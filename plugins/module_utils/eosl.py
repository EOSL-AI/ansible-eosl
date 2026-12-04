# -*- coding: utf-8 -*-
# Copyright: (c) 2026, EOSL.ai <hello@eosl.ai>
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""HTTP client for the EOSL.ai check route.

Since 1.2.0 this asks https://eosl.ai/api/v1/check about the part numbers a task names, at most 25
in one request. Matching happens on the EOSL.ai server. Versions up to 1.1.0 downloaded
https://eosl.ai/data/lookup.json (the whole database); that file stops being served on 2027-01-31.

EOSL.ai checks lists 25 part numbers at a time, up to a daily allowance per key (per address without
one). From 2027-03-01 a list needs an API key (https://eosl.ai/api/#key), sent as the X-EOSL-Key
header; until then a keyless answer carries a `notice`, collected in NOTICES for the caller to show
once. Answers are cached
for the life of the process, so several tasks or lookups in one play do not ask twice. When the
server refuses or cannot be reached this raises EoslError: a check that could not be made is a
failed task, never a list of "not found" parts.

Shaping lives in eosl_match.py and imports nothing from ansible, so it stays testable without a
framework. No third-party dependencies: stdlib plus ansible.module_utils.urls.
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import gzip
import io
import json

# Stdlib urllib.error, NOT ansible.module_utils.six.moves.urllib.error. `six.moves` is a lazy
# import shim that the AnsiballZ payload builder cannot always resolve statically, and ansible-core
# 2.15+ is Python 3 only, so six buys nothing here.
from urllib.error import HTTPError, URLError

from ansible.module_utils.urls import open_url

from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl_match import normalise

DEFAULT_API_URL = "https://eosl.ai/api/v1/check"
USER_AGENT = "ansible-eosl-lifecycle/1.3 (+https://eosl.ai/)"
BATCH = 25

_CACHE = {}
NOTICES = []  # EOSL.ai notices seen in this process, each once


class EoslError(Exception):
    """Raised for any failure to obtain or parse the lifecycle data."""


def check_url(api_url):
    """The check route for a configured URL. A playbook written for 1.1 may still carry the old
    lookup.json address; it means the same site, so it is translated rather than failed."""
    suffix = "/data/lookup.json"
    if api_url.endswith(suffix):
        return api_url[: -len(suffix)] + "/api/v1/check"
    return api_url


def _post(items, api_url, timeout, validate_certs, api_key=None):
    """One request for at most BATCH items. Returns the result rows, in order."""
    headers = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        headers["X-EOSL-Key"] = api_key
    try:
        # No explicit Accept-Encoding: open_url sets its own and decompresses gzip transparently.
        resp = open_url(
            api_url,
            data=json.dumps({"items": items, "records": True}),
            method="POST",
            headers=headers,
            timeout=timeout,
            validate_certs=validate_certs,
        )
        raw = resp.read()
    except HTTPError as e:
        message = ""
        try:
            message = json.loads(e.read().decode("utf-8")).get("message") or ""
        except Exception:  # noqa: BLE001 - the status code alone is still a usable reason
            pass
        raise EoslError(message or "HTTP %s from %s" % (e.code, api_url))
    except URLError as e:
        raise EoslError("could not reach %s: %s" % (api_url, e.reason))
    except Exception as e:  # noqa: BLE001 - surface the cause, never proceed on partial data
        raise EoslError("failed calling %s: %s" % (api_url, e))

    # SNIFF THE BYTES, DO NOT TRUST Content-Encoding. open_url decompresses the body but leaves
    # the Content-Encoding: gzip header on the response, so branching on that header tries to
    # gunzip already-plain JSON and dies with "Not a gzipped file". The gzip magic number
    # describes what the bytes ARE, which is the only thing that matters here.
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise EoslError("response from %s was not valid JSON: %s" % (api_url, e))

    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != len(items):
        # A 200 with an empty or truncated body is the exact failure that silently deleted 124
        # families from this database in July 2026. Treat it as an error, NEVER as "not found".
        raise EoslError(
            "response from %s did not answer every part number sent; refusing to report a short "
            "answer as 'not found'" % api_url
        )
    notice = data.get("notice")
    if notice and notice not in NOTICES:
        NOTICES.append(notice)
    return rows


def check_many(parts, vendor=None, api_url=DEFAULT_API_URL, timeout=30, validate_certs=True, use_cache=True,
               api_key=None):
    """Resolve part numbers to lookup records. Returns {part_as_supplied: record_or_None}."""
    url = check_url(api_url)
    api_key = (api_key or "").strip() or None
    vendor = (vendor or "").strip()
    out, todo = {}, []
    for p in parts:
        if p is None or str(p).strip() == "":
            continue
        key = str(p)
        ck = (url, key.strip().upper(), vendor.upper())
        if use_cache and ck in _CACHE:
            out[key] = _CACHE[ck]
        elif key not in todo:
            todo.append(key)
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        items = [dict(part=k, vendor=vendor) if vendor else dict(part=k) for k in chunk]
        for key, row in zip(chunk, _post(items, url, timeout, validate_certs, api_key)):
            rec = row.get("record") if row.get("found") else None
            out[key] = rec
            if use_cache:
                _CACHE[(url, key.strip().upper(), vendor.upper())] = rec
    return out


def resolve_many(parts, vendor=None, api_url=DEFAULT_API_URL, timeout=30, validate_certs=True, api_key=None):
    """Resolve an iterable of part numbers. Returns (results, unmatched).

    results maps the part number AS SUPPLIED to a normalised record, so callers can correlate
    against their own inventory without re-normalising.
    """
    recs = check_many(parts, vendor=vendor, api_url=api_url, timeout=timeout, validate_certs=validate_certs,
                      api_key=api_key)
    results, unmatched = {}, []
    for p in parts:
        if p is None or str(p).strip() == "":
            continue
        key = str(p)
        rec = recs.get(key)
        if rec is None:
            unmatched.append(key)
            results[key] = None
        else:
            results[key] = normalise(rec)
    return results, unmatched

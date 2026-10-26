# -*- coding: utf-8 -*-
# Copyright: (c) 2026, EOSL.ai <hello@eosl.ai>
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""HTTP client for the EOSL.ai lifecycle database.

Pure matching/shaping lives in eosl_match.py and imports nothing from ansible, so it stays testable
without a framework. This module adds only the network layer.

No third-party dependencies: stdlib plus ansible.module_utils.urls, matching the zero-dependency
posture of the rest of the EOSL.ai project.

ONE FETCH, NOT N. https://eosl.ai/data/lookup.json carries every tracked part number in a single
document (~93 KB gzipped, ~1.9 MB raw). Looking up 400 devices is one HTTP request, not 400 — which
is what makes this usable against a real inventory. The payload is cached per-process, so several
tasks or lookups in one play share the fetch.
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

from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl_match import (
    build_index,
    match,
    normalise,
)

DEFAULT_API_URL = "https://eosl.ai/data/lookup.json"
USER_AGENT = "ansible-eosl-lifecycle (+https://eosl.ai/)"

_CACHE = {}


class EoslError(Exception):
    """Raised for any failure to obtain or parse the lifecycle data."""


def fetch_lookup(api_url=DEFAULT_API_URL, timeout=30, use_cache=True, validate_certs=True):
    """Fetch and parse the lifecycle lookup document. Cached per-process by URL."""
    if use_cache and api_url in _CACHE:
        return _CACHE[api_url]
    try:
        # No explicit Accept-Encoding: open_url sets its own and decompresses gzip transparently.
        resp = open_url(
            api_url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            timeout=timeout,
            validate_certs=validate_certs,
        )
        raw = resp.read()
        # SNIFF THE BYTES, DO NOT TRUST Content-Encoding. open_url decompresses the body but leaves
        # the Content-Encoding: gzip header on the response, so branching on that header tries to
        # gunzip already-plain JSON and dies with "Not a gzipped file". Checking the gzip magic
        # number describes what the bytes ARE, which is the only thing that matters here, and it
        # stays correct whether or not a given ansible-core version decompresses for us.
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
    except HTTPError as e:
        raise EoslError("HTTP %s fetching %s" % (e.code, api_url))
    except URLError as e:
        raise EoslError("could not reach %s: %s" % (api_url, e.reason))
    except EoslError:
        raise
    except Exception as e:  # noqa: BLE001 - surface the cause, never proceed on partial data
        raise EoslError("failed fetching %s: %s" % (api_url, e))

    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise EoslError("response from %s was not valid JSON: %s" % (api_url, e))

    skus = data.get("skus") if isinstance(data, dict) else None
    if not isinstance(skus, list) or not skus:
        # A 200 with an empty or truncated body is the exact failure that silently deleted 124
        # families from this database in July 2026. Treat it as an error, NEVER as "no results" —
        # otherwise every part in the inventory reports as "not found" and the run looks clean.
        raise EoslError(
            "response from %s carried no part numbers — refusing to report an empty payload "
            "as 'not found'" % api_url
        )

    if use_cache:
        _CACHE[api_url] = skus
    return skus


def fetch_aliases(api_url=DEFAULT_API_URL, timeout=30, validate_certs=True):
    """Fetch https://eosl.ai/data/aliases.json (variant aliases, HISTORY §82), or None.

    The URL is the lookup URL with lookup.json replaced by aliases.json. Optional by design: any
    failure returns None and matching proceeds exactly as it did before the table existed.
    """
    url = api_url.replace("lookup.json", "aliases.json")
    if url == api_url:
        return None
    if url in _CACHE:
        return _CACHE[url]
    try:
        raw = open_url(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                       timeout=timeout, validate_certs=validate_certs).read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
        data = json.loads(raw.decode("utf-8"))
        al = {"open": data.get("open") or {}, "gated": data.get("gated") or {}}
    except Exception:  # noqa: BLE001 - optional data; never fail a play on it
        al = None
    _CACHE[url] = al
    return al


def resolve_many(parts, vendor=None, api_url=DEFAULT_API_URL, timeout=30, validate_certs=True):
    """Resolve an iterable of part numbers. Returns (results, unmatched).

    results maps the part number AS SUPPLIED to a normalised record, so callers can correlate
    against their own inventory without re-normalising.
    """
    skus = fetch_lookup(api_url=api_url, timeout=timeout, validate_certs=validate_certs)
    aliases = fetch_aliases(api_url=api_url, timeout=timeout, validate_certs=validate_certs)
    exact, loose_index = build_index(skus)
    results, unmatched = {}, []
    for p in parts:
        if p is None or str(p).strip() == "":
            continue
        key = str(p)
        rec = match(key, vendor, exact, loose_index, aliases)
        if rec is None:
            unmatched.append(key)
            results[key] = None
        else:
            results[key] = normalise(rec)
    return results, unmatched

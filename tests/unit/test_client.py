# -*- coding: utf-8 -*-
"""Unit tests for the HTTP client layer. Requires ansible-core (ansible.module_utils.urls).

    python -m pytest ansible-eosl/tests/unit/test_client.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "module_utils"))

# Stub the intra-collection import so eosl.py is importable without installing the collection
# under an ansible_collections/ tree.
import types  # noqa: E402
import eosl_match as _match  # noqa: E402

_pkg = "ansible_collections.eosl.lifecycle.plugins.module_utils"
for part in ("ansible_collections", "ansible_collections.eosl", "ansible_collections.eosl.lifecycle",
             "ansible_collections.eosl.lifecycle.plugins", _pkg):
    sys.modules.setdefault(part, types.ModuleType(part))
sys.modules[_pkg + ".eosl_match"] = _match

# ansible.module_utils.urls transitively imports `grp`, which does not exist on Windows — Ansible
# control nodes are POSIX-only. Skip rather than fail there; CI runs these on Linux.
m = pytest.importorskip(
    "eosl",
    reason="requires ansible-core on a POSIX control node (ansible.module_utils.urls needs grp)",
)


import json  # noqa: E402

REC = {"p": "X-1", "s": "x", "v": "V", "f": "F", "eol": "2025-10"}


def _resp(body, headers=None):
    class FakeResp:
        def __init__(self):
            self.headers = headers or {}

        def read(self):
            return body

    return FakeResp()


def _server(calls):
    """A stand-in for open_url that answers like /api/v1/check and records what it was sent."""
    def open_url(url, data=None, method=None, **kw):
        items = json.loads(data)["items"]
        calls.append({"url": url, "method": method, "items": items})
        rows = [{"part": i["part"], "found": True, "record": REC} if i["part"] == "X-1"
                else {"part": i["part"], "found": False} for i in items]
        return _resp(json.dumps({"results": rows}).encode())
    return open_url


def test_asks_the_check_route_and_caches(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "open_url", _server(calls))
    m._CACHE.clear()
    results, unmatched = m.resolve_many(["X-1", "NOPE"], vendor="V")
    assert results["X-1"]["end_of_service_life"] == "2025-10" and results["NOPE"] is None
    assert unmatched == ["NOPE"]
    assert calls[0]["url"] == "https://eosl.ai/api/v1/check" and calls[0]["method"] == "POST"
    assert calls[0]["items"] == [{"part": "X-1", "vendor": "V"}, {"part": "NOPE", "vendor": "V"}]
    m.resolve_many(["X-1", "NOPE"], vendor="V")      # served from cache
    assert len(calls) == 1
    m._CACHE.clear()


def test_sends_25_to_a_request(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "open_url", _server(calls))
    m._CACHE.clear()
    m.check_many(["P%d" % i for i in range(60)])
    assert [len(c["items"]) for c in calls] == [25, 25, 10]
    m._CACHE.clear()


def test_an_old_lookup_json_address_is_translated(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "open_url", _server(calls))
    m._CACHE.clear()
    m.check_many(["X-1"], api_url="https://mirror.example/data/lookup.json")
    assert calls[0]["url"] == "https://mirror.example/api/v1/check"
    m._CACHE.clear()


def test_a_short_answer_is_an_error_not_unmatched(monkeypatch):
    """A 200 with a truncated body deleted 124 families from this database once. It must be an error.

    This test would pass trivially if a short answer were read as "not found", so it asserts the
    raise: the gate has to be able to go red.
    """
    for body in (b'{"results": []}', b'{}', b'[]'):
        monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(body))
        m._CACHE.clear()
        with pytest.raises(m.EoslError) as e:
            m.check_many(["X-1"], use_cache=False)
        assert "did not answer every part number" in str(e.value)


def test_the_daily_limit_fails_with_the_servers_sentence(monkeypatch):
    import io
    from urllib.error import HTTPError
    msg = "This address has checked 250 of 250 part numbers today."

    def refuse(*a, **k):
        raise HTTPError("u", 429, "limit", {}, io.BytesIO(json.dumps({"message": msg}).encode()))
    monkeypatch.setattr(m, "open_url", refuse)
    m._CACHE.clear()
    with pytest.raises(m.EoslError) as e:
        m.resolve_many(["X-1"])
    assert msg in str(e.value)


# Regression tests for the CI failure "Not a gzipped file (b'17')". ansible's open_url decompresses
# gzip transparently BUT leaves Content-Encoding: gzip on the response, so the header is not
# evidence about the bytes. Both of these must pass; the header is deliberately a lie in the first.

GOOD = json.dumps({"results": [{"part": "X-1", "found": True, "record": REC}]}).encode()


def test_plain_body_with_a_lying_gzip_header_is_parsed(monkeypatch):
    monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(GOOD, {"Content-Encoding": "gzip"}))
    m._CACHE.clear()
    assert m.check_many(["X-1"], use_cache=False)["X-1"]["p"] == "X-1"


def test_genuinely_gzipped_body_is_decompressed(monkeypatch):
    import gzip
    import io
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as fh:
        fh.write(GOOD)
    monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(buf.getvalue(), {"Content-Encoding": "gzip"}))
    m._CACHE.clear()
    assert m.check_many(["X-1"], use_cache=False)["X-1"]["p"] == "X-1"


def _keyed_server(seen, extra=None):
    def open_url(url, data=None, method=None, headers=None, **kw):
        seen.append(headers or {})
        items = json.loads(data)["items"]
        body = {"results": [{"part": i["part"], "found": False} for i in items]}
        body.update(extra or {})
        return _resp(json.dumps(body).encode())
    return open_url


def test_no_key_sends_no_key_header(monkeypatch):
    seen = []
    monkeypatch.setattr(m, "open_url", _keyed_server(seen))
    m.check_many(["NOKEY-1"], use_cache=False)
    assert "X-EOSL-Key" not in seen[0]


def test_key_is_sent_as_a_header(monkeypatch):
    seen = []
    monkeypatch.setattr(m, "open_url", _keyed_server(seen))
    m.check_many(["KEY-1"], use_cache=False, api_key="eosl_0123456789abcdef0123")
    assert seen[0]["X-EOSL-Key"] == "eosl_0123456789abcdef0123"


def test_notice_is_collected_once_and_the_answer_stands(monkeypatch):
    seen = []
    del m.NOTICES[:]
    note = "From 2027-03-01, checking a list needs an API key."
    monkeypatch.setattr(m, "open_url", _keyed_server(seen, {"notice": note}))
    out = m.check_many(["N-%d" % i for i in range(30)], use_cache=False)
    assert len(out) == 30 and m.NOTICES == [note]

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


def test_fetch_rejects_an_empty_body_instead_of_reporting_no_results(monkeypatch):
    """A 200 with a truncated body deleted 124 families from this database once. It must be an error.

    This test would pass trivially if fetch_lookup returned [] on an empty payload, so it asserts
    the raise — the gate has to be able to go red.
    """
    class FakeResp:
        headers = {}

        def read(self):
            return b'{"skus": []}'

    monkeypatch.setattr(m, "open_url", lambda *a, **k: FakeResp())
    m._CACHE.clear()
    with pytest.raises(m.EoslError) as e:
        m.fetch_lookup(api_url="https://example.invalid/lookup.json", use_cache=False)
    assert "no part numbers" in str(e.value)


def test_fetch_parses_a_good_body_and_caches(monkeypatch):
    """The other half: the same code path must succeed on real-shaped input."""
    calls = {"n": 0}

    class FakeResp:
        headers = {}

        def read(self):
            calls["n"] += 1
            return b'{"skus": [{"p": "X-1", "s": "x", "v": "V", "f": "F"}]}'

    monkeypatch.setattr(m, "open_url", lambda *a, **k: FakeResp())
    m._CACHE.clear()
    url = "https://example.invalid/lookup.json"
    assert m.fetch_lookup(api_url=url)[0]["p"] == "X-1"
    m.fetch_lookup(api_url=url)          # served from cache
    assert calls["n"] == 1
    m._CACHE.clear()


# --- transport encoding -------------------------------------------------------------------------
# Regression tests for the CI failure "Not a gzipped file (b'17')". ansible's open_url decompresses
# gzip transparently BUT leaves Content-Encoding: gzip on the response, so the header is not
# evidence about the bytes. Both of these must pass; the header is deliberately a lie in the first.

def _resp(body, headers=None):
    class FakeResp:
        def __init__(self):
            self.headers = headers or {}

        def read(self):
            return body

    return FakeResp()


GOOD = b'{"skus": [{"p": "X-1", "s": "x", "v": "V", "f": "F"}]}'


def test_plain_body_with_a_lying_gzip_header_is_parsed(monkeypatch):
    """The exact CI failure: decompressed body, Content-Encoding still says gzip."""
    monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(GOOD, {"Content-Encoding": "gzip"}))
    m._CACHE.clear()
    assert m.fetch_lookup(api_url="https://example.invalid/a.json", use_cache=False)[0]["p"] == "X-1"


def test_genuinely_gzipped_body_is_decompressed(monkeypatch):
    """The other half: if a body really is gzipped, it must still be read."""
    import gzip as _gz
    import io as _io

    buf = _io.BytesIO()
    with _gz.GzipFile(fileobj=buf, mode="wb") as fh:
        fh.write(GOOD)
    monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(buf.getvalue(), {"Content-Encoding": "gzip"}))
    m._CACHE.clear()
    assert m.fetch_lookup(api_url="https://example.invalid/b.json", use_cache=False)[0]["p"] == "X-1"


def test_body_with_no_encoding_header_at_all_is_parsed(monkeypatch):
    monkeypatch.setattr(m, "open_url", lambda *a, **k: _resp(GOOD))
    m._CACHE.clear()
    assert m.fetch_lookup(api_url="https://example.invalid/c.json", use_cache=False)[0]["p"] == "X-1"
    m._CACHE.clear()

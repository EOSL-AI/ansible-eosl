# -*- coding: utf-8 -*-
"""Unit tests for part-number matching and record normalisation.

Imports eosl_match, which has NO ansible dependency — so these run anywhere.

Runnable standalone (no ansible-test, no Django, no network):

    python -m pytest ansible-eosl/tests/unit/test_matching.py

The matching functions here are a port of netbox-eosl/netbox_eosl/matching.py. The tests below
include the same cases so the two integrations cannot silently diverge on what a part number means.
"""
import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "module_utils"))

# Imported as a bare module so the test does not require the collection to be installed under an
# ansible_collections/ path.
import eosl_match as m  # noqa: E402


SKUS = [
    {"p": "WS-C3850-24T-L", "f": "Catalyst 3850 Series", "v": "Cisco", "s": "cisco-catalyst-3850",
     "eos": "2020-10", "eol": "2025-10", "src": "https://cisco.example/bulletin", "a": 0,
     "xs": 23, "xb": "Little or no runway", "bd": 1},
    {"p": "FortiGate-60E", "f": "FortiGate 60E", "v": "Fortinet", "s": "fortinet-fortigate-60e",
     "eos": "2026-09", "eol": "2031-09", "src": "https://fortinet.example/bulletin", "a": 0,
     "xs": 80, "xb": "Comfortable runway"},
    {"p": "C9300-24T-A", "f": "Catalyst 9300 Series", "v": "Cisco", "s": "cisco-catalyst-9300",
     "eos": "", "eol": "", "src": "https://cisco.example/datasheet", "a": 1, "xs": 100,
     "xb": "No end of life announced"},
]


@pytest.fixture
def index():
    return m.build_index(SKUS)


def test_loose_strips_punctuation_and_case():
    assert m.loose("FortiGate-60E") == "FORTIGATE60E"
    assert m.loose("fortigate 60e") == "FORTIGATE60E"
    assert m.loose("") == ""
    assert m.loose(None) == ""


def test_exact_match(index):
    exact, li = index
    assert m.match("WS-C3850-24T-L", "Cisco", exact, li)["s"] == "cisco-catalyst-3850"


def test_case_and_punctuation_insensitive(index):
    exact, li = index
    assert m.match("ws-c3850-24t-l", "Cisco", exact, li)["s"] == "cisco-catalyst-3850"
    assert m.match("WSC385024TL", "Cisco", exact, li)["s"] == "cisco-catalyst-3850"


def test_fortinet_abbreviation_expands_when_vendor_matches(index):
    exact, li = index
    assert m.match("FG-60E", "Fortinet", exact, li)["s"] == "fortinet-fortigate-60e"


def test_fortinet_abbreviation_is_vendor_gated(index):
    """FG-60E must NOT resolve when the manufacturer is not Fortinet — that would cross-match."""
    exact, li = index
    assert m.match("FG-60E", "Cisco", exact, li) is None
    assert m.match("FG-60E", None, exact, li) is None


def test_unknown_part_returns_none_not_a_near_neighbour(index):
    exact, li = index
    assert m.match("WS-C3850", "Cisco", exact, li) is None          # prefix must not match
    assert m.match("TOTALLY-MADE-UP", "Cisco", exact, li) is None
    assert m.match("", "Cisco", exact, li) is None
    assert m.match(None, "Cisco", exact, li) is None


def test_normalise_expands_wire_fields():
    rec = m.normalise(SKUS[0])
    assert rec["part_number"] == "WS-C3850-24T-L"
    assert rec["end_of_sale"] == "2020-10"
    assert rec["end_of_service_life"] == "2025-10"
    assert rec["source_url"] == "https://cisco.example/bulletin"
    assert rec["cisa_bod_26_02_scope"] is True
    assert rec["url"] == "https://eosl.ai/system/cisco-catalyst-3850/"


def test_normalise_none_is_none():
    assert m.normalise(None) is None


def test_status_active_when_no_eol_announced():
    assert m.normalise(SKUS[2])["status"] == "active"


def test_status_unknown_when_no_date_and_not_active():
    assert m.status_of({"active": False, "end_of_service_life": None}) == "unknown"


def test_status_reads_the_real_clock_not_a_hardcoded_date():
    """A hardcoded 'today' in a check invents findings — this project has been bitten by exactly that.

    Build the boundary cases relative to the actual current month.
    """
    today = datetime.date.today()
    past = "%04d-%02d" % (today.year - 1, today.month)
    future = "%04d-%02d" % (today.year + 1, today.month)
    current = "%04d-%02d" % (today.year, today.month)
    assert m.status_of({"active": False, "end_of_service_life": past}) == "unsupported"
    assert m.status_of({"active": False, "end_of_service_life": future}) == "supported"
    # The current month is not yet past.
    assert m.status_of({"active": False, "end_of_service_life": current}) == "supported"


def test_status_tolerates_malformed_dates_without_claiming_unsupported():
    assert m.status_of({"active": False, "end_of_service_life": "not-a-date"}) == "supported"


def test_summarise_counts_and_lists_unsupported():
    results = {
        "WS-C3850-24T-L": m.normalise(SKUS[0]),
        "C9300-24T-A": m.normalise(SKUS[2]),
        "MADE-UP": None,
    }
    counts, unsupported = m.summarise(results)
    assert counts["total"] == 3
    assert counts["not_found"] == 1
    assert counts["active"] == 1
    assert unsupported == ["WS-C3850-24T-L"]

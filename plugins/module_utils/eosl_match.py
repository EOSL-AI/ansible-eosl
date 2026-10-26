# -*- coding: utf-8 -*-
# Copyright: (c) 2026, EOSL.ai <hello@eosl.ai>
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Pure part-number matching and record shaping — NO ansible imports, so it is unit-testable standalone.

The split mirrors netbox-eosl, which keeps matching.py free of Django for the same reason: logic you
cannot test without booting a framework is logic that stops being tested.

THIS IS A PORT OF netbox-eosl/netbox_eosl/matching.py, DELIBERATELY. Two integrations that resolve
the same part number differently would be two definitions of one fact — the failure mode this project
has already been bitten by. If you change matching here, change it there, and keep
tests/unit/test_matching.py in step.
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import datetime
import re

# Official Fortinet SKU-abbreviation -> product-line prefixes. EOSL.ai stores the long form
# ("FortiGate-60E"); inventories commonly carry the short SKU form ("FG-60E").
FORTINET_PREFIX = {
    "FG": "FORTIGATE",
    "FS": "FORTISWITCH",
    "FAP": "FORTIAP",
    "FAZ": "FORTIANALYZER",
    "FMG": "FORTIMANAGER",
    "FWB": "FORTIWEB",
    "FAD": "FORTIADC",
    "FML": "FORTIMAIL",
    "FPX": "FORTIPROXY",
    "FEX": "FORTIEXTENDER",
    "FAC": "FORTIAUTHENTICATOR",
    "FDD": "FORTIDDOS",
    "FSA": "FORTISANDBOX",
}

BASE_URL = "https://eosl.ai"


def loose(s):
    """Uppercase, strip every non-alphanumeric char. 'FortiGate-60E' -> 'FORTIGATE60E'."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def build_index(skus):
    """Return (exact, loose_index): UPPER(pid)->rec and loose(pid)->rec.

    A loose key shared by two different families is struck out rather than resolved: stripping
    punctuation collapses distinct products onto one key (UAP-Outdoor / UAP-Outdoor+, and Palo Alto
    GP-100 against Dell GP100, across vendors), and first-writer-wins handed back whichever came first
    in the file. Unresolved is the correct answer to an ambiguous key. Same rule as src/match.js and
    functions/mcp.js (HISTORY §82).
    """
    exact, loose_index, ambiguous = {}, {}, set()
    for rec in skus:
        pid = (rec.get("p") or "").strip().upper()
        if not pid:
            continue
        exact.setdefault(pid, rec)
        lk = loose(pid)
        if lk in loose_index:
            if str(loose_index[lk].get("f")) != str(rec.get("f")):
                ambiguous.add(lk)
        else:
            loose_index[lk] = rec
    for k in ambiguous:
        loose_index.pop(k, None)
    return exact, loose_index


def _vendor_ok(vendor, rec):
    """True when no vendor is named, or the named vendor and the record's vendor contain one another."""
    lv, rv = loose(vendor), loose(rec.get("v"))
    return not lv or lv in rv or rv in lv


def _is_fortinet(vendor):
    return bool(vendor) and "FORTINET" in vendor.upper()


def candidate_loose_keys(part, vendor=None):
    """Loose keys to try, most-specific first. Vendor-gated aliases only; deterministic, never fuzzy."""
    keys, seen = [], set()

    def add(raw):
        k = loose(raw)
        if k and k not in seen:
            seen.add(k)
            keys.append(k)

    add(part)
    if _is_fortinet(vendor):
        lp = loose(part)
        for ab, full in FORTINET_PREFIX.items():
            if lp.startswith(ab) and len(lp) > len(ab) and not lp.startswith(full):
                add(full + lp[len(ab):])
    return keys


def match(part, vendor, exact, loose_index, aliases=None):
    """Resolve a part number to a record, or None. Exact -> loose -> Fortinet short code -> variant alias.

    `aliases` is https://eosl.ai/data/aliases.json (optional). Its entries are vetted when the site is
    built: every record an alias could mean has the same vendor and the same dates (EX4300-48T-TAA ->
    EX4300-48T, ASA5506 -> ASA5506-K8). "gated" aliases apply only when a vendor is named, and an alias
    hit must belong to the named vendor, so a Juniper MX80 can never resolve to a Meraki MX80.
    """
    if not part:
        return None
    u = part.strip().upper()
    if u in exact:
        return exact[u]
    keys = candidate_loose_keys(part, vendor)
    for k in keys:
        rec = loose_index.get(k)
        if rec:
            return rec
    if aliases:
        opened, gated = aliases.get("open") or {}, aliases.get("gated") or {}
        for k in keys:
            p = opened.get(k) or (gated.get(k) if loose(vendor) else None)
            rec = exact.get(str(p).upper()) if p else None
            if rec and _vendor_ok(vendor, rec):
                return rec
    return None


def normalise(rec):
    """Expand a compact lookup record into documented, stable field names.

    The wire format is abbreviated to keep the single-fetch payload small; users should never have
    to know that 'xb' means the support-runway band.
    """
    if rec is None:
        return None
    slug = rec.get("s")
    out = {
        "part_number": rec.get("p"),
        "family": rec.get("f"),
        "vendor": rec.get("v"),
        "slug": slug,
        "end_of_sale": rec.get("eos") or None,
        "end_of_service_life": rec.get("eol") or None,
        "active": bool(rec.get("a")),
        "support_runway_score": rec.get("xs"),
        "support_runway_band": rec.get("xb"),
        "source_url": rec.get("src") or None,
        "cisa_bod_26_02_scope": bool(rec.get("bd")),
        "url": "%s/system/%s/" % (BASE_URL, slug) if slug else None,
    }
    out["status"] = status_of(out)
    return out


def status_of(item, today=None):
    """'active' | 'unsupported' | 'supported' | 'unknown' — from the dates alone, never guessed.

    'active' means the manufacturer has announced no end of life. 'unknown' means this database
    holds no end-of-service-life date for the part; it does NOT mean the part is fine.

    `today` is injectable for tests only. It defaults to the real clock: a hardcoded "today" in a
    check is how this project once invented seven findings that did not exist.
    """
    if item.get("active"):
        return "active"
    eol = item.get("end_of_service_life")
    if not eol:
        return "unknown"
    return "unsupported" if _is_past(eol, today) else "supported"


def _is_past(ym, today=None):
    """True if a 'YYYY-MM' milestone is strictly before the current month."""
    try:
        parts = str(ym).split("-")
        y, mo = int(parts[0]), int(parts[1])
    except (ValueError, TypeError, IndexError):
        return False
    today = today or datetime.date.today()
    return (y, mo) < (today.year, today.month)


def summarise(results):
    """Counts by status, plus the unsupported part numbers — the list most playbooks act on."""
    counts = {"active": 0, "supported": 0, "unsupported": 0, "unknown": 0, "not_found": 0}
    unsupported = []
    for key, item in results.items():
        if item is None:
            counts["not_found"] += 1
            continue
        counts[item["status"]] = counts.get(item["status"], 0) + 1
        if item["status"] == "unsupported":
            unsupported.append(key)
    counts["total"] = len(results)
    return counts, sorted(unsupported)

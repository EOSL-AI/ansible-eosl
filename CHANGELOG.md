# Changelog

All notable changes to the `eosl.lifecycle` collection.

## 1.3.0

### Added

- An `api_key` option on `eosl.lifecycle.part_info` and the `eosl.lifecycle.eosl` lookup, also read
  from the `EOSL_API_KEY` environment variable. It is sent as an `X-EOSL-Key` header. From
  1 March 2027 EOSL.ai needs a key to check a list of part numbers; get one at
  https://eosl.ai/api/#key. Until then a run without a key works and shows EOSL.ai's notice as a
  warning. From that date, without a key, the task fails with the server's message; it never returns
  unchecked parts as `unmatched`.

## 1.2.0

### Changed

- The collection now asks `https://eosl.ai/api/v1/check` about the part numbers a task names, 25 in one
  request, and matching happens on the EOSL.ai server. Versions up to 1.1.0 downloaded
  `https://eosl.ai/data/lookup.json`, which stops being served on 31 January 2027. Upgrade before then.
- EOSL.ai checks up to a daily allowance per address (the current figure is on https://eosl.ai/api/). Past that, or when the server cannot be
  reached, the task fails with the server's message. It never returns unchecked parts as `unmatched`.
- An `api_url` still set to the old `.../data/lookup.json` address is translated to the check route on
  the same site.

## 1.1.0

### Added

- Variant aliases: after exact, loose and Fortinet short-code matching, parts resolve through EOSL.ai's
  vetted alias table (`/data/aliases.json`), fetched once per run and optional. Vendor packaging
  variants now find their record: Juniper `EX4300-48T-TAA`, Cisco `ASA5506`, Arista `DCS-7010TX-48-DC-R`,
  Meraki `MR36-HW`. Every alias is admitted only when all records it could mean share vendor and dates,
  and short or cross-vendor keys resolve only when a `vendor` is given.

### Fixed

- A loose key shared by two different products no longer resolves to whichever came first (Palo Alto
  `GP-100` against Dell `GP100`).

## 1.0.0

Initial release, published to Ansible Galaxy.

### Added

- `eosl.lifecycle.part_info` module — resolves a list of part numbers to source-backed end-of-sale
  and end-of-service-life dates, with the manufacturer's bulletin URL for each. Returns `parts`
  (per part number), an `unmatched` list, and summary counts. Supports check mode.
  The map is `parts` and not `results`: Ansible reserves `results` for loop output and silently
  renames a module return that uses it, which would have broken every documented example.
- `eosl.lifecycle.eosl` lookup plugin — the same data inline in templates and conditionals, with
  `on_missing` control (`null` / `skip` / `error`).
- Deterministic part-number matching: exact, then case/punctuation-insensitive, then vendor-gated
  SKU alias expansion (Fortinet `FG-` → `FortiGate-`). No fuzzy or substring matching; an unknown
  part is reported as unmatched and never resolved to a near neighbour.
- Single-request design: the whole lifecycle database is fetched once per process and cached, so an
  inventory of any size costs one HTTP round trip.
- No dependencies beyond ansible-core.

### Licence

Collection is **GPL-3.0-or-later**, the standard licence for Ansible modules (ansible-core itself is
GPLv3, and `ansible-test validate-modules` enforces the header). This covers the collection only —
the EOSL.ai dataset stays CC BY 4.0 and the NetBox plugin stays Apache-2.0.

### Notes

- Matching logic is a deliberate port of `netbox-eosl/netbox_eosl/matching.py` so both integrations
  resolve a given part number identically. Change one, change the other.
- An empty or truncated API response raises an error rather than reporting every part as "not
  found" — a silently truncated payload once removed 124 families from the upstream database, and a
  clean-looking "nothing matched" is the worst way for that to surface.

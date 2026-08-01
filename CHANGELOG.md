# Changelog

All notable changes to the `eosl.lifecycle` collection.

## 1.0.0 — unreleased

Initial release. Not yet published to Ansible Galaxy.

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

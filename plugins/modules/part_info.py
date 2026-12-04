#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, EOSL.ai <hello@eosl.ai>
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: part_info
short_description: Look up source-backed hardware end-of-life dates for part numbers
version_added: "1.0.0"
description:
  - Resolves enterprise hardware part numbers against the EOSL.ai lifecycle database and returns
    each part's end-of-sale date, end-of-service-life date, support status and the URL of the
    manufacturer's own end-of-life bulletin backing those dates.
  - The whole database is retrieved in a single HTTP request regardless of how many part numbers
    are supplied, so checking an entire inventory costs one round trip.
  - This module only reads remote data and never changes anything, so it fully supports check mode.
  - A part number the database does not carry is reported in RV(unmatched) and its entry in
    RV(parts) is C(null). It is never resolved to a similar part number.
options:
  part_numbers:
    description:
      - Part numbers to look up. Values are matched case-insensitively and ignoring punctuation.
    type: list
    elements: str
    required: true
  vendor:
    description:
      - Manufacturer name, used only to enable vendor-specific SKU abbreviation expansion
        (for example Fortinet C(FG-60E) to C(FortiGate-60E)).
      - Aliases are gated on this value, so supplying it cannot cross-match one manufacturer's
        part number onto another manufacturer's record.
    type: str
  api_url:
    description:
      - URL of the EOSL.ai check route. Lists are checked 25 part numbers a request, up to a daily
        allowance per key (per address without one); past that the task fails with the server's message.
    type: str
    default: https://eosl.ai/api/v1/check
  api_key:
    description:
      - EOSL.ai API key from U(https://eosl.ai/api/#key), sent as the C(X-EOSL-Key) header.
      - From 1 March 2027 a list check needs a key. Until then a task without one works and shows
        EOSL.ai's notice as a warning.
      - If not set, the C(EOSL_API_KEY) environment variable is used.
    type: str
    version_added: "1.3.0"
  timeout:
    description:
      - HTTP timeout in seconds.
    type: int
    default: 30
  validate_certs:
    description:
      - Whether to validate TLS certificates. Disabling this is not recommended.
    type: bool
    default: true
notes:
  - Dates describe what the manufacturer has published. Confirm anything load-bearing against the
    C(source_url) returned for that part before acting on it.
  - A status of C(unknown) means this database holds no end-of-service-life date for the part. It
    does not mean the part is supported.
seealso:
  - name: EOSL.ai JSON API
    description: Endpoint documentation for the data this module reads.
    link: https://eosl.ai/api/
  - name: EOSL.ai open dataset (CC BY 4.0)
    description: The same records as a downloadable dataset.
    link: https://eosl.ai/dataset/
author:
  - EOSL.ai (@Kranny36)
"""

EXAMPLES = r"""
- name: Check a handful of switches
  eosl.lifecycle.part_info:
    part_numbers:
      - WS-C3850-24T-L
      - N9K-C93180YC-EX
  register: eosl

- name: Show anything past vendor support
  ansible.builtin.debug:
    msg: "{{ eosl.summary.unsupported_part_numbers }}"

- name: Check the model this device reported, using gathered network facts
  eosl.lifecycle.part_info:
    part_numbers: "{{ [ansible_net_model] }}"
    vendor: Cisco
  register: eosl

- name: Fail the play if this device is past end of service life
  ansible.builtin.fail:
    msg: >-
      {{ ansible_net_model }} passed end of service life in
      {{ eosl.parts[ansible_net_model].end_of_service_life }}
      (source: {{ eosl.parts[ansible_net_model].source_url }})
  when: eosl.summary.counts.unsupported > 0

- name: Audit an entire inventory in one request, from a host var
  eosl.lifecycle.part_info:
    part_numbers: "{{ groups['all'] | map('extract', hostvars, 'device_model') | select('string') | list }}"
  delegate_to: localhost
  run_once: true
  register: audit
"""

RETURN = r"""
parts:
  description:
    - Map of each supplied part number to its lifecycle record, or C(null) when the database does
      not carry that part number.
    - Named C(parts) and not C(results) because Ansible reserves C(results) for loop output and
      silently renames a module return that uses it.
  returned: always
  type: dict
  sample:
    WS-C3850-24T-L:
      part_number: WS-C3850-24T-L
      family: Catalyst 3850 Series
      vendor: Cisco
      slug: cisco-catalyst-3850
      end_of_sale: "2020-10"
      end_of_service_life: "2025-10"
      status: unsupported
      active: false
      support_runway_score: 23
      support_runway_band: Little or no runway
      source_url: https://www.cisco.com/c/en/us/products/collateral/switches/catalyst-3850-series-switches/eos-eol-notice-c51-743072.html
      cisa_bod_26_02_scope: true
      url: https://eosl.ai/system/cisco-catalyst-3850/
unmatched:
  description: Supplied part numbers the database does not carry. Never guessed at.
  returned: always
  type: list
  elements: str
  sample: ["NOT-A-REAL-SKU"]
summary:
  description: Aggregate counts, and the part numbers that are past end of service life.
  returned: always
  type: dict
  contains:
    counts:
      description: Number of supplied parts in each status, plus C(total).
      type: dict
      returned: always
    unsupported_part_numbers:
      description: Supplied part numbers whose end-of-service-life date has passed.
      type: list
      returned: always
"""

from ansible.module_utils.basic import AnsibleModule, env_fallback
from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl import (
    DEFAULT_API_URL,
    NOTICES,
    EoslError,
    resolve_many,
)
from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl_match import summarise


def main():
    module = AnsibleModule(
        argument_spec=dict(
            part_numbers=dict(type="list", elements="str", required=True),
            vendor=dict(type="str"),
            api_url=dict(type="str", default=DEFAULT_API_URL),
            api_key=dict(type="str", no_log=True, fallback=(env_fallback, ["EOSL_API_KEY"])),
            timeout=dict(type="int", default=30),
            validate_certs=dict(type="bool", default=True),
        ),
        supports_check_mode=True,
    )

    try:
        results, unmatched = resolve_many(
            module.params["part_numbers"],
            vendor=module.params["vendor"],
            api_url=module.params["api_url"],
            timeout=module.params["timeout"],
            validate_certs=module.params["validate_certs"],
            api_key=module.params["api_key"],
        )
    except EoslError as e:
        module.fail_json(msg=str(e))
    for n in NOTICES:
        module.warn("%s Set api_key or EOSL_API_KEY." % n)

    counts, unsupported = summarise(results)
    module.exit_json(
        changed=False,
        parts=results,
        unmatched=unmatched,
        summary=dict(counts=counts, unsupported_part_numbers=unsupported),
    )


if __name__ == "__main__":
    main()

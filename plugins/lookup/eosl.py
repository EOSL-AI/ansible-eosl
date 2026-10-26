# -*- coding: utf-8 -*-
# Copyright: (c) 2026, EOSL.ai <hello@eosl.ai>
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
name: eosl
short_description: Look up hardware end-of-life dates for part numbers inline
version_added: "1.0.0"
description:
  - Returns the EOSL.ai lifecycle record for each part number given, for use directly in templates,
    conditionals and variable definitions.
  - The database is fetched once per process and cached, so repeated lookups in one play cost a
    single HTTP request.
  - Use the M(eosl.lifecycle.part_info) module instead when you want a registered result with
    summary counts, or when you need the run to fail cleanly on a lookup error.
options:
  _terms:
    description: Part numbers to look up.
    type: list
    elements: str
    required: true
  vendor:
    description:
      - Manufacturer name, used only to enable vendor-specific SKU abbreviation expansion.
      - Aliases are gated on this value, so it cannot cross-match between manufacturers.
    type: str
  api_url:
    description: URL of the lifecycle lookup document.
    type: str
    default: https://eosl.ai/data/lookup.json
  timeout:
    description: HTTP timeout in seconds.
    type: int
    default: 30
  validate_certs:
    description: Whether to validate TLS certificates.
    type: bool
    default: true
  on_missing:
    description:
      - What to do when the database does not carry a part number.
      - C(null) returns C(None) for that term, C(skip) omits it from the result list, C(error)
        fails the lookup.
      - A missing part is never resolved to a similar one under any setting.
    type: str
    choices: [ "null", skip, error ]
    default: "null"
notes:
  - Dates describe what the manufacturer has published. Confirm anything load-bearing against the
    returned C(source_url).
author:
  - EOSL.ai (@Kranny36)
"""

EXAMPLES = r"""
- name: Show the end-of-service-life date for one part
  ansible.builtin.debug:
    msg: "{{ lookup('eosl.lifecycle.eosl', 'WS-C3850-24T-L').end_of_service_life }}"

- name: Warn when the device model this host reported is past support
  ansible.builtin.debug:
    msg: "{{ ansible_net_model }} is past end of service life"
  vars:
    record: "{{ lookup('eosl.lifecycle.eosl', ansible_net_model, vendor='Cisco') }}"
  when: record is not none and record.status == 'unsupported'

- name: Build a report of several parts at once
  ansible.builtin.debug:
    msg: "{{ item.part_number }} -> {{ item.status }} ({{ item.source_url }})"
  loop: "{{ query('eosl.lifecycle.eosl', 'WS-C3850-24T-L', 'N9K-C93180YC-EX', on_missing='skip') }}"
"""

RETURN = r"""
_raw:
  description:
    - One lifecycle record per part number supplied, in the same order.
    - An entry is C(None) when the database does not carry that part and C(on_missing) is C(null).
  type: list
  elements: dict
"""

from ansible.errors import AnsibleError, AnsibleLookupError
from ansible.plugins.lookup import LookupBase

from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl import EoslError, fetch_aliases, fetch_lookup
from ansible_collections.eosl.lifecycle.plugins.module_utils.eosl_match import (
    build_index,
    match,
    normalise,
)


class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        self.set_options(var_options=variables, direct=kwargs)
        vendor = self.get_option("vendor")
        on_missing = self.get_option("on_missing")

        try:
            skus = fetch_lookup(
                api_url=self.get_option("api_url"),
                timeout=self.get_option("timeout"),
                validate_certs=self.get_option("validate_certs"),
            )
        except EoslError as e:
            raise AnsibleError("eosl lookup: %s" % e)

        aliases = fetch_aliases(
            api_url=self.get_option("api_url"),
            timeout=self.get_option("timeout"),
            validate_certs=self.get_option("validate_certs"),
        )
        exact, loose_index = build_index(skus)

        out = []
        for term in terms:
            rec = match(term, vendor, exact, loose_index, aliases)
            if rec is None:
                if on_missing == "error":
                    raise AnsibleLookupError(
                        "eosl lookup: no part number '%s' in the EOSL.ai database. It is not "
                        "resolved to a similar part on purpose — a wrong lifecycle date is worse "
                        "than none." % term
                    )
                if on_missing == "skip":
                    continue
                out.append(None)
                continue
            out.append(normalise(rec))
        return out

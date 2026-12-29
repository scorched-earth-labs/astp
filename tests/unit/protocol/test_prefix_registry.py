# Copyright 2026 Scorched Earth Labs, LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""SPEC §5.1.3 registers every versioned domain prefix the package hashes under, and no other.

A prefix used in code but not registered is an undocumented construction. One
registered but absent from the code is a construction the reference package
does not have. Both are read from the source, not from an import.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PREFIX = re.compile(r"\b[A-Z][A-Z0-9_]*:v\d+:")


def _registered() -> set:
    section = (ROOT / "SPEC.md").read_text(encoding="utf-8").split("#### 5.1.3 ", 1)[1].split("\n### ", 1)[0]
    return set(PREFIX.findall(section))


def _used() -> set:
    literal = re.compile(r"""["'](%s)""" % PREFIX.pattern)
    return {m for p in (ROOT / "astp").rglob("*.py") for m in literal.findall(p.read_text(encoding="utf-8"))}


def test_code_and_spec_name_the_same_prefixes():
    assert _used() - _registered() == set(), "used in code, not registered in SPEC §5.1.3"
    assert _registered() - _used() == set(), "registered in SPEC §5.1.3, not used in code"


def test_no_prefix_begins_another():
    every = _registered()
    assert len(every) > 50
    assert [(a, b) for a in every for b in every if a != b and b.startswith(a)] == []

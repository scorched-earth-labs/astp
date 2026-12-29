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
"""The 8.0.0 conformance documents and guide agree with the vectors and the package."""

import re
from pathlib import Path
from uuid import UUID

import pytest

from astp.adapters.memory_v8 import InMemoryRecordStoreV8, InMemoryVault
from astp.core.layer3_v4 import NODE_TYPES, hashed_fields

ROOT = Path(__file__).resolve().parents[2]
VECTORS = "".join(p.read_text() for p in sorted((ROOT / "vectors/8.0.0").glob("*.json")))
DOCUMENTS = {p.name: p.read_text() for p in sorted(ROOT.glob("CONFORMANCE*.md"))}
DEFINED = re.compile(r"^\*\*([A-Z][A-Z0-9]+-\d{3})\*\* —", re.M)


def section(name, start, end):
    text = DOCUMENTS[name]
    return text[text.index(start):text.index(end, text.index(start))]


@pytest.mark.parametrize("text", [
    DOCUMENTS["CONFORMANCE-AUTHOR.md"], DOCUMENTS["CONFORMANCE-LAYER3.md"],
    section("CONFORMANCE-TRUST.md", "**KH-008**", "**KH-004**"), section("CONFORMANCE-TRUST.md", "### 4.3 ", "## 5. "),
], ids=["author", "layer3", "trust-keys", "trust-8.0.0"])
def test_every_digest_is_in_the_vector_files(text):
    digests = set(re.findall(r"\b[0-9a-f]{64}\b", text))
    assert digests and not {d for d in digests if d not in VECTORS}


def test_every_vector_has_one_definition():
    ids = [(i, name) for name, text in DOCUMENTS.items() for i in DEFINED.findall(text)]
    repeated = {i for i, _ in ids if [j for j, _ in ids].count(i) > 1}
    assert not repeated
    families = "AR|SV|CDL|ER|WL|SS|HG|RN|LC|SH|TM"
    named = {i for text in [*DOCUMENTS.values(), (ROOT / "IMPLEMENTATION-AUTHOR.md").read_text()]
             for i in re.findall(rf"\b(?:{families})-\d{{3}}\b", text)}
    assert named <= {i for i, _ in ids}


@pytest.mark.parametrize("node_type", sorted(NODE_TYPES))
def test_the_document_lists_the_hashed_fields(node_type):
    assert ", ".join(f"`{f}`" for f in hashed_fields(node_type)) in DOCUMENTS["CONFORMANCE-LAYER3.md"]


def test_the_guide_example_runs():
    code = re.search(r"```python\n(.*?)```", (ROOT / "IMPLEMENTATION-AUTHOR.md").read_text(), re.S).group(1)
    episode_id = UUID(int=1)
    scope = dict(store=InMemoryRecordStoreV8(), vault=InMemoryVault(), episode_id=episode_id, node_id=UUID(int=2),
                 content=b"text", content_ref="c", content_hash="11" * 32)
    scope["store"].episodes[episode_id] = ("ACTIVE", None, None)
    exec(code, scope)
    assert scope["committed"]

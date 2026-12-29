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
"""
SPEC 8.0.0 draft constructions, checked against ``vectors/8.0.0/``.

Two checks per value: the library produces it, and so do the few lines of
``hashlib`` below, written from the draft text, which import nothing from
``astp``.
"""

import hashlib
import json
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from astp.core import codicil_v1 as C
from astp.core import seal_v4 as V

ROOT = Path(__file__).resolve().parents[2]
J = json.loads((ROOT / "vectors" / "8.0.0" / "author-seal-codicil.json").read_text(encoding="utf-8"))
B6 = json.loads((ROOT / "vectors" / "6.0.0" / "context-commitment.json").read_text(encoding="utf-8"))
EP = UUID(J["episode_id"])


# ── an independent implementation, from the draft text ──────────────────────

def sha(b): return hashlib.sha3_256(b).digest()
def u32(n): return n.to_bytes(4, "big")
def by(b): return b"\x01" + u32(len(b)) + b
def st(s): d = unicodedata.normalize("NFC", s).encode(); return b"\x02" + u32(len(d)) + d
def ui(n): return b"\x03" + n.to_bytes(8, "big")
def uu(s): return b"\x04" + UUID(s).bytes
def hs(h): return b"\x06" + bytes.fromhex(h)
def ls(enc, xs): return b"\x07" + u32(len(xs)) + b"".join(enc(x) for x in xs)
def op(enc, v): return b"\x00" if v is None else enc(v)


def ts(iso):
    d = datetime.fromisoformat(iso) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return b"\x05" + (d // timedelta(milliseconds=1)).to_bytes(8, "big")


def ref_author(a):
    if a["salt_hex"] is None:
        return sha(b"AUTHOR_COMMITMENT:v1:" + st(a["authored_by"])).hex()
    return sha(b"AUTHOR_COMMITMENT_SALTED:v1:" + by(bytes.fromhex(a["salt_hex"])) + st(a["authored_by"])).hex()


def ref_salt_id(h): return sha(b"COMMITMENT_SALT_ID:v1:" + by(bytes.fromhex(h))).hex()


def ref_component(kind, scheme, value, salt=None):
    head = st(kind) + op(st, scheme)
    if salt is None:
        return sha(b"REASONER_COMPONENT:v1:" + head + by(value)).hex()
    return sha(b"REASONER_COMPONENT_SALTED:v1:" + head + by(salt) + by(value)).hex()


def ref_descriptor(d):
    entries = [sha(b"REASONER_COMPONENT_ENTRY:v1:" + st(c["component_type"]) + st(c["capture_state"]) + op(st, c["digest_scheme"])
                   + op(st, c["strength"]) + op(hs, c["commitment"]) + op(hs, c["salt_id"])).hex()
               for c in sorted(d["components"], key=lambda c: c["component_type"].encode())]
    return sha(b"REASONER_DESCRIPTOR:v1:" + st(d["author_kind"]) + ls(hs, entries)).hex()


def ref_statement(s):
    return sha(b"REASONER_STATEMENT:v1:" + uu(s["first_segment_id"]) + uu(s["last_segment_id"]) + hs(s["subject_author_commitment"])
               + op(hs, s["subject_author_salt_id"]) + st(s["component_type"]) + op(st, s["digest_scheme"]) + st(s["strength"])
               + hs(s["commitment"]) + op(hs, s["salt_id"])).hex()


def ref_leaf(s):
    return sha(b"LEAF_HASH:v3:" + uu(s["node_id"]) + st(s["node_type"]) + st(s["schema_version"]) + ui(s["sequence_index"])
               + hs(s["content_hash"]) + op(uu, s["parent_node_id"]) + hs(s["author_commitment"]) + op(hs, s["author_salt_id"])
               + op(hs, s["descriptor_hash"]) + op(hs, s["evidence_hash"])).hex()


def ref_tree(leaves):
    level = [sha(b"TREE_LEAF:v2:" + bytes.fromhex(x)) for x in leaves]
    while len(level) > 1:
        level = [sha(b"TREE_NODE:v2:" + level[i] + level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0].hex()


def ref_set(prefix, hashes):
    m = sorted({bytes.fromhex(h) for h in hashes})
    return sha(prefix + u32(len(m)) + b"".join(m)).hex()


def ref_tombstone(t):
    ids = sorted(t["segment_ids"], key=lambda u: UUID(u).bytes)
    return sha(b"ERASURE_TOMBSTONE:v2:" + uu(t["tombstone_id"]) + uu(t["episode_id"]) + st(t["target_kind"]) + op(uu, t["entry_id"])
               + op(hs, t["target_hash"]) + ls(uu, ids) + ts(t["erased_at"]) + st(t["erasure_authority"]) + st(t["erasure_request_id"])
               + hs(t["erased_by_commitment"]) + op(hs, t["erased_by_salt_id"])).hex()


def ref_codicil(c):
    return sha(b"CODICIL:v1:" + uu(c["codicil_id"]) + uu(c["episode_id"]) + ui(c["codicil_sequence"]) + op(hs, c["prior_codicil_hash"])
               + op(hs, c["episode_root_hash"]) + st(c["content_kind"]) + hs(c["record_hash"]) + hs(c["author_commitment"])
               + op(hs, c["author_salt_id"]) + ts(c["created_at"]) + st(c["schema_version"])).hex()


def segs(key="segments"):
    return [V.SegmentSealInputV4(**{k: v for k, v in s.items() if k != "leaf_hash_v3"}) for s in J[key]]


def seal(segments=None, ephemeral=None):
    return V.compute_episode_seal_v4(EP, segments or segs(), capture_posture="declared_only", context_entry_hashes=J["context_entry_hashes"],
                                     signal_content_hashes=J["signals"], structural_member_hashes=J["structural_members"],
                                     ephemeral_segments=segs("ephemeral_segments") if ephemeral is None else ephemeral)


def chain(): return [C.ChainedCodicil(**c) for c in J["codicil_chain"]]


# ── vectors ─────────────────────────────────────────────────────────────────

def test_file_is_what_the_generator_writes():
    r = subprocess.run([sys.executable, "vectors/8.0.0/generate.py", "--check"], cwd=ROOT, env={"PYTHONPATH": str(ROOT)})
    assert r.returncode == 0


def test_author_commitments_and_salt_ids():
    for a in J["authors"].values():
        salt = bytes.fromhex(a["salt_hex"]) if a["salt_hex"] else None
        assert a["author_commitment"] == ref_author(a) == V.compute_author_commitment_v1(a["authored_by"], salt)
        if salt:
            assert a["salt_id"] == ref_salt_id(a["salt_hex"]) == V.compute_salt_id_v1(salt)


def test_components_and_descriptors():
    lab = bytes.fromhex(J["component_salt_hex"])
    for d in J["descriptors"].values():
        assert d["descriptor_hash"] == ref_descriptor(d)
        assert d["descriptor_hash"] == V.compute_descriptor_hash_v1(d["author_kind"], [V.ReasonerComponent(**c) for c in reversed(d["components"])])
        for c in d["components"]:
            if c["capture_state"] == "captured":
                k = c["component_type"]
                value = bytes.fromhex(J["base_weights_digest"]) if k == "base_weights" else J["component_values"][k].encode()
                assert c["commitment"] == ref_component(k, c["digest_scheme"], value, lab if c["salt_id"] else None)


def test_execution_evidence():
    e = J["evidence"]
    entries = sorted(sha(b"EXECUTION_EVIDENCE_ENTRY:v1:" + st(k) + hs(c) + op(hs, s)).hex() for k, c, s in e["entries"])
    assert e["evidence_hash"] == sha(b"EXECUTION_EVIDENCE:v1:" + ls(hs, entries)).hex() == J["segments"][5]["evidence_hash"]
    for bad in ([], [("tee-quote", "00" * 32, None)]):
        with pytest.raises(ValueError):
            V.compute_evidence_hash_v1(bad)


def test_a_plain_author_needs_a_descriptor():
    s = segs()[1]                                 # an older Segment: no descriptor, so its author must be salted
    with pytest.raises(ValueError):
        V.segment_leaf_hash_v3(s.model_copy(update={"author_salt_id": None}))


def test_leaves_statement_and_seal():
    assert J["statement"]["content_hash"] == ref_statement(J["statement"]) == J["segments"][-1]["content_hash"]
    for key in ("segments", "ephemeral_segments"):
        for raw, s in zip(J[key], segs(key)):
            assert raw["leaf_hash_v3"] == ref_leaf(raw) == V.segment_leaf_hash_v3(s)
    s = J["seal_v4"]
    assert s["spine_root"] == ref_tree([x["leaf_hash_v3"] for x in sorted(J["segments"], key=lambda x: x["sequence_index"])])
    assert s["exclusion_hash"] == ref_set(b"EXCLUSION:v3:", [x["leaf_hash_v3"] for x in J["ephemeral_segments"]])
    assert s["signal_manifest_hash"] == ref_set(b"SIGNAL_MANIFEST:v2:", J["signals"])
    assert s["structural_manifest_hash"] == ref_set(b"STRUCTURAL_MANIFEST:v1:", J["structural_members"])
    assert s["episode_root_hash"] == sha(b"EPISODE_ROOT:v3:" + uu(J["episode_id"]) + b"".join(hs(s[k]) for k in (
        "spine_root", "signal_manifest_hash", "structural_manifest_hash", "exclusion_hash", "context_manifest_hash"))).hex()
    assert json.loads(seal().model_dump_json()) == s
    assert (s["spine_algorithm_version"], s["hash_version"], s["ordering_version"]) == (4, 3, 2)


def test_context_manifest_is_the_ratified_version_3_value():
    assert J["seal_v4"]["context_manifest_hash"] in json.dumps(B6)


def test_tombstones_adoption_and_codicils():
    for t in J["tombstones"].values():
        body = {k: v for k, v in t.items() if k != "tombstone_hash"}
        assert t["tombstone_hash"] == ref_tombstone(t) == C.compute_erasure_tombstone_hash_v2(C.ErasureTombstoneV2(**body))
    rows = sorted(J["older_codicils"], key=lambda r: (r["created_at"], UUID(r["codicil_id"]).bytes))
    assert J["adoption_record_hash"] == sha(b"CODICIL_ADOPTION:v1:" + ls(uu, [r["codicil_id"] for r in rows])
                                            + ls(hs, [r["content_hash"] for r in rows]) + ls(ts, [r["created_at"] for r in rows])).hex()
    for c in J["codicil_chain"]:
        assert c["codicil_hash"] == ref_codicil(c)
    r = C.verify_codicil_chain(chain(), EP)
    assert r.ok and r.length == 4 and r.head == J["codicil_chain"][-1]["codicil_hash"]


# ── what the constructions must guarantee ───────────────────────────────────

@pytest.mark.parametrize("change", [{"author_commitment": "00" * 32}, {"author_salt_id": None}, {"descriptor_hash": None},
                                    {"evidence_hash": "00" * 32}])
def test_changing_who_or_what_wrote_a_segment_changes_the_root(change):
    s = segs()
    s[4] = s[4].model_copy(update=change)
    assert seal(s).episode_root_hash != J["seal_v4"]["episode_root_hash"]


def test_the_seal_reads_no_author_name():
    assert not {"authored_by", "author", "salt"} & set(V.SegmentSealInputV4.model_fields)


def test_equal_ephemeral_segments_do_not_collapse():
    e = segs("ephemeral_segments")
    assert e[0].content_hash == e[1].content_hash
    assert seal(ephemeral=e[:1]).exclusion_hash != seal(ephemeral=e).exclusion_hash


def test_descriptor_refusals():
    good = [V.ReasonerComponent(**c) for c in J["descriptors"]["hosted_agent"]["components"]]
    for kind, comps in [("agent", good[1:]), ("agent", good + good[:1]), ("human", good), ("robot", []),
                        ("agent", good + [V.ReasonerComponent(component_type="unnamespaced", capture_state="absent")])]:
        with pytest.raises(ValueError):
            V.compute_descriptor_hash_v1(kind, comps)
    with pytest.raises(ValueError):
        V.compute_component_commitment_v1("tool_definitions", b"")


def test_reading_a_component_change():
    def c(state="captured", commitment="11" * 32, strength="verifiable", salt=None, scheme=None):
        cap = state == "captured"
        return V.ReasonerComponent(component_type="adapter", capture_state=state, commitment=commitment if cap else None,
                                   strength=strength if cap else None, salt_id=salt, digest_scheme=scheme)
    cases = [
        (c(), c(), "unchanged"), (c(), c(commitment="22" * 32), "changed"),
        (c(), c(commitment="22" * 32, strength="attested"), "changed"),      # strength must not hide a change
        (c(), c(strength="attested"), "evidence_changed"), (c(), c("absent"), "changed"), (c("absent"), c("absent"), "unchanged"),
        (c(), c("declared_incomplete"), "unknown"), (c("absent"), c("declared_incomplete"), "unknown"),
        (c(), c(salt="33" * 32), "not_comparable"), (c(), c(scheme="x"), "not_comparable"), (c(), None, "not_comparable"),
    ]
    for a, b, want in cases:
        assert V.compare_component(a, b) == V.compare_component(b, a) == want


def test_reading_two_descriptors():
    hosted, local = ([V.ReasonerComponent(**c) for c in J["descriptors"][k]["components"]] for k in ("hosted_agent", "local_agent"))
    assert V.compare_descriptors(None, local) == V.compare_descriptors(local, None) == {"*": "not_comparable"}
    assert V.compare_descriptors(hosted, local) == {
        "adapter": "unknown", "base_weights": "unknown", "instructions": "unchanged", "model_identifier": "not_comparable",
        "sampling_parameters": "unchanged", "tool_definitions": "unchanged"}


def test_chain_detects_removal_reordering_alteration_and_second_starts():
    c = chain()
    second = c[0].model_copy(update={"codicil_id": uuid4()})
    readopt = c[1].model_copy(update={"content_kind": "adoption"})
    readopt.codicil_hash = C.compute_codicil_hash_v1(readopt)
    for bad, at in [(c[:1] + c[2:], 2), ([c[1], c[0]] + c[2:], 1), (c[1:], 1), ([c[0], second] + c[1:], 2), ([c[0], readopt], 2),
                    ([c[0], c[1].model_copy(update={"record_hash": "00" * 32})] + c[2:], 2)]:
        r = C.verify_codicil_chain(bad, EP)
        assert not r.ok and r.failed_at == at


def test_only_an_anchor_shows_the_last_codicil_was_removed():
    c = chain()
    cut, head = c[:-1], c[-1].codicil_hash
    assert C.verify_codicil_chain(cut, EP).ok
    assert C.check_anchored_heads(c, [head], submitters_authenticated=True) == "anchored"
    assert C.check_anchored_heads(cut, [head], submitters_authenticated=True) == "failure"
    assert C.check_anchored_heads(cut, [head], submitters_authenticated=False) == "unexplained_receipt"
    assert C.check_anchored_heads(c, [c[1].codicil_hash], submitters_authenticated=True) == "unanchored_tail"


def test_a_codicil_replaced_before_a_newer_anchored_head_is_found():
    c, heads, out, prior = chain(), [x.codicil_hash for x in chain()], [], None
    for x in c:
        x = x.model_copy(update={"prior_codicil_hash": prior, **({"record_hash": "00" * 32} if x.codicil_sequence == 2 else {})})
        x.codicil_hash = prior = C.compute_codicil_hash_v1(x)
        out.append(x)
    assert C.verify_codicil_chain(out, EP).ok
    assert C.check_anchored_heads(out, [heads[1], prior], submitters_authenticated=True) == "failure"


def test_tombstone_refuses_the_salt_it_destroys():
    t = {k: v for k, v in J["tombstones"]["author"].items() if k != "tombstone_hash"}
    with pytest.raises(ValueError):
        C.compute_erasure_tombstone_hash_v2(C.ErasureTombstoneV2(**{**t, "erased_by_salt_id": t["target_hash"]}))


# ── structure written under 8.0.0, and the version an Episode seals under ───

def test_structure_written_under_8_0_0():
    x = J["structure_8_0_0"]
    b, g, s = x["branch_point"], x["gate"], x["seal_v4"]
    through = [i["leaf_hash_v3"] for i in J["segments"][:5]]
    assert b["spine_merkle_snapshot"] == ref_tree(through) and b["source_segment_id"] == J["segments"][4]["node_id"]
    assert b["member_hash"] == sha(b"BRANCH_POINT:v2:" + uu(b["branch_point_id"]) + uu(b["episode_id"]) + uu(b["branch_id"])
                                   + uu(b["source_segment_id"]) + hs(b["spine_merkle_snapshot"]) + st(b["branch_type"])
                                   + st(b["declaration_type"]) + ts(b["created_at"]) + op(hs, b["parent_hash"])).hex()
    text = sha(b"HITL_TEXT:v1:" + uu(g["hitl_event_id"]) + st("context_json") + by(bytes.fromhex(g["context_salt_hex"])) + st(g["context_json"])).hex()
    context = sha(b"HITL_CONTEXT:v3:" + uu(g["hitl_event_id"]) + st(g["hitl_request_id"]) + uu(J["episode_id"]) + st(g["gate_type"])
                  + st(g["requesting_agent"]) + ts(g["invoked_at"]) + hs(text)).hex()
    resolution = sha(b"HITL_RESOLUTION:v3:" + uu(g["hitl_event_id"]) + st(g["decision"]) + st(g["resolved_by"]) + ts(g["resolved_at"])
                     + op(hs, g["rationale_commitment"])).hex()
    assert (g["context_commitment"], g["context_hash"], g["resolution_hash"]) == (text, context, resolution)
    assert g["member_hash"] == sha(b"HITL_NODE:v3:" + hs(context) + hs(resolution) + ls(hs, []) + ls(hs, [])).hex()
    assert s["structural_manifest_hash"] == ref_set(b"STRUCTURAL_MANIFEST:v1:", [*J["structural_members"], b["member_hash"], g["member_hash"]])
    assert s["episode_root_hash"] == sha(b"EPISODE_ROOT:v3:" + uu(J["episode_id"]) + b"".join(hs(s[k]) for k in (
        "spine_root", "signal_manifest_hash", "structural_manifest_hash", "exclusion_hash", "context_manifest_hash"))).hex()


def test_seal_version_cases():
    x = J["seal_versions"]
    node, author, identifier = "structural_node_not_committable", "segment_without_author", "episode_id_not_uuid"
    assert [(c["seal_version"], [r["reason"] for r in c["reasons"]], c["takes_a_new_segment"]) for c in x["cases"]] == [
        (4, [], True), (3, [author], False), (1, [node], False), (1, [identifier], False), (1, [node, author], False)]
    assert [c["report"] for c in x["checks"]] == [
        "justified", "justified", "unjustified", "unjustified", "unjustified", "justified", "justified", "unjustified"]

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
SPEC 8.0.0 draft: post-quantum signatures, human gates, renewal, and the
reasoner additions. Hashes are checked against ``vectors/8.0.0/signatures.json``
and against ``hashlib`` code that imports nothing from ``astp``.
"""

import hashlib
import hmac
import json
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from astp.core import codicil_v1 as C
from astp.core import hitl_v3 as G
from astp.core import seal_v4 as V
from astp.core import signature_renewal as R
from astp.nodes.segment.payload import SegmentPayload
from astp.protocol import keys as K
from astp.protocol import signatures as S
from astp.protocol import witness_v3 as W
from astp.protocol.errors import GovernanceViolation

ROOT = Path(__file__).resolve().parents[2]
J = json.loads((ROOT / "vectors" / "8.0.0" / "signatures.json").read_text(encoding="utf-8"))
T = datetime(2027, 1, 1, tzinfo=timezone.utc)
SALT, SALT2 = b"\x01" * 32, b"\x02" * 32
PQ, PQ2 = (S.private_key_from_seed("ml-dsa-65", bytes([i]) * 32) for i in (1, 2))
ED = S.private_key_from_seed("ed25519", bytes([3]) * 32)
H = "11" * 32


# ── an independent implementation, from the draft text ──────────────────────

def sha(b): return hashlib.sha3_256(b).hexdigest()
def f(tag, b): return bytes([tag]) + len(b).to_bytes(4, "big") + b
def by(b): return f(1, b)
def st(s): return f(2, unicodedata.normalize("NFC", s).encode())
def ui(n): return b"\x03" + n.to_bytes(8, "big")
def uu(s): return b"\x04" + UUID(s).bytes
def hs(h): return b"\x06" + bytes.fromhex(h)
def ls(enc, xs): return b"\x07" + len(xs).to_bytes(4, "big") + b"".join(enc(x) for x in xs)
def ts(iso): return b"\x05" + ((datetime.fromisoformat(iso) - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(milliseconds=1)).to_bytes(8, "big")


def ref_entry(e):
    key = by(bytes.fromhex(e["public_key"])) if e.get("public_key") else b"\x00"
    return sha(b"SIGNATURE_ENTRY:v1:" + hs(e["signed_hash"]) + st(e["signature_scheme"]) + key + by(bytes.fromhex(e["signature"]))
               + ui(e["key_derivation_version"]))


def ref_hkdf(ikm, salt, info, n):
    prk, out, t = hmac.new(salt, ikm, hashlib.sha3_256).digest(), b"", b""
    for i in range(1, -(-n // 32) + 1):
        t = hmac.new(prk, t + info.encode() + bytes([i]), hashlib.sha3_256).digest()
        out += t
    return out[:n]


def ref_tree(leaves):
    level = [hashlib.sha3_256(b"TREE_LEAF:v2:" + bytes.fromhex(x)).digest() for x in leaves]
    while len(level) > 1:
        level = [hashlib.sha3_256(b"TREE_NODE:v2:" + level[i] + level[i + 1]).digest() if i + 1 < len(level) else level[i]
                 for i in range(0, len(level), 2)]
    return level[0].hex()


def test_keys():
    k = J["keys"]
    ws = ref_hkdf(bytes.fromhex(k["root_key_material"]), k["workspace_id"].encode(), "astp.workspace.v3", 32)
    assert ws.hex() == k["workspace_key"]
    for scheme, n in (("ed25519", 32), ("ml-dsa-65", 32), ("slh-dsa-shake-192s", 72)):
        node = ref_hkdf(ws, k["node_id"].encode(), f"astp.node.v3:episode:{scheme}", n)
        assert node.hex() == k["node_seeds"][scheme]
        assert ref_hkdf(node, bytes.fromhex(k["spine_root"]), f"astp.seal.v3:{scheme}", n).hex() == k["seal_seeds"][scheme]
    assert k["node_seeds"]["ed25519"] != k["node_seeds"]["ml-dsa-65"]
    with pytest.raises(ValueError):
        K.derive_node_seed_v3(ws, "n", "episode", "rsa")


def test_entries_verify_and_hash():
    for name, e in J["entries"].items():
        assert e["entry_hash"] == ref_entry(e), name
        assert S.verify_signature(e["signature_scheme"], bytes.fromhex(e["public_key"]), bytes.fromhex(e["signature"]), e["signed_hash"]) == S.VALID


def test_gate():
    g = J["gate"]
    ev = uu(g["hitl_event_id"])
    c1 = sha(b"HITL_TEXT:v1:" + ev + st("context_json") + by(bytes.fromhex(g["context_salt_hex"])) + st(g["context_json"]))
    c2 = sha(b"HITL_TEXT:v1:" + ev + st("rationale") + by(bytes.fromhex(g["rationale_salt_hex"])) + st(g["rationale"]))
    assert (c1, c2) == (g["context_commitment"], g["rationale_commitment"])
    ctx = sha(b"HITL_CONTEXT:v3:" + ev + st(g["hitl_request_id"]) + uu(g["episode_id"]) + st(g["gate_type"]) + st(g["requesting_agent"])
              + ts(g["invoked_at"]) + hs(c1))
    res = sha(b"HITL_RESOLUTION:v3:" + ev + st(g["decision"]) + st(g["resolved_by"]) + ts(g["resolved_at"]) + hs(c2))
    assert (ctx, res) == (g["context_hash"], g["resolution_hash"])
    a, b = (sorted(ref_entry(J["entries"][n]) for n in g[k]) for k in ("invocation_entries", "resolution_entries"))
    assert g["node_hash"] == sha(b"HITL_NODE:v3:" + hs(ctx) + hs(res) + ls(hs, a) + ls(hs, b))


def test_renewals_and_batch():
    hashes = []
    for r in J["renewals"]:
        out = sorted((ref_entry(e), e["reason"]) for e in r["excluded"])
        want = sha(b"SIGNATURE_RENEWAL:v1:" + uu(r["renewal_id"]) + uu(r["node_id"]) + st(r["node_type"]) + hs(r["root"]) + ui(r["root_version"])
                   + ls(hs, sorted(ref_entry(J["entries"][n]) for n in r["covered"])) + ls(hs, [h for h, _ in out])
                   + ls(st, [w for _, w in out]) + ts(r["renewed_at"]))
        assert r["renewal_hash"] == want
        hashes.append(want)
    b = J["batch"]
    assert b["batch_root"] == sha(b"SIGNATURE_RENEWAL_BATCH:v1:" + uu(b["batch_id"]) + ui(len(hashes)) + hs(ref_tree(hashes)))
    proof, batch_id = R.InclusionProofV2(**b["proof_of_second"]), UUID(b["batch_id"])
    assert R.verify_in_batch(hashes[1], proof, batch_id, b["batch_root"])
    assert not R.verify_in_batch(hashes[0], proof, batch_id, b["batch_root"])
    assert not R.verify_in_batch(hashes[1], proof.model_copy(update={"leaf_count": 3}), batch_id, b["batch_root"])


def test_weights_and_segment_payload():
    files = J["weights"]["files"]
    order = sorted(files, key=lambda p: p.encode())
    assert J["weights"]["digest"] == sha(b"WEIGHTS_FILE_SET:v1:" + ls(st, order) + ls(hs, [files[p] for p in order]))
    for bad in ({}, {"/abs": H}, {"a/../b": H}, {"./a": H}, {"e\u0301": H, "\u00e9": H}):
        with pytest.raises(ValueError):
            V.compute_weights_file_set_digest(bad)
    p = J["segment_payload"]
    assert p["content_hash"] == sha(json.dumps({k: p[k] for k in ("content", "form", "segment_type")}, separators=(",", ":"), ensure_ascii=False).encode())
    a, b = (SegmentPayload("message", who, "x", content_hash_form=None) for who in ("one", "two"))
    assert SegmentPayload("message", "one", "x").compute_content_hash() == SegmentPayload("message", "two", "x").compute_content_hash()
    assert SegmentPayload.from_dict({"segment_type": "message", "author": "one", "content": "x"}).content_hash_form is None
    assert a.to_content_hash_input_v2() == b.to_content_hash_input_v2() and a.to_content_hash_input() != b.to_content_hash_input()


def test_the_file_is_current():
    assert subprocess.run([sys.executable, str(ROOT / "vectors/8.0.0/generate_signatures.py"), "--check"]).returncode == 0


# ── schemes ─────────────────────────────────────────────────────────────────

SLH = S.SignatureEntry(signature_scheme="slh-dsa-shake-192s", public_key=b"\0" * 48, signature=b"\0" * 16224)


def test_a_signature_is_valid_invalid_or_not_checked():
    e = S.sign_entry(PQ, H)
    assert S.check_entry(H, e) == S.VALID and S.check_entry("22" * 32, e) == S.INVALID
    assert S.check_entry(H, SLH) == S.NOT_CHECKED
    for change in ({"signature": e.signature[:-1]}, {"public_key": e.public_key + b"\0"}, {"signature_scheme": "ed25519"},
                   {"signature_scheme": "rsa"}, {"public_key": None}):
        assert S.check_entry(H, e.model_copy(update=change)) == S.INVALID
    # a wrong length is invalid even where the scheme cannot be checked
    assert S.check_entry(H, SLH.model_copy(update={"signature": SLH.signature[:-1]})) == S.INVALID
    with pytest.raises(NotImplementedError):
        S.private_key_from_seed("slh-dsa-shake-192s", bytes(72))


def test_a_phase_has_one_result():
    pq, ed = S.sign_entry(PQ, H), S.sign_entry(ED, H)
    assert S.check_signed_phase(H, []) == "unsigned"
    assert S.check_signed_phase(H, [pq]) == S.check_signed_phase(H, [pq, ed]) == S.VALID
    assert S.check_signed_phase(H, [ed]) == S.INVALID                                   # nothing post-quantum
    assert S.check_signed_phase(H, [pq, S.sign_entry(ED, "22" * 32)]) == S.INVALID      # one good, one bad
    assert S.check_signed_phase(H, [pq, SLH]) == S.NOT_CHECKED


# ── witnesses ───────────────────────────────────────────────────────────────

def witness(key, name, **kw):
    return W.sign_witness_record(key, **{**dict(witness_id=name, node_id=UUID(int=1), node_type="episode", root=H, root_version=4,
                                               sequence_index=0, logical_clock=0, witnessed_at=T, role="VERIFIER"), **kw})


def unchecked(name):
    return witness(PQ, name).model_copy(update={"signature_scheme": SLH.signature_scheme, "signature": SLH.signature, "public_key": SLH.public_key,
                                               "public_key_fingerprint": sha(SLH.public_key)})


def test_only_post_quantum_witnesses_count():
    old, new = witness(ED, "a"), witness(PQ, "b")
    assert W.check_witness_record(old, "author") == S.VALID                              # valid, and not counted
    assert W.witness_threshold([old], "author", 1) == "not_met"
    assert W.witness_threshold([old, new], "author", 1) == "met"
    assert W.witness_threshold([witness(ED, "b"), new], "author", 2) == "not_met"        # one party under two schemes
    assert W.witness_threshold([witness(PQ, "a"), new], "author", 2) == "not_met"        # one key under two names
    assert W.witness_threshold([witness(ED, "c"), new], "author", 2) == "not_met"        # two parties, one of them not counted


def test_a_seal_does_not_proceed_on_a_witness_it_could_not_check():
    assert W.witness_threshold([unchecked("a")], "author", 1) == "not_determinable"
    assert W.witness_threshold([unchecked("a"), witness(PQ, "b")], "author", 1) == "met"
    with pytest.raises(GovernanceViolation):
        W.enforce_witness_threshold([unchecked("a")], "author", 1)


def test_the_author_cannot_witness_and_an_erased_author_cannot_be_checked():
    r = witness(PQ, "a")
    assert W.check_witness_record(r, "a") == S.INVALID
    assert W.check_witness_record(r, None) == W.AUTHOR_NOT_CHECKABLE
    other = witness(PQ, "b")
    recorded = W.author_checks([r, other], "a")                   # what the erasure's start keeps
    assert recorded == {r.commitment_hash: "self", other.commitment_hash: "not_self"} and "a" not in recorded.values()
    assert W.check_witness_record(r, None, recorded) == S.INVALID and W.check_witness_record(other, None, recorded) == S.VALID
    assert W.witness_threshold([r, other], None, 1, recorded) == "met"
    assert W.witness_threshold([other], None, 1) == "not_re_established"
    assert W.witness_threshold([unchecked("c")], None, 1) == "not_determinable"
    gone = W.clear_self_witness(r)                                # it named the author, so it goes too
    assert gone.commitment_hash == r.commitment_hash and gone.witness_id is gone.public_key is gone.signature is None
    assert W.check_witness_record(gone, None, recorded) == W.check_witness_record(gone, "x") == S.INVALID
    for change in ({"root": "22" * 32}, {"public_key_fingerprint": "22" * 32}):
        assert W.check_witness_record(r.model_copy(update=change), "x") == S.INVALID


def test_an_erasure_does_not_make_an_episode_unsealable():
    late, unchecked_one = witness(PQ, "b"), unchecked("c")
    recorded = {late.commitment_hash: W.NOT_POSSIBLE}
    assert W.enforce_witness_threshold([witness(PQ, "b")], "a", 1) == ()
    assert W.enforce_witness_threshold([late], None, 1, recorded) == (late.commitment_hash,)          # it proceeds, and says so
    for records, known, minimum in (([late], {}, 1), ([late], recorded, 2), ([unchecked_one], recorded, 1), ([], recorded, 1),
                                    ([witness(ED, "d")], recorded, 1)):
        with pytest.raises(GovernanceViolation):
            W.enforce_witness_threshold(records, None, minimum, known)
    with pytest.raises(GovernanceViolation):
        W.enforce_witness_threshold([late], "b", 1, recorded)                                         # the author is known, and is the witness


# ── gates ───────────────────────────────────────────────────────────────────

def gate(rationale="no", signed=True):
    g = G.raise_gate(hitl_event_id=UUID(int=5), hitl_request_id="r", episode_id=UUID(int=1), gate_type="APPROVAL_REQUIRED",
                     requesting_agent="agent", invoked_at=T, context_json="{}", context_salt=SALT)
    if signed:
        g = g.model_copy(update={"invocation_signatures": (S.sign_entry(PQ, G.compute_hitl_context_hash_v3(g)),)})
    g = G.resolve_gate(g, status="RESOLVED", decision="REJECTED", resolved_by="p-1", resolved_at=T, rationale=rationale, rationale_salt=SALT2)
    if signed:
        g = g.model_copy(update={"resolution_signatures": (S.sign_entry(PQ2, G.compute_hitl_resolution_hash_v3(g)),)})
    return g


def test_a_gate_seals_and_verifies_after_both_texts_are_erased():
    g = gate()
    before = G.gate_member_hash(g)
    assert G.check_gate_texts(g) == {"context_json": "matches", "rationale": "matches"}
    for field in ("context_json", "rationale"):
        g = G.erase_gate_text(g, field)
        assert G.gate_member_hash(g) == before
    assert (g.context_json, g.context_salt, g.rationale, g.rationale_salt) == (None,) * 4
    assert G.check_gate_signatures(g) == {"invocation": "valid", "resolution": "valid"}
    gone = frozenset({g.context_commitment})
    assert G.check_gate_texts(g, gone) == {"context_json": "content no longer available", "rationale": "content missing, no erasure recorded"}


def test_what_a_gate_refuses():
    g = gate()
    for change in ({"rationale": "yes"}, {"resolution_signatures": g.invocation_signatures}):
        with pytest.raises(GovernanceViolation):
            G.gate_member_hash(g.model_copy(update=change))
    pending = G.raise_gate(hitl_event_id=UUID(int=5), hitl_request_id="r", episode_id=UUID(int=1), gate_type="REVIEW_ADVISORY",
                           requesting_agent="a", invoked_at=T, context_json="{}", context_salt=SALT)
    with pytest.raises(GovernanceViolation):
        G.erase_gate_text(pending, "context_json")
    with pytest.raises(GovernanceViolation):
        G.resolve_gate(g, status="RESOLVED", decision="APPROVED", resolved_by="p", resolved_at=T)
    for salt in (None, SALT):
        with pytest.raises(ValueError):
            G.resolve_gate(pending, status="RESOLVED", decision="APPROVED", resolved_by="p", resolved_at=T, rationale="x", rationale_salt=salt)
    with pytest.raises(ValueError):
        G.gate_member_hash(pending)


def test_an_empty_rationale_is_none_and_signatures_are_in_the_hash():
    assert gate("").rationale_commitment is None and G.check_gate_texts(gate(""))["rationale"] == "none given"
    assert G.gate_member_hash(gate(signed=False)) != G.gate_member_hash(gate())


def test_a_gate_text_tombstone():
    t = dict(tombstone_id=UUID(int=1), episode_id=UUID(int=2), target_kind="gate_text", entry_id=UUID(int=5), target_hash=H, erased_at=T,
             erasure_authority="a", erasure_request_id="r", erased_by_commitment=H)
    C.compute_erasure_tombstone_hash_v2(C.ErasureTombstoneV2(**t))
    for change in ({"entry_id": None}, {"target_hash": None}, {"segment_ids": [UUID(int=9)]}):
        with pytest.raises(ValueError):
            C.compute_erasure_tombstone_hash_v2(C.ErasureTombstoneV2(**{**t, **change}))


# ── renewal ─────────────────────────────────────────────────────────────────

def renewal(*signatures, n=1):
    return R.SignatureRenewal(renewal_id=UUID(int=n), node_id=UUID(int=1), node_type="episode", root=H, root_version=3,
                              signatures=list(signatures), renewed_at=T)


def test_a_signature_that_does_not_verify_is_excluded_with_a_reason():
    good = S.sign_entry(ED, H)
    lost = good.model_copy(update={"public_key": None})
    assert [R.carry(H, e, "ab" * 32).excluded for e in (good, S.sign_entry(ED, "22" * 32), lost, SLH)] == [
        None, "invalid", "key_not_found", "scheme_not_implemented"]
    base = R.compute_signature_renewal_hash_v1(renewal(R.carry(H, good)))
    assert base != R.compute_signature_renewal_hash_v1(renewal(R.carry(H, good), R.carry(H, SLH)))
    for bad in ([], [R.carry(H, good)] * 2, [R.carry(H, lost)], [R.carry(H, good).model_copy(update={"excluded": "dislike"})],
                [R.CarriedSignature(signed_hash=H, entry=lost)]):
        with pytest.raises(ValueError):
            R.compute_signature_renewal_hash_v1(renewal(*bad))


def test_the_report_is_for_each_signature():
    first, second = R.carry(H, S.sign_entry(ED, H)), R.carry("22" * 32, S.sign_entry(ED, "22" * 32))
    a, b, unknown = first.entry_hash(), second.entry_hash(), "33" * 32
    early = R.RenewalEvidence(renewal(first), anchored=(T, "log", "ed25519"))
    late = R.RenewalEvidence(renewal(first, second, n=2), anchored=(T + timedelta(900), "log", None))
    assert R.renewal_report(a, [late, early]) == ("renewed, anchored", (T, "log", "ed25519"))
    assert R.renewal_report(b, [late, early])[1][0] == T + timedelta(900)                # gains nothing from the earlier one
    assert R.renewal_report(a, [R.RenewalEvidence(renewal(first), attested_by="w")]) == ("renewed, attested", ("w",))
    assert R.renewal_report(a, [R.RenewalEvidence(renewal(first))])[0] == "renewed, no evidence of time"
    assert R.renewal_report(unknown, [early, late]) == ("none found", None)


def test_a_forged_or_excluded_signature_gains_nothing():
    forged = R.CarriedSignature(signed_hash=H, entry=S.sign_entry(ED, "22" * 32))        # listed as covered, and does not verify
    for s in (forged, R.carry(H, forged.entry), R.carry(H, SLH)):
        assert R.renewal_report(s.entry_hash(), [R.RenewalEvidence(renewal(s), anchored=(T, "log", None))]) == ("none found", None)


def test_a_renewal_of_a_renewal():
    r = renewal(R.carry(H, S.sign_entry(ED, H)))
    head = witness(PQ, "w", root=R.compute_signature_renewal_hash_v1(r))
    s = R.carry(head.commitment_hash, S.SignatureEntry(signature_scheme="ml-dsa-65", public_key=head.public_key, signature=head.signature))
    assert s.excluded is None and R.compute_signature_renewal_hash_v1(renewal(s, n=2))


# ── reasoner additions ──────────────────────────────────────────────────────

def test_optional_component_types_and_reported_names():
    core = [V.ReasonerComponent(component_type=t, capture_state="absent") for t in V.CORE_COMPONENT_TYPES]
    seen = V.ReasonerComponent(component_type="model_reported", capture_state="captured", strength="attested",
                               commitment=V.compute_component_commitment_v1("model_reported", V.model_reported_value(["b", "a", "b"])))
    assert V.compute_descriptor_hash_v1("agent", core) != V.compute_descriptor_hash_v1("agent", core + [seen])
    assert V.compare_descriptors(core, core + [seen])["model_reported"] == "not_comparable"
    assert V.model_reported_value(["b", "a", "b"]) == b'["a","b"]' and V.model_reported_value(["a"]) == b'["a"]'
    with pytest.raises(ValueError):
        V.model_reported_value([])


# ── erasing from a gate raised before 8.0.0 ──

def test_an_older_gate_still_seals_after_its_text_is_erased():
    x = J["older_gate"]
    g, member = G.OlderGate(**x["before"]), x["member_hash"]
    assert G.older_gate_member(g) == (member, "recomputed")
    erased = set()
    for t in x["erased"]:
        g, target = G.erase_older_gate_field(g, t["field"])
        assert target == t["target_hash"]
        erased.add(target)
        assert getattr(g, t["field"]) is None and G.older_gate_member(g, frozenset(erased)) == (member, x["report_after"])
    assert g == G.OlderGate(**x["after"])
    with pytest.raises(GovernanceViolation):
        G.older_gate_member(g)                                        # cleared, and no erasure says so


def test_a_stored_hash_is_used_only_for_what_was_erased():
    g = G.OlderGate(**J["older_gate"]["before"])
    forged = g.model_copy(update={"context_hash_v2": "ab" * 32})
    assert G.older_gate_member(forged) == G.older_gate_member(g)       # recomputed, whatever is stored
    with pytest.raises(GovernanceViolation):
        G.erase_older_gate_field(g.model_copy(update={"status": "INVOKED"}), "context_json")
    with pytest.raises(GovernanceViolation):                          # it never had a context: version 1, as before
        G.older_gate_member(g.model_copy(update={"context_json": None}))

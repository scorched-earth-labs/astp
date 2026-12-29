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
"""Regenerate author-seal-codicil.json from the 8.0.0 draft constructions.

    python vectors/8.0.0/generate.py            # rewrite the file
    python vectors/8.0.0/generate.py --check    # exit 1 if the file is stale

The values were generated while 8.0.0 was a draft and are unchanged by ratification.

The Episode is the one the 5.0.0 and 6.0.0 vectors seal, so the signal,
structural and context manifests are the ratified values. Only the leaves, the
exclusion set and therefore the root differ. Salts are fixed here for
reproducibility; a real salt is 32 CSPRNG bytes.
"""
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from astp.core import codicil_v1 as C
from astp.core import hitl_v3 as G
from astp.core import seal_v4 as V
from astp.core.seal_v2 import compute_branch_point_hash_v2
from astp.core.seal_version import NO_STORED_AUTHOR, NODE_NOT_COMMITTABLE, SealVersion, check_seal_version, seal_version_for

OUT = Path(__file__).with_name("author-seal-codicil.json")
ROOT = Path(__file__).resolve().parents[1]
STRUCTURAL = ("branch_point_v2", "branch_terminus_v2", "fork_point_v2", "departure_fork_point_v2",
              "fork_return_v2", "merge_point_v2", "hitl_node_v2")


def H(b: bytes) -> str:
    return hashlib.sha3_256(b).hexdigest()


def nid(i: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{i:012x}")


def dump(m) -> dict:
    return json.loads(m.model_dump_json())


def build() -> dict:
    b5 = json.loads((ROOT / "5.0.0" / "seal-constructions.json").read_text(encoding="utf-8"))
    b6 = json.loads((ROOT / "6.0.0" / "context-commitment.json").read_text(encoding="utf-8"))
    ep = UUID(b5["episode_id"])
    t = datetime(2027, 1, 1, 0, 0, 0, 123000, tzinfo=timezone.utc)

    human, agent = "person-é", "agent-α"
    salt, eraser_salt, lab_salt = bytes(range(32)), bytes(range(32, 64)), bytes(range(64, 96))
    human_c, human_s = V.compute_author_commitment_v1(human, salt), V.compute_salt_id_v1(salt)
    agent_salt = bytes(range(96, 128))           # the agent has older Segments here, so it stays salted
    agent_c, agent_s = V.compute_author_commitment_v1(agent, agent_salt), V.compute_salt_id_v1(agent_salt)
    system_c = V.compute_author_commitment_v1("scheduler")

    P = V.ReasonerComponent

    def cap(kind, value, strength="verifiable", scheme=None, slt=None):
        return P(component_type=kind, capture_state="captured", digest_scheme=scheme, strength=strength,
                 commitment=V.compute_component_commitment_v1(kind, value, digest_scheme=scheme, salt=slt),
                 salt_id=V.compute_salt_id_v1(slt) if slt else None)

    values = {"model_identifier": b"model-x-1", "instructions": "Answer in {language}. Révisé.".encode(),
              "sampling_parameters": b'{"temperature":0.2}'}
    hosted = [cap("model_identifier", values["model_identifier"], "attested"), cap("instructions", values["instructions"]),
              cap("sampling_parameters", values["sampling_parameters"]), P(component_type="tool_definitions", capture_state="absent"),
              P(component_type="base_weights", capture_state="declared_incomplete"),
              P(component_type="adapter", capture_state="declared_incomplete")]
    weights = bytes.fromhex(H(b"weights-as-loaded"))
    local = [cap("model_identifier", values["model_identifier"], slt=lab_salt), cap("instructions", values["instructions"]),
             cap("sampling_parameters", values["sampling_parameters"]), P(component_type="tool_definitions", capture_state="absent"),
             cap("base_weights", weights, scheme="example-tree-sha3-256"), P(component_type="adapter", capture_state="absent")]
    descriptors = {
        "hosted_agent": {"author_kind": "agent", "components": [dump(c) for c in hosted], "descriptor_hash": V.compute_descriptor_hash_v1("agent", hosted)},
        "local_agent": {"author_kind": "agent", "components": [dump(c) for c in local], "descriptor_hash": V.compute_descriptor_hash_v1("agent", local)},
        "human": {"author_kind": "human", "components": [], "descriptor_hash": V.compute_descriptor_hash_v1("human")},
        "system": {"author_kind": "system", "components": [], "descriptor_hash": V.compute_descriptor_hash_v1("system")},
    }

    # Segments 0..2 are older (no descriptor); then a human, the hosted agent and the local agent in turn.
    evidence = [("example/tee-quote", V.compute_component_commitment_v1("example/tee-quote", b"quote-bytes"), None)]
    evidence_hash = V.compute_evidence_hash_v1(evidence)

    def seg(s, i):
        who = i % 2 == 0
        d = None if i < 3 else descriptors["human"]["descriptor_hash"] if who else \
            descriptors["hosted_agent" if i == 3 else "local_agent"]["descriptor_hash"]
        return V.SegmentSealInputV4(
            node_id=UUID(s["node_id"]), node_type=s["node_type"], schema_version=s["schema_version"], sequence_index=s["sequence_index"],
            content_hash=s["content_hash"], parent_node_id=UUID(s["parent_node_id"]),
            author_commitment=human_c if who else agent_c, author_salt_id=human_s if who else agent_s, descriptor_hash=d,
            evidence_hash=evidence_hash if i == 5 else None)

    segments = [seg(s, i) for i, s in enumerate(b5["segments"])]
    n = len(segments)
    st_hash = V.compute_reasoner_statement_hash_v1(
        segments[1].node_id, segments[5].node_id, agent_c, agent_s, "base_weights", "example-tree-sha3-256", "attested",
        V.compute_component_commitment_v1("base_weights", weights, digest_scheme="example-tree-sha3-256"), None)
    segments.append(V.SegmentSealInputV4(node_id=nid(0x501), node_type="reasoner_statement", schema_version="8.0.0", sequence_index=n + 2,
                                         content_hash=st_hash, parent_node_id=ep, author_commitment=human_c, author_salt_id=human_s,
                                         descriptor_hash=descriptors["human"]["descriptor_hash"]))
    same = H(b"PASS")
    ephemeral = [V.SegmentSealInputV4(node_id=nid(0x510 + k), node_type="segment", schema_version="8.0.0", sequence_index=n + k,
                                      content_hash=same, parent_node_id=ep, author_commitment=c, author_salt_id=s,
                                      descriptor_hash=descriptors[d]["descriptor_hash"])
                 for k, (c, s, d) in enumerate([(system_c, None, "system"), (human_c, human_s, "human")])]
    entry_hashes = [e["entry_hash"] for e in b6["entries"]]
    members = [b5["structural_members"][k] for k in STRUCTURAL]
    seal = V.compute_episode_seal_v4(ep, segments, capture_posture="declared_only", context_entry_hashes=entry_hashes,
                                     signal_content_hashes=b5["signals"], ephemeral_segments=ephemeral, structural_member_hashes=members)

    # codicils: an adoption record, the author's erasure, a note
    eraser_c, eraser_s = V.compute_author_commitment_v1("privacy-officer", eraser_salt), V.compute_salt_id_v1(eraser_salt)
    older = [(nid(0x601), H(b"older note 1"), t), (nid(0x600), H(b"older note 0"), t)]
    mine = [s.node_id for s in segments + ephemeral if s.author_salt_id == human_s]
    T = C.ErasureTombstoneV2
    common = dict(episode_id=ep, erased_at=t + timedelta(minutes=2), erasure_authority="GDPR-Art17",
                  erasure_request_id="dsr-2027-0001", erased_by_commitment=eraser_c, erased_by_salt_id=eraser_s)
    tombs = {
        "author": T(tombstone_id=nid(0x700), target_kind="author", target_hash=human_s, segment_ids=mine, **common),
        "author_sealed_before_8_0_0": T(tombstone_id=nid(0x701), target_kind="author", segment_ids=mine[:2], **common),
        "context_entry": T(tombstone_id=nid(0x702), target_kind="context_entry", entry_id=UUID(b6["entries"][2]["entry_id"]),
                           target_hash=entry_hashes[2], **common),
        "component": T(tombstone_id=nid(0x703), target_kind="component", target_hash=V.compute_salt_id_v1(lab_salt), **common),
        "segment_content": T(tombstone_id=nid(0x704), target_kind="segment_content", target_hash=segments[0].content_hash,
                             segment_ids=[segments[0].node_id], **common),
    }
    adoption = C.compute_codicil_adoption_hash_v1(older)
    chain, prior = [], None
    for i, (kind, rec) in enumerate([("adoption", adoption), ("erasure_tombstone", C.compute_erasure_tombstone_hash_v2(tombs["author"])),
                                     ("reasoner_statement", st_hash), ("text", H(b"A closing note."))], 1):
        c = C.ChainedCodicil(codicil_id=nid(0x800 + i), episode_id=ep, codicil_sequence=i, prior_codicil_hash=prior,
                             episode_root_hash=seal.episode_root_hash, content_kind=kind, record_hash=rec, author_commitment=eraser_c,
                             author_salt_id=eraser_s, created_at=t + timedelta(minutes=i))
        c.codicil_hash = prior = C.compute_codicil_hash_v1(c)
        chain.append(c)

    # structure written under 8.0.0: a branch that binds a version 4 live root, and a gate
    # that timed out unsigned. Sealed apart, so the values above stay those of 5.0.0.
    live = V.compute_spine_root_sav4(segments[:5])
    bp = dict(branch_point_id=nid(0x901), episode_id=ep, branch_id=nid(0x902), source_segment_id=segments[4].node_id,
              spine_merkle_snapshot=live, branch_type="EXPLORATORY", declaration_type="EXPLICIT", created_at=t, parent_hash=None)
    gate = G.resolve_gate(G.raise_gate(
        hitl_event_id=nid(0x903), hitl_request_id="req-9", episode_id=ep, gate_type="APPROVAL_REQUIRED", requesting_agent=agent,
        invoked_at=t, context_json='{"why":"é"}', context_salt=bytes(range(128, 160))),
        status="TIMED_OUT", decision="REJECTED", resolved_by="system:timeout", resolved_at=t + timedelta(hours=1))
    added = [compute_branch_point_hash_v2(**bp), G.gate_member_hash(gate)]
    seal_8 = V.compute_episode_seal_v4(ep, segments, capture_posture="declared_only", context_entry_hashes=entry_hashes,
                                       signal_content_hashes=b5["signals"], ephemeral_segments=ephemeral, structural_member_hashes=members + added)
    structure = {
        "branch_point": {**{k: str(v) if isinstance(v, UUID) else v for k, v in bp.items()}, "created_at": t.isoformat(), "spine_root_version": 4,
                         "member_hash": added[0]},
        "gate": {**{f: getattr(gate, f) for f in ("hitl_request_id", "gate_type", "requesting_agent", "context_json", "context_commitment",
                                                  "status", "decision", "resolved_by", "rationale_commitment")},
                 "hitl_event_id": str(gate.hitl_event_id), "context_salt_hex": gate.context_salt.hex(), "invoked_at": gate.invoked_at.isoformat(),
                 "resolved_at": gate.resolved_at.isoformat(), "context_hash": G.compute_hitl_context_hash_v3(gate),
                 "resolution_hash": G.compute_hitl_resolution_hash_v3(gate), "member_hash": added[1]},
        "seal_v4": dump(seal_8),
    }

    # which version an unsealed Episode is on, and whether it takes a new Segment
    def shown(v):
        return [{"reason": r.reason, "subjects": list(r.subjects)} for r in v.reasons]

    def on(name, episode_id=str(ep), authorless=(), nodes=()):
        v = seal_version_for(episode_id=episode_id, segments_without_author=authorless, uncommittable_nodes=nodes)
        return {"case": name, "episode_id": episode_id, "older_segments_without_author": list(authorless), "uncommittable_nodes": list(nodes),
                "seal_version": v.version, "reasons": shown(v), "takes_a_new_segment": v.version == 4}
    s0, n0 = str(segments[0].node_id), str(nid(0x910))
    cases = [on("nothing in the way"), on("an older Segment has no author", authorless=[s0]), on("a structural node cannot be committed", nodes=[n0]),
             on("the identifier is not a UUID", "episode-7"), on("two rows apply", authorless=[s0], nodes=[n0])]

    def check(version, *reasons, a=(), n=()):
        recorded = SealVersion(version=version, reasons=[{"reason": r, "subjects": s} for r, s in reasons])
        return {"sealed_under": version, "recorded_reasons": shown(recorded), "older_segments_without_author": list(a), "uncommittable_nodes": list(n),
                "report": check_seal_version(recorded, episode_id=ep, segments_without_author=a, uncommittable_nodes=n)}
    seal_versions = {"cases": cases, "checks": [
        check(4), check(3, (NO_STORED_AUTHOR, [s0]), a=[s0]), check(3, a=[s0]), check(1), check(3, (NO_STORED_AUTHOR, [s0])),
        check(1, (NODE_NOT_COMMITTABLE, [n0]), n=[n0]), check(1, (NODE_NOT_COMMITTABLE, [n0]), (NO_STORED_AUTHOR, [s0]), a=[s0], n=[n0]),
        check(1, (NODE_NOT_COMMITTABLE, [n0]), a=[s0], n=[n0])]}

    return {
        "status": "Ratified with SPEC 8.0.0 (Episode of Record 26626abd-8932-4a29-b60b-281bcb99be57). Every value is fixed: a construction never changes in place, so a different value is a new versioned construction.",
        "hash": "SHA3-256 over the domain prefix and the SPEC 5.1.1 field encoding",
        "episode_id": str(ep),
        "authors": {
            "human": {"authored_by": human, "salt_hex": salt.hex(), "salt_id": human_s, "author_commitment": human_c},
            "agent": {"authored_by": agent, "salt_hex": agent_salt.hex(), "salt_id": agent_s, "author_commitment": agent_c},
            "system": {"authored_by": "scheduler", "salt_hex": None, "salt_id": None, "author_commitment": system_c},
            "eraser": {"authored_by": "privacy-officer", "salt_hex": eraser_salt.hex(), "salt_id": eraser_s, "author_commitment": eraser_c},
        },
        "component_values": {k: v.decode() for k, v in values.items()},
        "base_weights_digest": weights.hex(), "component_salt_hex": lab_salt.hex(),
        "descriptors": descriptors,
        "evidence": {"entries": [list(e) for e in evidence], "evidence_hash": evidence_hash},
        "statement": {"first_segment_id": str(segments[1].node_id), "last_segment_id": str(segments[5].node_id),
                      "subject_author_commitment": agent_c, "subject_author_salt_id": agent_s, "component_type": "base_weights",
                      "digest_scheme": "example-tree-sha3-256", "strength": "attested",
                      "commitment": V.compute_component_commitment_v1("base_weights", weights, digest_scheme="example-tree-sha3-256"),
                      "salt_id": None, "content_hash": st_hash},
        "segments": [{**dump(s), "leaf_hash_v3": V.segment_leaf_hash_v3(s)} for s in segments],
        "ephemeral_segments": [{**dump(s), "leaf_hash_v3": V.segment_leaf_hash_v3(s)} for s in ephemeral],
        "signals": b5["signals"], "structural_members": members, "context_entry_hashes": entry_hashes,
        "seal_v4": dump(seal),
        "older_codicils": [{"codicil_id": str(a), "content_hash": b, "created_at": c.isoformat()} for a, b, c in older],
        "adoption_record_hash": adoption,
        "tombstones": {k: {**dump(x), "tombstone_hash": C.compute_erasure_tombstone_hash_v2(x)} for k, x in tombs.items()},
        "codicil_chain": [dump(c) for c in chain],
        "structure_8_0_0": structure,
        "seal_versions": seal_versions,
    }


if __name__ == "__main__":
    text = json.dumps(build(), indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        sys.exit(0 if OUT.exists() and OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}")

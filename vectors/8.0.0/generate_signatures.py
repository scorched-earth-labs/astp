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
"""Regenerate signatures.json from the 8.0.0 draft constructions.

    python vectors/8.0.0/generate_signatures.py            # rewrite the file
    python vectors/8.0.0/generate_signatures.py --check    # exit 1 if the file is stale

The values were generated while 8.0.0 was a draft and are unchanged by ratification.

ML-DSA signing is randomised, so a signature cannot be reproduced. Signatures
already in the file are kept while they still verify, and every other value is
recomputed from them.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from astp.core import hitl_v3 as G
from astp.core import seal_v4 as V
from astp.core import signature_renewal as R
from astp.nodes.segment.payload import SegmentPayload
from astp.protocol import keys as K
from astp.protocol import signatures as S
from astp.protocol.hashing import sha3_256

OUT = Path(__file__).with_name("signatures.json")
T = datetime(2027, 1, 1, 9, 0, 0, 123000, tzinfo=timezone.utc)
OLD = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"entries": {}}


def nid(i: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{i:012x}")


def entry(name: str, key, signed_hash: str, version=None) -> S.SignatureEntry:
    fresh = S.sign_entry(key, signed_hash, version)
    old = OLD["entries"].get(name)
    if old is not None:
        kept = fresh.model_copy(update={"signature": bytes.fromhex(old["signature"])})
        if S.check_entry(signed_hash, kept) == S.VALID:
            return kept
    return fresh


def build() -> dict:
    rkm, root = bytes(range(32)), "5a" * 32
    ws = K.derive_workspace_key_v3(rkm, "workspace-1")
    seeds = {s: K.derive_node_seed_v3(ws, str(nid(1)), "episode", s) for s in S.SCHEMES}
    pq, ed = (S.private_key_from_seed(s, seeds[s]) for s in ("ml-dsa-65", "ed25519"))
    context_salt, rationale_salt = bytes(range(32, 64)), bytes(range(64, 96))

    gate = G.raise_gate(hitl_event_id=nid(2), hitl_request_id="req-1", episode_id=nid(1), gate_type="APPROVAL_REQUIRED",
                        requesting_agent="agent-α", invoked_at=T, context_json='{"why":"é"}', context_salt=context_salt)
    context_hash = G.compute_hitl_context_hash_v3(gate)
    entries = {"invocation": (context_hash, entry("invocation", pq, context_hash, 3))}
    gate = gate.model_copy(update={"invocation_signatures": (entries["invocation"][1],)})
    gate = G.resolve_gate(gate, status="RESOLVED", decision="APPROVED", resolved_by="person-7f3a", resolved_at=T,
                          rationale="fine", rationale_salt=rationale_salt)
    resolution_hash = G.compute_hitl_resolution_hash_v3(gate)
    entries["resolution"] = (resolution_hash, entry("resolution", pq, resolution_hash, 3))
    entries["resolution_ed25519"] = (resolution_hash, entry("resolution_ed25519", ed, resolution_hash, 3))
    gate = gate.model_copy(update={"resolution_signatures": (entries["resolution"][1], entries["resolution_ed25519"][1])})

    older = G.OlderGate(hitl_event_id=nid(30), hitl_request_id="req-0", episode_id=nid(1), gate_type="APPROVAL_REQUIRED",
                        requesting_agent="agent-α", invoked_at=T, status="RESOLVED", decision="APPROVED", resolved_by="person-7f3a",
                        resolved_at=T, context_json='{"ask":"release?"}', rationale="fine")
    cleared, targets = older, []
    for field in ("context_json", "rationale", "resolved_by"):
        cleared, target = G.erase_older_gate_field(cleared, field)
        targets.append({"field": field, "target_hash": target})
    member, _ = G.older_gate_member(older)
    assert G.older_gate_member(cleared, frozenset(t["target_hash"] for t in targets)) == (member, G.NOT_RECOMPUTABLE)

    old_hash = sha3_256(b"a commitment witnessed under ed25519")
    entries["old_witness"] = (old_hash, entry("old_witness", ed, old_hash, 2))
    lost = S.SignatureEntry(signature_scheme="ed25519", public_key=None, signature=b"\x07" * 64, key_derivation_version=1)
    renewals = [R.SignatureRenewal(renewal_id=nid(10 + i), node_id=nid(1), node_type="episode", root=root, root_version=3, renewed_at=T,
                                   signatures=[R.carry(old_hash, entries["old_witness"][1])] + extra)
                for i, extra in enumerate(([], [R.carry(old_hash, lost, "cd" * 32)]))]
    hashes = [R.compute_signature_renewal_hash_v1(r) for r in renewals]
    files = {"model-2.safetensors": "02" * 32, "model-1.safetensors": "01" * 32, "extra/é.bin": "03" * 32}
    return {
        "status": "Ratified with SPEC 8.0.0 (Episode of Record 26626abd-8932-4a29-b60b-281bcb99be57). Every value is fixed: a construction never changes in place, so a different value is a new versioned construction.",
        "keys": {"root_key_material": rkm.hex(), "workspace_id": "workspace-1", "node_id": str(nid(1)), "node_type": "episode",
                 "workspace_key": ws.hex(), "node_seeds": {s: v.hex() for s, v in seeds.items()}, "spine_root": root,
                 "seal_seeds": {s: K.derive_seal_seed_v3(v, root, s).hex() for s, v in seeds.items()}},
        "entries": {n: {"signed_hash": h, "signature_scheme": e.signature_scheme, "public_key": e.public_key.hex(),
                        "signature": e.signature.hex(), "key_derivation_version": e.key_derivation_version,
                        "entry_hash": S.compute_signature_entry_hash_v1(h, e)} for n, (h, e) in entries.items()},
        "gate": {**json.loads(gate.model_dump_json(exclude={"invocation_signatures", "resolution_signatures", "context_salt", "rationale_salt"})),
                 "context_salt_hex": context_salt.hex(), "rationale_salt_hex": rationale_salt.hex(),
                 "invocation_entries": ["invocation"], "resolution_entries": ["resolution", "resolution_ed25519"],
                 "context_hash": context_hash, "resolution_hash": resolution_hash, "node_hash": G.compute_hitl_node_hash_v3(gate)},
        "older_gate": {"before": json.loads(older.model_dump_json()), "erased": targets, "after": json.loads(cleared.model_dump_json()),
                       "member_hash": member, "report_after": G.NOT_RECOMPUTABLE},
        "renewals": [{**json.loads(r.model_dump_json(exclude={"signatures"})), "covered": ["old_witness"],
                      "excluded": [{"signed_hash": s.signed_hash, "signature_scheme": s.entry.signature_scheme, "signature": s.entry.signature.hex(),
                                    "key_derivation_version": s.entry.key_derivation_version, "reason": s.excluded,
                                    "public_key_fingerprint": s.public_key_fingerprint} for s in r.signatures if s.excluded],
                      "renewal_hash": h} for r, h in zip(renewals, hashes)],
        "batch": {"batch_id": str(nid(20)), "batch_root": R.compute_renewal_batch_root_v1(nid(20), hashes),
                  "proof_of_second": json.loads(R.prove_in_batch(hashes, 1).model_dump_json())},
        "weights": {"files": files, "digest_scheme": V.FILE_SET_SHA3_256, "digest": V.compute_weights_file_set_digest(files)},
        "segment_payload": {"form": "segment/2", "segment_type": "message", "content": "hé",
                            "content_hash": sha3_256(SegmentPayload("message", "person-7f3a", "hé").to_content_hash_input_v2())},
    }


if __name__ == "__main__":
    text = json.dumps(build(), indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        sys.exit(0 if OUT.exists() and OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8")
    print("wrote", OUT)

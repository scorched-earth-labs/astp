> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Post-Quantum Signatures (Draft)

**Version:** 8.0.0-draft.5
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`), the 8.0.0 seal (draft.5) and codicil (draft.5) drafts, NIST IR 8547 (final) and Episode `61d33133` ("NSA Advisory")
**Applies To:** §2.5.3, §4.6, §5.7.1, §16.2.1, §16.2.4, §16.3, §16.4.2, §16.4.3, G-11, G-12, G-17; `CONFORMANCE-TRUST.md`; `IMPLEMENTATION-PHASE3.md`

## 1. What is exposed

| Use | Today | Post-quantum position |
|---|---|---|
| Hashes, trees, seals, chains | SHA3-256 | No change |
| Key derivation | HKDF-SHA3-256 (§16.2.1) | No change |
| Witness signatures (§16.4) | Ed25519 | **Exposed** |
| Human gate signatures, both phases (§4.6) | Ed25519 | **Exposed** |
| Transparency log receipts (§16.3) | The log's own scheme, outside the protocol | **Exposed if the log signs with a classical scheme** |

A quantum computer cannot rewrite a sealed record. It could forge who vouched for it or approved it, or when a log received it. NIST IR 8547 (final), §4.1.1, Table 2, gives for EdDSA at "≥ 128 bits of classical security strength": "Deprecated after 2030", "Disallowed after 2035". Sealed Episodes are meant to outlast both dates.

## 2. Registered schemes

| `signature_scheme` | Standard | Public key | Signature | Role |
|---|---|---|---|---|
| `ed25519` | RFC 8032 | 32 bytes | 64 bytes | Existing records; new ones only beside a post-quantum signature |
| `ml-dsa-65` | FIPS 204 | 1,952 bytes | 3,309 bytes | **Default for new signatures** |
| `slh-dsa-shake-192s` | FIPS 205 | 48 bytes | 16,224 bytes | Optional, for the longest-lived records |

1. The message is unchanged: the 32 raw bytes of the commitment. ML-DSA and SLH-DSA are used in their pure form with an empty context string.
2. **Two families on purpose.** ML-DSA rests on lattice problems. SLH-DSA rests only on hash functions, which every other ASTP guarantee already needs. The reference package does not implement SLH-DSA yet, so until it does its fallback that rests on hashes alone is the anchor (§5).
3. A verifier MUST support `ed25519` and `ml-dsa-65`. A registered scheme it does not implement is reported as "not checked", never "valid" or "invalid". Where such a record could decide a threshold, the result is "not determinable", and a seal MUST NOT proceed on it (G-11).
4. Key and signature lengths are fixed by the scheme. A wrong length is invalid.
5. `ml-dsa-87` can be registered later without another change.

## 3. Witness records

1. `signature` and `public_key` become variable-length. `WITNESS_COMMITMENT:v2:` does not change, and existing records stay valid.
2. **Two schemes are two records.** A party that signs under both writes two records with the same `witness_id`, and G-11 counts it once.
3. **New seals need post-quantum witnesses.** For a node sealed under `root_version` 4, G-11 matches over records with a post-quantum scheme only. An `ed25519` record there can still be valid under G-12, and is not counted. Thresholds met by earlier seals are not judged again.

## 4. Human gates

For a gate raised under 8.0.0, each phase has a list of signatures in place of one signature and one fingerprint:

```
SignatureEntry { signature_scheme, public_key, signature, key_derivation_version }

signature_entry = SHA3-256( "SIGNATURE_ENTRY:v1:" ‖ HASH(signed_hash) ‖ STRING(signature_scheme)
                            ‖ BYTES|NULL(public_key) ‖ BYTES(signature) ‖ UINT|NULL(key_derivation_version) )
node_hash       = SHA3-256( "HITL_NODE:v3:" ‖ HASH(context_hash) ‖ HASH(resolution_hash)
                            ‖ LIST(HASH invocation entries, bytewise) ‖ LIST(HASH resolution entries, bytewise) )
```

1. Signing stays optional. An empty list states that the phase was not signed. A list that is not empty has at least one post-quantum entry. Every entry MUST verify, or the phase is reported as invalid; an unimplemented scheme reads "not checked". All keys in one phase belong to one signer. `public_key` is NULL only in an excluded entry of a renewal (§5). `hitl_schema` on the node, `2` or `3`, names the constructions it uses; an absent value reads as `2`.
2. **The Episode root now commits the signatures** of every gate that is concluded at the seal. Once the root is anchored, hashes alone show that they existed by then, and they need no renewal. A gate still `INVOKED` at the seal is not in the manifest (§5.7.1), so its signatures are renewed like any other (§5).
3. `context_hash` and `resolution_hash` are version 3 (§4.1). Each phase's signatures sign that phase's hash. A resolution signature is written in the same single transition as the resolution (G-17).
4. A gate raised earlier keeps `HITL_NODE:v2:` and both version 2 phase hashes, its single signature and its fingerprint, even if it is resolved later.

### 4.1 Gate text is erasable (Devin, 2026-12-28)

In version 2 the invocation context and the rationale enter the phase hashes as text, so neither can be erased. For a gate raised under 8.0.0, each enters as a salted commitment:

```
text_commitment = SHA3-256( "HITL_TEXT:v1:" ‖ UUID(hitl_event_id) ‖ STRING(field) ‖ BYTES(salt) ‖ STRING(content) )
context_hash    = SHA3-256( "HITL_CONTEXT:v3:" ‖ UUID(hitl_event_id) ‖ STRING(hitl_request_id) ‖ UUID(episode_id)
                            ‖ STRING(gate_type) ‖ STRING(requesting_agent) ‖ TIMESTAMP(invoked_at)
                            ‖ HASH(text_commitment of context_json) )
resolution_hash = SHA3-256( "HITL_RESOLUTION:v3:" ‖ UUID(hitl_event_id) ‖ STRING(decision) ‖ STRING(resolved_by)
                            ‖ TIMESTAMP(resolved_at) ‖ HASH|NULL(text_commitment of rationale) )
```

1. `field` is `context_json` or `rationale`, and `content` is its UTF-8 text. Each has a random 32-byte salt of its own. There is no plain form.
2. The commitments are stored on the node, are written once, and are hashed. The context's salt and commitment are written at invocation, and the rationale's in the resolution transition, each before its phase is signed. The two texts and two salts may stay on the node as properties outside every hash. An empty rationale is stored as NULL.
3. `resolved_by` stays in the preimage. It is an opaque identifier (author and reasoner draft §3.1).
4. **Erasure** destroys the salt first, then the text, in every stored copy, the operational HITL store included, and then writes the tombstone. A gate still `INVOKED` must be resolved or time out before its context can be erased. An erasure before the seal is witnessed by a tombstone Segment, and one after `CLOSED` by a codicil (codicil draft §6). It is witnessed by a `gate_text` tombstone (codicil draft §5). No hash, signature or root moves. §4.6 and G-17 are amended to permit clearing the two texts and two salts on a concluded gate, and nothing else.
5. **The seal never needs the text.** It computes both phase hashes from the stored fields and commitments, and §5.7.1 gains a row saying so.
   - Where a text and its salt are present, the seal and the verifier recompute the commitment. The seal MUST refuse on a mismatch. A verifier reports "text does not match its commitment", and still checks the hashes and signatures on their own.
   - Where the text is absent, a verifier reports "content no longer available" if a tombstone exists, and "content missing, no erasure recorded" if none does. Neither is an integrity failure.
6. The gate, its decision, its times and its signatures survive. A non-NULL commitment still shows that a rationale was given.
7. No audit record or other hashed record may carry either text. It carries the commitment.

## 5. Renewing existing signatures

A new witness signature on an old root protects the root. It does not protect the old signatures, because no root contains them. Once Ed25519 can be forged, a genuine old signature and a forged one look alike, unless something shows that the genuine one existed before then.

```
renewal = SHA3-256( "SIGNATURE_RENEWAL:v1:" ‖ UUID(renewal_id)
                    ‖ UUID(node_id) ‖ STRING(node_type) ‖ HASH(root) ‖ UINT(root_version)
                    ‖ LIST(HASH covered entries, bytewise)
                    ‖ LIST(HASH excluded entries, bytewise) ‖ LIST(STRING exclusion reasons, same order)
                    ‖ TIMESTAMP(renewed_at) )
```

1. **What it covers.** Every signature that no sealed root commits: witness records, gates written under version 2, version 3 gates not concluded at the seal, and the witness signatures on earlier renewals. Each is a `signature_entry`.
2. **Checked first.** The renewing party verifies each signature. One that fails goes in the excluded list with a reason: `invalid`, `key_not_found` or `scheme_not_implemented`.
3. **Carried in full.** The renewal is a codicil with `content_kind` `signature_renewal`. Its content holds each entry complete, with the public key. An entry excluded as `key_not_found` has a NULL `public_key` and carries the stored fingerprint. For a version 2 gate the key comes from the workspace key registry and must match the stored fingerprint.
4. **Additive.** Any party may write one, including an original witness who was left out. A verifier takes the union. No renewal can prove that it covered everything.
5. **Where it lives.** A renewal names its own node, so any Episode's chain may carry it. For a node that is not an Episode, the workspace designates one.
6. **What is signed and anchored.** The head of the carrying codicil chain, which has a `root` of its own (codicil draft §7). The witness MUST use a post-quantum scheme.
7. **The anchor is the evidence of time.** `renewed_at` and `witnessed_at` are the parties' own statements, and a dishonest one can backdate. A verifier reports, **for each signature**, the earliest evidence among the renewals that cover it. A signature first covered by a late renewal gains nothing from an earlier one:

| Finding | Report |
|---|---|
| A receipt covers the chain head, or a batch root with an inclusion proof | Renewed, anchored; with the log, its time and its signature scheme |
| A post-quantum witness only | Renewed, attested by that witness |
| Neither | Renewed, no evidence of time |
| No renewal found | None found. Any Episode's chain may carry one, so this is not proof that none exists. |

8. **It works only while the covered scheme is still trusted.** When that ends is the verifier's policy, not the protocol's. The verifier reports the times and never changes a threshold that was settled at seal.
9. A log whose receipts rest on a hash tree with a published head gives evidence that does not depend on its signature. Such a log is RECOMMENDED. `AnchorReceipt` gains `log_signature_scheme`, nullable; NULL reads "not stated".
10. Nothing is re-sealed.

The first row of the table applies to a signature only if the verifier finds it in the covered list. A covered signature that does not verify gains nothing.

**Many nodes at once.** A workspace may renew many nodes with one witness and one anchor:

```
batch_root = SHA3-256( "SIGNATURE_RENEWAL_BATCH:v1:" ‖ UUID(batch_id) ‖ UINT(count) ‖ HASH(tree root over the renewals, §5.4) )
```

The batch is witnessed and anchored as a node of type `renewal_batch`, with `batch_id` as `node_id`, `batch_root` as `root` and 1 as `root_version`. Its `workspace_id` is the workspace's own. It has no position, so `sequence_index`, `crystallization_sequence` and `logical_clock` are 0. For G-12 its author is the party that wrote it, stored as `created_by`. Each codicil carries its own renewal and an inclusion proof, so one Episode's proof reveals nothing about another's.

## 6. Keys

1. Derivation version 3 uses the `info` strings `astp.workspace.v3`, `astp.node.v3:{node_type}:{scheme}` and `astp.seal.v3:{scheme}`, with the same salts as version 2. One secret is then never used under two schemes.
2. For `ml-dsa-65`, the 32-byte output is the FIPS 204 key generation seed. `slh-dsa-shake-192s` needs 72 bytes, so its HKDF output length is 72: `SK.seed`, `SK.prf` and `PK.seed`, 24 bytes each, in that order (FIPS 205).
3. `NodeKeyRecord` gains `signature_scheme`; an absent value reads as `ed25519`.
4. Versions 1 and 2 are retained for `ed25519` only.

## 7. Reference package

`cryptography` provides ML-DSA from version 48 when built against OpenSSL 3.5 or later. The package's minimum rises from 42 to 48. It has no SLH-DSA module, so that scheme is specified and not implemented.

## 8. Vectors

An ML-DSA-65 record from a fixed seed with a stored signature (signing is randomised, so a vector checks verification); a wrong length; a mislabelled scheme; an unimplemented scheme that decides a threshold; one party under two schemes; an `ed25519` witness on a version 4 seal, not counted; a gate signed in both phases, one unsigned, and one with only `ed25519`, refused; a gate raised before 8.0.0 and resolved after; a signed gate that still verifies after its context is erased, then its rationale; an empty rationale stored as NULL; text absent with no tombstone; a commitment that does not match its text, refused at the seal; a gate sealed after its text was erased; a phase with one valid and one invalid entry; a gate still open at the seal; a renewal with a key not found; a forged entry that only a late renewal covers; a renewal, one with an altered signature, one with an excluded entry, two that together cover everything, a renewal of a renewal, a batch, and each reporting row of §5.

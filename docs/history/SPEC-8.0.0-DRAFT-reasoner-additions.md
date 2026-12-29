> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Reasoner Descriptor Additions (Draft)

**Version:** 8.0.0-draft.4
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** the 8.0.0 author and reasoner draft (draft.5) and Episode `a8ed53e5`, segments 1 to 31
**Applies To:** the author and reasoner draft §4 to §6; the seal draft §1 and §5; §2.5.3; §9.2; §12.4.1

The accepted draft already registers the model, instructions, tool definitions, sampling parameters, base weights and adapter. These are the points from the Episode that it does not settle.

1. **Digest scheme registry.** Two digests are compared only under the same scheme. The registry is part of the specification. Its first entry:

   ```
   file-set-sha3-256 = SHA3-256( "WEIGHTS_FILE_SET:v1:" ‖ LIST(STRING path) ‖ LIST(HASH file_hash) )
   ```

   - It covers every file that holds weight tensors of the loaded model, and no other. Configuration and tokenizer files are left out. Which files count depends on the files loaded and not on the runtime. A release that ships two weight formats gives two digests.
   - `path` is relative to the model root, separated by `/`, NFC-normalized, with no `.` or `..` part. Two files whose paths are equal after normalization are refused.
   - A link is followed and hashed as the file it points to, under the link's own path.
   - Both lists are in bytewise order of `path`. `file_hash` is the SHA3-256 of the file's bytes.
   - It identifies one packaging. Converting or requantising the weights gives a different digest.

   Other schemes are added by amendment, or as `namespace/name`.
2. **Two more registered types, optional in a descriptor.** `quantization` and `inference_runtime` change behaviour without changing the model name. Each value is UTF-8 text. Where only one of two descriptors lists such a type, the two are not comparable on it (the author draft's §5, second row, now covers every optional type).
3. **Selected and served.** `model_identifier` is the name used to select the model. A new optional type, `model_reported`, is the name the serving side returned. The value is always a canonical JSON list of the distinct names returned by the calls behind the record, sorted, even when there is one. An alias that is silently moved shows as a change here and not in `model_identifier`.
4. **Evidence of execution is not in the descriptor.** Evidence, such as a hardware attestation, belongs to one run. Inside the descriptor it would make every hash unique and end comparison. It is bound on the record it concerns:

   ```
   evidence_entry = SHA3-256( "EXECUTION_EVIDENCE_ENTRY:v1:" ‖ STRING(evidence_type) ‖ HASH(commitment) ‖ HASH|NULL(salt_id) )
   evidence_hash  = SHA3-256( "EXECUTION_EVIDENCE:v1:" ‖ LIST(HASH evidence_entry, ordered bytewise) )
   ```

   - The version 3 leaf and `ExecutionNode` `4.0.0` each gain `evidence_hash`, nullable and hashed. NULL states that none was recorded, so an empty list is refused.
   - `commitment` is plain or salted as a component is, with `evidence_type` as its `component_type`. Low-entropy personal data is salted.
   - Types are `namespace/name` only. 8.0.0 registers none, because ASTP does not vouch for any format.
   - Evidence that arrives after the leaf is hashed goes in a statement record, with `component_type` `execution_evidence` and the `evidence_hash` as its commitment.
   - A verifier reports it as "presented", never "verified". It enters no comparison and raises no component's `strength`.
5. **Keeping the text.** A hash shows that a prompt changed, not how. `verifiable` states that a copy was held at the commit of each Segment that names the descriptor. The copy is found by its commitment. If the copy is later lost or erased, a verifier reports "content no longer available", as in G-43, and never an integrity failure. Retained instructions that may be erased use the salted form.
6. **Boundary.** §2.5.3 leaves cognitive architecture to the implementation. A descriptor says which reasoner wrote a record, not how it reasoned, and §2.5.3 gains a sentence saying so.
7. **Shared excerpts.** One Segment's leaf fields, its descriptor and one inclusion proof show the author commitment and what was declared about the reasoner, as of the seal. The author's identifier is shown only if it and the salt are disclosed too. Codicils appended since are not shown, and plain commitments let a holder test guesses. §9.2 gains this as a named form, a "Segment excerpt", apart from the bare proof, which carries no content and no identifiers.
8. **Segment payload.** The reference `SegmentPayload` hashes the author inside `content_hash`, which the seal draft now forbids. It gains a second form, `segment/2` in `content_hash_form`: the canonical JSON of `form`, `segment_type` and `content`. The existing form is not edited.
9. **Layer 3.** A step may name a descriptor that no Segment names. The descriptor is stored in the same place and under the same key, before the step is written, and is kept while any leaf or step names it. Its write is part of that step's own write, ordered first, and needs no ledger operation.
10. **What it does not give.** It identifies a reasoner and does not make a run repeatable. It does not show runs that were left out.

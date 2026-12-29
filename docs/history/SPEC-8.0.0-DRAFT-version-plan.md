> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Version Plan and Prefix Registry (Draft)

**Version:** 8.0.0-draft.5
**Status:** Draft for review — **not ratified, not normative.** Nothing here applies to any existing seal.
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`)
**Applies To:** proposed text for §5.1.3, §5.7, §5.7.1, §5.8, §16.3 and §16.4.2; every later 8.0.0 draft cites this one.

## 1. One release

8.0.0 carries six groups of change: author and reasoner capture, the codicil chain, Layer 3 timing, Layer 3 shape with erasable content, post-quantum signatures, and the ledger rules. It is MAJOR because all but the last change hash preimages (`VERSIONING.md`). All of it is ratified in one Episode of Record.

| Document | Change |
|---|---|
| `SPEC.md` | 8.0.0; the 7.x text is retained as `docs/history/SPEC-v7.md` |
| `PROTOCOL-CONFORMANCE.md`, `PATENTS.md` | Revised to name 8.0.0 and ratified with it, as for 7.0.0 |
| `GLOSSARY.md` | New terms, added before the text that uses them |
| `CONFORMANCE-*.md`, `vectors/8.0.0/` | Vectors for every new construction |
| `astp` package | Next major version; `PROTOCOL_VERSION` 8.0.0 |

## 2. Version identifiers

| Family | Identifier | 7.0.1 | 8.0.0 |
|---|---|---|---|
| Leaf hash | `hash_version` | 2 | **3** |
| Seal construction | `spine_algorithm_version` | 3 | **4** |
| Leaf order | `ordering_version` | 2 | 2, unchanged |
| `ExecutionNode` field set | the node's `schema_version` | current | **next**, only for new fields |
| Codicil | the prefix, `CODICIL:v1:` | none | **new** |

The seal construction, the codicil chain and the Layer 3 field set version independently. The codicil chain and the Layer 3 field set are in no Episode root, so neither is selected by `spine_algorithm_version`.

**`spine_algorithm_version` 4 selects:** `hash_version` 3 leaves; the §5.4 tree, unchanged; `ordering_version` 2; the signal, structural and context manifests, unchanged; the exclusion set over leaf hashes (§5); and `EPISODE_ROOT:v3:` with the same six fields. The Episode root keeps its prefix because its construction does not change. Root version 3 therefore appears under seal versions 3 and 4, and the seal version is the one a verifier reads.

`root_version` in anchor and witness commitments (§16.3, §16.4.2) takes the value 4 for such a seal. Those constructions do not change. §16 gains one sentence: for an Episode, `root_version` is the seal's `spine_algorithm_version`, not the number in the Episode root's prefix.

## 3. Which version an Episode seals under

| Episode at the time of sealing | Seal version |
|---|---|
| Already sealed | Its own, permanently. Nothing is re-sealed. |
| Unsealed | 4. Leaves of older Segments are computed as the seal draft §3 says. |
| Unsealed, with an older Segment that has no stored author | 3, and only this case |

`PROTOCOL-CONFORMANCE.md` §3.2 says an implementation that seals only under an older version does not conform. Its 8.0.0 revision permits version 3 for the last row and nothing else.

An open Episode may hold structural nodes whose spine-state fields were computed over `hash_version` 2 leaves. They stay valid members: the member hash binds the stored value, and §5 says how a verifier cross-checks it.

## 4. New prefixes

| Prefix | Construction | Draft |
|---|---|---|
| `LEAF_HASH:v3:` | Leaf hash with author commitment, author salt identifier and descriptor hash | Seal |
| `AUTHOR_COMMITMENT:v1:` | Plain commitment to an author identity | Author form |
| `AUTHOR_COMMITMENT_SALTED:v1:` | Salted commitment to an author identity | Author form |
| `COMMITMENT_SALT_ID:v1:` | Identifier of a salt, for authors and components alike | Author form |
| `REASONER_COMPONENT:v1:` | Plain component commitment | Descriptor |
| `REASONER_COMPONENT_SALTED:v1:` | Salted component commitment | Descriptor |
| `REASONER_COMPONENT_ENTRY:v1:` | Component type, capture state, commitment, salt identifier | Descriptor |
| `REASONER_DESCRIPTOR:v1:` | The descriptor | Descriptor |
| `REASONER_STATEMENT:v1:` | Later claim about earlier Segments, in a Segment or a codicil | Seal |
| `CODICIL:v1:` | A codicil, bound to its predecessor | Codicil |
| `CODICIL_ADOPTION:v1:` | The codicils an Episode already held when its chain began | Codicil |
| `ERASURE_TOMBSTONE:v2:` | Witness of an erasure: context entry, author or component | Codicil |
| `EXCLUSION:v3:` | Exclusion set over `hash_version` 3 leaf hashes | Seal |
| `WEIGHTS_FILE_SET:v1:` | Digest of a set of weight files | Reasoner additions |
| `EXECUTION_EVIDENCE_ENTRY:v1:` | One piece of evidence about a run | Reasoner additions |
| `EXECUTION_EVIDENCE:v1:` | The evidence bound to a Segment or step | Reasoner additions |
| `LAYER3_CONTENT:v1:` | Plain commitment to Layer 3 content | Shape |
| `LAYER3_CONTENT_SALTED:v1:` | Salted commitment to Layer 3 content | Shape |
| `LAYER3_METHOD_KEY:v1:` | Comparable key for a method | Shape |
| `SIGNATURE_ENTRY:v1:` | One signature, its scheme and its key | Signatures |
| `HITL_NODE:v3:` | A human gate with its signatures | Signatures |
| `HITL_CONTEXT:v3:` | A gate's invocation | Signatures |
| `HITL_RESOLUTION:v3:` | A gate's resolution | Signatures |
| `HITL_TEXT:v1:` | Salted commitment to a gate's context or rationale | Signatures |
| `SIGNATURE_RENEWAL:v1:` | Proof that earlier signatures existed | Signatures |
| `SIGNATURE_RENEWAL_BATCH:v1:` | Many renewals under one root | Signatures |

Three byte forms have no prefix here:

- **Layer 3 nodes.** §21 Part III §8 leaves their byte form to the implementation.
- **A Segment's `content_hash`.** §4.3 leaves it to the payload type. The seal draft restricts what may enter it but does not define it.
- **Codicils written before 8.0.0.** They have no predecessor and no chained hash. The codicil draft says how a chain treats them.

Every prefix in §5.1.3 stays the definition of its own version.

## 5. Settled rules

1. **Excluded Segments.** Under seal version 4 the members of `exclusion_hash` are `hash_version` 3 leaf hashes, under `EXCLUSION:v3:`. The leaf binds `node_id`, so no two Segments collapse into one member. Duplicate collapse still applies to the signal manifest. A published member list no longer lets anyone test a guess at an ephemeral Segment's content.
2. **Spine-state fields carry a version label.** The label is the seal version whose spine-root construction produced the value. It is stored outside the preimage, and a node without one reads as version 2. It follows §5.8.1: checked, never trusted. A wrong label can only make a genuine cross-check fail.
3. **What §5.7.1 then says.** Over the same Segments, the value equals the spine root under the version the node records. It no longer says "the `spine_root` the seal computes".
4. **Merges.** `source_merkle_root` and `target_merkle_root_pre` each carry their own label, because the two Episodes may be on different versions. The sealing Episode's own construction decides its seal version.
5. **Fields that need no label.** `target_merkle_root_post` is not a spine root: it is derived from the two pre-merge roots and the resolutions (§19, known limitation 1). `spine_tip_hash_at_departure` and `fork_final_spine_tip_hash` are "the spine tip", which the specification never defines. The reference package uses the Episode's latest audit record hash, which no leaf version affects. §19.3.5 adopts that definition, and §5.7.1 says only that the tip is not a spine-state field. §19.3.2 ("spine after merge") and §19.3.3 ("recomputed spine root") are corrected to match limitation 1.

## 6. Settled for the lineage draft

**The declared observation property goes in the Layer 3 audit chain,** as a new event type written by the principal it describes. It adds no fourth hashed form, because the existing audit record construction (§8.1) covers it. A declaration governs the later events of its own chain, until the principal's next one there. The lineage draft says what a chain without a declaration means.

`ConformanceDeclaration` does not fit. A new field there would change `declaration_hash`, and a `capabilities` entry holds only an opaque name and a note.

> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Seal Construction Version 4 (Draft)

**Version:** 8.0.0-draft.5
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`), the 8.0.0 version plan (draft.4) and the author and reasoner draft (draft.2)
**Applies To:** §4.1, §4.3, §4.6, G-1, G-17, §5.2, §5.6, §5.7, §5.7.1, §5.8, §9.2, §9.3

## 1. Leaf hash, `hash_version` 3

```
leaf_hash = SHA3-256( "LEAF_HASH:v3:"
                      ‖ UUID(node_id) ‖ STRING(node_type) ‖ STRING(schema_version)
                      ‖ UINT(sequence_index) ‖ HASH(content_hash) ‖ UUID|NULL(parent_node_id)
                      ‖ HASH(author_commitment) ‖ HASH|NULL(author_salt_id) ‖ HASH|NULL(descriptor_hash)
                      ‖ HASH|NULL(evidence_hash) )
```

The first six fields are version 2's, unchanged. Every Segment written under 8.0.0 gets this leaf at creation. Version 3 applies to Segments only, including the two Segment types of §5. Other node types keep `hash_version` 2.

## 2. Stored fields (§4.1)

| Field | In the leaf | Mutability |
|---|---|---|
| `author_commitment` | Yes | Written once |
| `author_salt_id` | Yes | Written once |
| `descriptor_hash` | Yes | Written once |
| `evidence_hash` | Yes | Written once |
| `author_salt_ref` | No | Nulled on erasure |
| `author_erasure_state` | No | `present`, then `tombstoned` |
| `authored_by` | No | Now nullable; nulled on erasure |
| `content_hash_form` | No | Written once; names the byte form behind `content_hash` (§4) |

A NULL `authored_by` is valid only when `author_erasure_state` is `tombstoned`. The author MUST also be erasable from every other stored copy on the Segment, including its payload.

One salt covers all of an author's Segments in an Episode, so erasure is per author per Episode and is atomic across those Segments.

**Mutation rules.** G-1, G-17 and §4.6 are amended to say two things. The assignment of §3 is a single first write of an absent field, not a change to a node. `authored_by`, `author_salt_ref` and `author_erasure_state` are side-channel fields on the footing of §4.8.6, so nulling them in a sealed Episode is permitted for erasure and for nothing else.

## 3. Segments written before 8.0.0

Every version 3 leaf input has a defined value:

| Input | Value for an older Segment |
|---|---|
| The six version 2 fields | As stored |
| `author_commitment` | Computed from the stored `authored_by` |
| `author_salt_id` | From that author's one salt in this Episode; never NULL |
| `descriptor_hash`, `evidence_hash` | NULL |

**One assignment per Episode.** The author values of all its older Segments, ephemeral ones included, are assigned together at the Episode's first write under 8.0.0. That write may be a Segment, a structural node, a codicil, an erasure or the seal.

1. **One salt per author.** Older Segments always use the salted form. The author's new Segments in that Episode use the same salt, so an agent or system with older Segments there stays salted.
2. **Stored before use.** The values are stored before any version 4 root is computed. A retry reuses them.
3. **Exclusive.** Only one assignment can succeed for an Episode. A concurrent writer uses the stored result.
4. **Recorded.** It writes an audit record, `AUTHOR_COMMITMENT_ASSIGNED`, listing Segment identifiers, commitments and salt identifiers. It leaves `human_actor` unset, and its `agent_id` and `session_id` name the writing component, never a person.
5. **Until the seal.** A closed, unsealed Episode may still be assigned, as part of its seal or of an erasure. Once `sealed_at` is set, never.
6. **Nothing is rewritten.** The node keeps its own `hash_version` and `leaf_hash`. The version 3 leaf is computed from fields, never from an older leaf hash (§5.2).
7. **What it proves.** The commitment shows what the store held at the time in the audit record, not who wrote the Segment.

**No stored author.** §4.1 requires `authored_by`, so an older Segment without one is a defect in the store. The assignment then fails as a whole. The Episode takes no further Segments or structural nodes under 8.0.0 and seals under version 3, which binds no author and so claims nothing false. The implementation MUST report this.

## 4. What `content_hash` may contain

For a Segment written under 8.0.0, the `content_hash` preimage MUST NOT contain the author's identity as a field. The leaf is the only binding. Otherwise anyone holding the content could test a guess at the author, and destroying the salt would erase nothing.

- Which form was used is stored in `content_hash_form`. It is outside the preimage: a wrong value can only make a genuine check fail. A Segment without it uses the form its payload type had before 8.0.0.
- The byte form stays the payload type's (§4.3). The implementation documents it, and a verifier recomputes `content_hash` with no author input.
- A payload type that includes the author today needs a new versioned form beside the old one. The old form stays the definition of existing hashes.
- The rule is not retroactive. An older Segment whose `content_hash` contains its author seals under version 4, but its author cannot be fully erased. The implementation MUST report that when an erasure is requested.

## 5. Statement Segment

A claim made in an open Episode about earlier Segments. It is a non-ephemeral Segment with its own registered `node_type`, `reasoner_statement` (G-5), and its `content_hash` is:

```
content_hash = SHA3-256( "REASONER_STATEMENT:v1:"
               ‖ UUID(first_segment_id) ‖ UUID(last_segment_id)
               ‖ HASH(subject_author_commitment) ‖ HASH|NULL(subject_author_salt_id)
               ‖ STRING(component_type) ‖ STRING|NULL(digest_scheme) ‖ STRING(strength)
               ‖ HASH(commitment) ‖ HASH|NULL(salt_id) )
```

- **Range.** Both ends are Segments of the same Episode, in order, and both come before the statement. The range is inclusive.
- **Subject.** A range can hold several authors' Segments. The statement covers only those with the subject's author commitment.
- **Recognition.** The leaf binds `node_type`, so the label cannot be changed. The verifier then recomputes this hash to validate the record.
- **Leaf set.** `reasoner_statement`, and `erasure_tombstone` from the codicil draft, are Segments for §5.6 and G-1.
- **Standing.** It is reported as a later claim by the statement's own author. It never changes how a descriptor or a change between Segments is read.
- **Late evidence.** `component_type` may also be `execution_evidence` (reasoner additions, item 4).

## 6. Exclusion set

```
exclusion_hash = set( "EXCLUSION:v3:", hash_version 3 leaf hash of each EPHEMERAL Segment )
```

§3 applies to older ephemeral Segments too, because their leaf hashes are now members here.

## 7. Seal version 4

| `spine_algorithm_version` | Leaf input | Encoding | Exclusion set | Episode root |
|---|---|---|---|---|
| `4` | `hash_version` 3 leaf hash, `sequence_index` order | raw bytes, `TREE_LEAF:v2:` / `TREE_NODE:v2:` | `EXCLUSION:v3:` | version 3, unchanged |

- **Human gates.** A gate raised under 8.0.0 enters the structural manifest by its `HITL_NODE:v3:` hash (signatures draft §4). One raised earlier keeps its version 2 hash.
- **Live spine roots.** A structural node written under 8.0.0 records a version 4 spine root, labelled 4.
- **Inclusion proofs (§9.2).** The form is unchanged. The seal version says which leaf hash is being proven.
- **Verifier.** It rebuilds the root from stored fields alone, before and after an erasure. If the salt still exists, it also checks that each author commitment opens to the stored `authored_by`. A mismatch is reported as an author-binding failure, separate from a root failure. It checks that a named descriptor record rehashes to `descriptor_hash`; a missing record is reported and does not fail the root.

## 8. Limits of author erasure

Destroying the salt removes the author from the Segments. These places still hold a person's identity in plain form inside a hash:

| Place | Field | In the Episode root |
|---|---|---|
| Human gate raised before 8.0.0 (§4.6) | `resolved_by`, and any name in `rationale` or `context_json` | **Yes** |
| Aside (§19.4) | `initiated_by_human` | No |
| Audit record (§8.1) | `human_actor`, and `agent_id` or `session_id` if they identify a person | No |
| Witness record (§16.4.2) | `witness_id` | No |
| Context entry tombstone written before 8.0.0 (§4.9.3) | `erased_by` | No |

In those gates `rationale` and `context_json` enter their preimages as text, with no content hash in between, so they cannot be erased as content. An implementation MUST report the gate limit when an erasure is requested.

`author_salt_id` survives. The name is gone, but which Segments one author wrote in that Episode remains visible.

A name written in a Segment's own text is content, and is erased as content (§4.9.4).

## 9. Human gates raised under 8.0.0

Their context and rationale are salted commitments and can be erased (signatures draft §4.1), and `resolved_by` is an opaque identifier. This replaces the earlier decision to leave gate erasure out of 8.0.0 (Devin, 2026-12-28).

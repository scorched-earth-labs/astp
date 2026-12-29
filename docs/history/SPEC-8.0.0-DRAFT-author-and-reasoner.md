> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Author Commitment and Reasoner Descriptor (Draft)

**Version:** 8.0.0-draft.5
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`) and the 8.0.0 version plan, draft.3
**Applies To:** two new subsections of §4; §4.9.4 (the first salted construction on a Segment); §12.4.1 (`SEGMENT_COMMIT` covers the descriptor record). The leaf that binds these values is the seal draft's.

## 1. What this adds

A sealed Segment does not bind who wrote it, or which model and configuration produced it. This draft defines two values for the version 3 leaf to bind:

- **Author commitment:** who wrote the Segment.
- **Reasoner descriptor:** what the runtime declared about the reasoner that wrote it.

A descriptor proves what was declared at commit and that it has not changed since. It does not prove that the declaration was true, or that the named model ran.

## 2. Salts

```
salt_id = SHA3-256( "COMMITMENT_SALT_ID:v1:" ‖ BYTES(salt) )        salt: 32 bytes from a CSPRNG
```

- Two salted commitments are comparable only when their `salt_id`s are equal.
- `salt_id` is hashed and survives the salt's destruction. The pointer to the salt is side-channel, stored apart from the value, as in §4.8.6.
- Where a commitment is set, `salt_id` is NULL if and only if the plain construction was used, so no separate `salted` bit is needed. Where there is no commitment, `salt_id` is NULL.
- A salt's scope is its unit of both comparison and erasure. An author salt covers one author in one Episode (§3). A component salted as personal data uses a salt confined to one Episode and shared with nothing else. The scope of a confidentiality salt is the implementation's choice.
- This does not cover the context entry salts of §4.8.3, which are drawn per entry and have no identifier.

## 3. Author commitment

```
plain   = SHA3-256( "AUTHOR_COMMITMENT:v1:"        ‖ STRING(authored_by) )
salted  = SHA3-256( "AUTHOR_COMMITMENT_SALTED:v1:" ‖ BYTES(salt) ‖ STRING(authored_by) )
```

1. Every Segment under the version 3 leaf has an author commitment. It is never NULL.
2. **The salted form is the default.** The plain form is allowed only when the author is known to be an `agent` or `system` and its identifier is not personal data. A `human` author MUST be salted: a leaf with a NULL `author_salt_id` MUST name a descriptor whose `author_kind` is `agent` or `system`, and otherwise fails verification.
3. An author salt is used for one author in one Episode. It groups that author's Segments within the Episode and links nothing across Episodes. An author who writes again after being erased draws a new salt. Commitments under different `salt_id`s are "not comparable", never "different authors". Once an author is erased, the check in G-12 that a witness is not the author reads "not checkable", never invalid.
4. An author salt MUST NOT be used for a component. Destroying it must erase one author and nothing else.
5. **Older Segments.** The commitment is computed at seal from the stored `authored_by`. Their author's kind was never recorded, and they have no descriptor, so the salted form is always used. Their commitments are assigned as the seal draft §3 says.
6. **New Segments.** The salt is drawn within the commit of that author's first Segment in the Episode.

### 3.1 People are named by identifier (Devin, 2026-12-28)

This applies to every field in the protocol that identifies who did something, in every layer, including audit records, HITL events, witness records and Layer 3.

1. In a record written under 8.0.0, a person MUST be named by an opaque identifier. It MUST NOT be a name, email address, account handle or other value that identifies the person by itself.
2. The identifier MUST NOT be derived from such a value. A hash of an email address can be tested against a guess.
3. The link from identifier to person is kept outside the protocol's records. Destroying it is part of erasing that person. A public key identifies its holder too, so its entry in the key registry is part of the link.
4. An implementation documents how it assigns identifiers. A verifier cannot tell an opaque identifier from a name, so this is a declared obligation and not a check on the record.
5. An identifier still groups what one person did. That is why an author commitment is salted as well (rule 2 above).
6. Fields that name a thing or give a reason code, such as the Layer 3 names in the shape draft §2 and `trigger_context` and `explicit_reason` in audit records, MUST NOT name a person either.
7. Agents and systems may be named directly. Records written before 8.0.0 do not change.

## 4. Reasoner descriptor

```
ReasonerComponent {
  component_type:  string
  capture_state:   "captured" | "absent" | "declared_incomplete"
  digest_scheme:   string?     (weights and adapter only)
  strength:        "verifiable" | "attested" | null
  commitment:      HASH?
  salt_id:         HASH?
}
ReasonerDescriptor {
  descriptor_hash: HASH        (its key)
  author_kind:     "agent" | "human" | "system"
  components:      ReasonerComponent[]
}
```

```
plain   = SHA3-256( "REASONER_COMPONENT:v1:"        ‖ STRING(component_type) ‖ STRING|NULL(digest_scheme) ‖ BYTES(value) )
salted  = SHA3-256( "REASONER_COMPONENT_SALTED:v1:" ‖ STRING(component_type) ‖ STRING|NULL(digest_scheme) ‖ BYTES(salt) ‖ BYTES(value) )

component_hash  = SHA3-256( "REASONER_COMPONENT_ENTRY:v1:" ‖ STRING(component_type) ‖ STRING(capture_state)
                  ‖ STRING|NULL(digest_scheme) ‖ STRING|NULL(strength) ‖ HASH|NULL(commitment) ‖ HASH|NULL(salt_id) )
descriptor_hash = SHA3-256( "REASONER_DESCRIPTOR:v1:" ‖ STRING(author_kind) ‖ LIST(HASH component_hash) )
```

The list is ordered by `component_type`, bytewise on its UTF-8 form. A type appears at most once.

### 4.1 Component types

| `component_type` | `value` |
|---|---|
| `model_identifier` | UTF-8 text the runtime used to select the model |
| `instructions` | The standing instructions as the runtime holds them before insertion, with placeholders unexpanded |
| `tool_definitions` | Canonical JSON (§5.1.2) |
| `sampling_parameters` | Canonical JSON (§5.1.2) |
| `base_weights` | Digest of the weights as loaded, under `digest_scheme` |
| `adapter` | Digest of the adapter as loaded, under `digest_scheme` |

An implementation MAY add types under its own namespace, written `namespace/name`. Digest schemes are registered names, because sharded and quantised files have no single obvious digest.

### 4.2 Capture states

| State | Meaning | `commitment` | `strength` |
|---|---|---|---|
| `captured` | The runtime had the value | Set | Set |
| `absent` | The runtime knows there is none, for example no adapter | NULL | NULL |
| `declared_incomplete` | The runtime does not know, for example weights behind an API | NULL | NULL |

`captured` requires a value. An empty list or object, such as no tools, is `absent`.

`verifiable` means a retained copy existed at commit and reproduces the commitment. `attested` means none did. Descriptors are reused, so a runtime may name a descriptor with a `verifiable` component only if it holds the copy at that Segment's commit.

### 4.3 Rules

1. An `agent` descriptor lists all six types in §4.1. What to capture is elective; saying so is not.
2. A `human` or `system` descriptor lists no components.
3. A component whose value is low-entropy personal data MUST be salted, extending G-42. Salting for confidentiality is permitted for any component. A plain commitment to a model name discloses the name to anyone who guesses it. A plain digest of unreleased weights links every record made with them.
4. A descriptor has no identifier, time or Episode in its preimage, so the same configuration under the same salts always gives the same hash. It is stored once under that hash, before the first Segment that names it, as part of that Segment's `SEGMENT_COMMIT`. A repeat write changes nothing.
5. A descriptor is never changed. A fact learned later produces a new descriptor for later Segments. A claim about earlier Segments is a separate statement record.
6. A NULL `descriptor_hash` in a leaf states that none was recorded.
7. A descriptor record is kept while any leaf names it, and it travels with an exported Episode.

## 5. Reading a change

A verifier compares consecutive Segments with the same author commitment and `author_salt_id`. If `descriptor_hash` is equal, nothing declared has changed. If it differs, each component is read by the first row that applies:

| Comparison | Report |
|---|---|
| Either Segment has a NULL `descriptor_hash` | Nothing was recorded on that side; not comparable |
| An optional or namespaced type is in only one descriptor | Declared on one side only; not comparable |
| Either state is `declared_incomplete` | Unknown. If the states differ, the runtime's knowledge changed, which does not show that the component did. |
| One is `captured`, the other `absent` | The component changed |
| Both are `absent` | No change |
| `salt_id` or `digest_scheme` differs | Not comparable |
| Commitments differ | The component changed, whatever the strengths |
| Commitments are equal, strength differs | The component did not change; the evidence kept for it did |
| Commitments and strength are equal | No change |

## 6. Limits

- `instructions` proves that the standing part did not change. It does not prove that the model received nothing else. Inserted external content is a context entry (§4.8). An inserted date or session value is not external content and is not committed.
- Weights behind an API are invisible to the runtime. A provider can change them under a constant model name, and no descriptor will show it.
- Erasing an author does not remove `human_actor` from audit records (§8.1). Under §3.1 it holds only an opaque identifier, for records written from 8.0.0.
- Author erasure holds only if `content_hash` does not contain the author. The seal draft makes that rule. It cannot be made true for Segments already written with the author inside.

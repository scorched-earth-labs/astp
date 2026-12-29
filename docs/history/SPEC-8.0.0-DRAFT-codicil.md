> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Codicil Chain and Erasure Tombstone (Draft)

**Version:** 8.0.0-draft.7
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`) and the 8.0.0 version plan (draft.4), author and reasoner (draft.2) and seal (draft.4) drafts
**Applies To:** §4.4.1, §4.9, §9.3, §12.4.1, §16.3.1–§16.3.3, §16.4.1–§16.4.3, G-1, G-11, G-12, G-43, CM-006

## 1. The defect

§4.9.3, §9.3 and CM-006 rely on a codicil chain, and nothing defines one. `CodicilNode` names no predecessor and has no protocol hash, so a codicil can be removed without a trace. 8.0.0 adds the chain.

## 2. Codicil hash

```
codicil_hash = SHA3-256( "CODICIL:v1:"
               ‖ UUID(codicil_id) ‖ UUID(episode_id)
               ‖ UINT(codicil_sequence) ‖ HASH|NULL(prior_codicil_hash)
               ‖ HASH|NULL(episode_root_hash)
               ‖ STRING(content_kind) ‖ HASH(record_hash)
               ‖ HASH(author_commitment) ‖ HASH|NULL(author_salt_id)
               ‖ TIMESTAMP(created_at) ‖ STRING(schema_version) )
```

`CodicilNode` stores each of these fields, and `codicil_hash`. Its `author` becomes nullable and side-channel, like a Segment's `authored_by`. The author commitment follows the author and reasoner draft, with the one salt that author has in the Episode. Where the Episode has no assignment (seal draft §3), as when it was sealed before 8.0.0, the salt is drawn at that author's first codicil.

| `content_kind` | `record_hash` |
|---|---|
| `text` | `content_hash`, as today: SHA3-256 of `content` |
| `erasure_tombstone` | `ERASURE_TOMBSTONE:v2:` (§5) |
| `reasoner_statement` | `REASONER_STATEMENT:v1:` (seal draft §5) |
| `adoption` | `CODICIL_ADOPTION:v1:` (§4) |
| `signature_renewal` | `SIGNATURE_RENEWAL:v1:` (signatures draft §5) |

`episode_root_hash` is the Episode's sealed root, or NULL if the Episode is closed and not yet sealed.

**Statements.** A `reasoner_statement` codicil is allowed only in an Episode whose Segments carry author commitments. If its root is NULL, the verifier checks after the seal that both Segment identifiers are leaves of the sealed spine. If they are not, the statement is invalid and the chain still verifies.

## 3. Chain rules

1. There is one chain per Episode. `codicil_sequence` runs 1, 2, 3 without a gap. The first codicil's `prior_codicil_hash` is NULL; every later one names the codicil before it.
2. A codicil may be appended when the Episode is `CLOSED`, `SEALED` or `ARCHIVED`, and in no other state.
3. An append succeeds only against the current head. A writer that loses a race reads the new head and tries again. A writer that cannot read the head fails; it never guesses.
4. A retry with the same `codicil_id` and the same content changes nothing.
5. A codicil is never changed or removed. A correction is a new codicil.

A verifier walks the chain from sequence 1, recomputes every hash, and reports the first codicil that fails, the chain's length and its head.

## 4. Codicils written before 8.0.0

They stay as they are. If an Episode holds any, the first codicil appended under 8.0.0 is an adoption record:

```
record_hash = SHA3-256( "CODICIL_ADOPTION:v1:" ‖ LIST(UUID)(codicil_ids)
              ‖ LIST(HASH)(content_hashes) ‖ LIST(TIMESTAMP)(created_ats) )
```

The lists are in the same order: by `created_at`, then by `codicil_id`. The record shows what the store held at adoption. It cannot show whether a codicil was removed before then. Adoption happens once, at sequence 1; a second adoption record fails. Its author is the author of the codicil that triggered it.

## 5. Erasure tombstone, version 2

One construction covers every kind of erasure:

```
tombstone_hash = SHA3-256( "ERASURE_TOMBSTONE:v2:"
                 ‖ UUID(tombstone_id) ‖ UUID(episode_id)
                 ‖ STRING(target_kind) ‖ UUID|NULL(entry_id) ‖ HASH|NULL(target_hash) ‖ LIST(UUID)(segment_ids)
                 ‖ TIMESTAMP(erased_at) ‖ STRING(erasure_authority) ‖ STRING(erasure_request_id)
                 ‖ HASH(erased_by_commitment) ‖ HASH|NULL(erased_by_salt_id) )
```

| `target_kind` | `entry_id` | `target_hash` | `segment_ids` |
|---|---|---|---|
| `context_entry` | The entry | Its `entry_hash` | Empty |
| `author` | NULL | The destroyed salt's `salt_id` | Every Segment by that author, ascending |
| `component` | NULL | The destroyed salt's `salt_id` | Empty |
| `segment_content` | NULL | The Segment's `content_hash` | That one Segment |
| `gate_text` | The `hitl_event_id` | The erased text's commitment | Empty |

- **Sealed before 8.0.0.** Those Segments have no author salt. The erasure nulls `authored_by`, lists them in `segment_ids`, and `target_hash` is NULL. If the author also wrote codicils in the chain there, they do have a salt, and `target_hash` is its `salt_id`.
- **Who erased.** `erased_by` is now a commitment, so the tombstone does not name a person in a hash. It uses that person's one salt in the Episode. If that is the salt being destroyed, a new one is drawn first, so the record does not reveal that the eraser is the erased author. The Segment or codicil that carries the tombstone is then written under the new salt, and is outside the erasure.
- **Components.** A tombstone is required for a salt confined to one Episode, which every personal-data salt is. Destroying a wider confidentiality salt has no witness.
- **Version 1.** It stays the definition of tombstones already written.

## 6. Where a tombstone goes

| Episode state | Carrier | Bound by |
|---|---|---|
| Any state in which G-1 allows a Segment | A non-ephemeral Segment, `node_type` `erasure_tombstone`, whose `content_hash` is the tombstone hash. It is written on the main spine, never on a branch that could be abandoned. | The seal |
| `CLOSED`, `SEALED`, `ARCHIVED` | A codicil | The codicil chain |
| `CLOSING_PENDING_SEAL`, `CRYSTALLIZATION_PENDING`, `SEALING` | The erasure waits, and is reported as pending | — |

**An author erasure is one operation:** store the tombstone's fields, destroy the salt, null the name in every stored copy on that author's Segments and codicils, set `author_erasure_state`, and append the tombstone. It is reported as done only when all of that is done. If it is interrupted, it is completed, never undone; storing the fields first is what makes that possible. In detail:

1. **Start.** One write stores the tombstone's fields, declares the ledger intent `CONTENT_ERASE` (ledger draft §3), retires the author's salt, and clears the stored copies. From then on nothing listed is served. Any record that still names the retired salt, a Segment or a codicil, is refused in the write that would commit it, so the tombstone's list is final. Content already stored for a refused record MUST be destroyed. If the author wrote anything between the list being made and the start, under any salt, the start fails and is tried again.
2. **Eraser.** If the eraser is the erased author, their new salt is drawn before the start and takes force with it.
3. **Order.** Salts are destroyed first, then content, then any copy left in other stores, then the tombstone is appended. This replaces "atomically" in §4.9.2: the run is ordered and is always finished. Each step may be repeated. A store that cannot be reached has not destroyed anything. **A tombstone means that every earlier step is finished.**
4. **Resuming.** Once started, an erasure only goes forward. The tombstone's identifier is also its carrier's. A repeat looks for that carrier among Segments and codicils alike, whatever state the Episode is now in, and never writes a second. The carrier's kind follows the Episode's state at the time of the append.
5. **Seals.** A seal may start in mid-erasure. It reads commitments only, so nothing it commits depends on how far the erasure has gone. The tombstone then waits and goes in a codicil. Until it is there, a verifier reports the open `CONTENT_ERASE` entry as an erasure in progress.
6. **Names.** Whatever is kept to resume the operation, and every ledger entry it makes, MUST NOT hold the erased name after it is done.
7. **What was achieved.** This is reported for each Segment. One that never had an author salt, or whose `content_hash` may contain its author, is reported as "name removed, hash still open to guessing", never as erased.
8. **Codicils before 8.0.0.** Their `author` is cleared. Their content stays on the node and is outside the operation.

Every other `target_kind` uses the same operation, with its own content and salt in place of the author's.

**An erased author who writes again** in the same Episode gets a new salt. A verifier sees a different author, which is the intended result of the erasure.

## 7. What protects the end of the chain

The sealed root cannot commit codicils written after it, and a hash chain cannot show that its last record was removed. Three things narrow the gap:

1. **State on the target.** An entry or Segment marked `tombstoned` with no tombstone is reported as an unwitnessed erasure.
2. **Audit record.** Each append writes `CODICIL_APPENDED`, carrying the sequence and `codicil_hash`. It leaves `human_actor` unset, and its `agent_id` and `session_id` name the writing component, never a person. Hiding a removed codicil then means also cutting the audit chain.
3. **External anchor.** The chain, not the codicil, is what is anchored or witnessed. A verifier cannot look up a receipt for a codicil it does not know was removed.

| Existing field | Value for a codicil chain |
|---|---|
| `node_id`, `node_type` | The `episode_id`, and `codicil_chain` |
| `root`, `root_version` | The head's `codicil_hash`, and 1 |
| `crystallization_sequence`, or `sequence_index` for a witness | The head's `codicil_sequence` |
| `logical_clock` | The `episode_time` of that append's `CODICIL_APPENDED` record (§8.1) |

§16.3 and §16.4 are amended to match:

- **`root`** is a node's outermost sealed commitment or, for a codicil chain, the hash of its head. A chain head is not sealed.
- **Stored with each anchored head:** `anchored_at`, `logical_clock` and `workspace_id`. The receipt holds only the commitment's hash, so a verifier needs them to recompute it.
- **Lookup.** §16.3.3 gains one that returns every receipt for a `node_id` and `node_type`. It returns only receipts from the workspace's authenticated submitter. Otherwise anyone who can write to the log could plant one.
- **Witnesses.** G-12 compares the witness with the author of the codicil whose hash is the witnessed `root`, by opening that author's commitment. After an erasure the check is reported as not possible. G-11 does not apply, because a chain has no seal transition.

G-14 already permits anchoring outside crystallization.

**What a verifier reports.** It takes every receipt from the log, never from the store, and matches each to a stored codicil. Checking only the latest would miss a codicil replaced earlier in the chain.

| Finding | Report |
|---|---|
| Every receipt matches a stored codicil, and one matches the head | Anchored |
| Every receipt matches, but none matches the head, or there are none | Unanchored after the last match |
| A receipt matches no stored codicil | **Failure:** a codicil was removed or replaced |
| The same, on a log that cannot authenticate submitters | Unexplained receipt; not proof of removal |

**Who must anchor.** An implementation SHOULD anchor each head. One that claims the trust profile (`PROTOCOL-CONFORMANCE.md` §3.3) MUST: its writer retries until the anchor succeeds, and a verifier reports an unanchored tail as pending, not as a pass. The anchor follows the append and is never a condition of it: an erasure must not fail because an outside log is down.

## 8. CM-006

| Tombstone or codicil found | Result |
|---|---|
| In the spine, or in a chain that verifies | Pass |
| Listed in the adoption record | Pass |
| Written before 8.0.0, and the Episode has no chain yet | Reported as "unchained, before 8.0.0"; not a failure |
| A chain exists, and the codicil is neither in it nor listed | Fail |

New vectors cover a removed, reordered and altered codicil, a second first codicil, a second adoption, a removed last codicil with and without an anchor, a codicil replaced before a newer anchored head, an unexplained receipt on a log that cannot authenticate submitters, and a tombstone in an open Episode.

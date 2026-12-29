> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Write Intent Ledger (Draft)

**Version:** 8.0.0-draft.6
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`) and the other 8.0.0 drafts
**Applies To:** §12.1, §12.2, §12.4, G-37, G-38, G-39

## 1. The gaps

§12 obliges an implementation to ledger its operations but leaves four things open:

- It defines no entry fields. `pre_state_hash` and `post_state_hash` exist only in the reference package.
- An operation that was declared and then did not happen has no honest outcome. It can only be marked complete, or left looking interrupted.
- §12.1 says provisional state never enters persistent storage. §12.4.2 says an interrupted entry is evidence. Both cannot hold.
- The "provisional window" decides when an entry becomes a recovery candidate, and is not defined.

## 2. Entry schema

```
WriteIntentEntry {
  schema_version:        string      ("8.0.0"; absent on entries from before it)
  intent_id:             UUID
  operation:             string      (§12.4.1 register, or a namespaced extension)
  episode_id:            UUID
  subject_id:            string?     (the record written or changed; NULL only for a namespaced extension)
  stores_involved:       string[]    (roles, §12.1)
  last_completed_store:  string?     (a role)
  pre_state_hash:        HASH?       (§3)
  post_state_hash:       HASH?       (§3)
  status:                "PENDING" | "REPLAYING" | "COMPLETE" | "FAILED" | "NOT_PERFORMED"
  initiated_at:          datetime
  completed_at:          datetime?   (set only with COMPLETE)
  concluded_at:          datetime?   (set with COMPLETE and NOT_PERFORMED)
  recovery_started_at:   datetime?   (set on each move to REPLAYING)
  reason:                string?     (a code; required with FAILED and NOT_PERFORMED)
}
```

The entry is outside every seal and has no hash of its own. It carries no author name and no content. `reason` is a code from a list the implementation documents, never an exception message, which could quote either. All fields are present, with NULL where allowed.

## 3. Pre and post state

They answer one question for recovery: **did this write land?**

- `post_state_hash` is the protocol hash of the record the operation writes, computed before the first store write.
- `pre_state_hash` is the hash of what that record replaces or extends, where there is one.
- Either is NULL where the table says so. An identifier, or any other value that is not the named hash, MUST NOT be stored there.

| Operation | `pre_state_hash` | `post_state_hash` |
|---|---|---|
| `SEGMENT_COMMIT` | NULL | The Segment's leaf hash |
| `SIGNAL_COMMIT`, `ATTACHMENT_COMMIT` | NULL | The record's `content_hash` |
| `CONTEXT_COMMIT` | NULL | The `entry_hash` (§5.7.3) of the entry in its final `capture_state` |
| `CODICIL_APPEND` | The prior `codicil_hash`, or NULL for the first | The new `codicil_hash` |
| `CONTENT_ERASE` (new, Tier 1) | What is erased: the tombstone's `target_hash` | The tombstone hash. Never `NOT_PERFORMED` once a salt or content is destroyed. |
| `EPISODE_SEAL`, `CRYSTALLIZATION` | The prior `episode_root_hash`, where one exists | The `episode_root_hash` |
| `BRANCH_ABANDON` | The `branch_point_hash` | The terminus's member hash |
| `BRANCH_CREATE`, `FORK_CREATE`, `DEPARTURE_FORK_CREATE` | NULL | The structural node's member hash (§5.7.1) |
| `MERGE_EXECUTE` | `target_merkle_root_pre` | The merge point's member hash |
| `ASIDE_OPEN`, `SOLILOQUY_INIT` | NULL | The `ASIDE:v2:` or `SOLILOQUY:v2:` hash |
| `ASIDE_CLOSE`, `SOLILOQUY_CONCLUDE` | The hash of the aside or soliloquy | The terminus or conclusion hash |
| `EPISODE_CREATE`, `EPISODE_CLOSE`, `EPISODE_ARCHIVE`, `MANIFEST_FINALIZE`, `CONSULTATION_COMMIT` | NULL | NULL: the protocol defines no hash for the record. Recovery reads the record named by `subject_id`. |
| `FORK_RESOLVE` | NULL | NULL: it writes several records, one terminus for each discarded alternative |

Tier 2 operations are never recovered. Their hashes only tie the entry to its record.

Three gaps in the register are recorded here and not fixed in 8.0.0. `FORK_RESOLVE` writes several dependent records but is listed as Tier 2, although §12.4's own test makes that Tier 1 unless they commit indivisibly. No document says what `MANIFEST_FINALIZE` writes. No registered operation covers writing a `ForkReturn`; `FORK_RESOLVE` does not write one.

## 4. Outcomes

| Status | Meaning | Recovery candidate |
|---|---|---|
| `PENDING` | Declared; not concluded | Yes, once the provisional window has passed |
| `REPLAYING` | Recovery is running. It ends in `COMPLETE`, `NOT_PERFORMED` or `FAILED`. | Only once `recovery_started_at` is older than the window |
| `COMPLETE` | Every store in `stores_involved` confirmed | No |
| `FAILED` | The write stopped, and the record is in the structural store without every store confirmed, or it is not known whether it is there | Yes, unless its `reason` marks it unresolved |
| `NOT_PERFORMED` | The record is not in the authoritative structural store, and will not be written under this intent | No |

1. **Returning is not completing.** A writer that returns without an error but did not perform the operation MUST NOT record `COMPLETE`.
2. `NOT_PERFORMED` needs knowledge, not assumption. If the writer cannot tell whether the record is in that store, the outcome is `FAILED`. Durable content is written first (§12.1), so a write that is then refused can leave unreferenced content; `last_completed_store` shows it.
3. An operation refused before it was declared has no entry. A refusal is a governance event, outside the register (G-1).
4. `NOT_PERFORMED` applies to Tier 1 only. A Tier 2 entry is written when the store commits, so it is always `COMPLETE`.
5. The five statuses are a closed set, with no namespaced additions. A reader that meets an unknown one treats the outcome as unknown.
6. `COMPLETE` and `NOT_PERFORMED` are final. `FAILED` stays open until recovery reaches one of them. A new attempt is a new entry.
7. **Candidates.** A recovery candidate is a Tier 1 entry whose `concluded_at` is NULL, once the provisional window has passed, except a running recovery or an entry marked unresolved. §12.4 and §12.4.2 select on `completed_at` today, which would replay a `NOT_PERFORMED` entry; both are amended.
8. **Conditional changes.** Every status change succeeds only if both the status and `recovery_started_at` are what the changer last read or set. A writer or recovery that loses this stops. The move to `REPLAYING` sets `recovery_started_at`. A recovery that has run longer than the window counts as stopped.
9. **Deadline.** A writer makes no store write once the window has passed since `initiated_at`. A recovery makes none once the window has passed since its own `recovery_started_at`. Otherwise a slow writer could land a write after a recovery had concluded `NOT_PERFORMED`.

**Recovery** compares the structural store with `post_state_hash`:

| Found | Action |
|---|---|
| The record is present and matches | Finish the remaining stores, then `COMPLETE` |
| The record is present and does not match | `FAILED`, with a documented unresolved `reason`. Never overwrite the record, and never replay the entry again; it stays reported. |
| Absent, and the recovery can reproduce a record with that exact hash | Write it through the operation's normal checks, then `COMPLETE`. If a check refuses it, `NOT_PERFORMED`. |
| Absent, and it cannot | `NOT_PERFORMED` |

Where the table in §3 gives NULL, the implementation documents the test it uses, and an entry whose result cannot be established stays `FAILED`. Finding `subject_id` is not enough:

- **`EPISODE_CLOSE`, `EPISODE_ARCHIVE`:** the Episode always exists. Recovery checks the status the operation produces.
- **`CONSULTATION_COMMIT`:** recovery checks the node, every exchange and the participation record. All present means it landed, and none means it did not. A part of it is neither, so the entry stays `FAILED`, with a `reason` that says it landed in part. Recovery continues from where the chain stops or leaves it to an operator. It never replays the whole.

**For a seal:** the root is computed first, then the intent is declared with it, then the stores are written. An Episode with nothing to seal is refused before any intent is declared. If the seal is abandoned after declaration before the seal is in the structural store, it is `NOT_PERFORMED`.

## 5. Provisional state

§12.1 invariant 3 is replaced by:

> **3. Provisional content never enters persistent storage as a record.** A write is part of the record once it is in the authoritative structural store. The intent to write is not provisional content: it is a fact about an attempt, and it is kept.

Then:

1. **Window.** The provisional window is a period the implementation declares in its conformance declaration. It is shorter than the entry's coordinator key lifetime (§12.3) by at least the declared interval between recovery scans.
2. **Persistence.** An entry not concluded when the window passes is written to the `authoritative_structural` role before its key expires. §12.2 phase 3 is amended to match: today an entry moves there only on completion, so an interrupted write can expire with no trace. A `NOT_PERFORMED` entry moves there on conclusion, as a `COMPLETE` one does.
3. **Coordinator loss.** Invariant 1 says the coordinator's state is recoverable from the authoritative store. That is not true of an entry that is neither concluded nor persisted, and the invariant is amended to say so.
4. **Gap record.** Any period in which entries may have been lost or not written is recorded in the same store: `gap_id`, `started_at`, `ended_at` and `cause`, a code. `ended_at` is NULL while the gap is open, and an open gap covers everything since `started_at`. For a coordinator loss, `started_at` is no later than the start of the last completed persistence scan minus the provisional window. That scan persisted only entries whose window had passed, so a younger one is lost with the coordinator. Causes include coordinator loss, ledger unavailability, and a recovery scan that stopped for longer than the margin in rule 1.

## 6. What a verifier may conclude

| Found | Conclusion |
|---|---|
| `COMPLETE` | The operation happened |
| `NOT_PERFORMED` | It was attempted and did not happen |
| `PENDING` past the window, `REPLAYING`, or `FAILED` | It was attempted; the outcome is unknown until recovered |
| No entry | It did not happen, if the implementation conformed then and no gap record covers that time (G-39) |

Each conclusion is about one entry, which is one attempt. A `subject_id` can have a `NOT_PERFORMED` entry and a later `COMPLETE` one. Where §3 gives NULL, a `COMPLETE` reached by recovery shows that the result exists, not that this entry produced it.

The deadline in §4 cannot be atomic with the structural write. A record that carries the hash declared by a `NOT_PERFORMED` entry, with no other entry to account for it, is reported as a violation.

The ledger is in no hash, so a conclusion is only as strong as the store that holds it.

## 7. Entries written before 8.0.0

They are not rewritten, and are recognised by having no `schema_version`.

- **Pre and post state.** They had no defined meaning, so a reader MUST NOT compare them with a protocol hash.
- **`COMPLETE`.** G-37 already forbade marking completion early, so the status keeps its meaning. But through 7.0.1 a declared operation that did not happen had no status of its own, and a writer may have recorded it as `COMPLETE`. Where it matters, a reader confirms that the record exists.

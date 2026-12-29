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
"""The shared operations, over a store that implements the 8.0.0 contract."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from astp.adapters.memory import InMemoryStore
from astp.adapters.memory_v8 import InMemoryStoreV8, InMemoryVault
from astp.core import branch_operations as B
from astp.core import context_operations as X
from astp.core.branching import (
    BranchPointNode, BranchTerminusNode, DepartureForkPointNode, ForkCreationTrigger, ForkPointNode, MergePointNode)
from astp.core.context_v1 import ContextEntryNode
from astp.core.erasure_v2 import DONE, author_commitment, commit_segment, erase_content
from astp.core.seal_v2 import SegmentSealInput, compute_spine_root_sav2, spine_leaf_hashes_v2
from astp.core.ledger_v2 import missing_from_group
from astp.core.seal_v4 import compute_episode_seal_v4
from astp.core.seal_version import EpisodeNotOnVersion4, SealVersion, episode_seal_version
from astp.core.structural_members import structural_member_hash
from astp.adapters.base_v8 import SegmentRow
from astp.protocol.errors import BranchOperationError
from astp.protocol.hashing import sha3_256

T = datetime(2026, 12, 28, tzinfo=timezone.utc)


def new_store(segments=3, ephemeral=(1,), **row):
    store, vault, ep = InMemoryStoreV8(), InMemoryVault(), uuid4()
    store.episodes[str(ep)] = {"episode_id": str(ep), "episode_status": "ACTIVE"}
    for i in range(segments):
        c, s = author_commitment(store, vault, ep, "p-1")
        older = "author_commitment" in row                 # as an earlier version left it
        put = store.load_older_segment if older else lambda r: commit_segment(store, vault, r)
        assert older is (put(SegmentRow(**{**dict(
            node_id=uuid4(), episode_id=ep, schema_version="8.0.0", sequence_index=i, content_hash=sha3_256(bytes([i])), parent_node_id=ep,
            ephemeral=i in ephemeral, authored_by="p-1", author_commitment=c, author_salt_id=s), **row})) is None)
    return store, vault, ep


def last_entry(store, ep):
    return store.ledger(ep)[-1]


def branch(store, ep, at=2):
    seg = str(store.segment_rows(ep)[at].node_id)
    return B.create_branch(store, str(ep), seg, "try it")


def test_the_live_root_is_the_version_4_seal_root():
    store, _, ep = new_store()
    rows = store.segment_rows(ep)
    seal = compute_episode_seal_v4(ep, [r.seal_input() for r in rows if not r.ephemeral], capture_posture="none")
    assert B.live_spine_state(store, str(ep)) == (seal.spine_root, 4)
    prefix = compute_episode_seal_v4(ep, [rows[0].seal_input()], capture_posture="none")
    assert B.live_spine_root(store, str(ep), str(rows[1].node_id)) == prefix.spine_root


def test_an_episode_with_an_unknown_author_is_on_version_3():
    store, _, ep = new_store(authored_by=None, author_commitment=None, author_salt_id=None)
    leaves = [SegmentSealInput(**{f: getattr(r, f) for f in SegmentSealInput.model_fields}) for r in store.segment_rows(ep) if not r.ephemeral]
    assert B.live_spine_state(store, str(ep)) == (compute_spine_root_sav2(spine_leaf_hashes_v2(leaves)), 3)


def test_older_segments_need_their_authors_assigned_first():
    store, _, ep = new_store(author_commitment=None, author_salt_id=None)
    with pytest.raises(ValueError, match="assign"):
        B.live_spine_state(store, str(ep))


def test_branch_and_abandon():
    store, _, ep = new_store()
    r = branch(store, ep)
    point = BranchPointNode(**store.branch_points[r.branch_point_id])
    e = last_entry(store, ep)
    assert point.spine_root_version == 4
    assert (e.operation, e.subject_id, e.pre_state_hash, e.post_state_hash) == (
        "BRANCH_CREATE", r.branch_point_id, None, structural_member_hash(point))
    B.abandon_branch(store, r.branch_id, "agent", "no use")
    terminus = BranchTerminusNode(**next(iter(store.branch_termini.values())))
    e = last_entry(store, ep)
    assert terminus.spine_root_version == 4 and terminus.final_merkle_root == B.live_spine_root(store, str(ep))
    assert (e.pre_state_hash, e.post_state_hash) == (point.content_hash, structural_member_hash(terminus))


def test_a_node_no_manifest_could_hold_is_not_written():
    store, _, ep = new_store(segments=1, ephemeral=(0,))
    with pytest.raises(BranchOperationError):
        branch(store, ep, at=0)                            # no leaf, so no root for the snapshot
    assert not store.branch_points and not store.ledger(ep)


def test_each_sibling_of_a_fork_has_its_own_entry():
    store, _, ep = new_store()
    seg = str(store.segment_rows(ep)[2].node_id)
    B.create_fork(store, str(ep), seg, "goal", "why", [{"label": "a"}, {"label": "b"}])
    points = {i: structural_member_hash(ForkPointNode(**n)) for i, n in store.fork_points.items()}
    assert len(points) == 2 and {e.subject_id: e.post_state_hash for e in store.ledger(ep)} == points


def test_departure_fork():
    store, _, ep = new_store()
    branch(store, ep)                                      # the spine tip a departure binds is the latest audit record
    B.create_departure_fork(store, str(ep), str(store.segment_rows(ep)[2].node_id), "goal", next(iter(ForkCreationTrigger)))
    node = DepartureForkPointNode(**next(iter(store.departure_fork_points.values())))
    e = last_entry(store, ep)
    assert (e.operation, e.subject_id, e.post_state_hash) == ("DEPARTURE_FORK_CREATE", str(node.fork_point_id), structural_member_hash(node))


def test_merge_labels_each_root():
    store, _, ep = new_store()
    r = branch(store, ep)
    m = B.execute_merge(store, r.branch_id, str(ep), "done")
    node = MergePointNode(**next(iter(store.merge_points.values())))
    e = last_entry(store, ep)
    assert m and (node.source_root_version, node.target_root_version) == (4, 4)
    assert (e.operation, e.pre_state_hash, e.post_state_hash) == ("MERGE_EXECUTE", node.target_merkle_root_pre, structural_member_hash(node))


def entry(ep, **kw):
    return ContextEntryNode(**{**dict(entry_id=uuid4(), episode_id=ep, entry_type="external", provided_to="agent", provided_at=T,
                                      capture_state="captured", content_hash="11" * 32, salted=True, verifiability_at_seal="verifiable",
                                      content_ref="c", salt_ref="s"), **kw})


def test_a_context_entry_is_declared_first_and_erased_by_the_new_operation():
    store, vault, ep = new_store()
    vault.put("c", b"text"), vault.put("s", b"salt")
    n = entry(ep)
    r = X.commit_context_entry(store, n)
    e = last_entry(store, ep)
    assert (e.status, e.post_state_hash, e.subject_id, e.intent_id) == ("COMPLETE", r.entry_hash, str(n.entry_id), r.wil_intent_id)
    with pytest.raises(X.ContextOperationError):
        X.erase_context_entry(store, str(n.entry_id), erasure_authority="a", erasure_request_id="r", erased_by="p", content_and_salt_destroyed=True)
    assert erase_content(store, vault, job_id=uuid4(), episode_id=ep, kind="context_entry", target_hash=r.entry_hash, erased_by="p-2",
                         erased_at=T, erasure_authority="a", erasure_request_id="r", agent_id="c", session_id="c") == DONE
    after = store.context_entry(str(n.entry_id))
    assert (after["content_ref"], after["salt_ref"], after["erasure_state"]) == (None, None, "tombstoned")
    assert vault.get("c") is None and vault.get("s") is None
    assert X.context_entry_hash(ContextEntryNode(**after), None) == r.entry_hash


def test_a_write_that_raises_leaves_a_failed_intent():
    store, _, ep = new_store()

    def broken(_):
        raise OSError("disk")
    store.write_context_entry = broken
    with pytest.raises(OSError):
        X.commit_context_entry(store, entry(ep))
    e = last_entry(store, ep)
    assert (e.status, e.reason) == ("FAILED", "store_write_error")


def test_a_store_on_an_earlier_version_is_unchanged():
    store, ep, seg = InMemoryStore(), str(uuid4()), str(uuid4())
    store.episodes[ep] = {"episode_id": ep, "episode_status": "ACTIVE"}
    store.segments[seg] = {"segment_id": seg, "episode_id": ep, "sequence_index": 0, "content_hash": "11" * 32}
    r = B.create_branch(store, ep, seg, "try it")
    assert store.branch_points[r.branch_point_id]["spine_root_version"] is None
    assert [w["post_state_hash"] for w in store.wil_entries.values()] == [r.branch_point_id]


# ── Episodes that seal under an earlier version (SPEC §5.8.2) ───────────────

def later(ep, n):
    return SegmentRow(node_id=uuid4(), episode_id=ep, schema_version="8.0.0", sequence_index=n, content_hash="ee" * 32,
                      authored_by="p-1", author_commitment="aa" * 32)


def test_a_version_3_episode_takes_structure_and_no_segment():
    store, vault, ep = new_store(authored_by=None, author_commitment=None, author_salt_id=None)
    branch(store, ep)
    assert BranchPointNode(**next(iter(store.branch_points.values()))).spine_root_version == 3
    with pytest.raises(EpisodeNotOnVersion4):
        commit_segment(store, vault, later(ep, 3))
    assert store.add_segment(later(ep, 3)) is False        # the store refuses it too, in the write itself


def test_a_version_1_episode_takes_neither_and_keeps_its_row():
    store, vault, ep = new_store()
    r = branch(store, ep)
    store.branch_points[r.branch_point_id]["spine_merkle_snapshot"] = ""       # as a 4.x writer could leave it
    store.record._versions.clear()                                             # no write under 8.0.0 yet
    with pytest.raises(BranchOperationError):
        branch(store, ep, at=0)
    assert store.seal_version(ep) == SealVersion(version=1, reasons=[
        dict(reason="structural_node_not_committable", subjects=(r.branch_point_id,))])
    with pytest.raises(EpisodeNotOnVersion4):
        commit_segment(store, vault, later(ep, 3))
    with pytest.raises(X.ContextOperationError, match="version 1"):
        X.commit_context_entry(store, entry(ep))
    del store.branch_points[r.branch_point_id]
    assert store.add_segment(later(ep, 3)) is False and episode_seal_version(store, ep).version == 1


def test_a_segment_without_an_author_is_refused():
    store, vault, ep = new_store()
    with pytest.raises(ValueError, match="author commitment"):
        commit_segment(store, vault, later(ep, 3).model_copy(update={"author_commitment": None}))
    assert store.add_segment(later(ep, 3).model_copy(update={"author_commitment": None})) is False
    assert episode_seal_version(store, ep).version == 4


def test_a_fork_that_landed_in_part_shows():
    store, _, ep = new_store()
    B.create_fork(store, str(ep), str(store.segment_rows(ep)[2].node_id), "goal", "why", [{"label": "a"}, {"label": "b"}, {"label": "c"}])
    entries = store.ledger(ep)
    (group,) = {e.group_id for e in entries}
    assert missing_from_group(entries, group) == 0 and missing_from_group(entries[:2], group) == 1
    assert missing_from_group(entries, "other") is None


def test_an_ephemeral_segment_without_an_author_counts():
    store, _, ep = new_store(ephemeral=(1,))
    rows = store.record._segments[ep]
    rows[1] = rows[1].model_copy(update=dict(authored_by=None, author_commitment=None, author_salt_id=None))
    store.record._versions.clear()                                             # no write under 8.0.0 yet
    v = episode_seal_version(store, ep)
    assert v.version == 3 and v.reasons[0].subjects == (str(rows[1].node_id),)


def test_a_fork_resolution_is_tied_to_its_audit_record():
    store, _, ep = new_store()
    B.create_fork(store, str(ep), str(store.segment_rows(ep)[2].node_id), "goal", "why", [{"label": "a"}, {"label": "b"}])
    first = next(iter(store.fork_points))
    fork_id = store.fork_points[first]["fork_id"]
    B.resolve_fork(store, str(fork_id), first, "it is better")
    e = last_entry(store, ep)
    assert e.operation == "FORK_RESOLVE" and len(e.post_state_hash) == 64

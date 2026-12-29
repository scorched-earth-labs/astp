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
"""The structural-manifest member hash of a stored branch, fork or merge node (SPEC §5.7.1).

``seal_v2`` defines the constructions over plain values. This reads the values
off the nodes ``branch_operations`` writes. A node that cannot be hashed could
never enter a manifest, so the error is raised before it is written.
"""

from typing import Any, Optional
from uuid import UUID

from astp.core import seal_v2 as V2
from astp.core.branching import BranchPointNode, BranchTerminusNode, DepartureForkPointNode, ForkPointNode, MergePointNode


def _id(value: Any) -> Optional[UUID]:
    return None if value in (None, "") else UUID(str(value))


def structural_member_hash(n: Any) -> str:
    parent = getattr(n, "parent_hash", None) or None        # these models store "no parent" as ""
    if isinstance(n, BranchPointNode):
        return V2.compute_branch_point_hash_v2(n.branch_point_id, n.episode_id, n.branch_id, _id(n.source_segment_id), n.spine_merkle_snapshot,
                                               n.branch_type.value, n.declaration_type.value, n.timestamp_utc, parent)
    if isinstance(n, BranchTerminusNode):
        return V2.compute_branch_terminus_hash_v2(n.terminus_id, n.branch_id, n.terminus_type.value, n.branch_point_hash,
                                                  n.final_merkle_root or None, n.timestamp_utc)
    if isinstance(n, ForkPointNode):
        return V2.compute_fork_point_hash_v2(n.fork_point_id, n.fork_id, n.episode_id, n.origin_episode_id, _id(n.origin_segment_id),
                                             n.fork_objective, n.sibling_index, n.timestamp_utc, parent)
    if isinstance(n, DepartureForkPointNode):
        return V2.compute_departure_fork_point_hash_v2(
            n.fork_point_id, n.fork_id, n.fork_episode_id, n.origin_episode_id, _id(n.origin_segment_id), n.fork_objective,
            n.fork_creation_trigger.value, n.spine_tip_hash_at_departure, n.timestamp_utc, parent)
    if isinstance(n, MergePointNode):
        return V2.compute_merge_point_hash_v2(
            n.merge_point_id, n.merge_id, _id(n.source_episode_id), _id(n.target_episode_id), n.source_merkle_root,
            n.target_merkle_root_pre, n.target_merkle_root_post, _id(n.common_ancestor_id), n.merge_type.value, n.timestamp_utc, parent)
    raise TypeError(f"{type(n).__name__} is not a branch, fork or merge node")

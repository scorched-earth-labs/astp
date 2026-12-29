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
"""Which version an Episode seals under (SPEC §5.8.2).

The answer is fixed at the Episode's first write under 8.0.0, or at the seal if
there is none, and stored with its reason. A verifier rechecks the reason against
the stored Episode, so that an earlier version cannot be chosen freely.
"""

from typing import Any, Iterable, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict

NOT_A_UUID = "episode_id_not_uuid"
NODE_NOT_COMMITTABLE = "structural_node_not_committable"
NO_STORED_AUTHOR = "segment_without_author"


class SealReason(BaseModel):
    """``subjects`` are the stored records that give the reason."""
    model_config = ConfigDict(frozen=True)
    reason: str
    subjects: Tuple[str, ...]


class SealVersion(BaseModel):
    """``reasons`` holds every reason that applies, and is empty for version 4.
    Stored on the Episode, and outside every preimage."""
    model_config = ConfigDict(frozen=True)
    version: int = 4
    reasons: Tuple[SealReason, ...] = ()

    def why(self) -> str:
        return ", ".join(r.reason for r in self.reasons)


class EpisodeNotOnVersion4(ValueError):
    """The Episode seals under an earlier version, which would leave part of what is being written uncommitted."""


def seal_version_for(*, episode_id: Any, segments_without_author: Iterable[Any] = (), uncommittable_nodes: Iterable[Any] = ()) -> SealVersion:
    """For an unsealed Episode. Both lists hold records written before 8.0.0 only.
    Ephemeral and excluded Segments count: version 4 commits their authors too."""
    reasons = []
    try:
        UUID(str(episode_id))
    except ValueError:
        reasons.append(SealReason(reason=NOT_A_UUID, subjects=(str(episode_id),)))
    for reason, found in ((NODE_NOT_COMMITTABLE, uncommittable_nodes), (NO_STORED_AUTHOR, segments_without_author)):
        subjects = tuple(sorted(map(str, found)))
        if subjects:
            reasons.append(SealReason(reason=reason, subjects=subjects))
    if not reasons:
        return SealVersion()
    return SealVersion(version=3 if [r.reason for r in reasons] == [NO_STORED_AUTHOR] else 1, reasons=tuple(reasons))


def check_seal_version(recorded: SealVersion, *, episode_id: Any, segments_without_author: Iterable[Any] = (),
                       uncommittable_nodes: Iterable[Any] = ()) -> str:
    """What a verifier reports for a seal made under 8.0.0: ``justified`` or
    ``unjustified``. A seal under version 1 or 3 with no reason is unjustified."""
    found = seal_version_for(episode_id=episode_id, segments_without_author=segments_without_author, uncommittable_nodes=uncommittable_nodes)
    listed = lambda v: (v.version, {(r.reason, frozenset(r.subjects)) for r in v.reasons})
    return "justified" if listed(recorded) == listed(found) else "unjustified"


def episode_seal_version(store: Any, episode_id: UUID, *, fix: bool = False) -> SealVersion:
    """The stored answer, or the one the Episode would get now. ``fix`` stores it:
    every operation that writes calls it that way before its first write."""
    stored = store.seal_version(episode_id)
    if stored is not None:
        return stored
    v = seal_version_for(episode_id=episode_id, uncommittable_nodes=store.uncommittable_nodes(episode_id), segments_without_author=[
        s.node_id for s in store.segment_rows(episode_id)
        if s.author_commitment is None and s.authored_by is None and s.author_erasure_state == "present"])
    return store.fix_seal_version(episode_id, v) if fix else v

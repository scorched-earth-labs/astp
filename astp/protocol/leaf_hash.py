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
"""
ASTP — Position-Binding Leaf Hash

The authoritative leaf hash computation (SPEC §5.2). This is the
cryptographic foundation of the entire protocol.

The preimage includes:
  - node_id: identity
  - node_type: type tag (prevents type confusion attacks)
  - schema_version: version-aware verification
  - sequence_index: cognitive timeline position (IMMUTABLE)
  - content_hash: payload integrity
  - sealed_at: temporal seal
  - parent_node_id: graph position anchor

Explicitly EXCLUDED:
  - tree_leaf_index: mutable structural fact, changes during rebalancing

Variable-length fields (node_type, schema_version) are length-prefixed
to prevent collision attacks (e.g., ("ep","2.0") vs ("e","p2.0")).

sealed_at uses Unix milliseconds (8 bytes big-endian) for deterministic
encoding — avoids timezone/format non-determinism of ISO strings.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID

from astp.protocol.hashing import sha3_256


def compute_leaf_hash(
    node_id: UUID,
    node_type: str,
    schema_version: str,
    sequence_index: int,
    content_hash: str,
    sealed_at: Optional[datetime] = None,
    parent_node_id: Optional[UUID] = None,
) -> str:
    """Compute the position-binding leaf hash for a CognitiveNode.

    This function is the canonical implementation. Any deviation
    from this preimage construction is a protocol error.

    Returns:
        SHA3-256 hex string
    """
    node_type_bytes = node_type.encode("utf-8")
    schema_version_bytes = schema_version.encode("utf-8")

    # Convert sealed_at to Unix milliseconds for deterministic encoding
    if sealed_at is not None:
        sealed_at_ms = int(sealed_at.timestamp() * 1000)
    else:
        sealed_at_ms = 0

    preimage = (
        node_id.bytes                                           # 16 bytes (UUID)
        + len(node_type_bytes).to_bytes(4, "big")               # 4 bytes length prefix
        + node_type_bytes                                        # variable
        + len(schema_version_bytes).to_bytes(4, "big")           # 4 bytes length prefix
        + schema_version_bytes                                   # variable
        + sequence_index.to_bytes(8, "big")                      # 8 bytes big-endian
        + bytes.fromhex(content_hash)                            # 32 bytes
        + sealed_at_ms.to_bytes(8, "big")                        # 8 bytes
        + (parent_node_id.bytes if parent_node_id else b"\x00" * 16)  # 16 bytes
    )

    return sha3_256(preimage)


def compute_leaf_hash_from_node(node) -> str:
    """Convenience wrapper that extracts fields from a CognitiveNode."""
    return compute_leaf_hash(
        node_id=node.node_id,
        node_type=node.node_type,
        schema_version=node.schema_version,
        sequence_index=node.sequence_index,
        content_hash=node.content_hash,
        sealed_at=node.sealed_at,
        parent_node_id=node.parent_node_id,
    )


# ── hash_version 2 (SPEC 5.0.0) ─────────────────────

LEAF_HASH_V2_PREFIX = b"LEAF_HASH:v2:"


def compute_leaf_hash_v2(
    node_id: UUID,
    node_type: str,
    schema_version: str,
    sequence_index: int,
    content_hash: str,
    parent_node_id: Optional[UUID] = None,
) -> str:
    """Position-binding leaf hash, ``hash_version`` 2.

    The version 1 fields without ``sealed_at``. A leaf hash is computed once, when
    the node is created, and a node is unsealed at creation — so a value that only
    exists later cannot belong in it (under version 1 it made every sealed node
    fail content verification). Sealing is bound by the seal record instead.

    Encoded with the canonical field encoding under its own domain prefix; an
    absent parent is NULL, not sixteen zero bytes, so it cannot be confused with
    the nil UUID.
    """
    from astp.protocol.encoding import HASH, STRING, UINT, UUID_, hash_fields

    return hash_fields(LEAF_HASH_V2_PREFIX, [
        (UUID_, node_id),
        (STRING, node_type),
        (STRING, schema_version),
        (UINT, sequence_index),
        (HASH, content_hash),
        (UUID_, parent_node_id),
    ])


# ── hash_version 3 (8.0.0, draft) ───────────────────

LEAF_HASH_V3_PREFIX = b"LEAF_HASH:v3:"


def compute_leaf_hash_v3(
    node_id: UUID,
    node_type: str,
    schema_version: str,
    sequence_index: int,
    content_hash: str,
    parent_node_id: Optional[UUID] = None,
    *,
    author_commitment: str,
    author_salt_id: Optional[str] = None,
    descriptor_hash: Optional[str] = None,
    evidence_hash: Optional[str] = None,
) -> str:
    """Position-binding leaf hash, ``hash_version`` 3: the version 2 fields
    unchanged, then who wrote the Segment and what was declared about the
    reasoner that wrote it.

    ``author_commitment`` is never NULL. A NULL ``author_salt_id`` says the
    commitment is plain, which needs a descriptor to say the author is an agent
    or a system. A NULL ``descriptor_hash`` or ``evidence_hash`` says none was
    recorded."""
    from astp.protocol.encoding import HASH, STRING, UINT, UUID_, hash_fields

    if author_commitment is None:
        raise ValueError("a version 3 leaf always has an author_commitment")
    if author_salt_id is None and descriptor_hash is None:
        raise ValueError("a plain author commitment needs a descriptor naming an agent or a system")
    return hash_fields(LEAF_HASH_V3_PREFIX, [
        (UUID_, node_id),
        (STRING, node_type),
        (STRING, schema_version),
        (UINT, sequence_index),
        (HASH, content_hash),
        (UUID_, parent_node_id),
        (HASH, author_commitment),
        (HASH, author_salt_id),
        (HASH, descriptor_hash),
        (HASH, evidence_hash),
    ])

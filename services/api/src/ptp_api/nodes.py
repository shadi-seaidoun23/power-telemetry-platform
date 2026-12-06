"""Nodes and their bearer tokens. Tokens are random and stored only as a SHA-256 hash."""

import hashlib
import secrets
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import psycopg

NodeKind = Literal["real", "simulated"]


@dataclass(frozen=True)
class NodeCredentials:
    node_id: UUID
    token: str


def hash_token(token: str) -> bytes:
    # Tokens carry 256 random bits, so a fast hash is enough: there is nothing to brute-force.
    return hashlib.sha256(token.encode()).digest()


def seed_node(database_url: str, *, name: str, kind: NodeKind) -> NodeCredentials:
    """Create a Node with a new token and return its ID and the token (shown only once)."""
    token = secrets.token_urlsafe(32)
    with psycopg.connect(database_url) as conn:
        row = conn.execute(
            "INSERT INTO nodes (name, kind, token_hash) VALUES (%s, %s, %s) RETURNING id",
            (name, kind, hash_token(token)),
        ).fetchone()
    assert row is not None
    return NodeCredentials(node_id=row[0], token=token)

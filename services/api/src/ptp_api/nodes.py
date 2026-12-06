"""Nodes and their bearer tokens. Tokens are random and stored only as a SHA-256 hash."""

import hashlib
import secrets
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ptp_contracts import Capabilities, Node, NodeCredentials, NodeRegistration


def hash_token(token: str) -> bytes:
    # Tokens carry 256 random bits, so a fast hash is enough: there is nothing to brute-force.
    return hashlib.sha256(token.encode()).digest()


class UnknownToken(Exception):
    """A re-registration presented a token that belongs to no Node."""


class NameTaken(Exception):
    """Another Node already has this name."""


class UnitConflict(Exception):
    """A declared metric's unit differs from the one in the catalog."""

    def __init__(self, conflicts: list[tuple[str, str, str]]) -> None:
        self.conflicts = conflicts  # (metric, catalog unit, declared unit)
        super().__init__(conflicts)


def register(
    conn: Connection, reg: NodeRegistration, token: str | None = None
) -> tuple[NodeCredentials, bool]:
    """Register a Node; return its credentials and whether it was created.

    Without a token a new Node is created with a new token (shown only this once). With the
    token of an existing Node, that Node's name, kind and Capabilities are replaced.
    """
    capabilities = Jsonb(reg.capabilities.model_dump())
    try:
        with conn.transaction():
            if token is None:
                token = secrets.token_urlsafe(32)
                row = conn.execute(
                    "INSERT INTO nodes (name, kind, token_hash, capabilities)"
                    " VALUES (%s, %s, %s, %s) RETURNING id",
                    (reg.name, reg.kind, hash_token(token), capabilities),
                ).fetchone()
                created = True
            else:
                row = conn.execute(
                    "UPDATE nodes SET name = %s, kind = %s, capabilities = %s"
                    " WHERE token_hash = %s RETURNING id",
                    (reg.name, reg.kind, capabilities, hash_token(token)),
                ).fetchone()
                if row is None:
                    raise UnknownToken
                created = False
            _catalog(conn, reg.capabilities)
    except UniqueViolation as exc:
        raise NameTaken(reg.name) from exc
    assert row is not None
    return NodeCredentials(node_id=row[0], token=token), created


def _catalog(conn: Connection, capabilities: Capabilities) -> None:
    """Add the declared metrics to the catalog, filling a unit or Source not yet known.

    A metric has one unit across the fleet, so a declared unit that differs from the
    catalog's is refused. The Source may differ per Node (the Node's Capabilities keep its
    own); the catalog keeps the first one declared.
    """
    metrics = capabilities.metrics
    declared = ([m.name for m in metrics], [m.unit for m in metrics], [m.source for m in metrics])
    conflicts = conn.execute(
        "SELECT c.name, c.unit, d.unit FROM metrics c"
        " JOIN unnest(%s::text[], %s::text[], %s::text[]) AS d (name, unit, source)"
        " ON d.name = c.name WHERE c.unit <> d.unit ORDER BY c.name",
        declared,
    ).fetchall()
    if conflicts:
        raise UnitConflict(conflicts)
    conn.execute(
        "INSERT INTO metrics (name, unit, source)"
        " SELECT * FROM unnest(%s::text[], %s::text[], %s::text[])"
        " ON CONFLICT (name) DO UPDATE SET"
        " unit = coalesce(metrics.unit, EXCLUDED.unit),"
        " source = coalesce(metrics.source, EXCLUDED.source)",
        declared,
    )


# A Node is stale when nothing has been heard from it for longer than the threshold: since its
# last batch, or since it registered if it never sent one. Compared on the DB clock.
_NODE_COLUMNS = (
    "id, name, kind, capabilities, registered_at, last_seen_at,"
    " now() - coalesce(last_seen_at, registered_at) > make_interval(secs => %(stale_after_s)s)"
)


def get(conn: Connection, node_id: UUID, *, stale_after_s: float) -> Node | None:
    row = conn.execute(
        f"SELECT {_NODE_COLUMNS} FROM nodes WHERE id = %(id)s",
        {"id": node_id, "stale_after_s": stale_after_s},
    ).fetchone()
    return None if row is None else _node(row)


def _node(row: tuple[Any, ...]) -> Node:
    node_id, name, kind, capabilities, registered_at, last_seen_at, stale = row
    return Node(
        node_id=node_id,
        name=name,
        kind=kind,
        capabilities=capabilities,
        registered_at=registered_at,
        last_seen_at=last_seen_at,
        stale=stale,
    )


def list_all(conn: Connection, *, stale_after_s: float) -> list[Node]:
    rows = conn.execute(
        f"SELECT {_NODE_COLUMNS} FROM nodes ORDER BY name", {"stale_after_s": stale_after_s}
    ).fetchall()
    return [_node(row) for row in rows]

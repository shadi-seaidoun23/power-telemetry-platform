"""Registering Nodes and reading them back."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status

from ptp_api import nodes
from ptp_api.routes.deps import Bearer, Config, Db, not_found
from ptp_contracts import Node, NodeCredentials, NodeRegistration

router = APIRouter()


@router.post(
    "/v1/nodes/register",
    response_model=NodeCredentials,
    status_code=status.HTTP_201_CREATED,
    tags=["nodes"],
    summary="Register a Node with its Capabilities, or re-register it with its token",
    # The token is optional: without one a new Node is registered.
    openapi_extra={"security": [{"HTTPBearer": []}, {}]},
    responses={
        200: {"description": "Re-registered: the Node's Capabilities were replaced"},
        400: {"description": "Body could not be decoded (not UTF-8)"},
        401: {"description": "The token given belongs to no Node"},
        409: {"description": "Name taken by another Node, or a unit differs from the catalog"},
    },
)
def register_node(
    conn: Db, reg: NodeRegistration, response: Response, creds: Bearer
) -> NodeCredentials:
    try:
        result, created = nodes.register(conn, reg, None if creds is None else creds.credentials)
    except nodes.UnknownToken:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="The token belongs to no Node; register without one to get a new Node.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except nodes.NameTaken:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"A Node named {reg.name!r} already exists; re-register it with its"
            " token, or choose another name.",
        ) from None
    except nodes.UnitConflict as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Units differ from the metric catalog: "
            + "; ".join(
                f"{metric} is in {known!r}, not {declared!r}"
                for metric, known, declared in exc.conflicts
            ),
        ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return result


@router.get(
    "/v1/nodes",
    response_model=list[Node],
    tags=["read"],
    summary="Every Node: kind, Capabilities, last-seen time and whether it is stale",
)
def list_nodes(conn: Db, settings: Config) -> list[Node]:
    return nodes.list_all(conn, stale_after_s=settings.node_stale_after_s)


@router.get(
    "/v1/nodes/{node_id}",
    response_model=Node,
    tags=["read"],
    summary="One Node: kind, Capabilities, last-seen time and whether it is stale",
    responses={404: {"description": "No such Node"}},
)
def node_detail(conn: Db, node_id: UUID, settings: Config) -> Node:
    node = nodes.get(conn, node_id, stale_after_s=settings.node_stale_after_s)
    if node is None:
        raise not_found(node_id)
    return node

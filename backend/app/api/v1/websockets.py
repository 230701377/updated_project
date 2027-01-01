"""
Authenticated WebSocket real-time hub.

Every socket must present the same JWT the REST API uses. A connection is keyed
by the resolved local ``users.id``, so events can be delivered to exactly one
person instead of being broadcast to every client. The old implementation
accepted any connection (and hardcoded a demo user id), which allowed any
visitor to receive other customers' contract events.

Two channels:

* ``/ws/notifications?token=…`` -- personal channel. Receives only the events
  addressed to the authenticated user (notification created, own contract
  updated).
* ``/ws/contracts?token=…``     -- staff channel. Reviewer/admin/executive
  accounts only; contract payloads are never sent to a contract_user.

``/ws/contracts/{contract_id}`` is an authenticated room for live collaboration
on a single contract, and verifies the caller may actually view that contract.
"""
import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.config import settings
from app.core.rbac import can_view_contract
from app.core.security import decode_token
from app.db.session import SessionLocal, auth_lookup_user, bind_company
from app.models.models import Contract, User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ws", tags=["websockets"])


def _load_socket_user(token: Optional[str]) -> Optional[dict]:
    """Resolve a JWT query parameter to an active user, or ``None``.

    Returns a plain dict (not an ORM instance) because the session is closed
    before the socket starts receiving messages.
    """
    if not token:
        return None
    try:
        payload = decode_token(token)
    except ValueError:
        return None
    if payload.get("type") != "access":
        return None

    user_id = payload.get("sub")
    if not user_id:
        return None

    db = SessionLocal()
    try:
        if settings.DB_TENANT_RLS:
            from app.services.company_scope import DEFAULT_COMPANY_ID

            looked = auth_lookup_user(db, user_id=user_id, email=payload.get("email"))
            if looked:
                bind_company(db, looked.get("company_id") or DEFAULT_COMPANY_ID)
        user = db.query(User).filter(User.id == user_id).first()
        if not user or not user.is_active:
            return None
        return {
            "id": str(user.id),
            "role": user.role,
            "full_name": user.full_name,
            "company_id": str(user.company_id) if user.company_id else None,
        }
    except Exception:
        logger.warning("WebSocket authentication lookup failed", exc_info=False)
        return None
    finally:
        db.close()


class ConnectionManager:
    """Authenticated connections, grouped by user id."""

    def __init__(self) -> None:
        self.user_connections: Dict[str, Set[WebSocket]] = {}
        self.connection_roles: Dict[WebSocket, str] = {}
        self.contract_rooms: Dict[str, Set[WebSocket]] = {}

    async def connect_user(self, websocket: WebSocket, user_id: str, role: str) -> None:
        await websocket.accept()
        self.user_connections.setdefault(str(user_id), set()).add(websocket)
        self.connection_roles[websocket] = role
        logger.info(
            "WebSocket connected (role=%s). Users online: %d",
            role,
            len(self.user_connections),
        )

    def disconnect(self, websocket: WebSocket) -> None:
        self.connection_roles.pop(websocket, None)
        for user_id, sockets in list(self.user_connections.items()):
            sockets.discard(websocket)
            if not sockets:
                self.user_connections.pop(user_id, None)
        for contract_id, sockets in list(self.contract_rooms.items()):
            sockets.discard(websocket)
            if not sockets:
                self.contract_rooms.pop(contract_id, None)

    async def send_to_user(self, user_id: str, message: Dict[str, Any]) -> None:
        sockets = self.user_connections.get(str(user_id))
        if not sockets:
            return
        payload = json.dumps(message, default=str)
        dead: List[WebSocket] = []
        for websocket in list(sockets):
            try:
                await websocket.send_text(payload)
            except Exception:
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)

    async def broadcast_staff(self, message: Dict[str, Any]) -> None:
        """Send to authenticated staff only. Contract users never receive this."""
        if not self.connection_roles:
            return
        payload = json.dumps(message, default=str)
        dead: List[WebSocket] = []
        for websocket, role in list(self.connection_roles.items()):
            if role == "contract_user":
                continue
            try:
                await websocket.send_text(payload)
            except Exception:
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)

    async def connect_room(self, websocket: WebSocket, contract_id: str) -> None:
        await websocket.accept()
        self.contract_rooms.setdefault(contract_id, set()).add(websocket)

    async def broadcast_room(self, contract_id: str, message: Dict[str, Any]) -> None:
        sockets = self.contract_rooms.get(contract_id)
        if not sockets:
            return
        payload = json.dumps(message, default=str)
        dead: List[WebSocket] = []
        for websocket in list(sockets):
            try:
                await websocket.send_text(payload)
            except Exception:
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)


manager = ConnectionManager()

_main_loop: Optional[asyncio.AbstractEventLoop] = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _main_loop
    _main_loop = loop


def _dispatch(coro) -> None:
    """Schedule a broadcast from any thread, if a loop is available."""
    global _main_loop
    try:
        if _main_loop and _main_loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, _main_loop)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            _main_loop = loop
            loop.create_task(coro)
        else:
            logger.debug("No running event loop for a realtime dispatch")
    except Exception as exc:  # never break the write path over a socket
        logger.warning("Failed to dispatch a realtime event: %s", exc.__class__.__name__)


def dispatch_global_event(event_data: Dict[str, Any]) -> None:
    """Staff-wide broadcast (reviewers, managers, admins)."""
    _dispatch(manager.broadcast_staff(event_data))


def dispatch_user_event(user_id: Optional[str], event_data: Dict[str, Any]) -> None:
    """Send an event to one authenticated user only."""
    if not user_id:
        return
    _dispatch(manager.send_to_user(str(user_id), event_data))


@router.websocket("/notifications")
async def websocket_notifications_endpoint(websocket: WebSocket, token: str = Query(None)):
    """Personal notification channel. Unauthenticated connections are refused."""
    global _main_loop
    _main_loop = asyncio.get_running_loop()

    user = _load_socket_user(token)
    if not user:
        # 4401: policy violation, authentication required.
        await websocket.close(code=4401)
        return

    await manager.connect_user(websocket, user["id"], user["role"])
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": "connected",
                    "channel": "notifications",
                    "user_id": user["id"],
                }
            )
        )
        while True:
            data = await websocket.receive_text()
            try:
                payload = json.loads(data)
                if payload.get("type") == "ping":
                    await websocket.send_text(json.dumps({"event": "pong"}))
            except Exception:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket)


@router.websocket("/contracts")
async def websocket_contracts_endpoint(websocket: WebSocket, token: str = Query(None)):
    """Staff contracts channel. Customer accounts are refused."""
    global _main_loop
    _main_loop = asyncio.get_running_loop()

    user = _load_socket_user(token)
    if not user:
        await websocket.close(code=4401)
        return
    if user["role"] == "contract_user":
        # Customers receive their own data through /ws/notifications instead.
        await websocket.close(code=4403)
        return

    await manager.connect_user(websocket, user["id"], user["role"])
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": "connected",
                    "channel": "contracts",
                    "message": "Real-time contracts stream active.",
                }
            )
        )
        while True:
            data = await websocket.receive_text()
            try:
                payload = json.loads(data)
                if payload.get("type") == "ping":
                    await websocket.send_text(json.dumps({"event": "pong"}))
            except Exception:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket)


@router.websocket("/contracts/{contract_id}")
async def websocket_contract_room_endpoint(
    websocket: WebSocket, contract_id: str, token: str = Query(None)
):
    """Authenticated room for one contract; membership is checked server-side."""
    user = _load_socket_user(token)
    if not user:
        await websocket.close(code=4401)
        return

    db = SessionLocal()
    try:
        if settings.DB_TENANT_RLS:
            from app.services.company_scope import DEFAULT_COMPANY_ID

            bind_company(db, user.get("company_id") or DEFAULT_COMPANY_ID)
        contract = db.query(Contract).filter(Contract.id == contract_id).first()
        allowed = bool(contract) and can_view_contract(
            User(id=user["id"], role=user["role"]), contract
        )
    finally:
        db.close()

    if not allowed:
        await websocket.close(code=4403)
        return

    await manager.connect_room(websocket, contract_id)
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": "room_joined",
                    "contract_id": contract_id,
                    "message": f"Connected to live updates for contract {contract_id}",
                }
            )
        )
        while True:
            data = await websocket.receive_text()
            try:
                payload = json.loads(data)
                action = payload.get("action")
                if action == "typing":
                    await manager.broadcast_room(
                        contract_id,
                        {
                            "event": "user_typing",
                            "contract_id": contract_id,
                            "user_name": payload.get("user_name", "Team Member"),
                        },
                    )
                elif action == "comment":
                    await manager.broadcast_room(
                        contract_id,
                        {
                            "event": "new_comment",
                            "contract_id": contract_id,
                            "author": payload.get("author", "Reviewer"),
                            "comment": payload.get("comment", ""),
                        },
                    )
            except Exception:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket)

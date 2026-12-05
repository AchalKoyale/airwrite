"""
Real-Time Multi-User Collaboration Room Manager (WebSockets) for AIRWRITE.

Supports:
- Creating rooms with unique room codes
- Joining rooms with participant names & assigned colors
- Server-side participant list, host access controls (lock/unlock guest drawing)
- Live stroke synchronization, cursor presence, and disconnect/reconnect handling
"""

from __future__ import annotations

import json
import random
import string
import threading
import time
import uuid
from typing import Any, Dict, List, Optional


PARTICIPANT_COLORS = [
    "#38bdf8", "#34d399", "#fbbf24", "#fb7185", "#a78bfa", "#2dd4bf", "#f97316",
]


class RoomManager:
    """Thread-safe WebSocket room coordinator."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rooms: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _gen_code() -> str:
        chars = string.ascii_uppercase + string.digits
        return "".join(random.choices(chars, k=6))

    def create_room(self, host_name: str = "Host", workspace_mode: str = "office") -> Dict[str, Any]:
        with self._lock:
            code = self._gen_code()
            while code in self._rooms:
                code = self._gen_code()
            host_id = f"p-{uuid.uuid4().hex[:8]}"
            room = {
                "code": code,
                "created_at": time.time(),
                "workspace_mode": workspace_mode,
                "host_id": host_id,
                "host_name": host_name.strip() or "Host",
                "allow_guest_draw": True,
                "participants": {},  # pid -> {id, name, color, is_host, connected, ws}
                "strokes": [],
            }
            self._rooms[code] = room
            return self.serialize_room(code)

    def join_room(self, code: str, name: str = "Guest") -> Optional[Dict[str, Any]]:
        code = (code or "").strip().upper()
        with self._lock:
            room = self._rooms.get(code)
            if not room:
                return None
            pid = f"p-{uuid.uuid4().hex[:8]}"
            color = PARTICIPANT_COLORS[len(room["participants"]) % len(PARTICIPANT_COLORS)]
            is_host = len(room["participants"]) == 0
            if is_host:
                room["host_id"] = pid
            room["participants"][pid] = {
                "id": pid,
                "name": (name or "Guest").strip()[:36],
                "color": color,
                "is_host": is_host,
                "connected": False,
                "ws": None,
            }
            return {
                "room": self.serialize_room(code),
                "participant": {
                    "id": pid,
                    "name": room["participants"][pid]["name"],
                    "color": color,
                    "is_host": is_host,
                },
            }

    def list_rooms(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self.serialize_room(c) for c in self._rooms]

    def serialize_room(self, code: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            room = self._rooms.get(code.upper())
            if not room:
                return None
            return {
                "code": room["code"],
                "workspace_mode": room["workspace_mode"],
                "host_id": room["host_id"],
                "host_name": room["host_name"],
                "allow_guest_draw": room["allow_guest_draw"],
                "stroke_count": len(room["strokes"]),
                "participants": [
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "color": p["color"],
                        "is_host": p["is_host"],
                        "connected": p["connected"],
                    }
                    for p in room["participants"].values()
                ],
            }

    def set_access_control(self, code: str, allow_guest_draw: bool) -> Optional[Dict[str, Any]]:
        with self._lock:
            room = self._rooms.get(code.upper())
            if not room:
                return None
            room["allow_guest_draw"] = bool(allow_guest_draw)
            self._broadcast_locked(room, {
                "type": "room_update",
                "room": self.serialize_room(room["code"]),
            })
            return self.serialize_room(room["code"])

    def attach_ws(self, code: str, participant_id: str, ws: Any) -> Optional[Dict[str, Any]]:
        code = code.upper()
        with self._lock:
            room = self._rooms.get(code)
            if not room:
                return None
            if participant_id not in room["participants"]:
                # Allow reconnect by restoring a participant slot
                room["participants"][participant_id] = {
                    "id": participant_id,
                    "name": f"User-{participant_id[-4:]}",
                    "color": PARTICIPANT_COLORS[len(room["participants"]) % len(PARTICIPANT_COLORS)],
                    "is_host": len(room["participants"]) == 0,
                    "connected": True,
                    "ws": ws,
                }
            else:
                room["participants"][participant_id]["ws"] = ws
                room["participants"][participant_id]["connected"] = True

            snapshot = {
                "type": "room_init",
                "room": self.serialize_room(code),
                "strokes": list(room["strokes"]),
            }
            self._safe_send(ws, snapshot)
            self._broadcast_locked(room, {
                "type": "room_update",
                "room": self.serialize_room(code),
            })
            return snapshot

    def detach_ws(self, code: str, participant_id: str) -> None:
        code = code.upper()
        with self._lock:
            room = self._rooms.get(code)
            if not room:
                return
            p = room["participants"].get(participant_id)
            if p:
                p["connected"] = False
                p["ws"] = None
            self._broadcast_locked(room, {
                "type": "room_update",
                "room": self.serialize_room(code),
            })

    def handle_ws_message(self, code: str, participant_id: str, raw_msg: str) -> None:
        try:
            msg = json.loads(raw_msg)
        except json.JSONDecodeError:
            return
        mtype = msg.get("type")
        code = code.upper()

        with self._lock:
            room = self._rooms.get(code)
            if not room:
                return
            p = room["participants"].get(participant_id)
            if not p:
                return

            if mtype == "access_control" and p["is_host"]:
                room["allow_guest_draw"] = bool(msg.get("allow_guest_draw", True))
                self._broadcast_locked(room, {"type": "room_update", "room": self.serialize_room(code)})
                return

            if mtype in ("stroke_start", "stroke_point", "stroke_end", "clear", "undo"):
                if not room["allow_guest_draw"] and not p["is_host"]:
                    self._safe_send(p["ws"], {"type": "permission_denied", "message": "Host has locked guest drawing."})
                    return

            if mtype == "stroke_start":
                stroke = msg.get("stroke")
                if stroke:
                    stroke["author"] = p["name"]
                    room["strokes"].append(stroke)
                    self._broadcast_locked(room, {"type": "stroke_start", "stroke": stroke}, exclude=participant_id)
            elif mtype == "stroke_point":
                sid = msg.get("stroke_id")
                pt = msg.get("point")
                if sid and pt:
                    for s in reversed(room["strokes"]):
                        if s["id"] == sid:
                            s["points"].append(pt)
                            break
                    self._broadcast_locked(room, {"type": "stroke_point", "stroke_id": sid, "point": pt}, exclude=participant_id)
            elif mtype == "stroke_end":
                self._broadcast_locked(room, {"type": "stroke_end", "stroke_id": msg.get("stroke_id")}, exclude=participant_id)
            elif mtype == "cursor":
                self._broadcast_locked(room, {
                    "type": "cursor",
                    "participant_id": participant_id,
                    "name": p["name"],
                    "color": p["color"],
                    "x": msg.get("x"),
                    "y": msg.get("y"),
                }, exclude=participant_id)
            elif mtype == "clear":
                room["strokes"].clear()
                self._broadcast_locked(room, {"type": "room_clear"}, exclude=None)
            elif mtype == "undo":
                if room["strokes"]:
                    room["strokes"].pop()
                self._broadcast_locked(room, {"type": "room_sync", "strokes": list(room["strokes"])}, exclude=None)

    @staticmethod
    def _safe_send(ws: Any, payload: Dict[str, Any]) -> None:
        if ws is None:
            return
        try:
            ws.send(json.dumps(payload))
        except Exception:
            pass

    def _broadcast_locked(self, room: Dict[str, Any], payload: Dict[str, Any], exclude: Optional[str] = None) -> None:
        raw = json.dumps(payload)
        for pid, p in room["participants"].items():
            if exclude and pid == exclude:
                continue
            ws = p.get("ws")
            if ws is not None:
                try:
                    ws.send(raw)
                except Exception:
                    p["connected"] = False
                    p["ws"] = None

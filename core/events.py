"""
Real-Time EventHub for WebSocket and SSE Synchronization.
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from typing import Any, Dict, List


class EventHub:
    """Thread-safe pub/sub broadcaster for Laptop + Projector + Room listeners."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: Dict[str, queue.Queue] = {}
        self._ws_clients: Dict[str, Any] = {}

    def subscribe(self) -> tuple[str, queue.Queue]:
        sub_id = uuid.uuid4().hex
        q: queue.Queue = queue.Queue(maxsize=300)
        with self._lock:
            self._subscribers[sub_id] = q
        return sub_id, q

    def unsubscribe(self, sub_id: str) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def register_ws(self, ws: Any) -> str:
        ws_id = uuid.uuid4().hex
        with self._lock:
            self._ws_clients[ws_id] = ws
        return ws_id

    def unregister_ws(self, ws_id: str) -> None:
        with self._lock:
            self._ws_clients.pop(ws_id, None)

    def publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        message = {"type": event_type, "data": payload, "ts": time.time()}
        encoded = None
        with self._lock:
            dead_q: List[str] = []
            for sub_id, q in self._subscribers.items():
                try:
                    q.put_nowait(message)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(message)
                    except Exception:
                        dead_q.append(sub_id)
            for sub_id in dead_q:
                self._subscribers.pop(sub_id, None)

            if self._ws_clients:
                encoded = json.dumps(message)
                dead_ws: List[str] = []
                for ws_id, ws in self._ws_clients.items():
                    try:
                        ws.send(encoded)
                    except Exception:
                        dead_ws.append(ws_id)
                for ws_id in dead_ws:
                    self._ws_clients.pop(ws_id, None)

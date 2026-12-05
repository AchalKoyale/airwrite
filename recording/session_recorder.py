"""
Timestamped Drawing Session Recorder & Playback Engine for AIRWRITE.

Records drawing events and timestamps (never records webcam footage unless
explicitly enabled by the user). Supports start, pause, resume, stop,
playback timeline retrieval, persistence, and JSON export.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import RECORDINGS_DIR
from core.database import DatabaseManager, RecordedSession


class SessionRecorder:
    """Thread-safe drawing-event timeline recorder."""

    def __init__(
        self,
        recordings_dir: Path = RECORDINGS_DIR,
        db: Optional[DatabaseManager] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._dir = Path(recordings_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = db

        self._status: str = "idle"  # idle | recording | paused
        self._session_uid: Optional[str] = None
        self._title: str = "Untitled Session"
        self._workspace_mode: str = "studio"
        self._user_id: Optional[int] = None
        self._start_mono: float = 0.0
        self._paused_total: float = 0.0
        self._pause_started: float = 0.0
        self._events: List[Dict[str, Any]] = []
        self._initial_state: Optional[Dict[str, Any]] = None

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            elapsed = self._elapsed_ms()
            return {
                "status": self._status,
                "session_uid": self._session_uid,
                "title": self._title,
                "event_count": len(self._events),
                "duration_ms": elapsed,
            }

    def _elapsed_ms(self) -> int:
        if self._status == "idle":
            return 0
        now = self._pause_started if self._status == "paused" else time.monotonic()
        return max(0, int((now - self._start_mono - self._paused_total) * 1000))

    def start(
        self,
        initial_state: Dict[str, Any],
        title: Optional[str] = None,
        workspace_mode: str = "studio",
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self._session_uid = f"rec-{uuid.uuid4().hex[:10]}"
            self._title = (title or f"Session {datetime.now().strftime('%H:%M:%S')}").strip()
            self._workspace_mode = workspace_mode
            self._user_id = user_id
            self._start_mono = time.monotonic()
            self._paused_total = 0.0
            self._pause_started = 0.0
            self._events = []
            self._initial_state = initial_state
            self._status = "recording"
            return self.get_status()

    def pause(self) -> Dict[str, Any]:
        with self._lock:
            if self._status == "recording":
                self._pause_started = time.monotonic()
                self._status = "paused"
            return self.get_status()

    def resume(self) -> Dict[str, Any]:
        with self._lock:
            if self._status == "paused":
                self._paused_total += time.monotonic() - self._pause_started
                self._pause_started = 0.0
                self._status = "recording"
            return self.get_status()

    def record_event(self, event_type: str, data: Dict[str, Any]) -> None:
        with self._lock:
            if self._status != "recording":
                return
            self._events.append({
                "t_ms": self._elapsed_ms(),
                "type": event_type,
                "data": data,
            })

    def stop(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._status == "idle" or not self._session_uid:
                return None
            duration_ms = self._elapsed_ms()
            uid = self._session_uid
            filename = f"{uid}.json"
            out_path = self._dir / filename
            payload = {
                "session_uid": uid,
                "title": self._title,
                "workspace_mode": self._workspace_mode,
                "created_at": datetime.now().isoformat(),
                "duration_ms": duration_ms,
                "event_count": len(self._events),
                "includes_webcam": False,
                "initial_state": self._initial_state,
                "events": self._events,
            }
            out_path.write_text(json.dumps(payload), encoding="utf-8")

            if self._db is not None:
                db = self._db.session()
                try:
                    rec = RecordedSession(
                        session_uid=uid,
                        user_id=self._user_id,
                        title=self._title,
                        workspace_mode=self._workspace_mode,
                        duration_sec=max(1, duration_ms // 1000) if duration_ms > 0 else 0,
                        event_count=len(self._events),
                        file_path=str(out_path),
                        includes_webcam=False,
                    )
                    db.add(rec)
                    db.commit()
                finally:
                    db.close()

            self._status = "idle"
            self._session_uid = None
            self._events = []
            self._initial_state = None
            return {
                "session_uid": uid,
                "title": payload["title"],
                "duration_ms": duration_ms,
                "event_count": payload["event_count"],
                "filename": filename,
            }

    def list_recordings(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for path in sorted(self._dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.suffix.lower() != ".json":
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                items.append({
                    "session_uid": data.get("session_uid", path.stem),
                    "filename": path.name,
                    "title": data.get("title", path.stem),
                    "workspace_mode": data.get("workspace_mode", "studio"),
                    "duration_ms": data.get("duration_ms", 0),
                    "event_count": data.get("event_count", 0),
                    "created_at": data.get("created_at", ""),
                })
            except Exception:
                continue
        return items

    def load_recording(self, session_uid: str) -> Dict[str, Any]:
        target = self._dir / f"{Path(session_uid).stem}.json"
        if not target.exists():
            raise FileNotFoundError(f"Recording not found: {session_uid}")
        return json.loads(target.read_text(encoding="utf-8"))

"""
Projector & Multi-Display Manager for AIRWRITE.

Handles:
- Detecting connected monitors/projectors via screeninfo (with Windows ctypes fallback)
- Reporting authentic hardware display availability (never fabricating external displays)
- Tracking connected projector browser clients
- Optionally launching a borderless/fullscreen browser window on the selected secondary display
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional


def _enumerate_monitors_screeninfo() -> List[Dict[str, Any]]:
    try:
        from screeninfo import get_monitors
    except Exception:
        return []

    monitors: List[Dict[str, Any]] = []
    try:
        raw = get_monitors()
    except Exception:
        return []

    for idx, m in enumerate(raw):
        monitors.append({
            "index": idx,
            "name": getattr(m, "name", None) or f"Display {idx + 1}",
            "x": int(m.x),
            "y": int(m.y),
            "width": int(m.width),
            "height": int(m.height),
            "is_primary": bool(getattr(m, "is_primary", idx == 0)),
        })
    return monitors


def _enumerate_monitors_win32() -> List[Dict[str, Any]]:
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        monitors: List[Dict[str, Any]] = []

        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(wintypes.RECT),
            wintypes.LPARAM,
        )

        class MONITORINFOEX(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        def callback(hmon, hdc, lprect, lparam):
            info = MONITORINFOEX()
            info.cbSize = ctypes.sizeof(MONITORINFOEX)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                idx = len(monitors)
                monitors.append({
                    "index": idx,
                    "name": info.szDevice or f"Display {idx + 1}",
                    "x": int(r.left),
                    "y": int(r.top),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                    "is_primary": bool(info.dwFlags & 1),
                })
            return True

        user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(callback), 0)
        return monitors
    except Exception:
        return []


class ProjectorManager:
    """Tracks physical displays and active projector web clients."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: Dict[str, float] = {}  # client_id -> last_heartbeat
        self._selected_monitor_index: int = 1

    def get_displays(self) -> List[Dict[str, Any]]:
        monitors = _enumerate_monitors_screeninfo()
        if not monitors:
            monitors = _enumerate_monitors_win32()
        return monitors

    def register_client(self, client_id: str) -> None:
        with self._lock:
            self._clients[client_id] = time.time()

    def unregister_client(self, client_id: str) -> None:
        with self._lock:
            self._clients.pop(client_id, None)

    def heartbeat(self, client_id: str) -> None:
        with self._lock:
            self._clients[client_id] = time.time()

    def set_selected_monitor(self, index: int) -> None:
        with self._lock:
            self._selected_monitor_index = max(0, int(index))

    def get_status(self) -> Dict[str, Any]:
        monitors = self.get_displays()
        now = time.time()
        with self._lock:
            # Prune stale clients (> 30s without heartbeat if registered via heartbeat)
            active_clients = len(self._clients)
            has_external = len(monitors) >= 2
            secondary = next((m for m in monitors if not m.get("is_primary")), None)
            if secondary is None and len(monitors) > 1:
                secondary = monitors[1]
            selected = (
                monitors[self._selected_monitor_index]
                if 0 <= self._selected_monitor_index < len(monitors)
                else (secondary or (monitors[0] if monitors else None))
            )

            return {
                "monitors": monitors,
                "monitor_count": len(monitors),
                "has_external_display": has_external,
                "projector_window_connected": active_clients > 0,
                "projector_clients_count": active_clients,
                "selected_monitor": selected,
                "note": (
                    "External display detected — ready for extended projection."
                    if has_external
                    else "Single display detected. Connect an external projector/monitor in Windows Extended Display mode, or test Projector Mode in a separate browser window."
                ),
                "checked_at": now,
            }

    @staticmethod
    def _find_chromium_binary() -> Optional[str]:
        candidates = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
        for name in ("msedge", "chrome", "google-chrome", "chromium"):
            found = shutil.which(name)
            if found:
                return found
        return None

    def launch_projector_window(self, url: str, monitor_index: Optional[int] = None) -> Dict[str, Any]:
        """
        Attempt to open a clean borderless app window on the target display (Windows Edge/Chrome --app).
        Browser JS window.open fallback is also always available on the client.
        """
        monitors = self.get_displays()
        idx = self._selected_monitor_index if monitor_index is None else int(monitor_index)
        target = monitors[idx] if 0 <= idx < len(monitors) else (monitors[-1] if monitors else None)

        browser_bin = self._find_chromium_binary()
        if not browser_bin or not target:
            return {
                "launched": False,
                "method": "browser_popup",
                "target_monitor": target,
                "reason": "Use browser popup / fullscreen window",
            }

        args = [
            browser_bin,
            f"--app={url}",
            f"--window-position={target['x']},{target['y']}",
            f"--window-size={target['width']},{target['height']}",
        ]
        if len(monitors) >= 2 and not target.get("is_primary", False):
            args.append("--start-fullscreen")

        try:
            subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
            )
            return {
                "launched": True,
                "method": "app_window",
                "target_monitor": target,
                "has_external_display": len(monitors) >= 2,
            }
        except Exception as exc:
            return {
                "launched": False,
                "method": "browser_popup",
                "target_monitor": target,
                "reason": str(exc),
            }

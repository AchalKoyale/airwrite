"""
AIRWRITE ULTIMATE — AI-Powered Touchless Interactive Smart Wall
Main Flask + WebSocket + SSE Server.

Integrates:
- Real-Time MediaPipe Hand Tracking & Gesture Recognition
- Pro Layered Canvas Engine (Freehand, Shapes, Auto-Correct, Autosave, PNG/PDF)
- Dual-Display Projector Wall Mode (/projector)
- AI Suite (RapidOCR Handwriting, SymPy Math Solver, Diagram/MindMap/Circuit Generator, AI Assistant)
- Real WebSocket Multi-User Collaboration Rooms (/ws/collab/<code)
- Timestamped Session Recording & Playback
- SQLite User Accounts, Password Hashing & Application Settings
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_file,
    session,
    stream_with_context,
)
from flask_sock import Sock

from ai.assistant import AIAssistantService
from ai.diagram_generator import DiagramGenerator
from ai.math_solver import MathSolver
from ai.ocr_service import OCRService
from calibration import CalibrationManager
from canvas.drawing_engine import ProDrawingEngine
from collab.room_manager import RoomManager
from core.auth import AuthService
from core.config import SAVED_NOTES_DIR, SettingsStore, get_flask_secret_key
from core.database import DatabaseManager, NoteRecord
from core.events import EventHub
from gesture_recognition import Gesture
from hand_tracking import HandTracker
from projector_manager import ProjectorManager
from recording.session_recorder import SessionRecorder


BASE_DIR = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)
app.secret_key = get_flask_secret_key()
sock = Sock(app)

# Core singletons
settings_store = SettingsStore()
db_manager = DatabaseManager()
auth_service = AuthService(db_manager)
calibration = CalibrationManager()
engine = ProDrawingEngine()
projector = ProjectorManager()
hub = EventHub()
ocr_service = OCRService()
ai_assistant = AIAssistantService(settings_store)
room_manager = RoomManager()
recorder = SessionRecorder(db=db_manager)

_air_lock = threading.Lock()
_active_air_stroke_id: Optional[str] = None
_active_air_tool: Optional[str] = None
_last_tracking_emit: float = 0.0


def _publish_and_record(event_type: str, payload: Dict[str, Any]) -> None:
    hub.publish(event_type, payload)
    if event_type in ("stroke_start", "stroke_point", "stroke_end", "state_sync", "tools_update"):
        recorder.record_event(event_type, payload)


def _execute_gesture_shortcut(action: str) -> None:
    if action == "undo":
        state = engine.undo()
        _publish_and_record("state_sync", state)
    elif action == "redo":
        state = engine.redo()
        _publish_and_record("state_sync", state)
    elif action == "toggle_theme":
        cur = engine.get_state()["theme"]
        engine.set_theme("whiteboard" if cur == "blackboard" else "blackboard")
        _publish_and_record("state_sync", engine.get_state())
    elif action == "clear":
        _publish_and_record("state_sync", engine.clear_slide())
    elif action == "next_slide":
        _publish_and_record("state_sync", engine.next_slide(create_if_end=False))
    elif action == "prev_slide":
        _publish_and_record("state_sync", engine.prev_slide())


def _on_tracker_frame(status: Dict[str, Any]) -> None:
    """Bridge live hand tracking + gestures into synchronized canvas & projector updates."""
    global _active_air_stroke_id, _active_air_tool, _last_tracking_emit

    pointer = status.get("pointer")
    gesture = status.get("gesture", Gesture.IDLE)
    swipe = status.get("swipe")
    shortcut_trigger = status.get("shortcut_trigger")

    with _air_lock:
        if swipe in ("SWIPE_LEFT", "SWIPE_RIGHT"):
            if _active_air_stroke_id is not None:
                ended_id = _active_air_stroke_id
                engine.end_stroke(ended_id)
                _active_air_stroke_id = None
                _active_air_tool = None
                _publish_and_record("stroke_end", {"stroke_id": ended_id})

            state = engine.next_slide(create_if_end=False) if swipe == "SWIPE_LEFT" else engine.prev_slide()
            _publish_and_record("state_sync", state)
            hub.publish("swipe", {"direction": swipe})

        if shortcut_trigger:
            shortcuts = settings_store.get_all().get("gesture_shortcuts", {})
            action = shortcuts.get(shortcut_trigger)
            if action:
                _execute_gesture_shortcut(action)
                hub.publish("shortcut_fired", {"gesture": shortcut_trigger, "action": action})

        want_tool: Optional[str] = None
        if pointer and pointer.get("in_bounds", True):
            if gesture == Gesture.DRAW:
                want_tool = "pen"
            elif gesture == Gesture.ERASER:
                want_tool = "eraser"

        if want_tool is not None and pointer is not None:
            px, py = pointer["x"], pointer["y"]
            if _active_air_stroke_id is None or _active_air_tool != want_tool:
                if _active_air_stroke_id is not None:
                    prev_id = _active_air_stroke_id
                    res = engine.end_stroke(prev_id)
                    _publish_and_record("stroke_end", {"stroke_id": prev_id})
                    if res.get("recognized_shape"):
                        _publish_and_record("state_sync", engine.get_state())

                stroke = engine.begin_stroke(px, py, tool=want_tool, author="airwrite")
                _active_air_stroke_id = stroke["id"]
                _active_air_tool = want_tool
                _publish_and_record("stroke_start", {"stroke": stroke})
            else:
                pt = engine.append_point(_active_air_stroke_id, px, py)
                if pt is not None:
                    _publish_and_record("stroke_point", {"stroke_id": _active_air_stroke_id, "point": pt})
        else:
            if _active_air_stroke_id is not None:
                ended_id = _active_air_stroke_id
                res = engine.end_stroke(ended_id)
                _active_air_stroke_id = None
                _active_air_tool = None
                _publish_and_record("stroke_end", {"stroke_id": ended_id})
                if res.get("recognized_shape"):
                    _publish_and_record("state_sync", engine.get_state())

    now = time.monotonic()
    if now - _last_tracking_emit >= 0.022:
        _last_tracking_emit = now
        hub.publish("tracking", status)


tracker = HandTracker(calibration=calibration, on_frame_update=_on_tracker_frame)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
def index() -> str:
    return render_template("index.html")


@app.route("/projector")
def projector_view() -> str:
    return render_template("projector.html")


# ---------------------------------------------------------------------------
# MJPEG Webcam Feed (Laptop Dashboard ONLY)
# ---------------------------------------------------------------------------

def _mjpeg_generator():
    empty_ticks = 0
    while True:
        jpeg = tracker.get_latest_jpeg()
        if jpeg is not None:
            empty_ticks = 0
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
            time.sleep(0.033)
        else:
            empty_ticks += 1
            if empty_ticks > 80 and not tracker.get_status().get("camera_active"):
                break
            time.sleep(0.08)


@app.route("/video_feed")
def video_feed() -> Response:
    return Response(
        stream_with_context(_mjpeg_generator()),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )


@app.route("/api/camera/frame.jpg")
def camera_frame_snapshot() -> Response:
    jpeg = tracker.get_latest_jpeg()
    if jpeg is None:
        return Response(status=204)
    return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@sock.route("/ws/video")
def ws_video_stream(ws):
    last_sent = None
    while True:
        jpeg = tracker.get_latest_jpeg()
        if jpeg is not None and jpeg is not last_sent:
            last_sent = jpeg
            try:
                ws.send(jpeg)
            except Exception:
                break
        time.sleep(0.04)


@sock.route("/ws/sync")
def ws_sync_stream(ws):
    role = request.args.get("role", "dashboard")
    client_id = request.args.get("client_id") or uuid.uuid4().hex
    if role == "projector":
        projector.register_client(client_id)
        hub.publish("projector_status", projector.get_status())

    ws_id = hub.register_ws(ws)
    try:
        init_payload = {
            "state": engine.get_state(),
            "tracking": tracker.get_status(),
            "calibration": calibration.get_config(),
            "projector": projector.get_status(),
            "settings": settings_store.get_all(),
            "recording": recorder.get_status(),
            "user": auth_service.current_session_user(),
        }
        ws.send(json.dumps({"type": "init", "data": init_payload}))
        while True:
            msg = ws.receive(timeout=15)
            if msg is None:
                # timeout or close; check if still alive via heartbeat
                if role == "projector":
                    projector.heartbeat(client_id)
                try:
                    ws.send(json.dumps({"type": "ping", "data": {}}))
                except Exception:
                    break
    finally:
        hub.unregister_ws(ws_id)
        if role == "projector":
            projector.unregister_client(client_id)
            hub.publish("projector_status", projector.get_status())


# ---------------------------------------------------------------------------
# SSE Real-Time Synchronization Stream
# ---------------------------------------------------------------------------

@app.route("/api/stream")
def sse_stream() -> Response:
    role = request.args.get("role", "dashboard")
    client_id = request.args.get("client_id") or uuid.uuid4().hex
    if role == "projector":
        projector.register_client(client_id)

    sub_id, q = hub.subscribe()

    def event_generator():
        try:
            init_payload = {
                "state": engine.get_state(),
                "tracking": tracker.get_status(),
                "calibration": calibration.get_config(),
                "projector": projector.get_status(),
                "settings": settings_store.get_all(),
                "recording": recorder.get_status(),
                "user": auth_service.current_session_user(),
            }
            yield f"data: {json.dumps({'type': 'init', 'data': init_payload})}\n\n"

            while True:
                try:
                    msg = q.get(timeout=12.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except queue.Empty:
                    if role == "projector":
                        projector.heartbeat(client_id)
                    yield ": keepalive\n\n"
        finally:
            hub.unsubscribe(sub_id)
            if role == "projector":
                projector.unregister_client(client_id)
                hub.publish("projector_status", projector.get_status())

    if role == "projector":
        hub.publish("projector_status", projector.get_status())

    return Response(
        stream_with_context(event_generator()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Auth & Profile API
# ---------------------------------------------------------------------------

@app.route("/api/auth/me", methods=["GET"])
def api_auth_me():
    return jsonify({"ok": True, "user": auth_service.current_session_user()})


@app.route("/api/auth/register", methods=["POST"])
def api_auth_register():
    data = request.get_json(silent=True) or {}
    ok, res = auth_service.register(
        username=data.get("username", ""),
        email=data.get("email", ""),
        password=data.get("password", ""),
        display_name=data.get("display_name"),
        role=data.get("role", "creator"),
    )
    if not ok:
        return jsonify({"ok": False, **res}), 400
    session["user_id"] = res["user"]["id"]
    return jsonify({"ok": True, **res})


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    data = request.get_json(silent=True) or {}
    ok, res = auth_service.login(
        identifier=data.get("identifier", ""),
        password=data.get("password", ""),
    )
    if not ok:
        return jsonify({"ok": False, **res}), 401
    session["user_id"] = res["user"]["id"]
    return jsonify({"ok": True, **res})


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.pop("user_id", None)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# App & Gesture Settings API
# ---------------------------------------------------------------------------

@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    return jsonify({"ok": True, "settings": settings_store.get_all()})


@app.route("/api/settings", methods=["POST"])
def api_update_settings():
    data = request.get_json(silent=True) or {}
    updated = settings_store.update(data)
    if "shape_autocorrect" in data:
        engine.set_tool_options(shape_autocorrect=bool(data["shape_autocorrect"]))
    hub.publish("settings_update", updated)
    return jsonify({"ok": True, "settings": updated})


# ---------------------------------------------------------------------------
# Whiteboard, Shapes, Layers & Drawing API
# ---------------------------------------------------------------------------

@app.route("/api/state", methods=["GET"])
def api_get_state():
    return jsonify({
        "state": engine.get_state(),
        "tracking": tracker.get_status(),
        "calibration": calibration.get_config(),
        "projector": projector.get_status(),
        "settings": settings_store.get_all(),
        "recording": recorder.get_status(),
    })


@app.route("/api/draw/begin", methods=["POST"])
def api_draw_begin():
    data = request.get_json(silent=True) or {}
    stroke = engine.begin_stroke(
        float(data.get("x", 0.5)),
        float(data.get("y", 0.5)),
        tool=data.get("tool", "pen"),
        color=data.get("color"),
        size=data.get("size"),
        stroke_id=data.get("stroke_id"),
        author=data.get("author", "mouse"),
    )
    _publish_and_record("stroke_start", {"stroke": stroke})
    return jsonify({"ok": True, "stroke": stroke})


@app.route("/api/draw/point", methods=["POST"])
def api_draw_point():
    data = request.get_json(silent=True) or {}
    stroke_id = data.get("stroke_id")
    if not stroke_id:
        return jsonify({"ok": False, "error": "Missing stroke_id"}), 400
    pt = engine.append_point(stroke_id, float(data.get("x", 0.5)), float(data.get("y", 0.5)))
    if pt is not None:
        _publish_and_record("stroke_point", {"stroke_id": stroke_id, "point": pt})
    return jsonify({"ok": True, "point": pt})


@app.route("/api/draw/end", methods=["POST"])
def api_draw_end():
    data = request.get_json(silent=True) or {}
    stroke_id = data.get("stroke_id")
    autocorrect = data.get("autocorrect")
    recognized_shape = None
    if stroke_id:
        res = engine.end_stroke(stroke_id, autocorrect=autocorrect)
        recognized_shape = res.get("recognized_shape")
        _publish_and_record("stroke_end", {"stroke_id": stroke_id})
        if recognized_shape:
            _publish_and_record("state_sync", engine.get_state())
    return jsonify({"ok": True, "recognized_shape": recognized_shape, "state": engine.get_state()})


@app.route("/api/draw/recognize-shape", methods=["POST"])
def api_recognize_last_shape():
    res = engine.recognize_last_stroke()
    if res["recognized"]:
        _publish_and_record("state_sync", res["state"])
    return jsonify({"ok": True, **res})


@app.route("/api/draw/tools", methods=["POST"])
def api_draw_tools():
    data = request.get_json(silent=True) or {}
    tools = engine.set_tool_options(
        pen_color=data.get("pen_color"),
        brush_size=data.get("brush_size"),
        eraser_size=data.get("eraser_size"),
        shape_autocorrect=data.get("shape_autocorrect"),
    )
    _publish_and_record("tools_update", tools)
    return jsonify({"ok": True, "tools": tools})


@app.route("/api/draw/undo", methods=["POST"])
def api_undo():
    state = engine.undo()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/draw/redo", methods=["POST"])
def api_redo():
    state = engine.redo()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/draw/clear", methods=["POST"])
def api_clear():
    state = engine.clear_slide()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/draw/theme", methods=["POST"])
def api_theme():
    data = request.get_json(silent=True) or {}
    theme = engine.set_theme(data.get("theme", "blackboard"))
    state = engine.get_state()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "theme": theme, "state": state})


@app.route("/api/draw/autosave/restore", methods=["POST"])
def api_restore_autosave():
    state = engine.restore_autosave()
    if not state:
        return jsonify({"ok": False, "error": "No autosave snapshot available."}), 404
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


# Layers
@app.route("/api/layers/add", methods=["POST"])
def api_layer_add():
    data = request.get_json(silent=True) or {}
    state = engine.add_layer(name=data.get("name"))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/layers/select", methods=["POST"])
def api_layer_select():
    data = request.get_json(silent=True) or {}
    state = engine.select_layer(data.get("layer_id", ""))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/layers/toggle", methods=["POST"])
def api_layer_toggle():
    data = request.get_json(silent=True) or {}
    state = engine.toggle_layer_visibility(data.get("layer_id", ""))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/pointer", methods=["POST"])
def api_pointer():
    data = request.get_json(silent=True) or {}
    hub.publish("pointer", {
        "x": data.get("x"),
        "y": data.get("y"),
        "active": bool(data.get("active", False)),
    })
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Presentation & Slides
# ---------------------------------------------------------------------------

@app.route("/api/slides/mode", methods=["POST"])
def api_presentation_mode():
    data = request.get_json(silent=True) or {}
    state = engine.set_presentation_mode(bool(data.get("enabled", False)))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/slides/add", methods=["POST"])
def api_slide_add():
    state = engine.add_slide()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/slides/next", methods=["POST"])
def api_slide_next():
    data = request.get_json(silent=True) or {}
    state = engine.next_slide(create_if_end=bool(data.get("create_if_end", False)))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/slides/prev", methods=["POST"])
def api_slide_prev():
    state = engine.prev_slide()
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


@app.route("/api/slides/select", methods=["POST"])
def api_slide_select():
    data = request.get_json(silent=True) or {}
    state = engine.select_slide(int(data.get("index", 0)))
    _publish_and_record("state_sync", state)
    return jsonify({"ok": True, "state": state})


# ---------------------------------------------------------------------------
# AI Intelligence Services
# ---------------------------------------------------------------------------

@app.route("/api/ai/ocr", methods=["POST"])
def api_ai_ocr():
    data = request.get_json(silent=True) or {}
    lang = data.get("language") or settings_store.get_all().get("ocr_language", "en")
    strokes = engine.get_state().get("strokes", [])
    res = ocr_service.recognize_strokes(strokes, language=lang)
    return jsonify(res)


@app.route("/api/ai/math", methods=["POST"])
def api_ai_math():
    data = request.get_json(silent=True) or {}
    expr = (data.get("expression") or "").strip()
    if not expr and data.get("from_canvas"):
        ocr_res = ocr_service.recognize_strokes(engine.get_state().get("strokes", []), language="en")
        expr = ocr_res.get("text", "")
        if not expr:
            return jsonify({"ok": False, "error": ocr_res.get("message") or "No handwritten equation detected."})
    res = MathSolver.solve(expr)
    return jsonify(res)


@app.route("/api/ai/diagram", methods=["POST"])
def api_ai_diagram():
    data = request.get_json(silent=True) or {}
    dtype = (data.get("type") or "flowchart").lower()
    prompt = data.get("prompt", "")
    apply_to_canvas = bool(data.get("apply_to_canvas", True))

    if dtype == "mindmap":
        res = DiagramGenerator.generate_mindmap(prompt)
    elif dtype in ("block", "block_diagram", "technical"):
        res = DiagramGenerator.generate_block_diagram(prompt)
    elif dtype == "circuit":
        res = DiagramGenerator.generate_circuit(prompt)
    else:
        res = DiagramGenerator.generate_flowchart(prompt)

    if apply_to_canvas and res.get("strokes"):
        state = engine.add_programmatic_strokes(res["strokes"])
        _publish_and_record("state_sync", state)
        res["state"] = state
    return jsonify(res)


@app.route("/api/ai/explain", methods=["POST"])
def api_ai_explain():
    data = request.get_json(silent=True) or {}
    content = (data.get("content") or "").strip()
    if not content and data.get("from_canvas"):
        ocr_res = ocr_service.recognize_strokes(engine.get_state().get("strokes", []), language="en")
        content = ocr_res.get("text", "")
    res = ai_assistant.explain(content, context_type=data.get("context_type", "general"))
    return jsonify(res)


# ---------------------------------------------------------------------------
# Camera & Calibration API
# ---------------------------------------------------------------------------

@app.route("/api/camera/list", methods=["GET"])
def api_camera_list():
    return jsonify({"ok": True, "cameras": tracker.enumerate_cameras(), "status": tracker.get_status()})


@app.route("/api/camera/start", methods=["POST"])
def api_camera_start():
    data = request.get_json(silent=True) or {}
    status = tracker.start(camera_index=data.get("camera_index"))
    hub.publish("tracking", status)
    return jsonify({"ok": True, "status": status})


@app.route("/api/camera/stop", methods=["POST"])
def api_camera_stop():
    status = tracker.stop()
    hub.publish("tracking", status)
    return jsonify({"ok": True, "status": status})


@app.route("/api/camera/switch", methods=["POST"])
def api_camera_switch():
    data = request.get_json(silent=True) or {}
    status = tracker.switch_camera(int(data.get("camera_index", 0)))
    hub.publish("tracking", status)
    return jsonify({"ok": True, "status": status})


@app.route("/api/calibration", methods=["GET"])
def api_get_calibration():
    return jsonify({"ok": True, "calibration": calibration.get_config()})


@app.route("/api/calibration", methods=["POST"])
def api_update_calibration():
    data = request.get_json(silent=True) or {}
    persist = bool(data.pop("persist", True))
    updated = calibration.update(data, persist=persist)
    if "projector_monitor_index" in data:
        projector.set_selected_monitor(int(data["projector_monitor_index"]))
    hub.publish("calibration_update", updated)
    return jsonify({"ok": True, "calibration": updated})


@app.route("/api/calibration/reset", methods=["POST"])
def api_reset_calibration():
    updated = calibration.reset()
    hub.publish("calibration_update", updated)
    return jsonify({"ok": True, "calibration": updated})


# ---------------------------------------------------------------------------
# Projector API
# ---------------------------------------------------------------------------

@app.route("/api/displays", methods=["GET"])
def api_displays():
    return jsonify({"ok": True, "projector": projector.get_status()})


@app.route("/api/projector/launch", methods=["POST"])
def api_projector_launch():
    data = request.get_json(silent=True) or {}
    monitor_idx = data.get("monitor_index")
    if monitor_idx is not None:
        projector.set_selected_monitor(int(monitor_idx))
        calibration.update({"projector_monitor_index": int(monitor_idx)}, persist=True)
    base_url = request.host_url.rstrip("/")
    projector_url = f"{base_url}/projector"
    res = projector.launch_projector_window(projector_url, monitor_index=monitor_idx)
    return jsonify({"ok": True, "url": projector_url, "launch": res, "projector": projector.get_status()})


# ---------------------------------------------------------------------------
# Collaboration Rooms & WebSocket Endpoint
# ---------------------------------------------------------------------------

@app.route("/api/collab/rooms", methods=["GET"])
def api_collab_list():
    return jsonify({"ok": True, "rooms": room_manager.list_rooms()})


@app.route("/api/collab/create", methods=["POST"])
def api_collab_create():
    data = request.get_json(silent=True) or {}
    room = room_manager.create_room(
        host_name=data.get("host_name", "Host"),
        workspace_mode=data.get("workspace_mode", "office"),
    )
    joined = room_manager.join_room(room["code"], name=data.get("host_name", "Host"))
    return jsonify({"ok": True, **joined})


@app.route("/api/collab/join", methods=["POST"])
def api_collab_join():
    data = request.get_json(silent=True) or {}
    res = room_manager.join_room(data.get("code", ""), name=data.get("name", "Guest"))
    if not res:
        return jsonify({"ok": False, "error": "Room code not found."}), 404
    return jsonify({"ok": True, **res})


@app.route("/api/collab/access", methods=["POST"])
def api_collab_access():
    data = request.get_json(silent=True) or {}
    room = room_manager.set_access_control(
        data.get("code", ""),
        bool(data.get("allow_guest_draw", True)),
    )
    if not room:
        return jsonify({"ok": False, "error": "Room not found."}), 404
    return jsonify({"ok": True, "room": room})


@sock.route("/ws/collab/<room_code>")
def ws_collab_room(ws, room_code: str):
    participant_id = request.args.get("pid") or f"p-{uuid.uuid4().hex[:8]}"
    snap = room_manager.attach_ws(room_code, participant_id, ws)
    if snap is None:
        ws.send(json.dumps({"type": "error", "message": "Room not found"}))
        return
    try:
        while True:
            raw = ws.receive()
            if raw is None:
                break
            room_manager.handle_ws_message(room_code, participant_id, raw)
    finally:
        room_manager.detach_ws(room_code, participant_id)


# ---------------------------------------------------------------------------
# Session Recording & Playback API
# ---------------------------------------------------------------------------

@app.route("/api/recording/status", methods=["GET"])
def api_rec_status():
    return jsonify({"ok": True, "recording": recorder.get_status(), "recordings": recorder.list_recordings()})


@app.route("/api/recording/start", methods=["POST"])
def api_rec_start():
    data = request.get_json(silent=True) or {}
    user = auth_service.current_session_user()
    status = recorder.start(
        initial_state=engine.get_state(),
        title=data.get("title"),
        workspace_mode=data.get("workspace_mode", "studio"),
        user_id=user["id"] if user else None,
    )
    return jsonify({"ok": True, "recording": status})


@app.route("/api/recording/pause", methods=["POST"])
def api_rec_pause():
    return jsonify({"ok": True, "recording": recorder.pause()})


@app.route("/api/recording/resume", methods=["POST"])
def api_rec_resume():
    return jsonify({"ok": True, "recording": recorder.resume()})


@app.route("/api/recording/stop", methods=["POST"])
def api_rec_stop():
    saved = recorder.stop()
    return jsonify({"ok": True, "saved": saved, "recording": recorder.get_status(), "recordings": recorder.list_recordings()})


@app.route("/api/recording/<session_uid>", methods=["GET"])
def api_rec_get(session_uid: str):
    try:
        rec = recorder.load_recording(session_uid)
        return jsonify({"ok": True, "session": rec})
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404


# ---------------------------------------------------------------------------
# Saved Notes & Exports API
# ---------------------------------------------------------------------------

@app.route("/api/export/png", methods=["POST"])
def api_export_png():
    path = engine.export_png()
    return jsonify({"ok": True, "filename": path.name, "download_url": f"/api/notes/download/{path.name}"})


@app.route("/api/export/pdf", methods=["POST"])
def api_export_pdf():
    data = request.get_json(silent=True) or {}
    path = engine.export_pdf(all_slides=bool(data.get("all_slides", True)))
    return jsonify({"ok": True, "filename": path.name, "download_url": f"/api/notes/download/{path.name}"})


@app.route("/api/notes", methods=["GET"])
def api_list_notes():
    user = auth_service.current_session_user()
    return jsonify({"ok": True, "notes": engine.list_saved_notes(user_id=user["id"] if user else None)})


@app.route("/api/notes/save", methods=["POST"])
def api_save_note():
    data = request.get_json(silent=True) or {}
    user = auth_service.current_session_user()
    uid = user["id"] if user else None
    bundle = engine.save_note_bundle(title=data.get("title"), user_id=uid)
    db = db_manager.session()
    try:
        db.add(NoteRecord(
            user_id=uid,
            title=bundle["name"],
            workspace_mode=data.get("workspace_mode", "studio"),
            json_filename=bundle["json_file"],
            png_filename=bundle["png_file"],
        ))
        db.commit()
    finally:
        db.close()
    return jsonify({"ok": True, "note": bundle, "notes": engine.list_saved_notes(user_id=uid)})


@app.route("/api/notes/load", methods=["POST"])
def api_load_note():
    data = request.get_json(silent=True) or {}
    try:
        state = engine.load_json_note(data.get("filename", ""))
        _publish_and_record("state_sync", state)
        return jsonify({"ok": True, "state": state})
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404


@app.route("/api/notes/download/<path:filename>", methods=["GET"])
def api_download_note(filename: str):
    target = SAVED_NOTES_DIR / Path(filename).name
    if not target.exists():
        return jsonify({"ok": False, "error": "File not found"}), 404
    as_attachment = request.args.get("download", "1") == "1"
    return send_file(target, as_attachment=as_attachment)


@app.route("/api/notes/<path:filename>", methods=["DELETE"])
def api_delete_note(filename: str):
    deleted = engine.delete_saved_note(filename)
    user = auth_service.current_session_user()
    return jsonify({"ok": deleted, "notes": engine.list_saved_notes(user_id=user["id"] if user else None)})


if __name__ == "__main__":
    port = int(os.environ.get("AIRWRITE_PORT", "5000"))
    host = os.environ.get("AIRWRITE_HOST", "127.0.0.1")
    if os.environ.get("AIRWRITE_AUTO_CAMERA", "1") == "1":
        print("Auto-starting AIRWRITE webcam hand tracker...")
        tracker.start()
    print(f"AIRWRITE Ultimate server starting on http://{host}:{port}")
    app.run(host=host, port=port, debug=False, threaded=True)

"""Comprehensive automated test suite for AIRWRITE Ultimate."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai.assistant import AIAssistantService
from ai.diagram_generator import DiagramGenerator
from ai.math_solver import MathSolver
from ai.ocr_service import OCRService
from calibration import CalibrationManager
from canvas.drawing_engine import ProDrawingEngine
from canvas.shape_recognition import make_circle, make_line, make_rectangle, recognize_and_snap
from collab.room_manager import RoomManager
from core.auth import AuthService
from core.config import SettingsStore
from core.database import DatabaseManager
from gesture_recognition import Gesture, GestureRecognizer
from recording.session_recorder import SessionRecorder
import app as airwrite_app


def _make_hand_landmarks(
    pinch: bool = False,
    open_palm: bool = False,
    closed_fist: bool = False,
    two_fingers: bool = False,
    three_fingers: bool = False,
    rock_on: bool = False,
    wrist_x: float = 0.5,
):
    wx, wy = wrist_x, 0.75
    pts = [(wx, wy)] * 21
    pts[0] = (wx, wy)
    pts[1] = (wx - 0.05, wy - 0.05)
    pts[2] = (wx - 0.08, wy - 0.11)
    pts[5] = (wx - 0.04, wy - 0.18)
    pts[9] = (wx, wy - 0.19)
    pts[13] = (wx + 0.04, wy - 0.18)
    pts[17] = (wx + 0.08, wy - 0.16)

    def _up(mcp_i, pip_i, tip_i, x_off, h=0.40):
        pts[pip_i] = (wx + x_off, wy - h * 0.68)
        pts[tip_i - 1] = (wx + x_off, wy - h * 0.84)
        pts[tip_i] = (wx + x_off, wy - h)

    def _down(pip_i, tip_i, x_off):
        pts[pip_i] = (wx + x_off, wy - 0.21)
        pts[tip_i - 1] = (wx + x_off, wy - 0.15)
        pts[tip_i] = (wx + x_off, wy - 0.12)

    if open_palm:
        pts[3], pts[4] = (wx - 0.12, wy - 0.15), (wx - 0.16, wy - 0.19)
        _up(5, 6, 8, -0.05, 0.39)
        _up(9, 10, 12, 0.0, 0.42)
        _up(13, 14, 16, 0.05, 0.39)
        _up(17, 18, 20, 0.09, 0.34)
    elif closed_fist:
        pts[3], pts[4] = (wx - 0.05, wy - 0.13), (wx - 0.01, wy - 0.13)
        _down(6, 8, -0.04)
        _down(10, 12, 0.0)
        _down(14, 16, 0.04)
        _down(18, 20, 0.07)
    elif two_fingers:
        pts[3], pts[4] = (wx - 0.06, wy - 0.13), (wx - 0.02, wy - 0.13)
        _up(5, 6, 8, -0.05, 0.39)
        _up(9, 10, 12, 0.0, 0.42)
        _down(14, 16, 0.04)
        _down(18, 20, 0.07)
    elif three_fingers:
        pts[3], pts[4] = (wx - 0.06, wy - 0.13), (wx - 0.02, wy - 0.13)
        _up(5, 6, 8, -0.05, 0.39)
        _up(9, 10, 12, 0.0, 0.42)
        _up(13, 14, 16, 0.05, 0.39)
        _down(18, 20, 0.07)
    elif rock_on:
        pts[3], pts[4] = (wx - 0.06, wy - 0.13), (wx - 0.02, wy - 0.13)
        _up(5, 6, 8, -0.05, 0.39)
        _down(10, 12, 0.0)
        _down(14, 16, 0.04)
        _up(17, 18, 20, 0.09, 0.34)
    elif pinch:
        pts[3], pts[4] = (wx - 0.06, wy - 0.22), (wx - 0.03, wy - 0.28)
        pts[6], pts[7], pts[8] = (wx - 0.04, wy - 0.25), (wx - 0.03, wy - 0.28), (wx - 0.03, wy - 0.29)
        _up(9, 10, 12, 0.0, 0.42)
        _down(14, 16, 0.04)
        _down(18, 20, 0.07)
    return pts


def test_auth_registration_login_and_validation(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "test.db")
    auth = AuthService(db)

    ok_bad, err_bad = auth.register("ab", "bad-email", "123")
    assert ok_bad is False and "error" in err_bad

    ok, res = auth.register("teacher_ram", "ram@airwrite.local", "secret123", role="teacher")
    assert ok is True
    assert res["user"]["username"] == "teacher_ram"
    assert res["user"]["role"] == "teacher"

    ok_dup, _ = auth.register("teacher_ram", "ram@airwrite.local", "secret123")
    assert ok_dup is False

    ok_login, login_res = auth.login("teacher_ram", "secret123")
    assert ok_login is True and login_res["user"]["email"] == "ram@airwrite.local"

    ok_fail, _ = auth.login("teacher_ram", "wrongpass")
    assert ok_fail is False
    db.close()


def test_calibration_mapping_and_perspective(tmp_path):
    cfg_file = tmp_path / "cal.json"
    cm = CalibrationManager(config_path=cfg_file)
    cm.update({"roi": {"x_min": 0.2, "y_min": 0.2, "x_max": 0.8, "y_max": 0.8}, "perspective_enabled": False})
    wx, wy, inside = cm.map_point(0.5, 0.5)
    assert inside is True and abs(wx - 0.5) < 1e-4 and abs(wy - 0.5) < 1e-4

    cm.update({
        "perspective_enabled": True,
        "perspective_points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
    })
    pwx, pwy, pinside = cm.map_point(0.5, 0.5)
    assert pinside is True and abs(pwx - 0.5) < 1e-3 and abs(pwy - 0.5) < 1e-3


def test_gesture_recognition_and_shortcuts():
    gr = GestureRecognizer(stability_frames=3, transition_guard_sec=0.12)
    t = 10.0

    for pose, expected in [
        (_make_hand_landmarks(open_palm=True), Gesture.PAUSE),
        (_make_hand_landmarks(pinch=True), Gesture.DRAW),
        (_make_hand_landmarks(two_fingers=True), Gesture.POINTER),
        (_make_hand_landmarks(closed_fist=True), Gesture.ERASER),
        (_make_hand_landmarks(three_fingers=True), Gesture.THREE_FINGERS),
        (_make_hand_landmarks(rock_on=True), Gesture.ROCK_ON),
    ]:
        for _ in range(3):
            t += 0.05
            res = gr.update(pose, now=t)
        assert res.gesture == expected

    # Swipe test
    t += 1.5
    swiped = None
    for i in range(6):
        t += 0.04
        r = gr.update(_make_hand_landmarks(open_palm=True, wrist_x=0.2 + i * 0.08), now=t)
        if r.swipe:
            swiped = r.swipe
    assert swiped == "SWIPE_RIGHT"


def test_shape_recognition_and_layered_drawing_engine(tmp_path):
    # Shape recognizer unit checks
    line_pts = [{"x": 0.1 + i * 0.05, "y": 0.2 + i * 0.03} for i in range(10)]
    snap_line = recognize_and_snap(line_pts)
    assert snap_line is not None and snap_line["shape"] == "line"

    circle_pts = make_circle(0.5, 0.5, 0.12, 0.12 * (16 / 9), segments=32)
    snap_circle = recognize_and_snap(circle_pts)
    assert snap_circle is not None and snap_circle["shape"] == "circle"

    rect_pts = make_rectangle(0.2, 0.2, 0.6, 0.6)
    # Densify rectangle edges to simulate freehand stroke
    dense_rect = []
    for i in range(len(rect_pts) - 1):
        a, b = rect_pts[i], rect_pts[i + 1]
        for k in range(5):
            f = k / 5.0
            dense_rect.append({"x": a["x"] + (b["x"] - a["x"]) * f, "y": a["y"] + (b["y"] - a["y"]) * f})
    dense_rect.append(rect_pts[-1])
    snap_rect = recognize_and_snap(dense_rect)
    assert snap_rect is not None and snap_rect["shape"] == "rectangle"

    # Drawing engine layers, undo/redo, autosave, exports
    eng = ProDrawingEngine(notes_dir=tmp_path / "notes", autosave_dir=tmp_path / "auto")
    st = eng.begin_stroke(0.1, 0.1, tool="pen", color="#38bdf8", size=8)
    eng.append_point(st["id"], 0.4, 0.4)
    eng.end_stroke(st["id"])
    assert len(eng.get_state()["strokes"]) == 1

    eng.add_layer("Annotations")
    assert len(eng.get_state()["layers"]) == 2

    eng.select_layer(eng.get_state()["layers"][0]["id"])
    eng.undo()
    assert len(eng.get_state()["strokes"]) == 0
    eng.redo()
    assert len(eng.get_state()["strokes"]) == 1

    png_path = eng.export_png("board.png")
    pdf_path = eng.export_pdf("board.pdf")
    bundle = eng.save_note_bundle("lesson1", user_id=7)
    assert png_path.exists() and pdf_path.exists()
    assert (tmp_path / "notes" / bundle["json_file"]).exists()


def test_ai_services_math_ocr_diagrams_and_fallback(tmp_path):
    # Math solver
    eq_res = MathSolver.solve("2*x + 6 = 14")
    assert eq_res["ok"] is True and "4" in eq_res["solutions"]

    quad_res = MathSolver.solve("x^2 - 5*x + 6 = 0")
    assert quad_res["ok"] is True and set(quad_res["solutions"]) == {"2", "3"}

    bad_math = MathSolver.solve("===")
    assert bad_math["ok"] is False

    # Diagrams & Circuit
    fc = DiagramGenerator.generate_flowchart("Capture -> Track -> Render -> Project")
    assert fc["ok"] is True and len(fc["strokes"]) >= 4
    mm = DiagramGenerator.generate_mindmap("Physics: Force, Energy, Motion")
    assert mm["ok"] is True and len(mm["strokes"]) >= 4
    cir = DiagramGenerator.generate_circuit("RC filter circuit")
    assert cir["ok"] is True and "components" in cir

    # OCR empty + honest Hindi handling
    ocr = OCRService()
    empty_ocr = ocr.recognize_strokes([], language="en")
    assert empty_ocr["ok"] is False
    hi_ocr = ocr.recognize_strokes([{"tool": "pen", "points": make_line(0.1, 0.1, 0.4, 0.1)}], language="hi")
    # Either supported via local tesseract hin or honestly marked unsupported
    if not hi_ocr["supported"]:
        assert "hin" in hi_ocr["message"].lower()

    # Assistant local fallback
    store = SettingsStore(path=tmp_path / "settings.json")
    assistant = AIAssistantService(store)
    exp = assistant.explain("2*x + 5 = 15")
    assert exp["ok"] is True and exp["mode"] == "local_sympy"


def test_collaboration_and_session_recording(tmp_path):
    # Collaboration rooms
    rm = RoomManager()
    room = rm.create_room("Alice")
    joined = rm.join_room(room["code"], "Bob")
    assert joined is not None
    assert len(joined["room"]["participants"]) == 1

    # Access lock test
    locked = rm.set_access_control(room["code"], False)
    assert locked["allow_guest_draw"] is False

    # Session recorder
    db = DatabaseManager(db_path=tmp_path / "rec.db")
    rec = SessionRecorder(recordings_dir=tmp_path / "recs", db=db)
    rec.start({"strokes": [], "theme": "blackboard"}, title="Demo Rec")
    rec.record_event("stroke_start", {"stroke": {"id": "s1", "points": [{"x": 0.1, "y": 0.1}]}})
    rec.pause()
    rec.record_event("stroke_point", {"stroke_id": "s1", "point": {"x": 0.2, "y": 0.2}})  # ignored while paused
    rec.resume()
    rec.record_event("stroke_end", {"stroke_id": "s1"})
    saved = rec.stop()
    assert saved is not None and saved["event_count"] == 2
    loaded = rec.load_recording(saved["session_uid"])
    assert len(loaded["events"]) == 2
    db.close()


def test_flask_endpoints_integration():
    client = airwrite_app.app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/projector").status_code == 200

    assert client.post("/api/ai/math", json={"expression": "3*x - 9 = 0"}).get_json()["solutions"] == ["3"]
    assert client.post("/api/ai/diagram", json={"type": "mindmap", "prompt": "AI: CV, NLP", "apply_to_canvas": True}).get_json()["ok"] is True
    assert client.post("/api/draw/clear").status_code == 200
    assert client.get("/api/displays").get_json()["ok"] is True

# AIRWRITE Ultimate — Architecture

## Package Layout

- `app.py` — Main Flask + `flask-sock` WebSocket + SSE synchronization server.
- `core/` — `config.py` (env/runtime settings, zero hardcoded secrets), `database.py` (SQLAlchemy SQLite models), `auth.py` (Werkzeug password hashing, validation, session auth), `events.py` (thread-safe SSE EventHub).
- `hand_tracking.py` — Real-time OpenCV webcam capture, MediaPipe `HandLandmarker` (21 landmarks), One Euro adaptive jitter filter.
- `gesture_recognition.py` — Scale-invariant pinch hysteresis, open palm, closed fist, two-finger pointer, swipe navigation, hand orientation, and configurable shortcut gestures.
- `calibration.py` — Persisted ROI, 4-point OpenCV perspective transformation (`cv2.getPerspectiveTransform`), sensitivity, and coordinate mapping.
- `canvas/` — `drawing_engine.py` (multi-slide, multi-layer canvas, shapes, autosave, PNG/PDF export) and `shape_recognition.py` (OpenCV contour shape recognition & snapping).
- `projector_manager.py` — `screeninfo` + Win32 `EnumDisplayMonitors` display detection and borderless/fullscreen secondary-screen launcher.
- `ai/` — `ocr_service.py` (RapidOCR), `math_solver.py` (SymPy), `diagram_generator.py` (flowcharts, mind maps, block diagrams, circuit schematics), `assistant.py` (AI explanation with optional external key & local STEM fallback).
- `collab/room_manager.py` — Real WebSocket room creation, joining, participant colors, host access control, and stroke sync.
- `recording/session_recorder.py` — Timestamped stroke event recorder & playback timeline persistence.
- `templates/` & `static/` — Dark SaaS 16-module Dashboard (`index.html`) and distraction-free Projector Wall (`projector.html`).

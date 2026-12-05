# AIRWRITE — AI-Powered Touchless Interactive Smart Wall

AIRWRITE is a touchless interactive smart wall system that tracks hand movements via webcam (MediaPipe HandLandmarker + OpenCV) and displays synchronized writing, diagrams, and math solutions simultaneously on a laptop dashboard and an external projector wall (`/projector`).

## Local Setup (Full Computer Vision + Projector Mode)

```bash
pip install -r requirements-local.txt
python app.py
```

Open:
- **Laptop Dashboard:** `http://127.0.0.1:5000/`
- **Projector Wall Mode:** `http://127.0.0.1:5000/projector` (drag or launch onto Windows Extended Display via `Win + P -> Extend`)

## Run Tests

```bash
pytest -v
```

## Vercel Deployment

`requirements.txt`, `vercel.json`, and `api/index.py` are configured for serverless Vercel deployment (with `/tmp/airwrite` writable paths). Note that server-side OpenCV webcam tracking and persistent WebSocket rooms require running locally (`python app.py`), while Vercel serves the web dashboard, mouse/touch whiteboard, BroadcastChannel same-browser `/projector` tab sync, SymPy Math Solver, AI Diagram/MindMap/Circuit Generator, and PNG/PDF exports.

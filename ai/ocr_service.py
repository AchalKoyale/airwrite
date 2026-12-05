"""
Handwriting & Canvas Text Recognition Service for AIRWRITE.

Uses RapidOCR (ONNX Runtime) on a high-contrast preprocessed canvas render.
Handles English cleanly and honestly reports when Devanagari/Hindi OCR
dependencies (Tesseract `hin` or Vision API) are not installed rather than
fabricating output.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np
from PIL import Image, ImageDraw


class OCRService:
    """Lazy-loaded RapidOCR engine with preprocessing for thin whiteboard strokes."""

    def __init__(self) -> None:
        self._rapid = None
        self._init_error: Optional[str] = None

    def _get_rapid(self):
        if self._rapid is None and self._init_error is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
                self._rapid = RapidOCR()
            except Exception as exc:
                self._init_error = str(exc)
        return self._rapid

    @staticmethod
    def _has_tesseract_hindi() -> bool:
        exe = shutil.which("tesseract")
        if not exe:
            return False
        try:
            out = subprocess.check_output([exe, "--list-langs"], text=True, stderr=subprocess.STDOUT, timeout=3)
            return "hin" in out.splitlines()
        except Exception:
            return False

    @staticmethod
    def preprocess_strokes_to_bgr(
        strokes: List[Dict[str, Any]],
        width: int = 1600,
        height: int = 900,
    ) -> Optional[np.ndarray]:
        """Render strokes as crisp black ink on white background, cropped around content."""
        if not strokes:
            return None

        img = Image.new("L", (width, height), 255)
        draw = ImageDraw.Draw(img)
        has_ink = False

        for s in strokes:
            pts = s.get("points", [])
            if not pts:
                continue
            tool = s.get("tool", "pen")
            fill = 255 if tool == "eraser" else 0
            if tool != "eraser":
                has_ink = True
            lw = max(8, int(s.get("size", 6)) + 4)
            px_pts = [(p["x"] * width, p["y"] * height) for p in pts]
            if len(px_pts) == 1:
                cx, cy = px_pts[0]
                r = lw / 2.0
                draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)
            else:
                draw.line(px_pts, fill=fill, width=lw)
                r = lw / 2.0
                for cx, cy in px_pts:
                    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)

        if not has_ink:
            return None

        arr = np.array(img)
        ys, xs = np.where(arr < 200)
        if len(xs) == 0 or len(ys) == 0:
            return None

        pad = 48
        x1 = max(0, int(xs.min()) - pad)
        y1 = max(0, int(ys.min()) - pad)
        x2 = min(width, int(xs.max()) + pad)
        y2 = min(height, int(ys.max()) + pad)
        cropped = arr[y1:y2, x1:x2]

        # Slight morphological erosion (thickens black ink slightly for cleaner OCR)
        if cv2 is not None:
            kernel = np.ones((2, 2), np.uint8)
            cropped = cv2.erode(cropped, kernel, iterations=1)
            return cv2.cvtColor(cropped, cv2.COLOR_GRAY2BGR)
        return np.stack([cropped, cropped, cropped], axis=-1)

    def recognize_strokes(
        self,
        strokes: List[Dict[str, Any]],
        language: str = "en",
    ) -> Dict[str, Any]:
        lang = (language or "en").lower()
        bgr = self.preprocess_strokes_to_bgr(strokes)
        if bgr is None:
            return {
                "ok": False,
                "supported": True,
                "language": lang,
                "text": "",
                "lines": [],
                "message": "Canvas has no handwriting strokes to recognize.",
            }

        if lang == "hi":
            if self._has_tesseract_hindi():
                return self._run_tesseract_hindi(bgr)
            return {
                "ok": False,
                "supported": False,
                "language": "hi",
                "text": "",
                "lines": [],
                "message": (
                    "Hindi (Devanagari) handwriting OCR requires Tesseract OCR with the 'hin' language pack "
                    "installed on this machine (or an external Vision API key). Bundled RapidOCR supports English/Latin only."
                ),
            }

        engine = self._get_rapid()
        if engine is None:
            return {
                "ok": False,
                "supported": False,
                "language": lang,
                "text": "",
                "lines": [],
                "message": f"OCR engine unavailable: {self._init_error or 'rapidocr_onnxruntime not initialized'}",
            }

        result, _ = engine(bgr)
        if not result:
            return {
                "ok": True,
                "supported": True,
                "language": lang,
                "text": "",
                "lines": [],
                "message": "No clear text recognized in the current strokes. Try writing larger with spacing between characters.",
            }

        lines = []
        for item in result:
            # item = [box, text, confidence]
            text = str(item[1]).strip()
            conf = float(item[2]) if len(item) > 2 else 0.0
            if text:
                lines.append({"text": text, "confidence": round(conf, 3)})

        combined = " ".join(l["text"] for l in lines).strip()
        return {
            "ok": True,
            "supported": True,
            "language": lang,
            "text": combined,
            "lines": lines,
            "engine": "RapidOCR (ONNX)",
        }

    @staticmethod
    def _run_tesseract_hindi(bgr: np.ndarray) -> Dict[str, Any]:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            cv2.imwrite(str(tmp_path), bgr)
            text = subprocess.check_output(
                ["tesseract", str(tmp_path), "stdout", "-l", "hin+eng"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=8,
            ).strip()
            return {
                "ok": True,
                "supported": True,
                "language": "hi",
                "text": text,
                "lines": [{"text": line, "confidence": 0.8} for line in text.splitlines() if line.strip()],
                "engine": "Tesseract (hin+eng)",
            }
        except Exception as exc:
            return {
                "ok": False,
                "supported": False,
                "language": "hi",
                "text": "",
                "lines": [],
                "message": f"Hindi OCR failed: {exc}",
            }
        finally:
            tmp_path.unlink(missing_ok=True)

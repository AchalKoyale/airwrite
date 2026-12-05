"""
Canonical Drawing Engine for AIRWRITE.

Maintains synchronized whiteboard state across Laptop and Projector displays:
- Multi-slide / Presentation mode support
- Pen and Eraser strokes in normalized [0..1] coordinates (resolution-independent)
- Undo / Redo stacks per slide
- Blackboard and Whiteboard themes
- PNG and multi-page PDF export using Pillow and ReportLab
- Saved notes persistence (JSON + PNG + PDF in saved_notes/)
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdf_canvas


BASE_DIR = Path(__file__).resolve().parent
SAVED_NOTES_DIR = BASE_DIR / "saved_notes"
SAVED_NOTES_DIR.mkdir(parents=True, exist_ok=True)

THEMES = {
    "blackboard": {
        "bg_hex": "#0b1120",
        "bg_rgb": (11, 17, 32, 255),
        "default_pen": "#38bdf8",
    },
    "whiteboard": {
        "bg_hex": "#f8fafc",
        "bg_rgb": (248, 250, 252, 255),
        "default_pen": "#0f172a",
    },
}


def _hex_to_rgba(hex_color: str) -> Tuple[int, int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (56, 189, 248, 255)
    r = int(cleaned[0:2], 16)
    g = int(cleaned[2:4], 16)
    b = int(cleaned[4:6], 16)
    return (r, g, b, 255)


class DrawingEngine:
    """Thread-safe canonical canvas & slide manager."""

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        notes_dir: Path = SAVED_NOTES_DIR,
    ) -> None:
        self._lock = threading.RLock()
        self._width = width
        self._height = height
        self._notes_dir = Path(notes_dir)
        self._notes_dir.mkdir(parents=True, exist_ok=True)

        self._theme: str = "blackboard"
        self._presentation_mode: bool = False
        self._slides: List[Dict[str, Any]] = [self._new_slide(1)]
        self._current_slide: int = 0
        self._active_strokes: Dict[str, Dict[str, Any]] = {}

        # Tool defaults
        self._pen_color: str = "#38bdf8"
        self._brush_size: int = 6
        self._eraser_size: int = 34

    @staticmethod
    def _new_slide(index: int) -> Dict[str, Any]:
        return {
            "id": f"slide-{uuid.uuid4().hex[:8]}",
            "title": f"Page {index}",
            "strokes": [],
            "redo_stack": [],
        }

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._slides[self._current_slide]
            return {
                "width": self._width,
                "height": self._height,
                "theme": self._theme,
                "presentation_mode": self._presentation_mode,
                "current_slide": self._current_slide,
                "total_slides": len(self._slides),
                "slides_meta": [
                    {"id": s["id"], "title": s["title"], "stroke_count": len(s["strokes"])}
                    for s in self._slides
                ],
                "strokes": list(slide["strokes"]),
                "can_undo": len(slide["strokes"]) > 0,
                "can_redo": len(slide["redo_stack"]) > 0,
                "pen_color": self._pen_color,
                "brush_size": self._brush_size,
                "eraser_size": self._eraser_size,
            }

    def set_tool_options(
        self,
        pen_color: Optional[str] = None,
        brush_size: Optional[int] = None,
        eraser_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if pen_color:
                self._pen_color = pen_color
            if brush_size is not None:
                self._brush_size = max(1, min(64, int(brush_size)))
            if eraser_size is not None:
                self._eraser_size = max(6, min(120, int(eraser_size)))
            return {
                "pen_color": self._pen_color,
                "brush_size": self._brush_size,
                "eraser_size": self._eraser_size,
            }

    def set_theme(self, theme: str) -> str:
        with self._lock:
            if theme in THEMES:
                self._theme = theme
            return self._theme

    def set_presentation_mode(self, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            self._presentation_mode = bool(enabled)
            return self.get_state()

    def begin_stroke(
        self,
        x: float,
        y: float,
        tool: str = "pen",
        color: Optional[str] = None,
        size: Optional[int] = None,
        stroke_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            sid = stroke_id or f"st-{uuid.uuid4().hex[:10]}"
            use_tool = "eraser" if tool == "eraser" else "pen"
            stroke = {
                "id": sid,
                "tool": use_tool,
                "color": color or self._pen_color,
                "size": int(size if size is not None else (self._eraser_size if use_tool == "eraser" else self._brush_size)),
                "points": [{"x": round(float(x), 5), "y": round(float(y), 5)}],
                "timestamp": time.time(),
            }
            self._active_strokes[sid] = stroke
            slide = self._slides[self._current_slide]
            slide["strokes"].append(stroke)
            slide["redo_stack"].clear()
            return stroke

    def append_point(self, stroke_id: str, x: float, y: float) -> Optional[Dict[str, float]]:
        with self._lock:
            stroke = self._active_strokes.get(stroke_id)
            if not stroke:
                return None
            pts = stroke["points"]
            nx = round(float(x), 5)
            ny = round(float(y), 5)
            if pts:
                last = pts[-1]
                # Skip sub-pixel duplicate points
                if abs(last["x"] - nx) < 0.0005 and abs(last["y"] - ny) < 0.0005:
                    return None
            pt = {"x": nx, "y": ny}
            pts.append(pt)
            return pt

    def end_stroke(self, stroke_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._active_strokes.pop(stroke_id, None)

    def undo(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._slides[self._current_slide]
            if slide["strokes"]:
                popped = slide["strokes"].pop()
                self._active_strokes.pop(popped["id"], None)
                slide["redo_stack"].append(popped)
            return self.get_state()

    def redo(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._slides[self._current_slide]
            if slide["redo_stack"]:
                restored = slide["redo_stack"].pop()
                slide["strokes"].append(restored)
            return self.get_state()

    def clear_slide(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._slides[self._current_slide]
            slide["strokes"].clear()
            slide["redo_stack"].clear()
            self._active_strokes.clear()
            return self.get_state()

    def add_slide(self) -> Dict[str, Any]:
        with self._lock:
            new_idx = len(self._slides) + 1
            self._slides.append(self._new_slide(new_idx))
            self._current_slide = len(self._slides) - 1
            self._active_strokes.clear()
            return self.get_state()

    def select_slide(self, index: int) -> Dict[str, Any]:
        with self._lock:
            if 0 <= index < len(self._slides):
                self._current_slide = index
                self._active_strokes.clear()
            return self.get_state()

    def next_slide(self, create_if_end: bool = True) -> Dict[str, Any]:
        with self._lock:
            if self._current_slide + 1 < len(self._slides):
                self._current_slide += 1
            elif create_if_end:
                self._slides.append(self._new_slide(len(self._slides) + 1))
                self._current_slide = len(self._slides) - 1
            self._active_strokes.clear()
            return self.get_state()

    def prev_slide(self) -> Dict[str, Any]:
        with self._lock:
            if self._current_slide > 0:
                self._current_slide -= 1
                self._active_strokes.clear()
            return self.get_state()

    def _render_slide_image(self, slide: Dict[str, Any], theme: Optional[str] = None) -> Image.Image:
        """Render a single slide at full resolution (1920x1080) using Pillow with transparent ink compositing."""
        use_theme = theme or self._theme
        theme_info = THEMES.get(use_theme, THEMES["blackboard"])
        bg = Image.new("RGBA", (self._width, self._height), theme_info["bg_rgb"])
        ink = Image.new("RGBA", (self._width, self._height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(ink, "RGBA")

        for stroke in slide["strokes"]:
            pts = stroke.get("points", [])
            if not pts:
                continue
            tool = stroke.get("tool", "pen")
            size = max(1, int(stroke.get("size", 6)))
            rgba = (0, 0, 0, 0) if tool == "eraser" else _hex_to_rgba(stroke.get("color", "#38bdf8"))

            px_pts = [(p["x"] * self._width, p["y"] * self._height) for p in pts]
            if len(px_pts) == 1:
                cx, cy = px_pts[0]
                r = size / 2.0
                draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba)
            else:
                draw.line(px_pts, fill=rgba, width=size, joint="curve")
                # Round caps at vertices for smooth anti-aliased strokes
                r = size / 2.0
                for cx, cy in px_pts:
                    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba)

        return Image.alpha_composite(bg, ink).convert("RGB")

    def export_png(self, filename: Optional[str] = None) -> Path:
        with self._lock:
            slide = self._slides[self._current_slide]
            theme = self._theme
            img = self._render_slide_image(slide, theme)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename or f"airwrite_note_{stamp}.png"
        if not safe_name.lower().endswith(".png"):
            safe_name += ".png"
        out_path = self._notes_dir / Path(safe_name).name
        img.save(out_path, format="PNG")
        return out_path

    def export_pdf(self, filename: Optional[str] = None, all_slides: bool = True) -> Path:
        with self._lock:
            slides_to_export = list(self._slides) if all_slides else [self._slides[self._current_slide]]
            theme = self._theme
            images = [self._render_slide_image(s, theme) for s in slides_to_export]

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename or f"airwrite_notes_{stamp}.pdf"
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
        out_path = self._notes_dir / Path(safe_name).name

        page_size = (self._width * 0.5, self._height * 0.5)  # 960 x 540 pt (16:9)
        c = pdf_canvas.Canvas(str(out_path), pagesize=page_size)
        for img in images:
            c.drawImage(ImageReader(img), 0, 0, width=page_size[0], height=page_size[1])
            c.showPage()
        c.save()
        return out_path

    def save_note_bundle(self, title: Optional[str] = None) -> Dict[str, Any]:
        """Save editable JSON + PNG preview into saved_notes/."""
        with self._lock:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            base_name = (title or f"note_{stamp}").strip().replace(" ", "_")
            base_name = "".join(ch for ch in base_name if ch.isalnum() or ch in ("_", "-")) or f"note_{stamp}"

            json_path = self._notes_dir / f"{base_name}.json"
            png_path = self._notes_dir / f"{base_name}.png"

            payload = {
                "title": title or base_name,
                "saved_at": datetime.now().isoformat(),
                "theme": self._theme,
                "slides": self._slides,
                "current_slide": self._current_slide,
            }
            json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            img = self._render_slide_image(self._slides[self._current_slide], self._theme)
            img.save(png_path, format="PNG")

            return {
                "name": base_name,
                "json_file": json_path.name,
                "png_file": png_path.name,
                "saved_at": payload["saved_at"],
            }

    def list_saved_notes(self) -> List[Dict[str, Any]]:
        notes: List[Dict[str, Any]] = []
        for path in sorted(self._notes_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.suffix.lower() in (".png", ".pdf", ".json"):
                stat = path.stat()
                notes.append({
                    "filename": path.name,
                    "type": path.suffix.lower().lstrip("."),
                    "size_bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                })
        return notes

    def load_json_note(self, filename: str) -> Dict[str, Any]:
        target = self._notes_dir / Path(filename).name
        if not target.exists() or target.suffix.lower() != ".json":
            raise FileNotFoundError(f"Saved note not found: {filename}")
        data = json.loads(target.read_text(encoding="utf-8"))
        with self._lock:
            self._theme = data.get("theme", self._theme)
            slides = data.get("slides")
            if isinstance(slides, list) and slides:
                self._slides = slides
                self._current_slide = min(
                    max(0, int(data.get("current_slide", 0))),
                    len(self._slides) - 1,
                )
                self._active_strokes.clear()
            return self.get_state()

    def delete_saved_note(self, filename: str) -> bool:
        target = self._notes_dir / Path(filename).name
        if target.exists() and target.is_file():
            target.unlink()
            return True
        return False

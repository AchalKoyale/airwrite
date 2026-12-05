"""
Pro Layered Drawing Engine for AIRWRITE Ultimate.

Supports:
- Multi-slide / Presentation mode
- Multiple named layers per slide (visibility toggle, layer switching)
- Tools: pen, highlighter, eraser, line, rectangle, circle, arrow
- Optional automatic rough-shape recognition & snapping
- Undo / Redo per slide
- Autosave + User-scoped saved notes + PNG & PDF export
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

from canvas.shape_recognition import (
    make_arrow,
    make_circle,
    make_line,
    make_rectangle,
    recognize_and_snap,
)
from core.config import AUTOSAVE_DIR, SAVED_NOTES_DIR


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


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (56, 189, 248, alpha)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16), alpha)


class ProDrawingEngine:
    """Thread-safe canonical canvas engine with layers, shapes, autosave, and exports."""

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        notes_dir: Path = SAVED_NOTES_DIR,
        autosave_dir: Path = AUTOSAVE_DIR,
    ) -> None:
        self._lock = threading.RLock()
        self._width = width
        self._height = height
        self._notes_dir = Path(notes_dir)
        self._autosave_dir = Path(autosave_dir)
        self._notes_dir.mkdir(parents=True, exist_ok=True)
        self._autosave_dir.mkdir(parents=True, exist_ok=True)

        self._theme: str = "blackboard"
        self._presentation_mode: bool = False
        self._slides: List[Dict[str, Any]] = [self._new_slide(1)]
        self._current_slide: int = 0
        self._active_strokes: Dict[str, Dict[str, Any]] = {}

        # Tool defaults
        self._pen_color: str = "#38bdf8"
        self._brush_size: int = 6
        self._eraser_size: int = 34
        self._shape_autocorrect: bool = False
        self._last_autosave_ts: float = 0.0

    @staticmethod
    def _new_layer(name: str = "Main Ink") -> Dict[str, Any]:
        return {
            "id": f"layer-{uuid.uuid4().hex[:6]}",
            "name": name,
            "visible": True,
            "strokes": [],
        }

    @classmethod
    def _new_slide(cls, index: int) -> Dict[str, Any]:
        base_layer = cls._new_layer("Layer 1")
        return {
            "id": f"slide-{uuid.uuid4().hex[:8]}",
            "title": f"Page {index}",
            "layers": [base_layer],
            "active_layer_id": base_layer["id"],
            "redo_stack": [],
        }

    def _current_slide_obj(self) -> Dict[str, Any]:
        return self._slides[self._current_slide]

    def _active_layer(self, slide: Dict[str, Any]) -> Dict[str, Any]:
        lid = slide.get("active_layer_id")
        for layer in slide["layers"]:
            if layer["id"] == lid:
                return layer
        slide["active_layer_id"] = slide["layers"][0]["id"]
        return slide["layers"][0]

    def _visible_strokes(self, slide: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for layer in slide["layers"]:
            if layer.get("visible", True):
                out.extend(layer["strokes"])
        return out

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            visible_strokes = self._visible_strokes(slide)
            active_layer = self._active_layer(slide)
            return {
                "width": self._width,
                "height": self._height,
                "theme": self._theme,
                "presentation_mode": self._presentation_mode,
                "current_slide": self._current_slide,
                "total_slides": len(self._slides),
                "slides_meta": [
                    {
                        "id": s["id"],
                        "title": s["title"],
                        "stroke_count": sum(len(l["strokes"]) for l in s["layers"]),
                    }
                    for s in self._slides
                ],
                "layers": [
                    {
                        "id": l["id"],
                        "name": l["name"],
                        "visible": l["visible"],
                        "stroke_count": len(l["strokes"]),
                    }
                    for l in slide["layers"]
                ],
                "active_layer_id": active_layer["id"],
                "strokes": visible_strokes,
                "can_undo": len(active_layer["strokes"]) > 0,
                "can_redo": len(slide["redo_stack"]) > 0,
                "pen_color": self._pen_color,
                "brush_size": self._brush_size,
                "eraser_size": self._eraser_size,
                "shape_autocorrect": self._shape_autocorrect,
            }

    def set_tool_options(
        self,
        pen_color: Optional[str] = None,
        brush_size: Optional[int] = None,
        eraser_size: Optional[int] = None,
        shape_autocorrect: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if pen_color:
                self._pen_color = pen_color
            if brush_size is not None:
                self._brush_size = max(1, min(64, int(brush_size)))
            if eraser_size is not None:
                self._eraser_size = max(6, min(120, int(eraser_size)))
            if shape_autocorrect is not None:
                self._shape_autocorrect = bool(shape_autocorrect)
            return {
                "pen_color": self._pen_color,
                "brush_size": self._brush_size,
                "eraser_size": self._eraser_size,
                "shape_autocorrect": self._shape_autocorrect,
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

    # -----------------------------------------------------------------------
    # Layers Management
    # -----------------------------------------------------------------------

    def add_layer(self, name: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            layer = self._new_layer(name or f"Layer {len(slide['layers']) + 1}")
            slide["layers"].append(layer)
            slide["active_layer_id"] = layer["id"]
            return self.get_state()

    def select_layer(self, layer_id: str) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            if any(l["id"] == layer_id for l in slide["layers"]):
                slide["active_layer_id"] = layer_id
            return self.get_state()

    def toggle_layer_visibility(self, layer_id: str) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            for l in slide["layers"]:
                if l["id"] == layer_id:
                    l["visible"] = not l["visible"]
                    break
            return self.get_state()

    # -----------------------------------------------------------------------
    # Strokes & Shapes
    # -----------------------------------------------------------------------

    def begin_stroke(
        self,
        x: float,
        y: float,
        tool: str = "pen",
        color: Optional[str] = None,
        size: Optional[int] = None,
        stroke_id: Optional[str] = None,
        author: str = "local",
    ) -> Dict[str, Any]:
        with self._lock:
            sid = stroke_id or f"st-{uuid.uuid4().hex[:10]}"
            use_tool = tool if tool in ("pen", "highlighter", "eraser", "line", "rectangle", "circle", "arrow") else "pen"
            default_sz = self._eraser_size if use_tool == "eraser" else (self._brush_size * 2 if use_tool == "highlighter" else self._brush_size)
            stroke = {
                "id": sid,
                "tool": use_tool,
                "color": color or self._pen_color,
                "size": int(size if size is not None else default_sz),
                "alpha": 0.35 if use_tool == "highlighter" else 1.0,
                "points": [{"x": round(float(x), 5), "y": round(float(y), 5)}],
                "author": author,
                "timestamp": time.time(),
            }
            slide = self._current_slide_obj()
            layer = self._active_layer(slide)
            self._active_strokes[sid] = stroke
            layer["strokes"].append(stroke)
            slide["redo_stack"].clear()
            return stroke

    def append_point(self, stroke_id: str, x: float, y: float) -> Optional[Dict[str, float]]:
        with self._lock:
            stroke = self._active_strokes.get(stroke_id)
            if not stroke:
                return None
            nx = round(float(x), 5)
            ny = round(float(y), 5)
            pts = stroke["points"]
            tool = stroke.get("tool", "pen")

            # For geometric drag tools, preview geometry between start point & current point
            if tool in ("line", "rectangle", "circle", "arrow"):
                x0, y0 = pts[0]["x"], pts[0]["y"]
                if tool == "line":
                    stroke["points"] = make_line(x0, y0, nx, ny)
                elif tool == "rectangle":
                    stroke["points"] = make_rectangle(x0, y0, nx, ny)
                elif tool == "circle":
                    cx = (x0 + nx) * 0.5
                    cy = (y0 + ny) * 0.5
                    rx = abs(nx - x0) * 0.5
                    ry = abs(ny - y0) * 0.5
                    stroke["points"] = make_circle(cx, cy, rx, ry)
                elif tool == "arrow":
                    stroke["points"] = make_arrow(x0, y0, nx, ny)
                return {"x": nx, "y": ny, "replace_points": stroke["points"]}

            if pts:
                last = pts[-1]
                if abs(last["x"] - nx) < 0.0005 and abs(last["y"] - ny) < 0.0005:
                    return None
            pt = {"x": nx, "y": ny}
            pts.append(pt)
            return pt

    def end_stroke(self, stroke_id: str, autocorrect: Optional[bool] = None) -> Dict[str, Any]:
        with self._lock:
            stroke = self._active_strokes.pop(stroke_id, None)
            recognized_shape: Optional[str] = None
            use_auto = self._shape_autocorrect if autocorrect is None else bool(autocorrect)
            if stroke and use_auto and stroke.get("tool") == "pen":
                snapped = recognize_and_snap(stroke["points"])
                if snapped is not None:
                    stroke["points"] = snapped["points"]
                    recognized_shape = str(snapped["shape"])
            self._maybe_autosave()
            return {"stroke": stroke, "recognized_shape": recognized_shape}

    def add_programmatic_strokes(self, strokes: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Insert AI-generated diagrams/mindmaps/shapes onto active layer."""
        with self._lock:
            slide = self._current_slide_obj()
            layer = self._active_layer(slide)
            for s in strokes:
                stroke_copy = {
                    "id": s.get("id") or f"ai-{uuid.uuid4().hex[:8]}",
                    "tool": s.get("tool", "pen"),
                    "color": s.get("color", self._pen_color),
                    "size": int(s.get("size", 4)),
                    "alpha": float(s.get("alpha", 1.0)),
                    "points": s.get("points", []),
                    "label": s.get("label"),
                    "label_pos": s.get("label_pos"),
                    "author": "ai",
                    "timestamp": time.time(),
                }
                layer["strokes"].append(stroke_copy)
            slide["redo_stack"].clear()
            self._maybe_autosave(force=True)
            return self.get_state()

    def recognize_last_stroke(self) -> Dict[str, Any]:
        """Explicitly recognize & auto-correct the most recent freehand stroke."""
        with self._lock:
            slide = self._current_slide_obj()
            layer = self._active_layer(slide)
            if not layer["strokes"]:
                return {"recognized": False, "shape": None, "state": self.get_state()}
            last = layer["strokes"][-1]
            snapped = recognize_and_snap(last.get("points", []))
            if snapped is None:
                return {"recognized": False, "shape": None, "state": self.get_state()}
            last["points"] = snapped["points"]
            return {"recognized": True, "shape": snapped["shape"], "state": self.get_state()}

    # -----------------------------------------------------------------------
    # Undo / Redo / Clear / Slides
    # -----------------------------------------------------------------------

    def undo(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            layer = self._active_layer(slide)
            if layer["strokes"]:
                popped = layer["strokes"].pop()
                self._active_strokes.pop(popped["id"], None)
                slide["redo_stack"].append((layer["id"], popped))
            return self.get_state()

    def redo(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            if slide["redo_stack"]:
                layer_id, restored = slide["redo_stack"].pop()
                target = next((l for l in slide["layers"] if l["id"] == layer_id), self._active_layer(slide))
                target["strokes"].append(restored)
            return self.get_state()

    def clear_slide(self) -> Dict[str, Any]:
        with self._lock:
            slide = self._current_slide_obj()
            for l in slide["layers"]:
                l["strokes"].clear()
            slide["redo_stack"].clear()
            self._active_strokes.clear()
            self._maybe_autosave(force=True)
            return self.get_state()

    def add_slide(self) -> Dict[str, Any]:
        with self._lock:
            self._slides.append(self._new_slide(len(self._slides) + 1))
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

    # -----------------------------------------------------------------------
    # Rendering & Exports (PNG, PDF, Autosave, Notes)
    # -----------------------------------------------------------------------

    def render_slide_image(
        self,
        slide: Optional[Dict[str, Any]] = None,
        theme: Optional[str] = None,
        transparent_ink_only: bool = False,
    ) -> Image.Image:
        use_slide = slide or self._current_slide_obj()
        use_theme = theme or self._theme
        theme_info = THEMES.get(use_theme, THEMES["blackboard"])

        ink = Image.new("RGBA", (self._width, self._height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(ink, "RGBA")

        for layer in use_slide["layers"]:
            if not layer.get("visible", True):
                continue
            for stroke in layer["strokes"]:
                pts = stroke.get("points", [])
                if not pts:
                    continue
                tool = stroke.get("tool", "pen")
                size = max(1, int(stroke.get("size", 6)))
                alpha_f = float(stroke.get("alpha", 1.0))
                alpha_i = max(20, min(255, int(alpha_f * 255)))
                rgba = (0, 0, 0, 0) if tool == "eraser" else _hex_to_rgba(stroke.get("color", "#38bdf8"), alpha=alpha_i)

                px_pts = [(p["x"] * self._width, p["y"] * self._height) for p in pts]
                if len(px_pts) == 1:
                    cx, cy = px_pts[0]
                    r = size / 2.0
                    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba)
                else:
                    draw.line(px_pts, fill=rgba, width=size, joint="curve")
                    r = size / 2.0
                    for cx, cy in px_pts:
                        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba)

                if stroke.get("label") and stroke.get("label_pos"):
                    lx = stroke["label_pos"]["x"] * self._width
                    ly = stroke["label_pos"]["y"] * self._height
                    text_col = (248, 250, 252, 255) if use_theme == "blackboard" else (15, 23, 42, 255)
                    draw.text((lx, ly), str(stroke["label"]), fill=text_col)

        if transparent_ink_only:
            return ink
        bg = Image.new("RGBA", (self._width, self._height), theme_info["bg_rgb"])
        return Image.alpha_composite(bg, ink).convert("RGB")

    def export_png(self, filename: Optional[str] = None) -> Path:
        with self._lock:
            img = self.render_slide_image(self._current_slide_obj(), self._theme)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename or f"airwrite_note_{stamp}.png"
        if not safe_name.lower().endswith(".png"):
            safe_name += ".png"
        out_path = self._notes_dir / Path(safe_name).name
        img.save(out_path, format="PNG")
        return out_path

    def export_pdf(self, filename: Optional[str] = None, all_slides: bool = True) -> Path:
        with self._lock:
            slides = list(self._slides) if all_slides else [self._current_slide_obj()]
            images = [self.render_slide_image(s, self._theme) for s in slides]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename or f"airwrite_notes_{stamp}.pdf"
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
        out_path = self._notes_dir / Path(safe_name).name

        page_size = (self._width * 0.5, self._height * 0.5)
        c = pdf_canvas.Canvas(str(out_path), pagesize=page_size)
        for img in images:
            c.drawImage(ImageReader(img), 0, 0, width=page_size[0], height=page_size[1])
            c.showPage()
        c.save()
        return out_path

    def _maybe_autosave(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_autosave_ts < 10.0:
            return
        self._last_autosave_ts = now
        try:
            snap = {
                "saved_at": datetime.now().isoformat(),
                "theme": self._theme,
                "slides": self._slides,
                "current_slide": self._current_slide,
            }
            (self._autosave_dir / "latest_autosave.json").write_text(
                json.dumps(snap),
                encoding="utf-8",
            )
        except OSError:
            pass

    def restore_autosave(self) -> Optional[Dict[str, Any]]:
        target = self._autosave_dir / "latest_autosave.json"
        if not target.exists():
            return None
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            with self._lock:
                self._theme = data.get("theme", self._theme)
                if isinstance(data.get("slides"), list) and data["slides"]:
                    self._slides = data["slides"]
                    self._current_slide = min(
                        max(0, int(data.get("current_slide", 0))),
                        len(self._slides) - 1,
                    )
                    self._active_strokes.clear()
                return self.get_state()
        except Exception:
            return None

    def save_note_bundle(self, title: Optional[str] = None, user_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            prefix = f"u{user_id}_" if user_id else ""
            base_name = (title or f"note_{stamp}").strip().replace(" ", "_")
            base_name = "".join(ch for ch in base_name if ch.isalnum() or ch in ("_", "-")) or f"note_{stamp}"
            full_base = f"{prefix}{base_name}"

            json_path = self._notes_dir / f"{full_base}.json"
            png_path = self._notes_dir / f"{full_base}.png"

            payload = {
                "title": title or base_name,
                "user_id": user_id,
                "saved_at": datetime.now().isoformat(),
                "theme": self._theme,
                "slides": self._slides,
                "current_slide": self._current_slide,
            }
            json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            img = self.render_slide_image(self._current_slide_obj(), self._theme)
            img.save(png_path, format="PNG")

            return {
                "name": base_name,
                "json_file": json_path.name,
                "png_file": png_path.name,
                "saved_at": payload["saved_at"],
            }

    def list_saved_notes(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        notes: List[Dict[str, Any]] = []
        prefix = f"u{user_id}_" if user_id else None
        for path in sorted(self._notes_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.suffix.lower() not in (".png", ".pdf", ".json"):
                continue
            if prefix and path.name.startswith("u") and not path.name.startswith(prefix):
                continue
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
                # Backward compatibility for single-layer slides
                normalized = []
                for idx, s in enumerate(slides):
                    if "layers" not in s:
                        layer = self._new_layer("Layer 1")
                        layer["strokes"] = s.get("strokes", [])
                        s = {
                            "id": s.get("id", f"slide-{idx+1}"),
                            "title": s.get("title", f"Page {idx+1}"),
                            "layers": [layer],
                            "active_layer_id": layer["id"],
                            "redo_stack": [],
                        }
                    normalized.append(s)
                self._slides = normalized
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

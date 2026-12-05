/**
 * Shared Synchronized Pro Whiteboard Renderer for AIRWRITE (Laptop + Projector).
 * Supports freehand pen, highlighter, eraser (destination-out), geometric shapes,
 * and AI-generated diagram labels on a 1920x1080 virtual canvas.
 */
(function (global) {
  "use strict";

  class AirWriteCanvas {
    constructor(inkCanvas, pointerCanvas, stageElement) {
      this.inkCanvas = inkCanvas;
      this.pointerCanvas = pointerCanvas;
      this.stage = stageElement;

      this.inkCtx = inkCanvas.getContext("2d");
      this.ptrCtx = pointerCanvas.getContext("2d");

      this.width = inkCanvas.width || 1920;
      this.height = inkCanvas.height || 1080;

      this.strokes = [];
      this.activeMap = new Map();
      this.theme = "blackboard";
    }

    setTheme(theme) {
      this.theme = theme === "whiteboard" ? "whiteboard" : "blackboard";
      if (this.stage) {
        this.stage.classList.toggle("theme-blackboard", this.theme === "blackboard");
        this.stage.classList.toggle("theme-whiteboard", this.theme === "whiteboard");
      }
      // Re-render labels if theme changed
      this.redrawAll();
    }

    loadState(state) {
      if (!state) return;
      if (state.theme) {
        this.theme = state.theme === "whiteboard" ? "whiteboard" : "blackboard";
        if (this.stage) {
          this.stage.classList.toggle("theme-blackboard", this.theme === "blackboard");
          this.stage.classList.toggle("theme-whiteboard", this.theme === "whiteboard");
        }
      }
      this.strokes = Array.isArray(state.strokes)
        ? state.strokes.map((s) => ({
            ...s,
            points: (s.points || []).map((p) => ({ x: p.x, y: p.y })),
          }))
        : [];
      this.activeMap.clear();
      for (const s of this.strokes) {
        this.activeMap.set(s.id, s);
      }
      this.redrawAll();
    }

    beginStroke(stroke) {
      if (!stroke || !stroke.id) return;
      const copy = {
        ...stroke,
        points: (stroke.points || []).map((p) => ({ x: p.x, y: p.y })),
      };
      this.strokes.push(copy);
      this.activeMap.set(copy.id, copy);
      this._drawSegment(copy);
    }

    appendPoint(strokeId, point) {
      const stroke = this.activeMap.get(strokeId);
      if (!stroke || !point) return;

      if (Array.isArray(point.replace_points)) {
        stroke.points = point.replace_points.map((p) => ({ x: p.x, y: p.y }));
        this.redrawAll();
        return;
      }

      stroke.points.push({ x: point.x, y: point.y });
      if (["line", "rectangle", "circle", "arrow"].includes(stroke.tool)) {
        this.redrawAll();
      } else {
        this._drawSegment(stroke);
      }
    }

    endStroke(strokeId) {
      const stroke = this.activeMap.get(strokeId);
      if (stroke && !["line", "rectangle", "circle", "arrow"].includes(stroke.tool) && stroke.points.length >= 2) {
        this._drawFinalTip(stroke);
      }
    }

    redrawAll() {
      const ctx = this.inkCtx;
      ctx.save();
      ctx.globalCompositeOperation = "source-over";
      ctx.clearRect(0, 0, this.width, this.height);
      ctx.restore();

      for (const stroke of this.strokes) {
        this._drawWholeStroke(stroke);
      }
    }

    _configureStrokeStyle(ctx, stroke) {
      const isEraser = stroke.tool === "eraser";
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.lineWidth = Math.max(1, stroke.size || 6);
      if (isEraser) {
        ctx.globalCompositeOperation = "destination-out";
        ctx.globalAlpha = 1.0;
        ctx.strokeStyle = "rgba(0,0,0,1)";
        ctx.fillStyle = "rgba(0,0,0,1)";
      } else {
        ctx.globalCompositeOperation = "source-over";
        ctx.globalAlpha = typeof stroke.alpha === "number" ? stroke.alpha : (stroke.tool === "highlighter" ? 0.35 : 1.0);
        ctx.strokeStyle = stroke.color || "#38bdf8";
        ctx.fillStyle = stroke.color || "#38bdf8";
      }
    }

    _toPx(pt) {
      return { x: pt.x * this.width, y: pt.y * this.height };
    }

    _drawWholeStroke(stroke) {
      const pts = stroke.points || [];
      if (pts.length === 0) return;

      const ctx = this.inkCtx;
      ctx.save();
      this._configureStrokeStyle(ctx, stroke);

      const isPoly = ["line", "rectangle", "circle", "arrow"].includes(stroke.tool);

      if (pts.length === 1) {
        const p = this._toPx(pts[0]);
        ctx.beginPath();
        ctx.arc(p.x, p.y, (stroke.size || 6) / 2, 0, Math.PI * 2);
        ctx.fill();
      } else if (isPoly) {
        ctx.beginPath();
        const p0 = this._toPx(pts[0]);
        ctx.moveTo(p0.x, p0.y);
        for (let i = 1; i < pts.length; i++) {
          const p = this._toPx(pts[i]);
          ctx.lineTo(p.x, p.y);
        }
        ctx.stroke();
      } else {
        ctx.beginPath();
        const p0 = this._toPx(pts[0]);
        ctx.moveTo(p0.x, p0.y);
        for (let i = 1; i < pts.length - 1; i++) {
          const curr = this._toPx(pts[i]);
          const next = this._toPx(pts[i + 1]);
          ctx.quadraticCurveTo(curr.x, curr.y, (curr.x + next.x) * 0.5, (curr.y + next.y) * 0.5);
        }
        const last = this._toPx(pts[pts.length - 1]);
        ctx.lineTo(last.x, last.y);
        ctx.stroke();
      }

      if (stroke.label && stroke.label_pos) {
        ctx.globalAlpha = 1.0;
        ctx.globalCompositeOperation = "source-over";
        ctx.fillStyle = this.theme === "whiteboard" ? "#0f172a" : "#f8fafc";
        ctx.font = "600 24px Inter, Segoe UI, sans-serif";
        ctx.fillText(String(stroke.label), stroke.label_pos.x * this.width, stroke.label_pos.y * this.height);
      }

      ctx.restore();
    }

    _drawSegment(stroke) {
      const pts = stroke.points || [];
      if (pts.length === 0) return;
      const ctx = this.inkCtx;
      ctx.save();
      this._configureStrokeStyle(ctx, stroke);

      if (pts.length === 1) {
        const p = this._toPx(pts[0]);
        ctx.beginPath();
        ctx.arc(p.x, p.y, (stroke.size || 6) / 2, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
        return;
      }

      if (pts.length === 2) {
        const a = this._toPx(pts[0]);
        const b = this._toPx(pts[1]);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        ctx.restore();
        return;
      }

      const i = Math.max(1, pts.length - 2);
      const prev = this._toPx(pts[i - 1]);
      const curr = this._toPx(pts[i]);
      const next = this._toPx(pts[i + 1]);
      ctx.beginPath();
      ctx.moveTo((prev.x + curr.x) * 0.5, (prev.y + curr.y) * 0.5);
      ctx.quadraticCurveTo(curr.x, curr.y, (curr.x + next.x) * 0.5, (curr.y + next.y) * 0.5);
      ctx.stroke();
      ctx.restore();
    }

    _drawFinalTip(stroke) {
      const pts = stroke.points || [];
      if (pts.length < 2) return;
      const ctx = this.inkCtx;
      ctx.save();
      this._configureStrokeStyle(ctx, stroke);
      const prev = this._toPx(pts[pts.length - 2]);
      const last = this._toPx(pts[pts.length - 1]);
      ctx.beginPath();
      ctx.moveTo((prev.x + last.x) * 0.5, (prev.y + last.y) * 0.5);
      ctx.lineTo(last.x, last.y);
      ctx.stroke();
      ctx.restore();
    }

    updatePointer(pointer, gesture, brushSize, penColor, eraserSize) {
      const ctx = this.ptrCtx;
      ctx.clearRect(0, 0, this.width, this.height);
      if (!pointer || pointer.x == null || pointer.y == null) return;

      const px = pointer.x * this.width;
      const py = pointer.y * this.height;

      ctx.save();
      if (gesture === "ERASER") {
        const radius = (eraserSize || 34) / 2;
        ctx.beginPath();
        ctx.arc(px, py, radius, 0, Math.PI * 2);
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 3;
        ctx.setLineDash([8, 6]);
        ctx.stroke();
        ctx.fillStyle = "rgba(251, 191, 36, 0.12)";
        ctx.fill();
      } else if (gesture === "DRAW") {
        const radius = Math.max(5, (brushSize || 6) / 2 + 4);
        ctx.beginPath();
        ctx.arc(px, py, radius, 0, Math.PI * 2);
        ctx.fillStyle = penColor || "#38bdf8";
        ctx.globalAlpha = 0.85;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      } else if (gesture === "POINTER") {
        const grad = ctx.createRadialGradient(px, py, 2, px, py, 24);
        grad.addColorStop(0, "rgba(251, 113, 133, 0.95)");
        grad.addColorStop(0.4, "rgba(251, 113, 133, 0.45)");
        grad.addColorStop(1, "rgba(251, 113, 133, 0)");
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(px, py, 24, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(px, py, 6, 0, Math.PI * 2);
        ctx.fillStyle = "#fff";
        ctx.fill();
      } else {
        ctx.beginPath();
        ctx.arc(px, py, 12, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(56, 189, 248, 0.75)";
        ctx.lineWidth = 2.5;
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  global.AirWriteCanvas = AirWriteCanvas;
})(window);

/**
 * Gesture Telemetry & HUD Controller for AIRWRITE Dashboard.
 */
(function (global) {
  "use strict";

  const GESTURE_META = {
    IDLE: { icon: "🖐️", title: "Standby", sub: "Show your hand to the webcam", pill: "pill-muted" },
    DRAW: { icon: "🤏", title: "Pinch • Drawing", sub: "Index + Thumb pinched — writing in air", pill: "pill-ok" },
    PAUSE: { icon: "✋", title: "Open Palm • Paused", sub: "Release pinch to pause strokes", pill: "pill-accent" },
    ERASER: { icon: "✊", title: "Closed Fist • Eraser", sub: "Move fist to erase strokes", pill: "pill-warn" },
    POINTER: { icon: "✌️", title: "Two Fingers • Pointer", sub: "Laser pointer active on all displays", pill: "pill-accent" },
  };

  class GestureUI {
    constructor() {
      this.pill = document.getElementById("gesture-pill");
      this.icon = document.getElementById("gesture-icon");
      this.name = document.getElementById("gesture-name");
      this.sub = document.getElementById("gesture-sub");
      this.fps = document.getElementById("metric-fps");
      this.hand = document.getElementById("metric-hand");
      this.pinch = document.getElementById("metric-pinch");
      this.pinchBar = document.getElementById("pinch-bar-fill");
      this.pinchThresh = document.getElementById("pinch-thresh-label");
    }

    update(status, pinchThreshold) {
      if (!status) return;
      const g = status.gesture || "IDLE";
      const meta = GESTURE_META[g] || GESTURE_META.IDLE;

      if (this.pill) {
        this.pill.className = `pill ${meta.pill}`;
        this.pill.textContent = g;
      }
      if (this.icon) this.icon.textContent = meta.icon;
      if (this.name) this.name.textContent = status.gesture_label || meta.title;
      if (this.sub) this.sub.textContent = meta.sub;
      if (this.fps) this.fps.textContent = (status.fps || 0).toFixed(1);
      if (this.hand) this.hand.textContent = status.hand_detected ? "Locked" : "None";

      const ratio = typeof status.pinch_ratio === "number" ? status.pinch_ratio : 1.0;
      if (this.pinch) this.pinch.textContent = status.hand_detected ? ratio.toFixed(2) : "—";
      if (this.pinchThresh && typeof pinchThreshold === "number") {
        this.pinchThresh.textContent = `Thresh: ${pinchThreshold.toFixed(2)}`;
      }
      if (this.pinchBar) {
        // Closer pinch (smaller ratio) fills bar higher
        const pct = status.hand_detected ? Math.max(0, Math.min(100, (1.1 - ratio) * 100)) : 0;
        this.pinchBar.style.width = `${pct.toFixed(0)}%`;
      }
    }
  }

  global.GestureUI = GestureUI;
})(window);

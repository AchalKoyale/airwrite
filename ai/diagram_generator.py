"""
AI Diagram, Mind Map & Electronic Circuit Generator for AIRWRITE.

Generates structured vector strokes (boxes, circles, arrows, schematic components, labels)
that are added directly to the synchronized canvas (Laptop + Projector).
Also provides an Electronic Circuit Component Assistant with calculations.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List

from canvas.shape_recognition import make_arrow, make_circle, make_line, make_rectangle


def _box_with_label(cx: float, cy: float, w: float, h: float, label: str, color: str) -> List[Dict[str, Any]]:
    x1, y1 = max(0.02, cx - w / 2), max(0.02, cy - h / 2)
    x2, y2 = min(0.98, cx + w / 2), min(0.98, cy + h / 2)
    return [{
        "tool": "rectangle",
        "color": color,
        "size": 4,
        "points": make_rectangle(x1, y1, x2, y2),
        "label": label,
        "label_pos": {"x": round(x1 + 0.012, 4), "y": round(cy - 0.012, 4)},
    }]


class DiagramGenerator:
    """Generates Flowcharts, Mind Maps, Block/Technical Diagrams, and Circuit Schematics."""

    @staticmethod
    def generate_flowchart(prompt: str) -> Dict[str, Any]:
        # Extract steps separated by '->', '>', ',', or ';'
        raw = (prompt or "").strip()
        if "->" in raw:
            nodes = [p.strip() for p in raw.split("->") if p.strip()]
        elif "," in raw:
            nodes = [p.strip() for p in raw.split(",") if p.strip()]
        else:
            topic = raw or "Process"
            nodes = [f"Start: {topic}", "Input / Capture", "AI Processing", "Decision / Verify", "Final Output"]

        nodes = nodes[:6]
        n = len(nodes)
        strokes: List[Dict[str, Any]] = []
        y = 0.50
        margin_x = 0.09
        span = 1.0 - 2 * margin_x
        step_x = span / max(1, n)
        box_w = min(0.15, step_x * 0.68)
        box_h = 0.13

        colors = ["#38bdf8", "#34d399", "#a78bfa", "#fbbf24", "#60a5fa", "#fb7185"]
        centers = [margin_x + step_x * (i + 0.5) for i in range(n)]

        for i, label in enumerate(nodes):
            cx = centers[i]
            strokes.extend(_box_with_label(cx, y, box_w, box_h, label[:22], colors[i % len(colors)]))
            if i < n - 1:
                ax1 = cx + box_w / 2 + 0.005
                ax2 = centers[i + 1] - box_w / 2 - 0.005
                if ax2 > ax1:
                    strokes.append({
                        "tool": "arrow",
                        "color": "#94a3b8",
                        "size": 3,
                        "points": make_arrow(ax1, y, ax2, y, head_len=0.016),
                    })

        return {"ok": True, "diagram_type": "flowchart", "title": raw or "Flowchart", "strokes": strokes}

    @staticmethod
    def generate_mindmap(topic: str) -> Dict[str, Any]:
        raw = (topic or "AIRWRITE Concept").strip()
        # Allow "Center: branch1, branch2, branch3, branch4"
        if ":" in raw:
            center_title, rest = raw.split(":", 1)
            branches = [b.strip() for b in rest.split(",") if b.strip()]
        else:
            center_title = raw
            branches = ["Core Concepts", "Key Components", "Applications", "Workflow", "Benefits", "Next Steps"]

        branches = branches[:6]
        cx, cy = 0.50, 0.50
        strokes: List[Dict[str, Any]] = [{
            "tool": "circle",
            "color": "#38bdf8",
            "size": 5,
            "points": make_circle(cx, cy, 0.085, 0.12),
            "label": center_title[:20],
            "label_pos": {"x": cx - 0.055, "y": cy - 0.012},
        }]

        colors = ["#34d399", "#a78bfa", "#fbbf24", "#fb7185", "#60a5fa", "#2dd4bf"]
        radius_x, radius_y = 0.29, 0.30
        count = len(branches)

        for i, label in enumerate(branches):
            angle = (2.0 * math.pi * i / count) - math.pi / 2
            bx = cx + radius_x * math.cos(angle)
            by = cy + radius_y * math.sin(angle)
            # Connector line from central edge to branch box
            lx1 = cx + 0.088 * math.cos(angle)
            ly1 = cy + 0.122 * math.sin(angle)
            lx2 = bx - 0.075 * math.cos(angle)
            ly2 = by - 0.065 * math.sin(angle)
            strokes.append({
                "tool": "arrow",
                "color": colors[i % len(colors)],
                "size": 3,
                "points": make_arrow(lx1, ly1, lx2, ly2, head_len=0.014),
            })
            strokes.extend(_box_with_label(bx, by, 0.16, 0.10, label[:20], colors[i % len(colors)]))

        return {"ok": True, "diagram_type": "mindmap", "title": center_title, "strokes": strokes}

    @staticmethod
    def generate_block_diagram(prompt: str) -> Dict[str, Any]:
        raw = (prompt or "System Architecture").strip()
        blocks = [b.strip() for b in re.split(r"[,>/|]+", raw) if b.strip()]
        if len(blocks) < 2:
            blocks = ["Client / UI", "API Gateway", "Vision & AI Engine", "Database / Sync"]
        blocks = blocks[:5]

        strokes: List[Dict[str, Any]] = []
        n = len(blocks)
        y_start = 0.20
        y_step = 0.65 / max(1, n)
        colors = ["#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#fb7185"]

        for i, label in enumerate(blocks):
            cy = y_start + i * y_step
            strokes.extend(_box_with_label(0.50, cy, 0.34, 0.10, label[:28], colors[i % len(colors)]))
            if i < n - 1:
                next_cy = y_start + (i + 1) * y_step
                strokes.append({
                    "tool": "arrow",
                    "color": "#94a3b8",
                    "size": 3,
                    "points": make_arrow(0.50, cy + 0.052, 0.50, next_cy - 0.052, head_len=0.015),
                })

        return {"ok": True, "diagram_type": "block_diagram", "title": raw, "strokes": strokes}

    @staticmethod
    def generate_circuit(prompt: str) -> Dict[str, Any]:
        """Generate an electronic circuit schematic + component identification & guidance."""
        q = (prompt or "LED resistor circuit").lower()
        strokes: List[Dict[str, Any]] = []

        # Closed rectangular schematic loop: top rail (y=0.30), bottom rail (y=0.72), left=0.22, right=0.78
        # Left branch: DC Voltage Source (battery symbol)
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.22, 0.30, 0.22, 0.46)})
        strokes.append({"tool": "line", "color": "#fbbf24", "size": 5, "points": make_line(0.18, 0.46, 0.26, 0.46), "label": "V_dc (5V-9V)", "label_pos": {"x": 0.09, "y": 0.48}})
        strokes.append({"tool": "line", "color": "#fbbf24", "size": 3, "points": make_line(0.20, 0.50, 0.24, 0.50)})
        strokes.append({"tool": "line", "color": "#fbbf24", "size": 5, "points": make_line(0.18, 0.54, 0.26, 0.54)})
        strokes.append({"tool": "line", "color": "#fbbf24", "size": 3, "points": make_line(0.20, 0.58, 0.24, 0.58)})
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.22, 0.58, 0.22, 0.72)})

        # Top rail with Switch + Resistor (zig-zag)
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.22, 0.30, 0.34, 0.30)})
        # Switch
        strokes.append({"tool": "line", "color": "#34d399", "size": 4, "points": make_line(0.34, 0.30, 0.41, 0.24), "label": "Switch (SW1)", "label_pos": {"x": 0.33, "y": 0.20}})
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.42, 0.30, 0.52, 0.30)})

        # Zig-zag Resistor R1
        rx0 = 0.52
        zig = [{"x": rx0, "y": 0.30}]
        for k in range(6):
            zx = rx0 + (k + 0.5) * 0.022
            zy = 0.26 if k % 2 == 0 else 0.34
            zig.append({"x": round(zx, 4), "y": zy})
        zig.append({"x": round(rx0 + 6 * 0.022, 4), "y": 0.30})
        strokes.append({"tool": "pen", "color": "#fb7185", "size": 4, "points": zig, "label": "Resistor R1 (330 ohm)", "label_pos": {"x": 0.52, "y": 0.21}})
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.652, 0.30, 0.78, 0.30)})

        # Right branch: Capacitor (RC) or LED/Load
        if "rc" in q or "capacitor" in q or "filter" in q:
            strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.78, 0.30, 0.78, 0.48)})
            strokes.append({"tool": "line", "color": "#a78bfa", "size": 5, "points": make_line(0.74, 0.48, 0.82, 0.48), "label": "Capacitor C1 (100uF)", "label_pos": {"x": 0.83, "y": 0.49}})
            strokes.append({"tool": "line", "color": "#a78bfa", "size": 5, "points": make_line(0.74, 0.53, 0.82, 0.53)})
            strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.78, 0.53, 0.78, 0.72)})
            components = ["DC Voltage Source (V_dc)", "Switch (SW1)", "Resistor (R1)", "Capacitor (C1)", "Ground Reference"]
            notes = "RC Low-Pass / Charging Circuit: Time constant tau = R * C. Cutoff frequency f_c = 1 / (2 * pi * R * C)."
        else:
            strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.78, 0.30, 0.78, 0.45)})
            # LED triangle + cathode bar
            led_pts = [
                {"x": 0.74, "y": 0.45},
                {"x": 0.82, "y": 0.45},
                {"x": 0.78, "y": 0.55},
                {"x": 0.74, "y": 0.45},
            ]
            strokes.append({"tool": "pen", "color": "#34d399", "size": 4, "points": led_pts, "label": "LED (D1)", "label_pos": {"x": 0.83, "y": 0.48}})
            strokes.append({"tool": "line", "color": "#34d399", "size": 5, "points": make_line(0.74, 0.55, 0.82, 0.55)})
            strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.78, 0.55, 0.78, 0.72)})
            components = ["DC Battery Source", "SPST Switch (SW1)", "Current-Limiting Resistor (R1)", "Light Emitting Diode (D1)", "Ground"]
            notes = "Ohm's Law LED Protection: R = (V_source - V_led) / I_led. With 5V source, 2V LED, 10mA -> R = 300 ohm (use 330 ohm)."

        # Bottom ground rail + ground symbol
        strokes.append({"tool": "line", "color": "#38bdf8", "size": 4, "points": make_line(0.22, 0.72, 0.78, 0.72)})
        strokes.append({"tool": "line", "color": "#94a3b8", "size": 4, "points": make_line(0.50, 0.72, 0.50, 0.78)})
        strokes.append({"tool": "line", "color": "#94a3b8", "size": 4, "points": make_line(0.46, 0.78, 0.54, 0.78)})
        strokes.append({"tool": "line", "color": "#94a3b8", "size": 4, "points": make_line(0.475, 0.81, 0.525, 0.81)})
        strokes.append({"tool": "line", "color": "#94a3b8", "size": 4, "points": make_line(0.49, 0.84, 0.51, 0.84), "label": "GND", "label_pos": {"x": 0.55, "y": 0.79}})

        return {
            "ok": True,
            "diagram_type": "circuit",
            "title": prompt or "Circuit Schematic",
            "components": components,
            "analysis": notes,
            "strokes": strokes,
        }

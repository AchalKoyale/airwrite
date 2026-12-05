"""
Geometric Shape Recognition & Primitive Generators for AIRWRITE.

Detects rough freehand strokes and optionally snaps them into crisp:
- Straight Lines
- Circles
- Rectangles
- Triangles
- Arrows
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np


PointDict = Dict[str, float]


def make_line(x1: float, y1: float, x2: float, y2: float) -> List[PointDict]:
    return [{"x": round(x1, 5), "y": round(y1, 5)}, {"x": round(x2, 5), "y": round(y2, 5)}]


def make_rectangle(x1: float, y1: float, x2: float, y2: float) -> List[PointDict]:
    return [
        {"x": round(x1, 5), "y": round(y1, 5)},
        {"x": round(x2, 5), "y": round(y1, 5)},
        {"x": round(x2, 5), "y": round(y2, 5)},
        {"x": round(x1, 5), "y": round(y2, 5)},
        {"x": round(x1, 5), "y": round(y1, 5)},
    ]


def make_circle(cx: float, cy: float, rx: float, ry: Optional[float] = None, segments: int = 48) -> List[PointDict]:
    ry_val = rx if ry is None else ry
    pts: List[PointDict] = []
    for i in range(segments + 1):
        theta = (2.0 * math.pi * i) / segments
        pts.append({
            "x": round(float(np.clip(cx + rx * math.cos(theta), 0.0, 1.0)), 5),
            "y": round(float(np.clip(cy + ry_val * math.sin(theta), 0.0, 1.0)), 5),
        })
    return pts


def make_arrow(x1: float, y1: float, x2: float, y2: float, head_len: float = 0.028) -> List[PointDict]:
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-4:
        return make_line(x1, y1, x2, y2)
    angle = math.atan2(dy, dx)
    h_len = min(head_len, length * 0.35)
    wing1_x = x2 - h_len * math.cos(angle - math.pi / 6)
    wing1_y = y2 - h_len * math.sin(angle - math.pi / 6)
    wing2_x = x2 - h_len * math.cos(angle + math.pi / 6)
    wing2_y = y2 - h_len * math.sin(angle + math.pi / 6)
    return [
        {"x": round(x1, 5), "y": round(y1, 5)},
        {"x": round(x2, 5), "y": round(y2, 5)},
        {"x": round(wing1_x, 5), "y": round(wing1_y, 5)},
        {"x": round(x2, 5), "y": round(y2, 5)},
        {"x": round(wing2_x, 5), "y": round(wing2_y, 5)},
    ]


def recognize_and_snap(
    points: List[PointDict],
    aspect_ratio: float = 16.0 / 9.0,
) -> Optional[Dict[str, object]]:
    """
    Analyze a freehand stroke's normalized points.
    Returns {"shape": str, "points": List[PointDict]} if recognized, else None.
    """
    if len(points) < 6:
        return None

    # Convert to pixel-scaled space (1000 * aspect_ratio x 1000) so angles & circles are isotropic
    sx = 1000.0 * aspect_ratio
    sy = 1000.0
    arr = np.array([[p["x"] * sx, p["y"] * sy] for p in points], dtype=np.float32)

    # Path length and start-to-end distance
    diffs = np.diff(arr, axis=0)
    seg_lens = np.hypot(diffs[:, 0], diffs[:, 1])
    total_len = float(np.sum(seg_lens))
    if total_len < 40.0:
        return None

    end_dist = float(np.hypot(arr[-1, 0] - arr[0, 0], arr[-1, 1] - arr[0, 1]))
    bbox_w = float(np.max(arr[:, 0]) - np.min(arr[:, 0]))
    bbox_h = float(np.max(arr[:, 1]) - np.min(arr[:, 1]))
    diag = math.hypot(bbox_w, bbox_h)
    if diag < 30.0:
        return None

    # 1. Straight Line check
    straightness = end_dist / total_len
    if straightness > 0.92 and end_dist > diag * 0.85:
        return {
            "shape": "line",
            "points": make_line(points[0]["x"], points[0]["y"], points[-1]["x"], points[-1]["y"]),
        }

    # 2. Closed contour checks (circle, triangle, rectangle)
    closed_gap = end_dist / diag
    if closed_gap > 0.32 or cv2 is None:
        return None

    contour = arr.reshape(-1, 1, 2).astype(np.float32)
    area = abs(float(cv2.contourArea(contour)))
    perim = float(cv2.arcLength(contour, True))
    if area < 400.0 or perim < 60.0:
        return None

    circularity = (4.0 * math.pi * area) / (perim * perim)
    approx = cv2.approxPolyDP(contour, 0.045 * perim, True)
    vertices = len(approx)

    if vertices == 3:
        tri_pts = [
            {"x": round(float(v[0][0] / sx), 5), "y": round(float(v[0][1] / sy), 5)}
            for v in approx
        ]
        tri_pts.append(tri_pts[0])
        return {"shape": "triangle", "points": tri_pts}

    if vertices == 4:
        x, y, w, h = cv2.boundingRect(contour)
        rect_area = w * h
        fill_ratio = area / max(1.0, rect_area)
        if fill_ratio > 0.68:
            return {
                "shape": "rectangle",
                "points": make_rectangle(x / sx, y / sy, (x + w) / sx, (y + h) / sy),
            }

    if circularity > 0.70:
        (cx_px, cy_px), radius_px = cv2.minEnclosingCircle(contour)
        return {
            "shape": "circle",
            "points": make_circle(cx_px / sx, cy_px / sy, radius_px / sx, radius_px / sy),
        }

    return None

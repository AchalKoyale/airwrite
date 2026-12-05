"""
AI Assistant & Explanation Mode for AIRWRITE.

- Explains handwritten text, math expressions, or diagrams/circuits.
- Uses optional external API key (OpenAI/Gemini via env or runtime settings) when provided.
- Falls back honestly to deterministic local STEM & SymPy explanation when no API key is configured.
"""

from __future__ import annotations

from typing import Any, Dict

import requests

from ai.math_solver import MathSolver
from core.config import SettingsStore


class AIAssistantService:
    """Explanation & tutoring assistant with optional external LLM + honest local STEM fallback."""

    def __init__(self, settings: SettingsStore) -> None:
        self._settings = settings

    def explain(self, content: str, context_type: str = "general") -> Dict[str, Any]:
        text = (content or "").strip()
        if not text:
            return {"ok": False, "error": "Provide text, an equation, or a topic to explain."}

        api_key = self._settings.get_ai_api_key()
        provider = self._settings.get_all().get("ai_provider", "local")

        if api_key and provider == "openai":
            ext = self._call_openai(api_key, text, context_type)
            if ext["ok"]:
                return ext

        if api_key and provider == "gemini":
            ext = self._call_gemini(api_key, text, context_type)
            if ext["ok"]:
                return ext

        return self._local_explain(text, context_type)

    @staticmethod
    def _local_explain(text: str, context_type: str) -> Dict[str, Any]:
        lower = text.lower()
        # Check if mathematical
        if any(ch in text for ch in ("=", "+", "-", "*", "/", "^")) or any(
            kw in lower for kw in ("solve", "diff", "integrate", "sqrt", "sin", "cos")
        ):
            math_res = MathSolver.solve(text)
            if math_res.get("ok"):
                steps_txt = "\n".join(f"• {s}" for s in math_res.get("steps", []))
                return {
                    "ok": True,
                    "mode": "local_sympy",
                    "summary": f"Mathematical Solution: {math_res.get('result')}",
                    "explanation": (
                        f"Analyzed using the built-in SymPy symbolic engine:\n{steps_txt}\n\n"
                        f"Final Result: {math_res.get('result')}"
                    ),
                }

        # Electronic circuit keywords
        if any(kw in lower for kw in ("circuit", "resistor", "led", "capacitor", "ohm", "voltage", "diode")):
            return {
                "ok": True,
                "mode": "local_stem",
                "summary": "Electronic Circuit Breakdown",
                "explanation": (
                    f"Topic: '{text}'\n"
                    "• Voltage Source (V): Supplies electrical potential across the closed loop.\n"
                    "• Resistor (R): Limits current according to Ohm's Law (I = V / R) to protect sensitive components.\n"
                    "• Capacitor (C): Stores energy in an electric field; resists sudden voltage changes (tau = R * C).\n"
                    "• LED / Diode (D): Permits current flow in one forward direction once forward voltage (~1.8V–3.3V) is reached."
                ),
            }

        return {
            "ok": True,
            "mode": "local_stem",
            "summary": f"Study & Breakdown: {text[:60]}",
            "explanation": (
                f"Local AIRWRITE Assistant Summary for '{text}':\n"
                "1. Break the concept into Inputs -> Core Mechanism -> Outputs.\n"
                "2. Use the AI Diagram Generator or Mind Map tool to map relationships visually on the Smart Wall.\n"
                "3. Note: Configure an optional OpenAI/Gemini API key in Application Settings for open-ended LLM tutoring."
            ),
        }

    @staticmethod
    def _call_openai(api_key: str, text: str, context_type: str) -> Dict[str, Any]:
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [
                        {"role": "system", "content": f"You are AIRWRITE AI Assistant. Give a clear, concise {context_type} explanation."},
                        {"role": "user", "content": text},
                    ],
                    "max_tokens": 350,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                content = resp.json()["choices"][0]["message"]["content"].strip()
                return {"ok": True, "mode": "openai", "summary": "AI Explanation", "explanation": content}
        except Exception:
            pass
        return {"ok": False}

    @staticmethod
    def _call_gemini(api_key: str, text: str, context_type: str) -> Dict[str, Any]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
            resp = requests.post(
                url,
                json={
                    "contents": [{
                        "parts": [{"text": f"You are AIRWRITE AI Assistant ({context_type} mode). Explain clearly and concisely:\n{text}"}]
                    }]
                },
                timeout=12,
            )
            if resp.status_code == 200:
                data = resp.json()
                content = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                return {"ok": True, "mode": "gemini", "summary": "AI Explanation", "explanation": content}
        except Exception:
            pass
        return {"ok": False}

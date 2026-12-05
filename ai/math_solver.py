"""
SymPy-Powered AI Math Solver & Smart Calculator for AIRWRITE.

Supports:
- Linear, quadratic, polynomial & symbolic equations (e.g. "2x + 5 = 15", "x^2 - 5x + 6 = 0")
- Arithmetic & scientific expressions ("sin(pi/6) + sqrt(144)", "log(100, 10)")
- Calculus & algebra commands ("diff(x^3, x)", "integrate(x^2, x)", "factor(x^2 - 9)")
- Step-by-step breakdown + final exact & numeric results
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)


TRANSFORMS = standard_transformations + (
    implicit_multiplication_application,
    convert_xor,
)

SAFE_LOCALS = {
    "x": sp.Symbol("x"),
    "y": sp.Symbol("y"),
    "z": sp.Symbol("z"),
    "t": sp.Symbol("t"),
    "n": sp.Symbol("n"),
    "pi": sp.pi,
    "e": sp.E,
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "sqrt": sp.sqrt,
    "log": sp.log,
    "ln": sp.ln,
    "exp": sp.exp,
    "abs": sp.Abs,
    "factorial": sp.factorial,
    "diff": sp.diff,
    "integrate": sp.integrate,
    "factor": sp.factor,
    "expand": sp.expand,
    "simplify": sp.simplify,
}


def _normalize_math_text(raw: str) -> str:
    txt = (raw or "").strip()
    txt = txt.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-")
    txt = re.sub(r"\s+", " ", txt)
    return txt


class MathSolver:
    """Symbolic and scientific math engine powered by SymPy."""

    @staticmethod
    def solve(expression: str) -> Dict[str, Any]:
        cleaned = _normalize_math_text(expression)
        if not cleaned:
            return {"ok": False, "error": "Please enter or recognize a mathematical expression."}

        steps: List[str] = [f"Input expression: {cleaned}"]

        try:
            if "=" in cleaned:
                parts = cleaned.split("=")
                if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                    return {"ok": False, "error": "Equation must have a valid left and right side around '='."}

                lhs = parse_expr(parts[0], local_dict=SAFE_LOCALS, transformations=TRANSFORMS)
                rhs = parse_expr(parts[1], local_dict=SAFE_LOCALS, transformations=TRANSFORMS)
                eq = sp.Eq(lhs, rhs)
                steps.append(f"Parsed equation: {sp.pretty(eq, use_unicode=False)}")

                diff_expr = sp.simplify(lhs - rhs)
                steps.append(f"Standard form: {diff_expr} = 0")

                free_syms = sorted(eq.free_symbols, key=lambda s: s.name)
                if not free_syms:
                    truth = bool(sp.simplify(lhs - rhs) == 0)
                    steps.append(f"Identity evaluation: {truth}")
                    return {
                        "ok": True,
                        "kind": "identity",
                        "input": cleaned,
                        "steps": steps,
                        "result": "True (Identity)" if truth else "False (Contradiction)",
                        "latex": sp.latex(eq),
                    }

                target = free_syms[0]
                if len(free_syms) == 1:
                    # Show degree / factoring insight when polynomial
                    try:
                        poly = sp.Poly(diff_expr, target)
                        deg = poly.degree()
                        steps.append(f"Detected degree-{deg} polynomial in '{target}'.")
                        factored = sp.factor(diff_expr)
                        if factored != diff_expr:
                            steps.append(f"Factored form: {factored} = 0")
                    except Exception:
                        pass

                solutions = sp.solve(eq, target)
                sol_strs = [f"{target} = {s}" for s in solutions]
                numeric_strs = []
                for s in solutions:
                    try:
                        if s.is_real is not False:
                            numeric_strs.append(f"{float(s.evalf()):.6g}")
                    except Exception:
                        pass

                steps.append(f"Solved for {target}: {', '.join(sol_strs) if sol_strs else 'No closed-form solution'}")
                return {
                    "ok": True,
                    "kind": "equation",
                    "input": cleaned,
                    "variable": str(target),
                    "steps": steps,
                    "solutions": [str(s) for s in solutions],
                    "numeric": numeric_strs,
                    "result": ", ".join(sol_strs) if sol_strs else "No solution",
                    "latex": sp.latex(eq),
                }

            # Expression / Calculus / Calculator evaluation
            expr = parse_expr(cleaned, local_dict=SAFE_LOCALS, transformations=TRANSFORMS)
            steps.append(f"Parsed symbolic form: {expr}")
            simplified = sp.simplify(expr)
            if simplified != expr:
                steps.append(f"Simplified: {simplified}")

            numeric_val = None
            if not simplified.free_symbols:
                try:
                    numeric_val = f"{float(simplified.evalf()):.10g}"
                    steps.append(f"Decimal evaluation: {numeric_val}")
                except Exception:
                    pass

            return {
                "ok": True,
                "kind": "expression",
                "input": cleaned,
                "steps": steps,
                "result": str(simplified),
                "numeric": numeric_val,
                "latex": sp.latex(simplified),
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Could not parse '{cleaned}': {exc}",
                "steps": steps,
            }

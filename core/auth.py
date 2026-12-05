"""
Authentication, Input Validation, and Session Security for AIRWRITE Ultimate.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from flask import session
from werkzeug.security import check_password_hash, generate_password_hash

from core.database import DatabaseManager, User


USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AVATAR_COLORS = ["#38bdf8", "#34d399", "#fbbf24", "#fb7185", "#a78bfa", "#60a5fa"]


class AuthService:
    """Handles user registration, login, password hashing, and session resolution."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    @staticmethod
    def validate_registration(username: str, email: str, password: str) -> Optional[str]:
        if not USERNAME_RE.match(username):
            return "Username must be 3-32 characters (letters, numbers, _, ., -)."
        if not EMAIL_RE.match(email):
            return "Please enter a valid email address."
        if len(password) < 6:
            return "Password must be at least 6 characters long."
        return None

    def register(
        self,
        username: str,
        email: str,
        password: str,
        display_name: Optional[str] = None,
        role: str = "creator",
    ) -> Tuple[bool, Dict[str, Any]]:
        username = (username or "").strip()
        email = (email or "").strip().lower()
        password = password or ""
        display_name = (display_name or username).strip()[:80]
        role = role if role in ("creator", "teacher", "student", "presenter") else "creator"

        err = self.validate_registration(username, email, password)
        if err:
            return False, {"error": err}

        db = self._db.session()
        try:
            existing = db.query(User).filter(
                (User.username == username) | (User.email == email)
            ).first()
            if existing:
                return False, {"error": "Username or email is already registered."}

            color = AVATAR_COLORS[abs(hash(username)) % len(AVATAR_COLORS)]
            user = User(
                username=username,
                email=email,
                display_name=display_name or username,
                role=role,
                password_hash=generate_password_hash(password),
                avatar_color=color,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return True, {"user": self.serialize_user(user)}
        finally:
            db.close()

    def login(self, identifier: str, password: str) -> Tuple[bool, Dict[str, Any]]:
        ident = (identifier or "").strip()
        if not ident or not password:
            return False, {"error": "Username/email and password are required."}

        db = self._db.session()
        try:
            user = db.query(User).filter(
                (User.username == ident) | (User.email == ident.lower())
            ).first()
            if not user or not check_password_hash(user.password_hash, password):
                return False, {"error": "Invalid credentials."}
            return True, {"user": self.serialize_user(user)}
        finally:
            db.close()

    def get_user_by_id(self, user_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if not user_id:
            return None
        db = self._db.session()
        try:
            user = db.query(User).filter(User.id == int(user_id)).first()
            return self.serialize_user(user) if user else None
        finally:
            db.close()

    def current_session_user(self) -> Optional[Dict[str, Any]]:
        uid = session.get("user_id")
        return self.get_user_by_id(uid)

    @staticmethod
    def serialize_user(user: User) -> Dict[str, Any]:
        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "display_name": user.display_name,
            "role": user.role,
            "avatar_color": user.avatar_color,
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }

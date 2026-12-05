"""
SQLite Database Layer (SQLAlchemy) for AIRWRITE Ultimate.

Models:
- User: accounts with hashed passwords, role (teacher/student/host/member), profile metadata
- NoteRecord: user-scoped saved notes & exports
- RecordedSession: metadata for timestamped drawing recordings
- CollabRoomRecord: persisted room audit metadata
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, relationship, scoped_session, sessionmaker

from core.config import DB_PATH


Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(48), unique=True, nullable=False, index=True)
    email = Column(String(120), unique=True, nullable=False, index=True)
    display_name = Column(String(80), nullable=False)
    role = Column(String(32), default="creator", nullable=False)
    password_hash = Column(String(256), nullable=False)
    avatar_color = Column(String(16), default="#38bdf8", nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    notes = relationship("NoteRecord", back_populates="owner", cascade="all, delete-orphan")
    recordings = relationship("RecordedSession", back_populates="owner", cascade="all, delete-orphan")


class NoteRecord(Base):
    __tablename__ = "note_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    title = Column(String(140), nullable=False)
    workspace_mode = Column(String(32), default="studio", nullable=False)
    json_filename = Column(String(200), nullable=False)
    png_filename = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    owner = relationship("User", back_populates="notes")


class RecordedSession(Base):
    __tablename__ = "recorded_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_uid = Column(String(48), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    title = Column(String(140), nullable=False)
    workspace_mode = Column(String(32), default="studio", nullable=False)
    duration_sec = Column(Integer, default=0, nullable=False)
    event_count = Column(Integer, default=0, nullable=False)
    file_path = Column(Text, nullable=False)
    includes_webcam = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    owner = relationship("User", back_populates="recordings")


class DatabaseManager:
    """Thread-safe SQLAlchemy session factory."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        target = Path(db_path) if db_path else DB_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        self._engine = create_engine(
            f"sqlite:///{target}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        Base.metadata.create_all(self._engine)
        self._session_factory = scoped_session(
            sessionmaker(bind=self._engine, autoflush=False, autocommit=False)
        )

    def session(self):
        return self._session_factory()

    def close(self) -> None:
        self._session_factory.remove()
        self._engine.dispose()

"""SQLite database layer for YouTube Channel Monitor."""

import sqlite3
from datetime import datetime, date
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent / "monitor.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist."""
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                channel_url TEXT UNIQUE NOT NULL,
                channel_id TEXT,
                added_at TEXT DEFAULT (datetime('now')),
                enabled INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS processed_videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id TEXT UNIQUE NOT NULL,
                channel_db_id INTEGER REFERENCES channels(id),
                title TEXT,
                upload_date TEXT,
                processed_at TEXT DEFAULT (datetime('now')),
                transcript_method TEXT,
                status TEXT
            );
        """)


# ── Channel operations ──────────────────────────────────────────────────────

def add_channel(name: str, url: str) -> int:
    """Add a channel. Returns the new channel id."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO channels (name, channel_url) VALUES (?, ?)",
            (name, url.strip()),
        )
        return cur.lastrowid


def remove_channel(url: str) -> bool:
    """Soft-delete a channel (disable). Returns True if found."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE channels SET enabled = 0 WHERE channel_url = ?",
            (url.strip(),),
        )
        return cur.rowcount > 0


def list_channels() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM channels ORDER BY added_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_enabled_channels() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM channels WHERE enabled = 1 ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]


def update_channel_id(channel_db_id: int, youtube_channel_id: str):
    """Cache the resolved YouTube channel ID."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE channels SET channel_id = ? WHERE id = ?",
            (youtube_channel_id, channel_db_id),
        )


# ── Processed video operations ───────────────────────────────────────────────

def is_video_processed(video_id: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM processed_videos WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return row is not None


def mark_video_processed(
    video_id: str,
    channel_db_id: int,
    title: str,
    upload_date: str,
    transcript_method: str,
    status: str,
):
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO processed_videos
               (video_id, channel_db_id, title, upload_date, transcript_method, status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (video_id, channel_db_id, title, upload_date, transcript_method, status),
        )


def get_today_processed_videos(channel_db_id: int) -> list[dict]:
    today = date.today().strftime("%Y%m%d")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM processed_videos WHERE channel_db_id = ? AND upload_date = ?",
            (channel_db_id, today),
        ).fetchall()
        return [dict(r) for r in rows]

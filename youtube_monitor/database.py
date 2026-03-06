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
    """Create tables if they don't exist. Safe to call multiple times."""
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                channel_url TEXT UNIQUE NOT NULL,
                channel_id TEXT,
                thumbnail_url TEXT,
                subscriber_count INTEGER DEFAULT 0,
                added_at TEXT DEFAULT (datetime('now')),
                enabled INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS processed_videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id TEXT UNIQUE NOT NULL,
                channel_db_id INTEGER REFERENCES channels(id),
                title TEXT,
                upload_date TEXT,
                duration INTEGER DEFAULT 0,
                view_count INTEGER DEFAULT 0,
                like_count INTEGER DEFAULT 0,
                comment_count INTEGER DEFAULT 0,
                thumbnail_url TEXT,
                video_url TEXT,
                description TEXT,
                summary TEXT,
                processed_at TEXT DEFAULT (datetime('now')),
                transcript_method TEXT,
                status TEXT,
                docx_path TEXT
            );

            CREATE TABLE IF NOT EXISTS pipeline_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT,
                message TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
        """)
        # Migrate existing DBs that lack new columns
        _migrate(conn)


def _migrate(conn: sqlite3.Connection):
    """Add new columns to existing tables if they don't exist."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(processed_videos)")}
    new_cols = {
        "duration": "INTEGER DEFAULT 0",
        "view_count": "INTEGER DEFAULT 0",
        "like_count": "INTEGER DEFAULT 0",
        "comment_count": "INTEGER DEFAULT 0",
        "thumbnail_url": "TEXT",
        "video_url": "TEXT",
        "description": "TEXT",
        "summary": "TEXT",
        "docx_path": "TEXT",
    }
    for col, col_type in new_cols.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE processed_videos ADD COLUMN {col} {col_type}")

    existing_ch = {row[1] for row in conn.execute("PRAGMA table_info(channels)")}
    new_ch_cols = {
        "thumbnail_url": "TEXT",
        "subscriber_count": "INTEGER DEFAULT 0",
    }
    for col, col_type in new_ch_cols.items():
        if col not in existing_ch:
            conn.execute(f"ALTER TABLE channels ADD COLUMN {col} {col_type}")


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


def delete_channel(channel_id: int) -> bool:
    """Permanently delete a channel and its videos."""
    with get_connection() as conn:
        conn.execute("DELETE FROM processed_videos WHERE channel_db_id = ?", (channel_id,))
        cur = conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
        return cur.rowcount > 0


def toggle_channel(channel_id: int, enabled: bool):
    with get_connection() as conn:
        conn.execute(
            "UPDATE channels SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, channel_id),
        )


def list_channels() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT c.*,
               COUNT(v.id) as total_videos,
               SUM(CASE WHEN v.status='success' THEN 1 ELSE 0 END) as success_videos
               FROM channels c
               LEFT JOIN processed_videos v ON c.id = v.channel_db_id
               GROUP BY c.id
               ORDER BY c.added_at DESC"""
        ).fetchall()
        return [dict(r) for r in rows]


def get_enabled_channels() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM channels WHERE enabled = 1 ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]


def update_channel_meta(channel_db_id: int, channel_id: str = None,
                        thumbnail_url: str = None, subscriber_count: int = None):
    """Update cached channel metadata."""
    updates = []
    params = []
    if channel_id is not None:
        updates.append("channel_id = ?")
        params.append(channel_id)
    if thumbnail_url is not None:
        updates.append("thumbnail_url = ?")
        params.append(thumbnail_url)
    if subscriber_count is not None:
        updates.append("subscriber_count = ?")
        params.append(subscriber_count)
    if not updates:
        return
    params.append(channel_db_id)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE channels SET {', '.join(updates)} WHERE id = ?", params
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
    duration: int = 0,
    view_count: int = 0,
    like_count: int = 0,
    comment_count: int = 0,
    thumbnail_url: str = "",
    video_url: str = "",
    description: str = "",
    summary: str = "",
    docx_path: str = "",
):
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO processed_videos
               (video_id, channel_db_id, title, upload_date, transcript_method, status,
                duration, view_count, like_count, comment_count,
                thumbnail_url, video_url, description, summary, docx_path)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (video_id, channel_db_id, title, upload_date, transcript_method, status,
             duration, view_count, like_count, comment_count,
             thumbnail_url, video_url, description, summary, docx_path),
        )


def get_videos(
    channel_db_id: int = None,
    upload_date: str = None,
    limit: int = 100,
    offset: int = 0,
    search: str = None,
) -> list[dict]:
    """Query processed videos with optional filters."""
    conditions = []
    params = []

    if channel_db_id is not None:
        conditions.append("v.channel_db_id = ?")
        params.append(channel_db_id)
    if upload_date:
        conditions.append("v.upload_date = ?")
        params.append(upload_date)
    if search:
        conditions.append("v.title LIKE ?")
        params.append(f"%{search}%")

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.extend([limit, offset])

    with get_connection() as conn:
        rows = conn.execute(
            f"""SELECT v.*, c.name as channel_name, c.channel_url
                FROM processed_videos v
                JOIN channels c ON v.channel_db_id = c.id
                {where}
                ORDER BY v.upload_date DESC, v.processed_at DESC
                LIMIT ? OFFSET ?""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def get_video_count(channel_db_id: int = None, upload_date: str = None) -> int:
    conditions = []
    params = []
    if channel_db_id is not None:
        conditions.append("channel_db_id = ?")
        params.append(channel_db_id)
    if upload_date:
        conditions.append("upload_date = ?")
        params.append(upload_date)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    with get_connection() as conn:
        row = conn.execute(
            f"SELECT COUNT(*) FROM processed_videos {where}", params
        ).fetchone()
        return row[0]


def get_dashboard_stats() -> dict:
    today = date.today().strftime("%Y%m%d")
    with get_connection() as conn:
        total_channels = conn.execute("SELECT COUNT(*) FROM channels WHERE enabled=1").fetchone()[0]
        today_videos = conn.execute(
            "SELECT COUNT(*) FROM processed_videos WHERE upload_date=?", (today,)
        ).fetchone()[0]
        total_videos = conn.execute("SELECT COUNT(*) FROM processed_videos").fetchone()[0]
        total_success = conn.execute(
            "SELECT COUNT(*) FROM processed_videos WHERE status='success'"
        ).fetchone()[0]
        return {
            "total_channels": total_channels,
            "today_videos": today_videos,
            "total_videos": total_videos,
            "total_success": total_success,
        }


# ── Pipeline log operations ──────────────────────────────────────────────────

def add_log(level: str, message: str):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO pipeline_logs (level, message) VALUES (?, ?)",
            (level, message),
        )


def get_recent_logs(limit: int = 200) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM pipeline_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


def clear_old_logs(keep_days: int = 7):
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM pipeline_logs WHERE created_at < datetime('now', ?)",
            (f"-{keep_days} days",),
        )

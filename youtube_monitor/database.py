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
        conn.executescript(
            """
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
                transcript_text TEXT,
                local_audio_path TEXT,
                error_message TEXT,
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
        """
        )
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
        "transcript_text": "TEXT",
        "local_audio_path": "TEXT",
        "error_message": "TEXT",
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
        conn.execute(
            "DELETE FROM processed_videos WHERE channel_db_id = ?", (channel_id,)
        )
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


def update_channel_meta(
    channel_db_id: int,
    channel_id: str = None,
    thumbnail_url: str = None,
    subscriber_count: int = None,
):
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
        conn.execute(f"UPDATE channels SET {', '.join(updates)} WHERE id = ?", params)


# ── Processed video operations ───────────────────────────────────────────────


def is_video_processed(video_id: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM processed_videos WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return row is not None


def get_video_status_map(video_ids: list[str]) -> dict[str, str]:
    if not video_ids:
        return {}
    placeholders = ",".join("?" for _ in video_ids)
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT video_id, status FROM processed_videos WHERE video_id IN ({placeholders})",
            video_ids,
        ).fetchall()
    return {row["video_id"]: row["status"] for row in rows}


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
    transcript_text: str = "",
    local_audio_path: str = "",
    error_message: str = "",
    docx_path: str = "",
):
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO processed_videos
               (video_id, channel_db_id, title, upload_date, transcript_method, status,
                duration, view_count, like_count, comment_count,
                thumbnail_url, video_url, description, summary, transcript_text,
                local_audio_path, error_message, docx_path)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(video_id) DO UPDATE SET
                 channel_db_id = excluded.channel_db_id,
                 title = excluded.title,
                 upload_date = excluded.upload_date,
                 transcript_method = excluded.transcript_method,
                 status = excluded.status,
                 duration = excluded.duration,
                 view_count = excluded.view_count,
                 like_count = excluded.like_count,
                 comment_count = excluded.comment_count,
                 thumbnail_url = excluded.thumbnail_url,
                 video_url = excluded.video_url,
                 description = excluded.description,
                 summary = CASE
                     WHEN excluded.summary IS NOT NULL AND excluded.summary != '' THEN excluded.summary
                     ELSE processed_videos.summary
                 END,
                 transcript_text = CASE
                     WHEN excluded.transcript_text IS NOT NULL AND excluded.transcript_text != '' THEN excluded.transcript_text
                     ELSE processed_videos.transcript_text
                 END,
                 local_audio_path = CASE
                     WHEN excluded.local_audio_path IS NOT NULL AND excluded.local_audio_path != '' THEN excluded.local_audio_path
                     ELSE processed_videos.local_audio_path
                 END,
                 error_message = CASE
                     WHEN excluded.error_message IS NOT NULL AND excluded.error_message != '' THEN excluded.error_message
                     ELSE processed_videos.error_message
                 END,
                 docx_path = CASE
                     WHEN excluded.docx_path IS NOT NULL AND excluded.docx_path != '' THEN excluded.docx_path
                     ELSE processed_videos.docx_path
                 END,
                 processed_at = datetime('now')""",
            (
                video_id,
                channel_db_id,
                title,
                upload_date,
                transcript_method,
                status,
                duration,
                view_count,
                like_count,
                comment_count,
                thumbnail_url,
                video_url,
                description,
                summary,
                transcript_text,
                local_audio_path,
                error_message,
                docx_path,
            ),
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
            f"""SELECT
                v.id, v.video_id, v.channel_db_id, v.title, v.upload_date,
                v.duration, v.view_count, v.like_count, v.comment_count,
                v.thumbnail_url, v.video_url, v.description, v.summary,
                v.processed_at, v.transcript_method, v.status, v.docx_path,
                v.local_audio_path, v.error_message,
                LENGTH(COALESCE(v.transcript_text, '')) as content_length,
                c.name as channel_name, c.channel_url
                FROM processed_videos v
                JOIN channels c ON v.channel_db_id = c.id
                {where}
                ORDER BY v.upload_date DESC, v.processed_at DESC
                LIMIT ? OFFSET ?""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def get_video_content(video_id: str) -> Optional[dict]:
    with get_connection() as conn:
        row = conn.execute(
            """SELECT
                v.id, v.video_id, v.channel_db_id, v.title, v.upload_date,
                v.duration, v.view_count, v.like_count, v.comment_count,
                v.thumbnail_url, v.video_url, v.description, v.summary,
                v.transcript_text, v.transcript_method, v.status,
                v.local_audio_path, v.error_message, v.processed_at,
                c.name as channel_name, c.channel_url
               FROM processed_videos v
               JOIN channels c ON v.channel_db_id = c.id
               WHERE v.video_id = ?
               LIMIT 1""",
            (video_id,),
        ).fetchone()
        return dict(row) if row else None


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
        total_channels = conn.execute(
            "SELECT COUNT(*) FROM channels WHERE enabled=1"
        ).fetchone()[0]
        today_videos = conn.execute(
            "SELECT COUNT(*) FROM processed_videos WHERE upload_date=?", (today,)
        ).fetchone()[0]
        total_videos = conn.execute("SELECT COUNT(*) FROM processed_videos").fetchone()[
            0
        ]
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

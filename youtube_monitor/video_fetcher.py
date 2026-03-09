"""Fetch recent videos from YouTube channels using yt-dlp (no API key required)."""

import logging
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


def fetch_recent_videos(channel_url: str, days_back: int = 1, max_videos: int = 20) -> list[dict]:
    """
    Fetch videos published within the last `days_back` days from a YouTube channel.

    Returns a list of dicts with keys:
        id, title, upload_date (YYYYMMDD), url, duration (seconds), description
    """
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        raise RuntimeError("yt-dlp not installed. Run: pip install yt-dlp")

    cutoff = (date.today() - timedelta(days=days_back)).strftime("%Y%m%d")
    logger.info(f"Fetching videos from {channel_url} since {cutoff}")

    # Normalize URL to /videos tab to get upload playlist
    videos_url = _normalize_channel_url(channel_url)

    ydl_opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "dateafter": cutoff,
        "playlistend": max_videos if max_videos > 0 else None,
    }

    videos = []
    with YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(videos_url, download=False)
        except Exception as e:
            logger.error(f"Failed to fetch channel {channel_url}: {e}")
            return []

        if not info:
            return []

        entries = info.get("entries", [])
        if not entries:
            # Sometimes ydl returns a single video
            entries = [info]

        for entry in entries:
            if not entry:
                continue

            video_id = entry.get("id") or entry.get("url", "").split("v=")[-1]
            upload_date = entry.get("upload_date", "")

            # Filter by date (yt-dlp dateafter sometimes includes older videos)
            if upload_date and upload_date < cutoff:
                continue

            url = entry.get("url") or entry.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}"
            if not url.startswith("http"):
                url = f"https://www.youtube.com/watch?v={video_id}"

            # Best thumbnail: pick highest resolution available
            thumbnails = entry.get("thumbnails") or []
            thumbnail_url = ""
            if thumbnails:
                thumbnail_url = thumbnails[-1].get("url", "")
            elif entry.get("thumbnail"):
                thumbnail_url = entry.get("thumbnail", "")
            if not thumbnail_url and video_id:
                thumbnail_url = f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"

            videos.append({
                "id": video_id,
                "title": entry.get("title", "Unknown Title"),
                "upload_date": upload_date,
                "url": url,
                "duration": entry.get("duration") or 0,
                "description": entry.get("description", ""),
                "view_count": entry.get("view_count") or 0,
                "like_count": entry.get("like_count") or 0,
                "comment_count": entry.get("comment_count") or 0,
                "thumbnail_url": thumbnail_url,
            })

    logger.info(f"Found {len(videos)} new video(s) from {channel_url}")
    return videos


def get_video_metadata(video_url: str) -> Optional[dict]:
    """Fetch full metadata for a single video."""
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        return None

    ydl_opts = {"quiet": True, "no_warnings": True}
    with YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(video_url, download=False)
            video_id = info.get("id", "")
            thumbnails = info.get("thumbnails") or []
            thumbnail_url = thumbnails[-1].get("url", "") if thumbnails else info.get("thumbnail", "")
            if not thumbnail_url and video_id:
                thumbnail_url = f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"
            return {
                "id": video_id,
                "title": info.get("title"),
                "upload_date": info.get("upload_date"),
                "duration": info.get("duration") or 0,
                "description": info.get("description", ""),
                "uploader": info.get("uploader", ""),
                "uploader_url": info.get("uploader_url", ""),
                "view_count": info.get("view_count") or 0,
                "like_count": info.get("like_count") or 0,
                "comment_count": info.get("comment_count") or 0,
                "thumbnail_url": thumbnail_url,
                "url": video_url,
            }
        except Exception as e:
            logger.error(f"Failed to get metadata for {video_url}: {e}")
            return None


def download_audio(video_url: str, output_path: str) -> Optional[str]:
    """
    Download audio from a YouTube video and save as MP3.

    Args:
        video_url: YouTube video URL
        output_path: Directory or full path (without extension) to save audio

    Returns:
        Path to the downloaded audio file, or None on failure.
    """
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        return None

    import os
    from pathlib import Path

    out_template = str(output_path) + ".%(ext)s"

    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }
        ],
    }

    with YoutubeDL(ydl_opts) as ydl:
        try:
            ydl.download([video_url])
        except Exception as e:
            logger.error(f"Audio download failed for {video_url}: {e}")
            return None

    mp3_path = str(output_path) + ".mp3"
    if Path(mp3_path).exists():
        return mp3_path

    logger.error(f"Audio file not found after download: {mp3_path}")
    return None


def _normalize_channel_url(url: str) -> str:
    """Ensure URL points to the channel's uploads playlist."""
    url = url.rstrip("/")
    # If already pointing to a specific section, return as-is
    if "/videos" in url or "/shorts" in url or "list=" in url:
        return url
    # Append /videos to get the uploads tab
    return url + "/videos"

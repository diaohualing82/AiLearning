"""
Daily scheduling and pipeline orchestration for YouTube Channel Monitor.

The main pipeline:
  1. Get enabled channels from DB
  2. Fetch today's new videos via yt-dlp
  3. Extract transcript (3-tier fallback)
  4. Summarize with AI
  5. Generate per-channel DOCX report
  6. Mark videos as processed in DB
"""

import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Callable

logger = logging.getLogger(__name__)

# Optional callback for streaming log lines to web clients
_log_callback: Optional[Callable[[str, str], None]] = None


def set_log_callback(cb: Callable[[str, str], None]):
    """Register a callback(level, message) for real-time log streaming."""
    global _log_callback
    _log_callback = cb


def _log(level: str, message: str):
    getattr(logger, level.lower(), logger.info)(message)
    if _log_callback:
        try:
            _log_callback(level, message)
        except Exception:
            pass
    # Also persist to DB
    try:
        import database as db

        db.add_log(level.upper(), message)
    except Exception:
        pass


def run_pipeline(config: dict, progress_callback: Optional[Callable] = None):
    """
    Execute the full monitoring pipeline for all enabled channels.

    Args:
        config: Application configuration dict
        progress_callback: Optional callback(channel_name, video_title, status)
    """
    import database as db
    from video_fetcher import fetch_recent_videos
    from transcript_extractor import extract_transcript
    from summarizer import summarize
    from document_generator import generate_channel_report

    report_date = date.today()
    days_back = config.get("fetch", {}).get("days_back", 1)
    max_videos = config.get("fetch", {}).get("max_videos_per_channel", 20)
    retry_non_success = config.get("fetch", {}).get("retry_non_success", True)
    retry_statuses = set(
        config.get("fetch", {}).get("retry_statuses", ["no_content", "failed"])
    )
    output_dir = config.get("output_dir", "~/youtube_monitor_reports")

    channels = db.get_enabled_channels()
    if not channels:
        _log("WARNING", "No channels configured.")
        return

    _log("INFO", f"Pipeline started | {len(channels)} channel(s) | {report_date}")

    total_videos = 0
    total_success = 0
    total_failed = 0

    for channel in channels:
        channel_name = channel["name"]
        channel_url = channel["channel_url"]
        channel_db_id = channel["id"]

        _log("INFO", f"{'='*50}")
        _log("INFO", f"Channel: {channel_name}")
        _log("INFO", f"URL: {channel_url}")

        try:
            videos = fetch_recent_videos(
                channel_url, days_back=days_back, max_videos=max_videos
            )
        except Exception as e:
            _log("ERROR", f"Failed to fetch videos for {channel_name}: {e}")
            continue

        if not videos:
            _log("INFO", f"No new videos found for {channel_name}")
            continue

        # Filter already processed videos (optionally retry non-success records)
        status_map = db.get_video_status_map([v["id"] for v in videos])
        new_videos = []
        skipped = 0
        retried = 0
        for video in videos:
            prev_status = status_map.get(video["id"])
            if prev_status is None:
                new_videos.append(video)
                continue
            if retry_non_success and prev_status in retry_statuses:
                new_videos.append(video)
                retried += 1
                continue
            skipped += 1

        if skipped:
            _log("INFO", f"Skipping {skipped} already-processed video(s)")
        if retried:
            _log("INFO", f"Retrying {retried} previously non-success video(s)")

        if not new_videos:
            _log("INFO", "All videos already processed.")
            continue

        _log("INFO", f"Processing {len(new_videos)} video(s)...")

        channel_video_results = []
        channel_docx_path = ""

        for video in new_videos:
            video_id = video["id"]
            title = video["title"]
            total_videos += 1

            _log("INFO", f"  ▶ {title}")

            transcript = ""
            transcript_method = "no_content"
            summary_text = ""
            status = "no_content"
            error_message = ""

            try:
                transcript, transcript_method = extract_transcript(
                    video_id, video["url"], config
                )
                _log(
                    "INFO",
                    f"    Transcript: {transcript_method} ({len(transcript)} chars)",
                )
                summary_text = summarize(transcript, title, config)
                status = "success"
                total_success += 1
                _log("INFO", f"    ✓ Summary generated")

            except RuntimeError as e:
                _log("WARNING", f"    ✗ No transcript: {e}")
                status = "no_content"
                error_message = str(e)
                total_failed += 1

            except Exception as e:
                _log("ERROR", f"    ✗ Error: {e}")
                status = "failed"
                error_message = str(e)
                total_failed += 1

            if progress_callback:
                try:
                    progress_callback(channel_name, title, status)
                except Exception:
                    pass

            # Record in DB with full metadata
            db.mark_video_processed(
                video_id=video_id,
                channel_db_id=channel_db_id,
                title=title,
                upload_date=video.get("upload_date", ""),
                transcript_method=transcript_method,
                status=status,
                duration=video.get("duration", 0),
                view_count=video.get("view_count", 0),
                like_count=video.get("like_count", 0),
                comment_count=video.get("comment_count", 0),
                thumbnail_url=video.get("thumbnail_url", ""),
                video_url=video.get("url", ""),
                description=(video.get("description") or "")[:500],
                summary=summary_text,
                transcript_text=transcript,
                error_message=error_message,
            )

            channel_video_results.append(
                {
                    "title": title,
                    "url": video.get("url", ""),
                    "upload_date": video.get("upload_date", ""),
                    "duration": video.get("duration", 0),
                    "view_count": video.get("view_count", 0),
                    "like_count": video.get("like_count", 0),
                    "comment_count": video.get("comment_count", 0),
                    "thumbnail_url": video.get("thumbnail_url", ""),
                    "transcript_method": transcript_method,
                    "summary": summary_text,
                    "status": status,
                }
            )

        # Generate DOCX report for this channel
        if channel_video_results:
            try:
                channel_docx_path = generate_channel_report(
                    channel_name=channel_name,
                    videos=channel_video_results,
                    output_dir=output_dir,
                    report_date=report_date,
                )
                _log("INFO", f"  Report saved: {channel_docx_path}")

                # Update docx_path for all videos in this batch
                import database as db2

                for v_result in channel_video_results:
                    try:
                        with db2.get_connection() as conn:
                            conn.execute(
                                "UPDATE processed_videos SET docx_path=? WHERE video_id=?",
                                (
                                    channel_docx_path,
                                    v_result.get("url", "").split("v=")[-1],
                                ),
                            )
                    except Exception:
                        pass

            except Exception as e:
                _log("ERROR", f"  Failed to generate report for {channel_name}: {e}")

    _log("INFO", f"{'='*50}")
    _log(
        "INFO",
        f"Pipeline complete: {total_success} succeeded, {total_failed} failed out of {total_videos} total",
    )
    _log("INFO", f"Reports saved to: {output_dir}")


def start_scheduler(config: dict):
    """Start the APScheduler daily job runner (blocking)."""
    try:
        from apscheduler.schedulers.blocking import BlockingScheduler
    except ImportError:
        print("APScheduler not installed. Run: pip install APScheduler")
        sys.exit(1)

    schedule_time = config.get("schedule_time", "08:00")
    hour, minute = [int(x) for x in schedule_time.split(":")]

    scheduler = BlockingScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        func=run_pipeline,
        args=[config],
        trigger="cron",
        hour=hour,
        minute=minute,
        id="daily_youtube_monitor",
        name="YouTube Channel Monitor",
        replace_existing=True,
    )

    next_run = (
        scheduler.get_jobs()[0].next_run_time if scheduler.get_jobs() else "unknown"
    )
    _log("INFO", f"Scheduler started. Daily run at {schedule_time} (Asia/Shanghai)")
    _log("INFO", f"Next run: {next_run}")

    try:
        scheduler.start()
    except KeyboardInterrupt:
        _log("INFO", "Scheduler stopped by user.")
        scheduler.shutdown()

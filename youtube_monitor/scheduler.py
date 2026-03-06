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
from typing import Optional

logger = logging.getLogger(__name__)


def run_pipeline(config: dict, force_date: Optional[str] = None):
    """
    Execute the full monitoring pipeline for all enabled channels.

    Args:
        config: Application configuration dict
        force_date: Override date string (YYYYMMDD) for testing
    """
    import database as db
    from video_fetcher import fetch_recent_videos
    from transcript_extractor import extract_transcript
    from summarizer import summarize
    from document_generator import generate_channel_report

    report_date = date.today()
    days_back = config.get("fetch", {}).get("days_back", 1)
    max_videos = config.get("fetch", {}).get("max_videos_per_channel", 20)
    output_dir = config.get("output_dir", "~/youtube_monitor_reports")

    channels = db.get_enabled_channels()
    if not channels:
        logger.warning("No channels configured. Use 'python main.py add <url>' to add channels.")
        return

    logger.info(f"Starting pipeline for {len(channels)} channel(s) | {report_date}")

    total_videos = 0
    total_success = 0
    total_failed = 0

    for channel in channels:
        channel_name = channel["name"]
        channel_url = channel["channel_url"]
        channel_db_id = channel["id"]

        logger.info(f"\n{'='*60}")
        logger.info(f"Channel: {channel_name} ({channel_url})")
        logger.info(f"{'='*60}")

        try:
            videos = fetch_recent_videos(channel_url, days_back=days_back, max_videos=max_videos)
        except Exception as e:
            logger.error(f"Failed to fetch videos for {channel_name}: {e}")
            continue

        if not videos:
            logger.info(f"No new videos found for {channel_name}")
            continue

        # Filter already processed videos
        new_videos = [v for v in videos if not db.is_video_processed(v["id"])]
        skipped = len(videos) - len(new_videos)
        if skipped:
            logger.info(f"Skipping {skipped} already-processed video(s)")

        if not new_videos:
            logger.info("All videos already processed.")
            continue

        logger.info(f"Processing {len(new_videos)} new video(s)...")

        channel_video_results = []

        for video in new_videos:
            video_id = video["id"]
            title = video["title"]
            total_videos += 1

            logger.info(f"\n  Video: {title}")
            logger.info(f"  URL: {video['url']}")

            transcript_method = "no_content"
            summary_text = ""
            status = "no_content"

            try:
                transcript, transcript_method = extract_transcript(
                    video_id, video["url"], config
                )
                summary_text = summarize(transcript, title, config)
                status = "success"
                total_success += 1
                logger.info(f"  ✓ Done [{transcript_method}]")

            except RuntimeError as e:
                # All transcript methods failed
                logger.warning(f"  ✗ No transcript: {e}")
                status = "no_content"
                total_failed += 1

            except Exception as e:
                logger.error(f"  ✗ Processing error: {e}")
                status = "failed"
                total_failed += 1

            # Record in DB
            db.mark_video_processed(
                video_id=video_id,
                channel_db_id=channel_db_id,
                title=title,
                upload_date=video.get("upload_date", ""),
                transcript_method=transcript_method,
                status=status,
            )

            channel_video_results.append({
                "title": title,
                "url": video["url"],
                "upload_date": video.get("upload_date", ""),
                "duration": video.get("duration", 0),
                "transcript_method": transcript_method,
                "summary": summary_text,
                "status": status,
            })

        # Generate DOCX report for this channel
        if channel_video_results:
            try:
                doc_path = generate_channel_report(
                    channel_name=channel_name,
                    videos=channel_video_results,
                    output_dir=output_dir,
                    report_date=report_date,
                )
                logger.info(f"\n  Report saved: {doc_path}")
            except Exception as e:
                logger.error(f"  Failed to generate report for {channel_name}: {e}")

    logger.info(f"\n{'='*60}")
    logger.info(f"Pipeline complete: {total_success} succeeded, {total_failed} failed, {total_videos} total")
    logger.info(f"Reports saved to: {output_dir}")
    logger.info(f"{'='*60}\n")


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

    next_run = scheduler.get_jobs()[0].next_run_time if scheduler.get_jobs() else "unknown"
    logger.info(f"Scheduler started. Daily run at {schedule_time} (Asia/Shanghai)")
    logger.info(f"Next run: {next_run}")
    logger.info("Press Ctrl+C to stop.")

    try:
        scheduler.start()
    except KeyboardInterrupt:
        logger.info("Scheduler stopped by user.")
        scheduler.shutdown()

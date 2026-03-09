"""
Transcript extraction pipeline:

  Tier 1: youtube-transcript-api
  Tier 2: Gemini API audio transcription
  Tier 3: 阿里云百炼 ASR
  Tier 4: FunASR local transcription
  Tier 5: 火山引擎 ASR
"""

import logging
import os
import time
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

TRANSCRIPT_METHOD_API = "transcript_api"
TRANSCRIPT_METHOD_GEMINI = "gemini_audio"
TRANSCRIPT_METHOD_BAILIAN = "bailian_asr"
TRANSCRIPT_METHOD_FUNASR = "funasr_local"
TRANSCRIPT_METHOD_VOLC = "volcengine_asr"


def extract_transcript(video_id: str, video_url: str, config: dict) -> Tuple[str, str]:
    """
    Extract transcript text from a YouTube video using a fallback pipeline.

    Returns:
        (transcript_text, method_used)

    Raises:
        RuntimeError: If all methods fail.
    """
    pref_lang = config.get("language", "zh")

    # ── Tier 1: youtube-transcript-api ────────────────────────────────────────
    logger.info(f"[{video_id}] Tier 1: Trying youtube-transcript-api...")
    text = _try_transcript_api(video_id, pref_lang)
    if text:
        logger.info(
            f"[{video_id}] ✓ Transcript obtained via youtube-transcript-api ({len(text)} chars)"
        )
        return text, TRANSCRIPT_METHOD_API

    # Need audio for Tier 2 and 3
    audio_path = _download_audio(video_id, video_url, config)

    # ── Tier 2: Gemini API ─────────────────────────────────────────────────────
    if audio_path:
        logger.info(f"[{video_id}] Tier 2: Trying Gemini API transcription...")
        from audio_transcriber import transcribe_with_gemini

        text = transcribe_with_gemini(audio_path, config)
        if text:
            _cleanup_audio(audio_path)
            logger.info(
                f"[{video_id}] ✓ Transcript obtained via Gemini ({len(text)} chars)"
            )
            return text, TRANSCRIPT_METHOD_GEMINI

    # ── Tier 3: 阿里云百炼 ASR ────────────────────────────────────────────────
    if audio_path:
        logger.info(f"[{video_id}] Tier 3: Trying 阿里云百炼 ASR...")
        from audio_transcriber import transcribe_with_bailian

        text = transcribe_with_bailian(audio_path, config)
        if text:
            _cleanup_audio(audio_path)
            logger.info(
                f"[{video_id}] ✓ Transcript obtained via 阿里云百炼 ASR ({len(text)} chars)"
            )
            return text, TRANSCRIPT_METHOD_BAILIAN

    if audio_path:
        logger.info(f"[{video_id}] Tier 4: Trying FunASR local transcription...")
        from audio_transcriber import transcribe_with_funasr

        text = transcribe_with_funasr(audio_path, config)
        if text:
            _cleanup_audio(audio_path)
            logger.info(
                f"[{video_id}] ✓ Transcript obtained via FunASR ({len(text)} chars)"
            )
            return text, TRANSCRIPT_METHOD_FUNASR

    # ── Tier 5: 火山引擎 ASR ──────────────────────────────────────────────────
    if audio_path:
        logger.info(f"[{video_id}] Tier 5: Trying 火山引擎 ASR...")
        from audio_transcriber import transcribe_with_volcengine

        text = transcribe_with_volcengine(audio_path, config)
        _cleanup_audio(audio_path)
        if text:
            logger.info(
                f"[{video_id}] ✓ Transcript obtained via 火山引擎 ASR ({len(text)} chars)"
            )
            return text, TRANSCRIPT_METHOD_VOLC

    raise RuntimeError(
        f"All transcript extraction methods failed for video {video_id}. "
        "Check API keys and network connectivity."
    )


def _try_transcript_api(video_id: str, pref_lang: str) -> Optional[str]:
    """Attempt to get transcript via youtube-transcript-api."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        from youtube_transcript_api._errors import (
            TranscriptsDisabled,
            NoTranscriptFound,
            VideoUnavailable,
        )
    except ImportError:
        logger.error(
            "youtube-transcript-api not installed. Run: pip install youtube-transcript-api"
        )
        return None

    # Language priority list based on preference
    lang_priority = _build_lang_priority(pref_lang)

    try:
        # Try preferred languages first
        try:
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        except (TranscriptsDisabled, VideoUnavailable) as e:
            logger.info(f"Transcripts unavailable: {e}")
            return None

        # Try manually created transcripts first, then auto-generated
        for created_manually in (True, False):
            for lang in lang_priority:
                try:
                    if created_manually:
                        t = transcript_list.find_manually_created_transcript([lang])
                    else:
                        t = transcript_list.find_generated_transcript([lang])
                    segments = t.fetch()
                    return _segments_to_text(segments)
                except Exception:
                    continue

        # Last resort: get whatever is available
        try:
            transcripts = list(transcript_list)
            if transcripts:
                segments = transcripts[0].fetch()
                return _segments_to_text(segments)
        except Exception:
            pass

    except Exception as e:
        logger.debug(f"youtube-transcript-api error for {video_id}: {e}")

    return None


def _build_lang_priority(pref_lang: str) -> list[str]:
    """Build language code priority list."""
    if pref_lang.startswith("zh"):
        return ["zh", "zh-Hans", "zh-Hant", "zh-CN", "zh-TW", "en"]
    return [pref_lang, "en", "zh", "zh-Hans"]


def _segments_to_text(segments: list) -> str:
    """Convert transcript segments to plain text."""
    parts = []
    for seg in segments:
        text = (
            seg.get("text", "").strip()
            if isinstance(seg, dict)
            else getattr(seg, "text", "").strip()
        )
        if text:
            parts.append(text)
    return " ".join(parts)


def _download_audio(video_id: str, video_url: str, config: dict) -> Optional[str]:
    """Download audio for the video. Returns path without extension."""
    temp_dir = config.get("transcript", {}).get(
        "temp_audio_dir", "/tmp/youtube_monitor_audio"
    )
    Path(temp_dir).mkdir(parents=True, exist_ok=True)

    output_base = str(Path(temp_dir) / video_id)

    # Check if already downloaded (mp3)
    if Path(output_base + ".mp3").exists():
        return output_base + ".mp3"

    logger.info(f"[{video_id}] Downloading audio...")
    from video_fetcher import download_audio

    audio_path = download_audio(video_url, output_base)

    if audio_path:
        logger.info(f"[{video_id}] Audio downloaded: {audio_path}")
    else:
        logger.warning(
            f"[{video_id}] Audio download failed (ffmpeg may not be installed)"
        )

    return audio_path


def _cleanup_audio(audio_path: Optional[str]):
    """Remove temporary audio file."""
    if audio_path and Path(audio_path).exists():
        try:
            Path(audio_path).unlink()
        except Exception:
            pass

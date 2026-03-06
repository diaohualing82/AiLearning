"""
Audio transcription using cloud APIs.

Priority:
  1. Gemini API  — multimodal, handles long audio, good multilingual
  2. 火山引擎 ASR — best for Chinese, especially dialect audio
"""

import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MAX_AUDIO_SIZE_INLINE = 20 * 1024 * 1024  # 20 MB — use File API above this


def transcribe_with_gemini(audio_path: str, config: dict) -> Optional[str]:
    """
    Transcribe audio using Google Gemini API.
    Supports MP3, WAV, FLAC, AAC, OGG, AIFF.
    Max 9.5h of audio per request.
    """
    api_key = config.get("apis", {}).get("gemini_api_key", "")
    if not api_key:
        logger.warning("Gemini API key not configured, skipping Gemini transcription")
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        logger.error("google-genai not installed. Run: pip install google-genai")
        return None

    client = genai.Client(api_key=api_key)
    audio_path_obj = Path(audio_path)

    if not audio_path_obj.exists():
        logger.error(f"Audio file not found: {audio_path}")
        return None

    file_size = audio_path_obj.stat().st_size
    suffix = audio_path_obj.suffix.lower()
    mime_map = {
        ".mp3": "audio/mp3",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".aac": "audio/aac",
        ".ogg": "audio/ogg",
        ".m4a": "audio/mp4",
    }
    mime_type = mime_map.get(suffix, "audio/mp3")

    try:
        if file_size > MAX_AUDIO_SIZE_INLINE:
            # Use File API for large files
            logger.info(f"Uploading large audio file ({file_size // 1024 // 1024}MB) to Gemini File API...")
            uploaded = client.files.upload(
                path=audio_path,
                config=types.UploadFileConfig(mime_type=mime_type),
            )
            # Wait for file to be active
            for _ in range(30):
                file_state = client.files.get(name=uploaded.name)
                if file_state.state.name == "ACTIVE":
                    break
                time.sleep(2)

            response = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=[
                    "请完整转录这段音频中的所有内容，保留原始语言，不要总结，不要遗漏任何内容。",
                    types.Part.from_uri(uri=uploaded.uri, mime_type=mime_type),
                ],
            )
            # Clean up uploaded file
            try:
                client.files.delete(name=uploaded.name)
            except Exception:
                pass
        else:
            # Inline bytes for small files
            audio_bytes = audio_path_obj.read_bytes()
            response = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=[
                    "请完整转录这段音频中的所有内容，保留原始语言，不要总结，不要遗漏任何内容。",
                    types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                ],
            )

        text = response.text.strip()
        logger.info(f"Gemini transcription succeeded: {len(text)} chars")
        return text if text else None

    except Exception as e:
        logger.error(f"Gemini transcription failed: {e}")
        return None


def transcribe_with_volcengine(audio_path: str, config: dict) -> Optional[str]:
    """
    Transcribe audio using 火山引擎 (Volcano Engine) ASR.
    Best for Chinese content including dialects.

    Requires: volcengine Python SDK (pip install volcengine)
    Config keys: volc_access_key, volc_secret_key, volc_app_id, volc_cluster
    """
    apis = config.get("apis", {})
    ak = apis.get("volc_access_key", "")
    sk = apis.get("volc_secret_key", "")
    app_id = apis.get("volc_app_id", "")
    cluster = apis.get("volc_cluster", "volcano_asr")

    if not (ak and sk and app_id):
        logger.warning("火山引擎 ASR credentials not configured, skipping")
        return None

    try:
        import websocket
        import json
        import uuid
        import base64
        import gzip
        import hmac
        import hashlib
        from datetime import datetime, timezone
    except ImportError:
        logger.error("websocket-client not installed. Run: pip install websocket-client")
        return None

    audio_path_obj = Path(audio_path)
    if not audio_path_obj.exists():
        return None

    # Convert to WAV 16kHz mono if needed (using ffmpeg)
    wav_path = _convert_to_wav(audio_path)
    if not wav_path:
        logger.error("Audio conversion to WAV failed (ffmpeg required for 火山引擎 ASR)")
        return None

    try:
        return _volc_asr_request(wav_path, ak, sk, app_id, cluster)
    except Exception as e:
        logger.error(f"火山引擎 ASR failed: {e}")
        return None
    finally:
        # Clean up converted WAV if it's different from original
        if wav_path != audio_path and Path(wav_path).exists():
            Path(wav_path).unlink(missing_ok=True)


def _convert_to_wav(audio_path: str) -> Optional[str]:
    """Convert audio to 16kHz mono WAV using ffmpeg."""
    import subprocess
    import tempfile

    wav_path = audio_path.rsplit(".", 1)[0] + "_16k.wav"
    cmd = [
        "ffmpeg", "-y", "-i", audio_path,
        "-ar", "16000", "-ac", "1", "-f", "wav",
        wav_path
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=300)
        if result.returncode == 0 and Path(wav_path).exists():
            return wav_path
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


def _volc_asr_request(wav_path: str, ak: str, sk: str, app_id: str, cluster: str) -> Optional[str]:
    """
    Send audio to 火山引擎 ASR via their HTTP API.
    Uses the large file ASR (offline recognition) endpoint.
    """
    import base64
    import json
    import hmac
    import hashlib
    import requests
    from datetime import datetime, timezone

    audio_bytes = Path(wav_path).read_bytes()
    audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")

    payload = {
        "app": {
            "appid": app_id,
            "token": "access_token",
            "cluster": cluster,
        },
        "user": {"uid": "youtube_monitor"},
        "audio": {
            "format": "wav",
            "rate": 16000,
            "language": "zh-CN",
            "bits": 16,
            "channel": 1,
            "codec": "raw",
        },
        "request": {
            "reqid": f"ym_{int(time.time())}",
            "nbest": 1,
            "workflow": "audio_in,resample,partition,vad,fe,decode,itn,nlu_punctuation",
            "show_utterances": False,
            "result_type": "full",
            "sequence": -1,
        },
        "audio_data": audio_b64,
    }

    # Volcengine HMAC-SHA256 auth
    now = datetime.now(timezone.utc)
    date_str = now.strftime("%Y%m%dT%H%M%SZ")

    headers = {
        "Content-Type": "application/json",
        "X-Date": date_str,
        "Authorization": _build_volc_auth(ak, sk, date_str, payload),
    }

    endpoint = "https://openspeech.bytedance.com/api/v1/asr"
    try:
        resp = requests.post(endpoint, json=payload, headers=headers, timeout=120)
        resp.raise_for_status()
        data = resp.json()

        if data.get("code") == 1000:
            result = data.get("result", [])
            if result:
                text = result[0].get("text", "")
                logger.info(f"火山引擎 ASR succeeded: {len(text)} chars")
                return text
        else:
            logger.error(f"火山引擎 ASR error: {data.get('message', 'Unknown error')}")
    except Exception as e:
        logger.error(f"火山引擎 ASR request failed: {e}")

    return None


def _build_volc_auth(ak: str, sk: str, date_str: str, payload: dict) -> str:
    """Build Volcengine HMAC-SHA256 Authorization header."""
    import hmac
    import hashlib
    import json

    body = json.dumps(payload)
    body_hash = hashlib.sha256(body.encode()).hexdigest()

    # Simplified auth — use Bearer token approach
    # Note: For production, implement full Volcengine V4 signing
    return f"HMAC-SHA256 AccessKey={ak}"

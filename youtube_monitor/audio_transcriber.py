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
_FUNASR_MODEL_CACHE = {}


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
            logger.info(
                f"Uploading large audio file ({file_size // 1024 // 1024}MB) to Gemini File API..."
            )
            uploaded = client.files.upload(
                file=audio_path,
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
                    uploaded,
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

        text = (response.text or "").strip()
        logger.info(f"Gemini transcription succeeded: {len(text)} chars")
        return text if text else None

    except Exception as e:
        logger.error(f"Gemini transcription failed: {e}")
        return None


def transcribe_with_bailian(audio_path: str, config: dict) -> Optional[str]:
    apis = config.get("apis", {})
    api_key = apis.get("bailian_api_key") or os.environ.get("DASHSCOPE_API_KEY", "")
    configured_model = apis.get("bailian_asr_model", "paraformer-realtime-v2")
    model = configured_model
    if configured_model == "fun-asr":
        model = "paraformer-realtime-v2"
        logger.warning(
            "当前使用本地音频流识别，bailian_asr_model=fun-asr 会失败，已自动回退 paraformer-realtime-v2"
        )
    if not api_key:
        logger.warning("阿里云百炼 ASR API key not configured, skipping")
        return None

    audio_path_obj = Path(audio_path)
    if not audio_path_obj.exists():
        logger.error(f"Audio file not found: {audio_path}")
        return None

    try:
        import dashscope
        from dashscope.audio.asr import Recognition, RecognitionCallback
    except ImportError:
        logger.error("dashscope not installed. Run: pip install dashscope")
        return None

    dashscope.api_key = api_key
    if apis.get("bailian_region", "") == "intl":
        dashscope.base_http_api_url = "https://dashscope-intl.aliyuncs.com/api/v1"
        dashscope.base_websocket_api_url = (
            "wss://dashscope-intl.aliyuncs.com/api-ws/v1/inference"
        )
    else:
        dashscope.base_http_api_url = "https://dashscope.aliyuncs.com/api/v1"
        dashscope.base_websocket_api_url = (
            "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
        )

    class _BailianCallback(RecognitionCallback):
        def __init__(self):
            self.parts: list[str] = []
            self.error: str = ""

        def on_event(self, result) -> None:
            text = ""
            if hasattr(result, "get_sentence"):
                try:
                    sentence = result.get_sentence()
                    if sentence and isinstance(sentence, dict):
                        text = str(
                            sentence.get("text") or sentence.get("sentence") or ""
                        ).strip()
                except Exception:
                    text = ""
            if text:
                self.parts.append(text)

        def on_error(self, message) -> None:
            self.error = str(message)

        def on_close(self) -> None:
            return None

        def on_complete(self) -> None:
            return None

    def _extract_text(result) -> str:
        if result is None:
            return ""
        if isinstance(result, str):
            return result.strip()
        if isinstance(result, dict):
            output = result.get("output")
            if isinstance(output, dict):
                for key in ("text", "sentence", "transcript"):
                    if output.get(key):
                        return str(output.get(key)).strip()
                if isinstance(output.get("sentences"), list):
                    merged = " ".join(
                        str(x.get("text", "")).strip()
                        for x in output["sentences"]
                        if isinstance(x, dict)
                    ).strip()
                    if merged:
                        return merged
        if hasattr(result, "get_sentence"):
            try:
                sentence = result.get_sentence()
                if sentence and isinstance(sentence, dict):
                    text = sentence.get("text") or sentence.get("sentence", "")
                    if text:
                        return str(text).strip()
            except Exception:
                pass
        output = None
        try:
            output = object.__getattribute__(result, "output")
        except Exception:
            try:
                output = result["output"]
            except Exception:
                output = None
        if isinstance(output, dict):
            for key in ("text", "sentence", "transcript"):
                if output.get(key):
                    return str(output.get(key)).strip()
            if isinstance(output.get("sentences"), list):
                merged = " ".join(
                    str(x.get("text", "")).strip()
                    for x in output["sentences"]
                    if isinstance(x, dict)
                ).strip()
                if merged:
                    return merged
        to_dict_callable = None
        try:
            to_dict_callable = object.__getattribute__(result, "to_dict")
        except Exception:
            to_dict_callable = None
        if callable(to_dict_callable):
            try:
                data = to_dict_callable()
                if isinstance(data, dict):
                    text = (
                        data.get("output", {}).get("text")
                        if isinstance(data.get("output"), dict)
                        else ""
                    )
                    if text:
                        return str(text).strip()
            except Exception:
                pass
        return ""

    normalized_audio_path = _convert_to_wav(audio_path) or audio_path
    callback = _BailianCallback()

    task = None
    for kwargs in (
        {
            "model": model,
            "callback": callback,
            "format": "wav",
            "sample_rate": 16000,
        },
        {"model": model, "callback": callback, "format": "mp3", "sample_rate": 16000},
    ):
        try:
            task = Recognition(**kwargs)
            break
        except Exception as e:
            logger.debug(f"阿里云百炼 ASR init attempt failed: {e}")
            task = None
    if task is None:
        logger.error("阿里云百炼 ASR initialization failed")
        return None

    result = None
    try:
        for payload in (
            {"audio": str(normalized_audio_path)},
            {"file": str(normalized_audio_path)},
            {"input": str(normalized_audio_path)},
        ):
            try:
                result = task.call(**payload)
                break
            except TypeError:
                continue
        if result is None:
            result = task.call(str(normalized_audio_path))
    except Exception as e:
        logger.error(f"阿里云百炼 ASR request failed: {e}")
        return None
    finally:
        if normalized_audio_path != audio_path and Path(normalized_audio_path).exists():
            Path(normalized_audio_path).unlink(missing_ok=True)

    if callback.error:
        logger.error(f"阿里云百炼 ASR callback error: {callback.error}")

    callback_text = " ".join([x for x in callback.parts if x]).strip()
    if callback_text:
        logger.info(f"阿里云百炼 ASR succeeded: {len(callback_text)} chars")
        return callback_text

    text = _extract_text(result)
    if text:
        logger.info(f"阿里云百炼 ASR succeeded: {len(text)} chars")
        return text
    logger.warning("阿里云百炼 ASR returned empty text")
    return None


def transcribe_with_funasr(audio_path: str, config: dict) -> Optional[str]:
    transcript_cfg = config.get("transcript", {})
    if transcript_cfg.get("funasr_enabled", True) is False:
        logger.info("FunASR disabled by config, skipping")
        return None

    audio_path_obj = Path(audio_path)
    if not audio_path_obj.exists():
        logger.error(f"Audio file not found: {audio_path}")
        return None

    try:
        from funasr import AutoModel
    except ImportError:
        logger.error("funasr not installed. Run: pip install funasr")
        return None

    try:
        from funasr.utils.postprocess_utils import rich_transcription_postprocess
    except ImportError:
        rich_transcription_postprocess = None

    model_name = transcript_cfg.get("funasr_model", "paraformer-zh")
    punc_model = transcript_cfg.get("funasr_punc_model", "ct-punc")
    vad_model = transcript_cfg.get("funasr_vad_model", "fsmn-vad")
    device = transcript_cfg.get("funasr_device", "auto")
    batch_size_s = int(transcript_cfg.get("funasr_batch_size_s", 8))
    use_itn = bool(transcript_cfg.get("funasr_use_itn", True))
    merge_vad = bool(transcript_cfg.get("funasr_merge_vad", True))

    cache_key = (model_name, punc_model, vad_model, device)
    model = _FUNASR_MODEL_CACHE.get(cache_key)
    if model is None:
        kwargs = {
            "model": model_name,
            "punc_model": punc_model,
            "device": device,
        }
        if vad_model:
            kwargs["vad_model"] = vad_model
        try:
            model = AutoModel(**kwargs)
        except Exception as e:
            logger.error(f"FunASR model init failed: {e}")
            return None
        _FUNASR_MODEL_CACHE[cache_key] = model

    normalized_audio_path = _convert_to_wav(audio_path) or audio_path
    try:
        result = model.generate(
            input=normalized_audio_path,
            batch_size_s=batch_size_s,
            use_itn=use_itn,
            merge_vad=merge_vad,
        )
    except Exception as e:
        logger.error(f"FunASR transcription failed: {e}")
        return None
    finally:
        if normalized_audio_path != audio_path and Path(normalized_audio_path).exists():
            Path(normalized_audio_path).unlink(missing_ok=True)

    text = ""
    try:
        if isinstance(result, list) and result:
            item = result[0]
            if isinstance(item, dict):
                text = str(item.get("text", "")).strip()
        elif isinstance(result, dict):
            text = str(result.get("text", "")).strip()
        elif isinstance(result, str):
            text = result.strip()
    except Exception:
        text = ""

    if text and rich_transcription_postprocess:
        try:
            text = rich_transcription_postprocess(text)
        except Exception:
            pass

    if text:
        logger.info(f"FunASR transcription succeeded: {len(text)} chars")
        return text
    logger.warning("FunASR returned empty text")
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
        logger.error(
            "websocket-client not installed. Run: pip install websocket-client"
        )
        return None

    audio_path_obj = Path(audio_path)
    if not audio_path_obj.exists():
        return None

    # Convert to WAV 16kHz mono if needed (using ffmpeg)
    wav_path = _convert_to_wav(audio_path)
    if not wav_path:
        logger.error(
            "Audio conversion to WAV failed (ffmpeg required for 火山引擎 ASR)"
        )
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
        "ffmpeg",
        "-y",
        "-i",
        audio_path,
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "wav",
        wav_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=300)
        if result.returncode == 0 and Path(wav_path).exists():
            return wav_path
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


def _volc_asr_request(
    wav_path: str, ak: str, sk: str, app_id: str, cluster: str
) -> Optional[str]:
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

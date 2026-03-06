"""
AI-powered video summarization.

Primary:  Deepseek API (deepseek-chat, OpenAI-compatible)
Fallback: Gemini API (gemini-2.0-flash)

All summaries are output in Chinese regardless of the source language.
"""

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一位专业的YouTube视频内容分析师。
请根据提供的视频字幕内容，用中文生成一份结构化分析报告，包含以下三个部分：

**【视频主旨】**
用2-3句话概括视频的核心主题和目的。

**【核心观点】**
列出5-8个主要观点或关键信息，每个观点用一句话表达，以"•"开头。

**【内容摘要】**
用100-200字对视频内容做一个完整的中文总结。

注意：
- 如果原文是英文，请翻译并用中文输出
- 保持客观，忠实于原始内容
- 如果字幕质量较差，请尽力提取有用信息"""


def summarize(transcript: str, title: str, config: dict) -> str:
    """
    Summarize video transcript using AI.

    Args:
        transcript: Full transcript text
        title: Video title (for context)
        config: Application config dict

    Returns:
        Formatted Chinese summary string.
    """
    max_chars = config.get("transcript", {}).get("max_chars_for_summary", 12000)

    # Truncate if too long (keep the beginning which usually has core content)
    if len(transcript) > max_chars:
        transcript = transcript[:max_chars] + "\n\n[内容过长，已截断]"

    user_message = f"视频标题：{title}\n\n字幕内容：\n{transcript}"

    # Try Deepseek first
    result = _summarize_with_deepseek(user_message, config)
    if result:
        return result

    # Fallback to Gemini
    logger.warning("Deepseek summarization failed, trying Gemini...")
    result = _summarize_with_gemini(user_message, config)
    if result:
        return result

    # Last resort: return a placeholder
    logger.error("All summarization methods failed")
    return f"[摘要生成失败]\n请检查 API Key 配置。\n\n原始字幕（前500字）:\n{transcript[:500]}"


def _summarize_with_deepseek(user_message: str, config: dict) -> Optional[str]:
    """Summarize using Deepseek API (OpenAI-compatible)."""
    api_key = config.get("apis", {}).get("deepseek_api_key", "")
    if not api_key:
        logger.warning("Deepseek API key not configured")
        return None

    try:
        from openai import OpenAI, RateLimitError, APIError
    except ImportError:
        logger.error("openai package not installed. Run: pip install openai")
        return None

    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

    for attempt in range(3):
        try:
            response = client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_message},
                ],
                max_tokens=2000,
                temperature=0.7,
            )
            text = response.choices[0].message.content.strip()
            logger.info(f"Deepseek summarization succeeded ({len(text)} chars)")
            return text

        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "rate" in err_str.lower():
                wait = 2 ** (attempt + 1)
                logger.warning(f"Deepseek rate limited, waiting {wait}s...")
                time.sleep(wait)
            else:
                logger.error(f"Deepseek summarization error: {e}")
                return None

    return None


def _summarize_with_gemini(user_message: str, config: dict) -> Optional[str]:
    """Summarize using Gemini API as fallback."""
    api_key = config.get("apis", {}).get("gemini_api_key", "")
    if not api_key:
        logger.warning("Gemini API key not configured")
        return None

    try:
        from google import genai
    except ImportError:
        logger.error("google-genai not installed. Run: pip install google-genai")
        return None

    client = genai.Client(api_key=api_key)

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=f"{SYSTEM_PROMPT}\n\n{user_message}",
            )
            text = response.text.strip()
            logger.info(f"Gemini summarization succeeded ({len(text)} chars)")
            return text

        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "quota" in err_str.lower():
                wait = 2 ** (attempt + 1)
                logger.warning(f"Gemini rate limited, waiting {wait}s...")
                time.sleep(wait)
            else:
                logger.error(f"Gemini summarization error: {e}")
                return None

    return None

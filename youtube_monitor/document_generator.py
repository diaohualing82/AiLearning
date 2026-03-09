"""
DOCX report generator for YouTube Channel Monitor.

Output per channel: {channel_name}_{YYYY-MM-DD}.docx

Document structure:
  - Title: [频道名] 每日视频报告
  - Date, video count
  - Per video: title, metadata, 主旨/核心观点/内容摘要
"""

import logging
import re
from datetime import date
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def _seconds_to_duration(seconds: int) -> str:
    """Convert seconds to HH:MM:SS or MM:SS string."""
    if seconds is None:
        return "未知"
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "未知"
    if seconds <= 0:
        return "未知"
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _method_label(method: str) -> str:
    labels = {
        "transcript_api": "YouTube字幕",
        "gemini_audio": "Gemini语音识别",
        "volcengine_asr": "火山引擎语音识别",
        "no_content": "无法提取内容",
    }
    return labels.get(method, method)


def generate_channel_report(
    channel_name: str,
    videos: list[dict],
    output_dir: str,
    report_date: Optional[date] = None,
) -> str:
    """
    Generate a DOCX report for one channel's daily videos.

    Args:
        channel_name: Display name of the channel
        videos: List of dicts with keys:
            title, url, upload_date, duration, transcript_method,
            summary (AI summary text), status
        output_dir: Directory to save the DOCX file
        report_date: Date for the report (defaults to today)

    Returns:
        Path to the generated DOCX file.
    """
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor, Inches
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
    except ImportError:
        raise RuntimeError("python-docx not installed. Run: pip install python-docx")

    if report_date is None:
        report_date = date.today()

    date_str = report_date.strftime("%Y-%m-%d")
    safe_channel_name = re.sub(r'[\\/*?:"<>|]', "_", channel_name)
    filename = f"{safe_channel_name}_{date_str}.docx"
    output_path = Path(output_dir) / filename

    doc = Document()

    # ── Page margins ──────────────────────────────────────────────────────────
    for section in doc.sections:
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.2)
        section.right_margin = Inches(1.2)

    # ── Document title ────────────────────────────────────────────────────────
    title_para = doc.add_heading(f"【{channel_name}】每日视频报告", level=1)
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_heading_color(title_para, "1F4E79")

    # ── Subtitle ──────────────────────────────────────────────────────────────
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = sub.add_run(f"报告日期：{date_str}　　共处理视频：{len(videos)} 个")
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor(0x44, 0x44, 0x44)

    doc.add_paragraph()  # spacing

    # ── Per-video sections ────────────────────────────────────────────────────
    success_count = 0
    for idx, video in enumerate(videos, 1):
        _add_video_section(doc, idx, video)
        if video.get("status") == "success":
            success_count += 1

    # ── Footer summary ────────────────────────────────────────────────────────
    doc.add_paragraph()
    footer = doc.add_paragraph()
    run = footer.add_run(
        f"─── 报告完毕 | 成功处理 {success_count}/{len(videos)} 个视频 | "
        f"生成时间：{date_str} ───"
    )
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Save
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    logger.info(f"Report saved: {output_path}")
    return str(output_path)


def _add_video_section(doc, idx: int, video: dict):
    """Add a single video's section to the document."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    title = video.get("title", "未知标题")
    duration = _seconds_to_duration(video.get("duration", 0))
    upload_date_raw = video.get("upload_date", "")
    upload_date = _format_date(upload_date_raw)
    url = video.get("url", "")
    method = video.get("transcript_method", "unknown")
    status = video.get("status", "unknown")
    summary = video.get("summary", "")

    # ── Video header ─────────────────────────────────────────────────────────
    heading = doc.add_heading(f"{idx}. {title}", level=2)
    _set_heading_color(heading, "2E74B5")

    # ── Metadata row ─────────────────────────────────────────────────────────
    meta = doc.add_paragraph()
    meta_run = meta.add_run(
        f"发布日期：{upload_date}　　时长：{duration}　　"
        f"内容提取方式：{_method_label(method)}"
    )
    meta_run.font.size = Pt(9)
    meta_run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # URL
    if url:
        url_para = doc.add_paragraph()
        url_run = url_para.add_run(f"视频链接：{url}")
        url_run.font.size = Pt(9)
        url_run.font.color.rgb = RGBColor(0x00, 0x56, 0xA6)

    doc.add_paragraph()

    # ── Summary content ───────────────────────────────────────────────────────
    if status == "no_content" or not summary:
        warn_para = doc.add_paragraph()
        warn_run = warn_para.add_run("⚠️ 该视频无法提取内容（无字幕且音频转录失败）")
        warn_run.font.color.rgb = RGBColor(0xFF, 0x66, 0x00)
        warn_run.font.size = Pt(10)
    else:
        _render_summary(doc, summary)

    # ── Divider ───────────────────────────────────────────────────────────────
    divider = doc.add_paragraph("─" * 60)
    divider.runs[0].font.color.rgb = RGBColor(0xCC, 0xCC, 0xCC)
    divider.runs[0].font.size = Pt(9)


def _render_summary(doc, summary_text: str):
    """Parse and render the AI summary into formatted paragraphs."""
    from docx.shared import Pt, RGBColor

    lines = summary_text.split("\n")
    current_section = None

    for line in lines:
        line = line.strip()
        if not line:
            continue

        # Section headers like 【视频主旨】
        if line.startswith("【") and line.endswith("】") or (line.startswith("**【") and "】**" in line):
            section_name = line.strip("*").strip("【】").strip()
            p = doc.add_paragraph()
            run = p.add_run(f"【{section_name}】")
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
            current_section = section_name
            continue

        # Bullet points
        if line.startswith("•") or line.startswith("-") or line.startswith("*"):
            p = doc.add_paragraph(style="List Bullet")
            run = p.add_run(line.lstrip("•-* "))
            run.font.size = Pt(10)
            continue

        # Numbered items
        if len(line) > 2 and line[0].isdigit() and line[1] in ".、":
            p = doc.add_paragraph(style="List Number")
            run = p.add_run(line[2:].strip())
            run.font.size = Pt(10)
            continue

        # Regular text
        p = doc.add_paragraph()
        run = p.add_run(line)
        run.font.size = Pt(10)


def _set_heading_color(heading_para, hex_color: str):
    """Set the color of all runs in a heading paragraph."""
    from docx.shared import RGBColor
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    for run in heading_para.runs:
        run.font.color.rgb = RGBColor(r, g, b)


def _format_date(raw_date: str) -> str:
    """Convert YYYYMMDD to YYYY-MM-DD."""
    if len(raw_date) == 8:
        return f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    return raw_date or "未知"

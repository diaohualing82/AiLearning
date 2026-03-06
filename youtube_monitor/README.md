# YouTube Channel Monitor

每日自动监听指定 YouTube 频道，提取视频内容，AI 总结关键观点，生成中文 DOCX 报告。

## 功能特点

- **无需 YouTube API Key** — 使用 yt-dlp 直接解析频道页面
- **智能内容提取（三级备选）**：
  1. YouTube 字幕 API（免费，最快）
  2. Gemini API 音频转录（付费，支持长达 9.5 小时音频）
  3. 火山引擎 ASR（付费，中文识别最准）
- **AI 中文总结** — Deepseek API 主力，Gemini 备选
- **每频道每天生成一个 DOCX** — 结构化的视频报告
- **定时自动执行** — 每天指定时间自动运行

---

## 快速开始

### 1. 安装依赖

```bash
cd youtube_monitor
pip install -r requirements.txt
```

> 如需音频转录备选功能，还需安装系统级 ffmpeg：
> - Ubuntu/Debian: `sudo apt install ffmpeg`
> - macOS: `brew install ffmpeg`

### 2. 配置

编辑 `config.yaml`，填入你的 API Keys：

```yaml
output_dir: ~/youtube_monitor_reports  # DOCX 保存目录
schedule_time: "08:00"                  # 每天执行时间

apis:
  deepseek_api_key: "sk-xxxx"          # Deepseek API Key (必填)
  gemini_api_key: "AIzaSyxxxx"         # Gemini API Key (推荐)
  volc_access_key: ""                  # 火山引擎 AK (可选)
  volc_secret_key: ""                  # 火山引擎 SK (可选)
  volc_app_id: ""                      # 火山引擎 ASR AppID (可选)
```

也可以通过环境变量设置（优先级更高）：
```bash
export DEEPSEEK_API_KEY="sk-xxxx"
export GEMINI_API_KEY="AIzaSyxxxx"
```

### 3. 添加要监听的频道

```bash
# 添加频道（自动从URL提取名称）
python main.py add "https://www.youtube.com/@channelname"

# 指定自定义名称
python main.py add "https://www.youtube.com/@channelname" --name "我的频道"

# 查看所有频道
python main.py list
```

### 4. 立即运行（测试）

```bash
python main.py run
```

### 5. 启动每日定时任务

```bash
# 每天 08:00 (北京时间) 自动运行
python main.py start
```

> 建议使用 `nohup` 或 `screen` 保持后台运行：
> ```bash
> nohup python main.py start > monitor.log 2>&1 &
> ```

---

## 输出示例

报告保存在 `output_dir` 目录下，文件名格式：

```
~/youtube_monitor_reports/
  ├── 频道A_2026-03-06.docx
  ├── 频道B_2026-03-06.docx
  └── ...
```

每个 DOCX 文档结构：

```
【频道名】每日视频报告 - 2026-03-06
共处理视频：N 个

1. 视频标题
   发布日期：2026-03-06  时长：12:34  提取方式：YouTube字幕
   视频链接：https://...

   【视频主旨】
   ...

   【核心观点】
   • 观点1
   • 观点2
   ...

   【内容摘要】
   ...
   ────────────────────────────────────────────

2. 下一个视频
   ...
```

---

## CLI 命令

| 命令 | 说明 |
|------|------|
| `python main.py add <URL>` | 添加频道 |
| `python main.py remove <URL>` | 移除频道 |
| `python main.py list` | 列出所有频道 |
| `python main.py run` | 立即执行（手动触发）|
| `python main.py start` | 启动定时任务（长驻进程）|
| `python main.py config` | 显示当前配置 |
| `python main.py --config /path/to/config.yaml <command>` | 指定配置文件 |

---

## 内容提取逻辑

```
视频
 │
 ├─► [Tier 1] youtube-transcript-api
 │     优先获取中文字幕，其次英文字幕
 │     成功 → 直接送入 AI 总结
 │
 ├─► [Tier 2] Gemini API 音频转录
 │     yt-dlp 下载音频 → 上传到 Gemini
 │     文件 <20MB 直接上传，≥20MB 用 File API
 │
 └─► [Tier 3] 火山引擎 ASR
       中文识别最准确，支持方言
       需配置 AK/SK/AppID
```

---

## API Keys 获取

| 服务 | 用途 | 获取地址 |
|------|------|---------|
| Deepseek | AI 总结（必填）| https://platform.deepseek.com |
| Gemini | 音频转录 + 备选总结 | https://ai.google.dev |
| 火山引擎 | 中文 ASR（可选）| https://www.volcengine.com |

---

## 常见问题

**Q: 没有字幕的视频怎么处理？**
A: 系统会自动下载音频，使用 Gemini API 或火山引擎 ASR 转录。需要 ffmpeg 和对应 API Key。

**Q: 只有英文字幕的视频，总结会是什么语言？**
A: AI 总结统一输出中文（会自动翻译）。

**Q: 视频太长怎么办？**
A: 字幕超过 12000 字符时会截取前半部分送入 AI 总结（可在 config.yaml 调整 `max_chars_for_summary`）。

**Q: 如何避免重复处理视频？**
A: 系统使用本地 SQLite（`monitor.db`）记录已处理的视频 ID，不会重复处理。

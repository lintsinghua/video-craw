# video-craw

> **Auto-crawl videos from YouTube / Bilibili by keyword, extract clean audio (WAV 16kHz mono) for TTS / ASR / voice cloning / Demucs vocal separation.**

[中文](#中文说明) | [English](#english)

---

## English

### What it does

Search → Download → Transcode, all in one command.  
Give it a keyword (or a list), and it hands back a neatly formatted WAV file per entry — ready to feed into any TTS training, ASR pipeline, or voice-cloning workflow.

### Features

- **Three modes**: quick (person name), keyword-file (one audio per line), full YAML config
- **Bilibili + YouTube** support; try Bilibili first (no proxy needed), fall back to YouTube
- **Deduplication**: manifest-based, safe to re-run
- **Duration filter**: skip videos that are too short or too long
- **Clip extraction**: grab the middle N seconds instead of the whole file
- **Demucs v4 vocal separation** (optional): strip background music before saving
- **ffmpeg pipeline**: always outputs WAV 16 kHz mono (or your custom spec)

### Requirements

- Python 3.9+
- ffmpeg (`brew install ffmpeg` / `sudo apt install ffmpeg`)

### Quick start

```bash
# 1. Clone
git clone https://github.com/lintsinghua/video-craw.git
cd video-craw

# 2. Setup (auto-creates .venv + installs deps)
bash scripts/setup.sh

# 3a. Quick mode — grab 5 clips per platform for a person
bash scripts/run_quick.sh --person "Jay Chou" --per-platform 5

# 3b. Keyword-file mode — one WAV per line in the .txt
bash scripts/run_keywords.sh -f keywords.example.txt --platforms bilibili

# 3c. Full config mode
cp config.example.yaml my_config.yaml   # edit as needed
bash scripts/run.sh -c my_config.yaml
```

### Keyword file format

```text
# comments and blank lines are ignored
周杰伦
罗永浩
Taylor Swift
鲁迅 朗读
```

### Output structure

```
downloads/
├── .manifest.json          # dedup / resume state
├── 周杰伦/
│   ├── youtube/<id>__<title>.wav
│   └── bilibili/<id>__<title>.wav
└── Taylor Swift/
    └── youtube/...
```

### Key options

| Flag | Default | Description |
|---|---|---|
| `--clip-seconds N` | 10 | Extract middle N seconds; 0 = keep full |
| `--min-duration N` | 10 | Skip videos shorter than N seconds |
| `--max-duration N` | 1800 | Skip videos longer than N seconds; 0 = unlimited |
| `--sample-rate` | 16000 | Output sample rate |
| `--channels` | 1 | 1 = mono, 2 = stereo |
| `--vocal` | off | Enable Demucs vocal separation |
| `--proxy` | — | e.g. `http://127.0.0.1:7890` (needed for YouTube in China) |

### Vocal separation (Demucs)

Add `--vocal` to any command. First run downloads ~80 MB model weights (cached afterwards).  
On Mac, the backend auto-selects MPS for GPU acceleration.

> **Note**: demucs + torch are heavy (~700 MB). If you don't need vocal separation, comment out the last two lines in `requirements.txt` before running setup.

---

## 中文说明

### 简介

按关键词自动从 **YouTube / Bilibili** 搜索 → 下载 → 提取并统一转码为音频文件。  
默认输出 **WAV 16kHz 单声道**，直接适配 TTS 训练、ASR 语料、声音克隆、Demucs 去伴奏等下游任务。

### 三种调用方式

| 方式 | 适用场景 | 入口 |
|---|---|---|
| 快速模式 | 人名 + 简单偏好 | `scripts/run_quick.sh` |
| 关键词文件模式 | .txt 名单，每行 1 个关键词 → 每关键词产出 1 条音频 | `scripts/run_keywords.sh` |
| 完整配置模式 | 精细控制（每人不同数量、cookies、Demucs 模型）| `scripts/run.sh -c config.yaml` |

### 安装

```bash
git clone https://github.com/lintsinghua/video-craw.git
cd video-craw

# 自动创建 .venv 并安装依赖（幂等，重复执行安全）
bash scripts/setup.sh
```

系统需提前安装 **ffmpeg**：

```bash
brew install ffmpeg          # macOS
sudo apt install ffmpeg      # Ubuntu/Debian
```

### 快速使用

```bash
# 快速模式：每平台抓 5 条
bash scripts/run_quick.sh --person "周杰伦" --per-platform 5

# 关键词文件模式：每关键词 1 条，优先 B站
bash scripts/run_keywords.sh -f keywords.example.txt --platforms bilibili

# 完整配置模式
cp config.example.yaml my_config.yaml
# 编辑 my_config.yaml
bash scripts/run.sh -c my_config.yaml
```

### 常见坑

| 现象 | 处理 |
|---|---|
| YouTube `Sign in to confirm you're not a bot` | 配置 `--cookies-youtube` 或换代理 |
| 国内连不上 YouTube | 加 `--proxy http://127.0.0.1:7890` |
| `--vocal` 第一次很慢 | Demucs 在下载 ~80MB 模型权重，之后缓存复用 |
| B站 HTTP 412 | IP 限速，yt-dlp 自动跳过并轮询下一候选，属正常现象 |

---

## License

MIT

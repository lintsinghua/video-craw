#!/usr/bin/env python3
"""快速按人物名抓取，无需手写 config.yaml。

会在指定的输出目录下生成 _generated_config.yaml 并立即调用 fetch_audio.py。

示例:
    python scripts/quick_fetch.py --person "周杰伦" --person "罗永浩" \
        --output ./output --per-platform 5 --proxy http://127.0.0.1:7890

注意:
    - 此脚本必须在 skill 自带的 venv 内运行；建议通过 scripts/run_quick.sh 调用，
      或先 source .venv/bin/activate。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import yaml

SKILL_DIR = Path(__file__).resolve().parent.parent


def build_config(args: argparse.Namespace) -> dict:
    persons = [{"name": name} for name in args.person]
    cfg: dict = {
        "output_dir": str(Path(args.output).resolve()),
        "concurrency": args.concurrency,
        "manifest_file": str((Path(args.output) / ".manifest.json").resolve()),
        "audio": {
            "format": args.format,
            "sample_rate": args.sample_rate,
            "channels": args.channels,
            "min_duration": args.min_duration,
            "clip_seconds": args.clip_seconds,
        },
        "vocal_extract": {
            "enabled": args.vocal,
            "backend": "demucs",
            "model": "htdemucs",
            "device": "auto",
            "shifts": 0,
        },
        "diarize": {
            "enabled": args.diarize,
            "backend": "pyannote",
            "hf_token": args.hf_token or "",
            "device": "auto",
            "min_segment_sec": 0.5,
            "min_target_total_sec": float(args.min_target_total_sec),
            "pad_ms": 50,
        },
        "defaults": {
            "youtube": args.youtube if args.youtube is not None else args.per_platform,
            "bilibili": args.bilibili if args.bilibili is not None else args.per_platform,
        },
        "max_duration": args.max_duration,
        "cookies": {
            "youtube": args.cookies_youtube or "",
            "bilibili": args.cookies_bilibili or "",
        },
        "proxy": args.proxy or "",
        "persons": persons,
    }
    return cfg


def main() -> int:
    p = argparse.ArgumentParser(description="video-craw 快速抓取（自动生成 config.yaml）")
    p.add_argument("--person", action="append", required=True, help="目标人物，可多次指定")
    p.add_argument(
        "--output",
        default=str(SKILL_DIR / "downloads"),
        help="输出根目录，默认 <skill_dir>/downloads/",
    )
    p.add_argument("--per-platform", type=int, default=5, help="每个平台抓取条数，默认 5")
    p.add_argument("--youtube", type=int, default=None, help="覆盖 YouTube 抓取数（0=关闭）")
    p.add_argument("--bilibili", type=int, default=None, help="覆盖 Bilibili 抓取数（0=关闭）")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--format", default="wav", choices=["wav", "mp3", "m4a"])
    p.add_argument("--sample-rate", type=int, default=16000)
    p.add_argument("--channels", type=int, default=1, choices=[1, 2])
    p.add_argument("--min-duration", type=int, default=10, help="原始时长下限秒")
    p.add_argument("--clip-seconds", type=int, default=10, help="截取中间多少秒，0=保留全长")
    p.add_argument("--max-duration", type=int, default=1800, help="单条最长秒数，0=不限")
    p.add_argument("--vocal", action="store_true", help="启用 Demucs 人声提取（去 BGM）")
    p.add_argument(
        "--diarize",
        action="store_true",
        help="启用 pyannote 说话人分离，只保留视频里说话最多的那个人（需 HF token）",
    )
    p.add_argument(
        "--hf-token",
        default="",
        help="HuggingFace token；留空则读环境变量 HF_TOKEN",
    )
    p.add_argument(
        "--min-target-total-sec",
        type=float,
        default=5.0,
        help="目标人总时长不足该值时跳过；默认 5.0",
    )
    p.add_argument("--proxy", default="", help='HTTP/SOCKS5 代理，如 "http://127.0.0.1:7890"')
    p.add_argument("--cookies-youtube", default="", help="YouTube cookies 文件路径")
    p.add_argument("--cookies-bilibili", default="", help="Bilibili cookies 文件路径")
    p.add_argument("--dry-run", action="store_true", help="仅打印搜索命中，不下载")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    output_dir = Path(args.output).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = output_dir / "_generated_config.yaml"
    cfg = build_config(args)
    cfg_path.write_text(
        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    print(f"[quick_fetch] 已生成配置: {cfg_path}", file=sys.stderr)

    cmd = [sys.executable, str(SKILL_DIR / "fetch_audio.py"), "-c", str(cfg_path)]
    if args.dry_run:
        cmd.append("--dry-run")
    if args.verbose:
        cmd.append("-v")

    return subprocess.call(cmd, cwd=str(SKILL_DIR))


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""按关键词列表批量抓取，每个关键词**严格只产出 1 条音频**。

输入: 一份 .txt 文件，每行一个关键词；空行或以 # 开头的行会被忽略。

策略:
  对每个关键词，按 --platforms 顺序在每个平台拉取 top N 候选；按顺序尝试下载，
  一旦某条成功（或已存在），立刻跳到下一个关键词，剩余候选放弃。

示例:
    python scripts/fetch_keywords.py --file keywords.txt
    python scripts/fetch_keywords.py --file keywords.txt --platforms bilibili youtube --proxy http://127.0.0.1:7890
    python scripts/fetch_keywords.py --file keywords.txt --output ./my_corpus --vocal
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR))

from src.diarize import DiarizeConfig  # noqa: E402
from src.downloader import AudioSpec, FilteredOut, download_audio, safe_name  # noqa: E402
from src.manifest import Manifest  # noqa: E402
from src.searchers import SEARCHERS  # noqa: E402
from src.vocal import VocalConfig  # noqa: E402


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)


def read_keywords(path: Path) -> list[str]:
    if not path.exists():
        raise SystemExit(f"[错误] 关键词文件不存在: {path}")
    out: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        out.append(s)
    if not out:
        raise SystemExit(f"[错误] 关键词文件为空（或全是注释）: {path}")
    return out


def try_download_one(
    keyword: str,
    platforms: list[str],
    candidates_per_platform: int,
    audio: AudioSpec,
    vocal: VocalConfig,
    diarize: DiarizeConfig,
    output_dir: Path,
    manifest: Manifest,
    proxy: str,
    cookies: dict[str, str],
    max_duration: int,
) -> tuple[str, str]:
    """对一个关键词，跨平台/候选尝试，直到成功 1 条。
    返回 (status, message). status ∈ {"ok", "exists", "fail"}。
    """
    log = logging.getLogger("kw")
    person_safe = safe_name(keyword)

    for plat in platforms:
        try:
            items = SEARCHERS[plat](keyword, candidates_per_platform, proxy=proxy)
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] '%s' 搜索异常: %s", plat, keyword, e)
            continue
        if not items:
            log.info("  [%s] 0 命中", plat)
            continue
        log.info("  [%s] %d 候选 -> 顺序尝试", plat, len(items))

        person_dir = output_dir / person_safe / plat
        for it in items:
            video_id = it["video_id"]
            url = it["url"]
            title = it.get("title") or ""

            if manifest.has(plat, video_id):
                # 已下载过 → 视为该关键词已搞定
                msg = f"[exists] '{keyword}' <- {plat}/{video_id} {title}"
                return "exists", msg

            try:
                res = download_audio(
                    url,
                    out_dir=person_dir,
                    audio=audio,
                    platform=plat,
                    video_id=video_id,
                    cookies_file=cookies.get(plat, ""),
                    proxy=proxy,
                    max_duration=max_duration,
                    vocal=vocal,
                    diarize=diarize,
                )
            except FilteredOut as e:
                log.info("    [skip 过滤] %s/%s: %s", plat, video_id, e)
                continue
            except Exception as e:  # noqa: BLE001
                log.warning("    [err] %s/%s: %s", plat, video_id, e)
                continue
            if res is None:
                log.warning("    [fail] %s/%s 无返回", plat, video_id)
                continue

            final_path, info = res
            manifest.add(
                platform=plat,
                video_id=video_id,
                file=str(final_path),
                title=info.get("title"),
                person=keyword,
                url=url,
            )
            return "ok", f"[ok] '{keyword}' -> {final_path}"

    return "fail", f"[fail] '{keyword}' 所有平台/候选都未拿到可用音频"


def main() -> int:
    p = argparse.ArgumentParser(
        description="按关键词列表批量抓取，每关键词产出 1 条音频"
    )
    p.add_argument("--file", "-f", required=True, help="关键词 txt 文件，每行一个")
    p.add_argument(
        "--output",
        "-o",
        default=str(SKILL_DIR / "downloads"),
        help="输出根目录，默认 <skill_dir>/downloads/",
    )
    p.add_argument(
        "--platforms",
        nargs="+",
        default=["bilibili", "youtube"],
        choices=["bilibili", "youtube"],
        help="按此顺序尝试，第一个成功就停。默认 bilibili 优先（无需代理）",
    )
    p.add_argument(
        "--candidates-per-platform",
        type=int,
        default=3,
        help="每个平台拉取的候选数（用于失败重试）；默认 3",
    )
    p.add_argument("--format", default="wav", choices=["wav", "mp3", "m4a"])
    p.add_argument("--sample-rate", type=int, default=16000)
    p.add_argument("--channels", type=int, default=1, choices=[1, 2])
    p.add_argument("--min-duration", type=int, default=10)
    p.add_argument("--clip-seconds", type=int, default=10, help="0=保留全长")
    p.add_argument("--max-duration", type=int, default=1800, help="0=不限")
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
    p.add_argument("--proxy", default="")
    p.add_argument("--cookies-youtube", default="")
    p.add_argument("--cookies-bilibili", default="")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    setup_logging(args.verbose)
    log = logging.getLogger("main")

    kw_file = Path(args.file).resolve()
    keywords = read_keywords(kw_file)
    log.info("从 %s 读取 %d 个关键词", kw_file, len(keywords))

    output_dir = Path(args.output).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(output_dir / ".manifest.json")

    audio = AudioSpec(
        format=args.format,
        sample_rate=args.sample_rate,
        channels=args.channels,
        min_duration=args.min_duration,
        clip_seconds=args.clip_seconds,
    )
    vocal = VocalConfig(
        enabled=args.vocal,
        backend="demucs",
        model="htdemucs",
        device="auto",
        shifts=0,
    )
    diarize = DiarizeConfig(
        enabled=args.diarize,
        backend="pyannote",
        hf_token=args.hf_token,
        device="auto",
        min_target_total_sec=float(args.min_target_total_sec),
    )

    if args.vocal:
        try:
            from src.vocal import is_available as vocal_available  # noqa: WPS433
            if not vocal_available():
                log.error("已启用 --vocal 但未安装 demucs；请 pip install demucs 后重试")
                return 1
        except Exception as e:  # noqa: BLE001
            log.error("vocal 模块加载失败: %s", e)
            return 1

    if args.diarize:
        try:
            from src.diarize import is_available as diar_available  # noqa: WPS433
            if not diar_available():
                log.error(
                    "已启用 --diarize 但未安装 pyannote.audio；"
                    "请 pip install pyannote.audio 后重试"
                )
                return 1
        except Exception as e:  # noqa: BLE001
            log.error("diarize 模块加载失败: %s", e)
            return 1

    cookies = {
        "youtube": args.cookies_youtube,
        "bilibili": args.cookies_bilibili,
    }

    counts: dict[str, int] = {"ok": 0, "exists": 0, "fail": 0}
    for idx, kw in enumerate(keywords, 1):
        log.info("====== [%d/%d] %s ======", idx, len(keywords), kw)
        status, msg = try_download_one(
            keyword=kw,
            platforms=args.platforms,
            candidates_per_platform=args.candidates_per_platform,
            audio=audio,
            vocal=vocal,
            diarize=diarize,
            output_dir=output_dir,
            manifest=manifest,
            proxy=args.proxy,
            cookies=cookies,
            max_duration=args.max_duration,
        )
        counts[status] += 1
        log.info("  %s", msg)

    log.info(
        "全部完成。成功 %d，已存在 %d，失败 %d。输出: %s",
        counts["ok"],
        counts["exists"],
        counts["fail"],
        output_dir,
    )
    return 0 if counts["fail"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())

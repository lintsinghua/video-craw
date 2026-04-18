#!/usr/bin/env python3
"""
video_craw - 多平台关键词音频抓取工具

用法:
    python fetch_audio.py -c config.yaml
    python fetch_audio.py -c config.yaml --dry-run        # 仅打印搜索结果，不下载
    python fetch_audio.py -c config.yaml --person "周杰伦" # 仅处理指定人物
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from src.config import PLATFORMS, Config, Person, load_config
from src.diarize import is_available as diarize_available
from src.downloader import FilteredOut, download_audio, safe_name
from src.manifest import Manifest
from src.searchers import SEARCHERS
from src.vocal import is_available as vocal_available


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # 屏蔽过吵的库
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)


def check_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        print(
            "[错误] 未检测到 ffmpeg，请先安装：\n"
            "  macOS:  brew install ffmpeg\n"
            "  Ubuntu: sudo apt install ffmpeg\n"
            "  Windows: 从 https://ffmpeg.org/download.html 下载并加入 PATH",
            file=sys.stderr,
        )
        sys.exit(1)


def gather_targets(cfg: Config, persons: list[Person]) -> list[dict[str, Any]]:
    """对每个人物 × 每个平台执行搜索，汇总待下载列表。"""
    log = logging.getLogger("search")
    targets: list[dict[str, Any]] = []
    for person in persons:
        log.info("====== 人物: %s ======", person.name)
        for plat in PLATFORMS:
            limit = cfg.limit_for(person, plat)
            if limit <= 0:
                continue
            try:
                items = SEARCHERS[plat](person.name, limit, proxy=cfg.proxy)
            except Exception as e:  # noqa: BLE001
                log.warning("[%s] %s 搜索异常: %s", plat, person.name, e)
                items = []
            log.info("  [%s] 命中 %d 条", plat, len(items))
            for it in items:
                it["person"] = person.name
                targets.append(it)
    return targets


def process_one(
    cfg: Config,
    manifest: Manifest,
    item: dict[str, Any],
) -> tuple[bool, str]:
    """处理单个视频；返回 (是否新下载成功, 描述)。"""
    person = item["person"]
    platform = item["platform"]
    video_id = item["video_id"]
    url = item["url"]

    if manifest.has(platform, video_id):
        return False, f"[skip 已存在] {platform}/{video_id} {item.get('title') or ''}"

    person_dir = cfg.output_dir / safe_name(person) / platform
    cookies = cfg.cookies.get(platform, "")

    try:
        res = download_audio(
            url,
            out_dir=person_dir,
            audio=cfg.audio,
            platform=platform,
            video_id=video_id,
            cookies_file=cookies,
            proxy=cfg.proxy,
            max_duration=cfg.max_duration,
            vocal=cfg.vocal,
            diarize=cfg.diarize,
        )
    except FilteredOut as e:
        return False, f"[skip 已过滤] {platform}/{video_id} {e}"
    if res is None:
        return False, f"[fail] {platform}/{video_id} {url}"

    final_path, info = res
    manifest.add(
        platform=platform,
        video_id=video_id,
        file=str(final_path),
        title=info.get("title"),
        person=person,
        url=url,
    )
    return True, f"[ok] {platform}/{video_id} -> {final_path.name}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="多平台（YouTube/B站/TikTok/抖音）关键词音频抓取"
    )
    parser.add_argument(
        "-c", "--config", default="config.yaml", help="配置文件路径"
    )
    parser.add_argument(
        "--person",
        action="append",
        help="仅处理指定人物名（可多次指定）；不传则处理配置中所有人物",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行搜索并打印结果，不进行下载",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="调试日志")
    args = parser.parse_args()

    setup_logging(args.verbose)
    log = logging.getLogger("main")

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        print(
            f"[错误] 找不到配置文件 {cfg_path}\n"
            f"请先复制示例: cp config.example.yaml {cfg_path}",
            file=sys.stderr,
        )
        return 1

    cfg = load_config(cfg_path)

    if not args.dry_run:
        check_ffmpeg()
        if cfg.vocal.enabled and not vocal_available():
            print(
                "[错误] 已启用 vocal_extract，但未检测到 demucs。\n"
                "  请安装：pip install demucs\n"
                "  或在 config.yaml 中关闭：vocal_extract.enabled = false",
                file=sys.stderr,
            )
            return 1
        if cfg.diarize.enabled and not diarize_available():
            print(
                "[错误] 已启用 diarize，但未检测到 pyannote.audio。\n"
                "  请安装：pip install pyannote.audio\n"
                "  并在 HF 网站同意 pyannote/speaker-diarization-3.1 模型协议、\n"
                "  在 config.yaml 中填写 diarize.hf_token 或设环境变量 HF_TOKEN。",
                file=sys.stderr,
            )
            return 1

    persons = cfg.persons
    if args.person:
        wanted = {p.strip() for p in args.person}
        persons = [p for p in cfg.persons if p.name in wanted]
        if not persons:
            log.error("--person 指定的人物在配置中均不存在: %s", args.person)
            return 1

    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(cfg.manifest_file)

    log.info(
        "目标 %d 人 / 输出 %s / 并发 %d / 音频 %s %dHz %dch / 人声提取 %s / "
        "说话人分离 %s",
        len(persons),
        cfg.output_dir,
        cfg.concurrency,
        cfg.audio.format,
        cfg.audio.sample_rate,
        cfg.audio.channels,
        f"{cfg.vocal.backend}:{cfg.vocal.model}" if cfg.vocal.enabled else "off",
        f"{cfg.diarize.backend}:dominant" if cfg.diarize.enabled else "off",
    )

    targets = gather_targets(cfg, persons)
    log.info("共汇总 %d 条待处理视频", len(targets))

    if args.dry_run:
        for t in targets:
            print(
                f"  - [{t['platform']}] {t['person']} | {t['video_id']} | "
                f"{t.get('title') or ''} | {t['url']}"
            )
        return 0

    if not targets:
        log.warning("没有任何可下载的目标，结束。")
        return 0

    ok = skip = fail = 0
    with ThreadPoolExecutor(max_workers=cfg.concurrency) as pool:
        futures = {pool.submit(process_one, cfg, manifest, t): t for t in targets}
        for fut in as_completed(futures):
            t = futures[fut]
            try:
                downloaded, msg = fut.result()
            except Exception as e:  # noqa: BLE001
                fail += 1
                log.error("任务异常 %s/%s: %s", t["platform"], t["video_id"], e)
                continue
            log.info(msg)
            if downloaded:
                ok += 1
            elif msg.startswith("[skip"):
                skip += 1
            else:
                fail += 1

    log.info(
        "全部完成。新下载 %d，已存在跳过 %d，失败 %d。输出目录: %s",
        ok,
        skip,
        fail,
        cfg.output_dir.resolve(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

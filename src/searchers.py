"""
平台关键词搜索器：根据人物名拿到一批可下载的视频 URL。

返回结构统一为 list[dict]，字段：
    {
        "platform": "youtube" | "bilibili",
        "video_id": str,         # 平台内唯一 ID
        "url":      str,         # 可直接交给 yt-dlp 下载
        "title":    str | None,
        "duration": int | None,  # 秒
        "uploader": str | None,
    }
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import requests
from yt_dlp import YoutubeDL

log = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def _ydl_search(query: str, limit: int, proxy: str = "") -> list[dict[str, Any]]:
    """通过 yt-dlp 内置搜索关键字执行搜索（支持 ytsearch / bilisearch 等）。"""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "ignoreerrors": True,
        "socket_timeout": 30,
    }
    if proxy:
        opts["proxy"] = proxy

    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(query, download=False)
    if not info:
        return []
    return [e for e in (info.get("entries") or []) if e][:limit]


# ---------- YouTube ----------
def search_youtube(name: str, limit: int, proxy: str = "") -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    log.info("[YouTube] 搜索 %r (top %d)", name, limit)
    try:
        entries = _ydl_search(f"ytsearch{limit}:{name}", limit, proxy=proxy)
    except Exception as e:
        log.warning("[YouTube] 搜索失败: %s", e)
        return []

    results = []
    for e in entries:
        vid = e.get("id")
        if not vid:
            continue
        results.append(
            {
                "platform": "youtube",
                "video_id": vid,
                "url": e.get("url") or f"https://www.youtube.com/watch?v={vid}",
                "title": e.get("title"),
                "duration": e.get("duration"),
                "uploader": e.get("uploader") or e.get("channel"),
            }
        )
    return results


# ---------- Bilibili ----------
def search_bilibili(name: str, limit: int, proxy: str = "") -> list[dict[str, Any]]:
    """优先使用 yt-dlp 的 bilisearch；失败时回退官方 search API。"""
    if limit <= 0:
        return []
    log.info("[Bilibili] 搜索 %r (top %d)", name, limit)

    # --- 1) yt-dlp 内置 ---
    try:
        entries = _ydl_search(f"bilisearch{limit}:{name}", limit, proxy=proxy)
        if entries:
            results = []
            for e in entries:
                vid = e.get("id") or ""
                url = e.get("url")
                if not url and vid:
                    url = f"https://www.bilibili.com/video/{vid}"
                if not url:
                    continue
                results.append(
                    {
                        "platform": "bilibili",
                        "video_id": vid or url,
                        "url": url,
                        "title": e.get("title"),
                        "duration": e.get("duration"),
                        "uploader": e.get("uploader"),
                    }
                )
            if results:
                return results
    except Exception as e:
        log.debug("[Bilibili] yt-dlp 搜索失败，回退 HTTP: %s", e)

    # --- 2) 官方 search API 回退 ---
    api = (
        "https://api.bilibili.com/x/web-interface/search/type"
        f"?search_type=video&keyword={quote(name)}&page=1"
    )
    try:
        sess = requests.Session()
        sess.headers.update(
            {
                "User-Agent": _UA,
                "Referer": "https://www.bilibili.com/",
            }
        )
        # 必须先访问首页拿 buvid cookie
        sess.get("https://www.bilibili.com/", timeout=15, proxies=_proxies(proxy))
        r = sess.get(api, timeout=20, proxies=_proxies(proxy))
        data = r.json()
        items = (data.get("data") or {}).get("result") or []
    except Exception as e:
        log.warning("[Bilibili] HTTP 搜索失败: %s", e)
        return []

    results = []
    for it in items[:limit]:
        bvid = it.get("bvid")
        if not bvid:
            continue
        title = re.sub(r"<[^>]+>", "", it.get("title") or "")
        results.append(
            {
                "platform": "bilibili",
                "video_id": bvid,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "title": title,
                "duration": _parse_bili_duration(it.get("duration")),
                "uploader": it.get("author"),
            }
        )
    return results


def _parse_bili_duration(s: str | None) -> int | None:
    if not s:
        return None
    parts = s.split(":")
    try:
        parts = [int(p) for p in parts]
    except ValueError:
        return None
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


# ---------- 工具 ----------
def _proxies(proxy: str) -> dict[str, str] | None:
    if not proxy:
        return None
    return {"http": proxy, "https": proxy}


SEARCHERS = {
    "youtube": search_youtube,
    "bilibili": search_bilibili,
}

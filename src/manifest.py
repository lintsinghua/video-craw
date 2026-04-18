"""下载历史 / 去重清单。

按 (platform, video_id) 唯一标识一个视频，避免重复下载。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


class Manifest:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self._data = {}

    @staticmethod
    def _key(platform: str, video_id: str) -> str:
        return f"{platform}::{video_id}"

    def has(self, platform: str, video_id: str) -> bool:
        return self._key(platform, video_id) in self._data

    def get_path(self, platform: str, video_id: str) -> str | None:
        rec = self._data.get(self._key(platform, video_id))
        return rec.get("file") if rec else None

    def add(
        self,
        platform: str,
        video_id: str,
        file: str,
        title: str | None,
        person: str,
        url: str,
    ) -> None:
        with self._lock:
            self._data[self._key(platform, video_id)] = {
                "platform": platform,
                "video_id": video_id,
                "file": file,
                "title": title,
                "person": person,
                "url": url,
                "downloaded_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._flush()

    def _flush(self) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)

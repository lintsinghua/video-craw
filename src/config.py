"""配置文件加载与校验。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .diarize import DiarizeConfig
from .downloader import AudioSpec
from .vocal import VocalConfig

PLATFORMS = ("youtube", "bilibili")


@dataclass
class Person:
    name: str
    platforms: dict[str, int] = field(default_factory=dict)


@dataclass
class Config:
    output_dir: Path
    concurrency: int
    manifest_file: Path
    audio: AudioSpec
    vocal: VocalConfig
    diarize: DiarizeConfig
    defaults: dict[str, int]
    max_duration: int
    cookies: dict[str, str]
    proxy: str
    persons: list[Person]

    def limit_for(self, person: Person, platform: str) -> int:
        if platform in person.platforms:
            return int(person.platforms[platform])
        return int(self.defaults.get(platform, 0))


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

    audio_raw = raw.get("audio") or {}
    audio = AudioSpec(
        format=str(audio_raw.get("format", "wav")).lower(),
        sample_rate=int(audio_raw.get("sample_rate", 16000)),
        channels=int(audio_raw.get("channels", 1)),
        min_duration=int(audio_raw.get("min_duration", 10)),
        clip_seconds=int(audio_raw.get("clip_seconds", 10)),
    )

    vocal_raw = raw.get("vocal_extract") or {}
    vocal = VocalConfig(
        enabled=bool(vocal_raw.get("enabled", False)),
        backend=str(vocal_raw.get("backend", "demucs")).lower(),
        model=str(vocal_raw.get("model", "htdemucs")),
        device=str(vocal_raw.get("device", "auto")).lower(),
        shifts=int(vocal_raw.get("shifts", 0)),
    )

    diarize_raw = raw.get("diarize") or {}
    diarize = DiarizeConfig(
        enabled=bool(diarize_raw.get("enabled", False)),
        backend=str(diarize_raw.get("backend", "pyannote")).lower(),
        hf_token=str(diarize_raw.get("hf_token") or ""),
        device=str(diarize_raw.get("device", "auto")).lower(),
        min_segment_sec=float(diarize_raw.get("min_segment_sec", 0.5)),
        min_target_total_sec=float(diarize_raw.get("min_target_total_sec", 5.0)),
        pad_ms=int(diarize_raw.get("pad_ms", 50)),
        overlap_guard_ms=int(diarize_raw.get("overlap_guard_ms", 250)),
    )

    defaults_raw = raw.get("defaults") or {}
    defaults = {p: int(defaults_raw.get(p, 0)) for p in PLATFORMS}

    cookies_raw = raw.get("cookies") or {}
    cookies = {p: str(cookies_raw.get(p) or "") for p in PLATFORMS}

    persons_raw = raw.get("persons") or []
    persons: list[Person] = []
    for item in persons_raw:
        if isinstance(item, str):
            persons.append(Person(name=item))
            continue
        name = (item.get("name") or "").strip()
        if not name:
            continue
        plats = item.get("platforms") or {}
        plats_norm = {
            k: int(v) for k, v in plats.items() if k in PLATFORMS
        }
        persons.append(Person(name=name, platforms=plats_norm))

    if not persons:
        raise ValueError("config.persons 为空，请至少配置一个目标人物。")

    return Config(
        output_dir=Path(raw.get("output_dir", "./output")).expanduser(),
        concurrency=max(1, int(raw.get("concurrency", 4))),
        manifest_file=Path(
            raw.get("manifest_file", "./output/.manifest.json")
        ).expanduser(),
        audio=audio,
        vocal=vocal,
        diarize=diarize,
        defaults=defaults,
        max_duration=int(raw.get("max_duration", 0)),
        cookies=cookies,
        proxy=str(raw.get("proxy") or ""),
        persons=persons,
    )

"""基于 yt-dlp 的下载 + 音频转码（统一输出 WAV/MP3/M4A）。"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .diarize import DiarizeConfig, DiarizeFiltered, extract_target_speaker
from .vocal import VocalConfig, extract_vocals

log = logging.getLogger(__name__)


class FilteredOut(Exception):
    """因 min/max_duration 等条件被过滤跳过（非错误，仅区分日志标签）。"""


@dataclass
class AudioSpec:
    format: str = "wav"          # wav / mp3 / m4a
    sample_rate: int = 16000
    channels: int = 1
    min_duration: int = 10       # 视频/音频总时长最小阈值（秒），低于则跳过
    clip_seconds: int = 10       # 截取中间这么长的音频作为最终输出（秒）


_INVALID_FS_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def safe_name(s: str, max_len: int = 80) -> str:
    s = _INVALID_FS_CHARS.sub("_", s).strip(" ._")
    return (s or "untitled")[:max_len]


def download_audio(
    url: str,
    out_dir: Path,
    audio: AudioSpec,
    *,
    platform: str,
    video_id: str,
    cookies_file: str = "",
    proxy: str = "",
    max_duration: int = 0,
    vocal: VocalConfig | None = None,
    diarize: DiarizeConfig | None = None,
) -> tuple[Path, dict[str, Any]] | None:
    """
    下载单个视频并转码为指定音频格式。

    返回 (final_audio_path, info_dict)；若被跳过/失败返回 None。
    文件名格式：{video_id}__{safe_title}.{ext}
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    ext = audio.format.lower()
    out_tmpl = str(out_dir / f"{video_id}__%(title).80B.%(ext)s")

    # 让 yt-dlp 仅负责下载并提取为目标容器；
    # 重采样 / 声道转换 / 截取 我们用 ffmpeg 显式做，确保 100% 生效。
    ydl_opts: dict[str, Any] = {
        "outtmpl": out_tmpl,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "ignoreerrors": False,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "format": "bestaudio/best",
        "noplaylist": True,
        "playlist_items": "1",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": ext,
                "preferredquality": "0",
            }
        ],
        "restrictfilenames": False,
        "windowsfilenames": True,
        "overwrites": False,
        "socket_timeout": 60,
    }
    if cookies_file:
        ydl_opts["cookiefile"] = cookies_file
    if proxy:
        ydl_opts["proxy"] = proxy

    # 时长过滤（最小 / 最大）
    min_dur = max(0, int(audio.min_duration or 0))

    def _match(info: dict[str, Any], *, incomplete: bool = False) -> str | None:
        d = info.get("duration") or 0
        if min_dur and d and d < min_dur:
            return f"duration {d}s < min_duration {min_dur}s"
        if max_duration and d and d > max_duration:
            return f"duration {d}s > max_duration {max_duration}s"
        return None

    if min_dur or (max_duration and max_duration > 0):
        ydl_opts["match_filter"] = _match

    try:
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except DownloadError as e:
        log.warning("[%s/%s] 下载失败: %s", platform, video_id, e)
        return None
    except Exception as e:  # noqa: BLE001
        log.warning("[%s/%s] 异常: %s", platform, video_id, e)
        return None

    if not info:
        return None

    title = info.get("title") or video_id
    final_path = out_dir / f"{video_id}__{safe_name(title)}.{ext}"

    # yt-dlp 实际产出文件名可能略不同（safe_name 与 yt-dlp 内部清洗规则差异），
    # 统一兜底：扫描 out_dir 内 {video_id}__*.{ext}
    if not final_path.exists():
        candidates = sorted(out_dir.glob(f"{video_id}__*.{ext}"))
        if not candidates:
            dur = info.get("duration") or 0
            if min_dur and dur and dur < min_dur:
                raise FilteredOut(
                    f"时长 {dur}s < min_duration={min_dur}s"
                )
            if max_duration and dur and dur > max_duration:
                raise FilteredOut(
                    f"时长 {dur}s > max_duration={max_duration}s"
                )
            log.warning(
                "[%s/%s] 未找到产出文件（可能被 yt-dlp 过滤）",
                platform, video_id,
            )
            return None
        final_path = candidates[0]

    # 处理流水线：
    #   1) 检查实际时长是否 ≥ min_duration（兜底，防止元数据缺失）
    #   2) 若不需要 diarize：先截取中间 clip_seconds（节省后续耗时）
    #      若需要 diarize：保留全长，等挑出目标 speaker 后再截
    #   3) （可选）demucs 提取人声
    #   4) （可选）pyannote 说话人分离 + 拼接目标人
    #   5) 截取 / 重采样 / 混轨到目标 spec
    try:
        final_path = _process_pipeline(final_path, audio, vocal, diarize)
    except FilteredOut:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("[%s/%s] 音频后处理失败: %s", platform, video_id, e)
        return None

    return final_path, info


def _probe_duration(path: Path) -> float | None:
    """用 ffprobe 取音频实际时长（秒）。"""
    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True, text=True, timeout=30, check=True,
        )
        s = r.stdout.strip()
        return float(s) if s else None
    except Exception:  # noqa: BLE001
        return None


def _probe_spec(path: Path) -> tuple[int, int] | None:
    """返回 (sample_rate, channels)；失败返回 None。"""
    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=sample_rate,channels",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True, text=True, timeout=30, check=True,
        )
        lines = [x.strip() for x in r.stdout.strip().splitlines() if x.strip()]
        if len(lines) >= 2:
            return int(lines[0]), int(lines[1])
    except Exception:  # noqa: BLE001
        pass
    return None


def _process_pipeline(
    path: Path,
    spec: AudioSpec,
    vocal: VocalConfig | None,
    diarize: DiarizeConfig | None = None,
) -> Path:
    """裁剪 → （可选）提人声 → （可选）说话人分离 → 规格化。返回最终文件路径。"""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise RuntimeError("缺少 ffmpeg / ffprobe")

    duration = _probe_duration(path)
    if duration is None or duration <= 0:
        raise RuntimeError(f"无法读取音频时长: {path.name}")

    min_dur = max(0, int(spec.min_duration or 0))
    if min_dur and duration < min_dur:
        path.unlink(missing_ok=True)
        raise FilteredOut(
            f"音频实际时长 {duration:.2f}s < min_duration={min_dur}s"
        )

    clip_len = max(0, int(spec.clip_seconds or 0))
    use_vocal = bool(vocal and vocal.enabled)
    use_diar = bool(diarize and diarize.enabled)

    # 路径 A：什么后处理都不要 → 一次 ffmpeg 完成截取+重采样+格式化（最快）
    if not use_vocal and not use_diar:
        if clip_len <= 0 or clip_len >= duration:
            cur = _probe_spec(path)
            if cur and cur == (spec.sample_rate, spec.channels):
                return path
            start, length = 0.0, duration
        else:
            start = (duration - clip_len) / 2.0
            length = float(clip_len)
        _ffmpeg_finalize(path, start, length, spec)
        return path

    # 路径 B：要做 vocal 和/或 diarize
    # B1. 截取策略：
    #     - 若要 diarize：必须保留全长（10s 窗口里目标人可能没说话）
    #     - 否则可以先截到 clip_seconds，节省 demucs 时间
    if not use_diar and clip_len > 0 and clip_len < duration:
        start = (duration - clip_len) / 2.0
        _ffmpeg_trim_keepspec(path, start, float(clip_len))

    # B2. demucs 提取人声（去伴奏，in-place 替换文件）
    if use_vocal:
        path = extract_vocals(path, vocal)

    # B3. pyannote 说话人分离 + 拼接目标人
    if use_diar:
        try:
            path = extract_target_speaker(path, diarize)  # type: ignore[arg-type]
        except DiarizeFiltered as e:
            path.unlink(missing_ok=True)
            raise FilteredOut(f"diarize: {e}") from e

        # 拼接后的纯目标人音轨上再做截取
        new_dur = _probe_duration(path) or 0
        if clip_len > 0 and new_dur > clip_len:
            start = (new_dur - clip_len) / 2.0
            _ffmpeg_finalize(path, start, float(clip_len), spec)
            return path

    # B4. 重采样 / 混轨到目标 spec
    _ffmpeg_finalize(path, 0.0, None, spec)
    return path


def _ffmpeg_finalize(
    path: Path,
    start: float,
    length: float | None,
    spec: AudioSpec,
) -> None:
    """ffmpeg 一次完成：[可选裁剪] + 重采样 + 声道 + 编码。"""
    tmp = path.with_suffix(f".tmp{path.suffix}")
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if length is not None and length > 0:
        cmd += ["-t", f"{length:.3f}"]
    cmd += [
        "-i", str(path),
        "-vn",
        "-ar", str(spec.sample_rate),
        "-ac", str(spec.channels),
    ]
    if spec.format.lower() == "wav":
        cmd += ["-c:a", "pcm_s16le"]
    cmd.append(str(tmp))
    _run_ffmpeg(cmd, tmp)
    tmp.replace(path)


def _ffmpeg_trim_keepspec(path: Path, start: float, length: float) -> None:
    """裁剪中间片段但保留原采样率/声道（给 demucs 用）。"""
    tmp = path.with_suffix(f".tmp{path.suffix}")
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", f"{start:.3f}",
        "-t", f"{length:.3f}",
        "-i", str(path),
        "-vn",
        "-c:a", "pcm_s16le",  # 用 PCM 避免有损 → 提高 demucs 输入质量
        str(tmp),
    ]
    _run_ffmpeg(cmd, tmp)
    tmp.replace(path)


def _run_ffmpeg(cmd: list[str], tmp_to_clean: Path) -> None:
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)
    except subprocess.CalledProcessError as e:
        tmp_to_clean.unlink(missing_ok=True)
        raise RuntimeError(
            f"ffmpeg 失败: {e.stderr.decode(errors='ignore').strip()[-500:]}"
        ) from e
    except Exception:
        tmp_to_clean.unlink(missing_ok=True)
        raise

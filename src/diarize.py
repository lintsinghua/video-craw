"""说话人分离（speaker diarization）+ 目标说话人提取。

后端：pyannote-audio 3.x（通过 Python API 调用）。

策略：dominant —— 取总说话时长最长的 speaker，把其所有片段拼成一条单说话人 wav。
适用于"主角占比明显"的视频（演讲、单人 vlog 主轨、答记者问等）。

输出：拼接后的 wav 原地替换原文件。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class DiarizeConfig:
    enabled: bool = False
    backend: str = "pyannote"                 # 目前仅 pyannote
    hf_token: str = ""                        # 也可走环境变量 HF_TOKEN / HUGGINGFACE_TOKEN
    device: str = "auto"                      # auto / cpu / cuda / mps
    min_segment_sec: float = 0.5              # 丢弃过短片段（噪声/插话）
    min_target_total_sec: float = 5.0         # 目标人总时长不足则视为过滤
    pad_ms: int = 50                          # 拼接每段前后扩展毫秒（避免切断尾音）
    overlap_guard_ms: int = 250               # 把"他人"timeline 主动外扩这么多毫秒
                                              # 再做差集，给 pyannote 边界误差留余量
    diarization_model: str = "pyannote/speaker-diarization-3.1"


class DiarizeFiltered(Exception):
    """目标说话人不足以截出可用片段；上游应当作 FilteredOut 处理。"""


def _resolve_device(device: str) -> str:
    if device != "auto":
        return device
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
    except Exception:  # noqa: BLE001
        pass
    return "cpu"


def _resolve_hf_token(cfg: DiarizeConfig) -> str:
    return (
        cfg.hf_token
        or os.environ.get("HF_TOKEN")
        or os.environ.get("HUGGINGFACE_TOKEN")
        or ""
    )


def is_available() -> bool:
    """检测 pyannote.audio 是否可导入。"""
    try:
        import pyannote.audio  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def extract_target_speaker(input_path: Path, cfg: DiarizeConfig) -> Path:
    """
    对 input_path 做 diarization → 选说话最多的 speaker → 拼成单一说话人 wav。

    返回新路径（默认与 input_path 同；非 wav 输入会被替换为 wav 扩展名）。
    目标人时长不足抛 DiarizeFiltered；其它失败抛 RuntimeError。
    """
    if not cfg.enabled:
        return input_path
    if cfg.backend.lower() != "pyannote":
        raise RuntimeError(f"未知的 diarize.backend: {cfg.backend}")
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("缺少 ffmpeg（diarize 切片/拼接需要）")

    token = _resolve_hf_token(cfg)
    if not token:
        raise RuntimeError(
            "pyannote 需要 HuggingFace token：在 config.diarize.hf_token 填写，"
            "或设环境变量 HF_TOKEN；并需先在 HuggingFace 网站同意 "
            f"{cfg.diarization_model} 模型协议。"
        )

    try:
        import torch  # type: ignore
        from pyannote.audio import Pipeline  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            f"pyannote.audio 未安装或加载失败: {e}；请 pip install pyannote.audio"
        ) from e

    device_str = _resolve_device(cfg.device)
    log.info(
        "  [diarize] pyannote (device=%s strategy=dominant) ← %s",
        device_str, input_path.name,
    )

    # pyannote.audio 3.x 用 use_auth_token，4.x 改名为 token；兼容两种
    try:
        pipeline = Pipeline.from_pretrained(cfg.diarization_model, token=token)
    except TypeError:
        pipeline = Pipeline.from_pretrained(
            cfg.diarization_model, use_auth_token=token
        )
    if pipeline is None:
        raise RuntimeError(
            f"无法加载 {cfg.diarization_model}；检查 HF token / 是否已同意模型协议"
        )
    try:
        pipeline.to(torch.device(device_str))
    except Exception as e:  # noqa: BLE001
        log.warning("    [diarize] device=%s 不可用，回退 cpu (%s)", device_str, e)
        pipeline.to(torch.device("cpu"))

    diar = pipeline(str(input_path))

    # pyannote 3.x 直接返回 Annotation；4.x 返回 DiarizeOutput.speaker_diarization
    annotation = getattr(diar, "speaker_diarization", diar)

    # 1) 统计每个 speaker 的总说话时长（用于挑 dominant）
    raw_spans_by_spk: dict[str, list[tuple[float, float]]] = {}
    for turn, _, spk in annotation.itertracks(yield_label=True):
        raw_spans_by_spk.setdefault(spk, []).append((turn.start, turn.end))

    if not raw_spans_by_spk:
        raise DiarizeFiltered("diarization 未检出任何有效说话人片段")

    target = max(
        raw_spans_by_spk,
        key=lambda s: sum(e - b for b, e in raw_spans_by_spk[s]),
    )

    # 2) 用 pyannote.core 做严格的"目标人独占"timeline：
    #    target_timeline - union(others_timeline)
    #    这样目标人和别人重叠说话的那段会被剔掉。
    from pyannote.core import Annotation as _Ann, Segment, Timeline  # type: ignore

    target_tl = Timeline(
        [Segment(b, e) for b, e in raw_spans_by_spk[target]]
    ).support()
    guard = max(0.0, cfg.overlap_guard_ms / 1000.0)
    others_segments = [
        Segment(max(0.0, b - guard), e + guard)
        for spk, spans in raw_spans_by_spk.items()
        if spk != target
        for b, e in spans
    ]
    if others_segments:
        others_tl = Timeline(others_segments).support()
        clean_tl = target_tl.extrude(others_tl)
    else:
        clean_tl = target_tl

    # 3) 拿 clean_tl 转回 (start, end) 列表 + 过滤过短片段 + 合并相邻
    spans = [
        (seg.start, seg.end)
        for seg in clean_tl
        if seg.duration >= cfg.min_segment_sec
    ]
    spans = _merge_close(spans, gap=0.2)

    total = sum(e - b for b, e in spans)
    if total < cfg.min_target_total_sec:
        raise DiarizeFiltered(
            f"目标说话人 {target} 独占片段总时长 {total:.1f}s "
            f"< min_target_total_sec={cfg.min_target_total_sec}s"
            f"（原始 {sum(e - b for b, e in raw_spans_by_spk[target]):.1f}s，"
            f"扣除与他人重叠后剩余）"
        )

    log.info(
        "  [diarize] 目标=%s，%d 段，独占 %.1fs（共 %d speaker；"
        "扣除与他人重叠 %.1fs）",
        target,
        len(spans),
        total,
        len(raw_spans_by_spk),
        sum(e - b for b, e in raw_spans_by_spk[target]) - total,
    )

    return _concat_segments(input_path, spans, cfg.pad_ms / 1000.0)


def _merge_close(
    spans: list[tuple[float, float]], gap: float = 0.2
) -> list[tuple[float, float]]:
    if not spans:
        return []
    spans = sorted(spans)
    out: list[list[float]] = [list(spans[0])]
    for b, e in spans[1:]:
        if b - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([b, e])
    return [(b, e) for b, e in out]


def _ffmpeg_extract(src: Path, start: float, length: float, dst: Path) -> None:
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", f"{max(0.0, start):.3f}",
        "-t", f"{max(0.05, length):.3f}",
        "-i", str(src),
        "-vn", "-c:a", "pcm_s16le",
        str(dst),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"ffmpeg 切片失败: {(e.stderr or b'').decode(errors='ignore')[-300:]}"
        ) from e


def _concat_segments(
    input_path: Path,
    spans: list[tuple[float, float]],
    pad: float,
) -> Path:
    """切多段 → ffmpeg concat demuxer 拼接 → 替换原文件。"""
    if not spans:
        raise RuntimeError("无可拼接片段")

    with tempfile.TemporaryDirectory(prefix="diar_cat_") as tmp_s:
        tmp = Path(tmp_s)
        parts: list[Path] = []
        for i, (b, e) in enumerate(spans):
            sb = max(0.0, b - pad)
            length = (e - b) + 2 * pad
            seg = tmp / f"seg_{i:04d}.wav"
            _ffmpeg_extract(input_path, sb, length, seg)
            parts.append(seg)

        list_file = tmp / "concat.txt"
        list_file.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in parts),
            encoding="utf-8",
        )

        out_tmp = tmp / "out.wav"
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0",
            "-i", str(list_file),
            "-c", "copy",
            str(out_tmp),
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=600)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(
                f"ffmpeg concat 失败: "
                f"{(e.stderr or b'').decode(errors='ignore')[-300:]}"
            ) from e

        # 拼接结果统一为 wav；非 wav 输入直接换扩展名
        target = input_path
        if target.suffix.lower() != ".wav":
            target = input_path.with_suffix(".wav")
        shutil.copy2(str(out_tmp), str(target))
        if target != input_path:
            input_path.unlink(missing_ok=True)
        return target

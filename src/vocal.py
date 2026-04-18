"""人声提取（vocal separation）。

后端：Demucs v4。通过 CLI 子进程调用，避免在主进程导入庞大的 torch。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class VocalConfig:
    enabled: bool = False
    backend: str = "demucs"          # 目前仅 demucs
    model: str = "htdemucs"          # htdemucs / htdemucs_ft / mdx_extra ...
    device: str = "auto"             # auto / cpu / cuda / mps
    shifts: int = 0                  # 0=最快；>0 提质量、成倍变慢


def _resolve_device(device: str) -> str:
    """auto → 自动选择 cuda > mps > cpu。"""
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


def is_available() -> bool:
    """检测 demucs CLI / Python 包是否可用。"""
    if shutil.which("demucs"):
        return True
    try:
        import demucs  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def extract_vocals(input_path: Path, cfg: VocalConfig) -> Path:
    """
    在原地把音频替换为只含人声的版本。

    返回新路径（默认与 input_path 相同；若 demucs 输出扩展名不同会调整）。
    失败抛 RuntimeError。
    """
    if not cfg.enabled:
        return input_path
    if cfg.backend.lower() != "demucs":
        raise RuntimeError(f"未知的 vocal_extract.backend: {cfg.backend}")

    device = _resolve_device(cfg.device)
    log.info(
        "  [vocal] demucs 提取人声 (model=%s device=%s shifts=%d) ← %s",
        cfg.model, device, cfg.shifts, input_path.name,
    )

    with tempfile.TemporaryDirectory(prefix="demucs_") as tmpdir:
        out_root = Path(tmpdir)
        cmd = [
            "demucs",
            "-n", cfg.model,
            "--two-stems", "vocals",
            "-d", device,
            "--shifts", str(max(0, cfg.shifts)),
            "-o", str(out_root),
            str(input_path),
        ]
        try:
            r = subprocess.run(
                cmd, check=True, capture_output=True, timeout=1800
            )
        except FileNotFoundError as e:
            raise RuntimeError(
                "未检测到 demucs 命令。请先安装：pip install demucs"
            ) from e
        except subprocess.CalledProcessError as e:
            err = (e.stderr or b"").decode(errors="ignore").strip()
            raise RuntimeError(f"demucs 处理失败: {err[-500:]}") from e
        log.debug("demucs stdout: %s", (r.stdout or b"").decode(errors="ignore"))

        # demucs 输出布局：{out_root}/{model_name}/{track_stem}/vocals.wav
        candidates = list(out_root.rglob("vocals.*"))
        if not candidates:
            files = [p.relative_to(out_root) for p in out_root.rglob("*") if p.is_file()]
            raise RuntimeError(f"demucs 未产出 vocals 文件；目录内容: {files}")
        vocals = candidates[0]

        # 用 vocals 文件替换原始文件（保持 input_path 的扩展名以兼容下游处理）
        target = input_path.with_suffix(vocals.suffix)
        shutil.copy2(str(vocals), str(target))
        if target != input_path:
            input_path.unlink(missing_ok=True)
        return target

"""媒体二进制基建单源：ffmpeg/ffprobe 解析+能力探测+异步执行信封+确定性探测族。

三仓收归（r276，r247 挂账直兑）：piying（合成/质检/资产/导出）、yiwei（转码/时长）、
nexus media_tts（转码）此前四种二进制解析形态并存；本原语统一「imageio 内置优先、
系统 PATH 兜底」双二进制解析与子进程执行错误信封。合成编排（ass 烧录/ducking/
双通道）业务性强留各业务仓（r247 判词）；imageio-ffmpeg 由消费方仓声明依赖，
此处惰性 import，缺包时在解析点 fail-loud。
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from nexus.logging import get_logger

logger = get_logger("nexus.media_ffmpeg")

_DURATION_RE = re.compile(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)")
_BLACK_RE = re.compile(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)")
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([\d.]+)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*([\d.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)")
_ERROR_TAIL_CHARS = 400
_PROC_TIMEOUT_S = 300.0
_PROBE_TIMEOUT_S = 60


class MediaToolError(RuntimeError):
    pass


@lru_cache(maxsize=None)
def resolve_imageio_ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise MediaToolError(f"imageio-ffmpeg 不可用: {exc}") from exc


@lru_cache(maxsize=None)
def resolve_ffmpeg_exe(prefer_system: bool = False) -> str:
    system = shutil.which("ffmpeg")
    if prefer_system and system:
        return system
    try:
        return resolve_imageio_ffmpeg_exe()
    except MediaToolError:
        if system:
            return system
        raise MediaToolError("ffmpeg 不可用：imageio-ffmpeg 缺失且系统 PATH 无 ffmpeg") from None


@lru_cache(maxsize=None)
def resolve_ffprobe_exe() -> str | None:
    return shutil.which("ffprobe")



@lru_cache(maxsize=None)
def bin_has(bin_path: str, capability: str, *, is_filter: bool = False) -> bool:
    sub = "-filters" if is_filter else "-encoders"
    try:
        probe = subprocess.run(
            [bin_path, "-hide_banner", sub], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and f" {capability} " in probe.stdout


async def run_media_bin(
    bin_path: str,
    args: list[str],
    *,
    label: str = "media",
    cwd: Path | None = None,
    timeout_s: float = _PROC_TIMEOUT_S,
) -> str:
    proc = await asyncio.create_subprocess_exec(
        bin_path, *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd) if cwd else None,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        raise MediaToolError(f"{label} 超时（>{timeout_s:g}s）") from None
    text = stderr.decode(errors="ignore")
    if proc.returncode != 0:
        raise MediaToolError(f"{label} 失败: {text[-_ERROR_TAIL_CHARS:]}")
    return text


def probe_duration_s_sync(path: Path) -> float:
    target = Path(path)
    if not target.exists():
        raise MediaToolError(f"媒体文件不存在: {target}")
    ffprobe = resolve_ffprobe_exe()
    if ffprobe:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(target)],
            capture_output=True, text=True, timeout=_PROBE_TIMEOUT_S,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            return float(probe.stdout.strip())
    proc = subprocess.run(
        [resolve_ffmpeg_exe(prefer_system=True), "-i", str(target)],
        capture_output=True, text=True, timeout=_PROBE_TIMEOUT_S,
    )
    match = _DURATION_RE.search(proc.stderr or "")
    if not match:
        raise MediaToolError(f"无法解析时长: {target.name}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


async def probe_duration_s(path: Path) -> float:
    target = Path(path)
    if not target.exists():
        raise MediaToolError(f"媒体文件不存在: {target}")
    ffprobe = resolve_ffprobe_exe()
    if ffprobe:
        proc = await asyncio.create_subprocess_exec(
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(target),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=_PROBE_TIMEOUT_S)
        if proc.returncode == 0 and stdout.strip():
            return float(stdout.decode().strip())
    proc = await asyncio.create_subprocess_exec(
        resolve_ffmpeg_exe(prefer_system=True), "-i", str(target),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=_PROBE_TIMEOUT_S)
    match = _DURATION_RE.search(stderr.decode(errors="ignore"))
    if not match:
        raise MediaToolError(f"无法解析时长: {target.name}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def probe_format_tags(path: Path) -> dict:
    ffprobe = resolve_ffprobe_exe()
    if not ffprobe:
        raise MediaToolError("ffprobe 不可用（系统未安装）")
    target = Path(path)
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format_tags", "-of", "json", str(target)],
        capture_output=True, text=True, timeout=_PROBE_TIMEOUT_S,
    )
    if probe.returncode != 0:
        raise MediaToolError(f"ffprobe 元数据探测失败: {probe.stderr[:200]}")
    return json.loads(probe.stdout or "{}")


@dataclass
class MediaQualityEvents:
    black_segments: list[tuple[float, float, float]] = field(default_factory=list)
    freeze_segments: list[tuple[float, float, float]] = field(default_factory=list)
    silence_segments: list[tuple[float, float, float]] = field(default_factory=list)
    probe_ok: bool = True
    error: str = ""


async def probe_media_quality(
    path: Path,
    *,
    black_min_s: float = 2.0,
    freeze_min_s: float = 2.0,
    silence_min_s: float = 3.0,
    duration_hint: float | None = None,
    prefer_system: bool = False,
) -> MediaQualityEvents:
    events = MediaQualityEvents()
    if not Path(path).exists():
        events.probe_ok = False
        events.error = f"媒体文件缺失: {path}"
        return events
    video_filter = (
        f"blackdetect=d={black_min_s:g}:pix_th=0.10,freezedetect=n=-60dB:d={freeze_min_s:g}"
    )
    audio_filter = f"silencedetect=n=-50dB:d={silence_min_s:g}"
    args = [
        "-hide_banner", "-nostats", "-i", str(path),
        "-vf", video_filter, "-af", audio_filter, "-f", "null", "-",
    ]
    try:
        text = await run_media_bin(
            resolve_ffmpeg_exe(prefer_system=prefer_system), args, label="quality_probe"
        )
    except MediaToolError as exc:
        events.probe_ok = False
        events.error = str(exc)
        return events
    events.black_segments = [
        (float(m[0]), float(m[1]), float(m[2])) for m in _BLACK_RE.findall(text)
    ]
    freeze_starts = [float(v) for v in _FREEZE_START_RE.findall(text)]
    freeze_durs = [float(v) for v in _FREEZE_DUR_RE.findall(text)]
    events.freeze_segments = [
        (start, start + dur, dur) for start, dur in zip(freeze_starts, freeze_durs)
    ]
    if len(freeze_starts) > len(freeze_durs):
        tail = freeze_starts[-1]
        end = duration_hint if duration_hint else tail
        events.freeze_segments.append((tail, end, end - tail))
    events.silence_segments = [
        (float(end) - float(dur), float(end), float(dur))
        for end, dur in _SILENCE_END_RE.findall(text)
    ]
    return events


__all__ = [
    "MediaQualityEvents",
    "MediaToolError",
    "bin_has",
    "probe_duration_s",
    "probe_duration_s_sync",
    "probe_format_tags",
    "probe_media_quality",
    "resolve_ffmpeg_exe",
    "resolve_ffprobe_exe",
    "resolve_imageio_ffmpeg_exe",
    "run_media_bin",
]

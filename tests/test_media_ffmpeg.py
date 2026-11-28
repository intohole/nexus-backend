import asyncio
import subprocess
from pathlib import Path

import pytest

from nexus.media_ffmpeg import (
    MediaQualityEvents,
    MediaToolError,
    bin_has,
    probe_duration_s,
    probe_duration_s_sync,
    probe_format_tags,
    probe_media_quality,
    resolve_ffmpeg_exe,
    resolve_ffprobe_exe,
    resolve_imageio_ffmpeg_exe,
    run_media_bin,
)

_MISSING = Path("/nonexistent/r276_missing.bin")


def _have_ffmpeg() -> bool:
    try:
        return bool(resolve_ffmpeg_exe())
    except MediaToolError:
        return False


pytestmark = pytest.mark.skipif(not _have_ffmpeg(), reason="imageio-ffmpeg/ffmpeg 均不可用")


@pytest.fixture(autouse=True)
def _clear_caches():
    resolve_ffmpeg_exe.cache_clear()
    resolve_imageio_ffmpeg_exe.cache_clear()
    resolve_ffprobe_exe.cache_clear()
    bin_has.cache_clear()
    yield
    resolve_ffmpeg_exe.cache_clear()
    resolve_imageio_ffmpeg_exe.cache_clear()
    resolve_ffprobe_exe.cache_clear()
    bin_has.cache_clear()


@pytest.fixture
def tone_wav(tmp_path):
    out = tmp_path / "tone.wav"
    subprocess.run(
        [resolve_ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         str(out)],
        capture_output=True, timeout=60, check=True,
    )
    return out


@pytest.fixture
def flat_mp4(tmp_path):
    out = tmp_path / "flat.mp4"
    subprocess.run(
        [resolve_ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
        capture_output=True, timeout=60, check=True,
    )
    return out


def test_media_tool_error_is_runtime_error():
    assert issubclass(MediaToolError, RuntimeError)


def test_resolve_ffmpeg_exe_returns_existing_path():
    path = resolve_ffmpeg_exe()
    assert Path(path).exists()


def test_resolve_imageio_ffmpeg_exe_returns_existing_path():
    assert Path(resolve_imageio_ffmpeg_exe()).exists()


def test_resolve_ffprobe_exe_shape():
    probe = resolve_ffprobe_exe()
    assert probe is None or Path(probe).exists()


def test_bin_has_real_encoder():
    assert bin_has(resolve_ffmpeg_exe(), "libx264") is True


def test_bin_has_missing_capability():
    assert bin_has(resolve_ffmpeg_exe(), "no_such_encoder_xyz") is False


def test_bin_has_fake_binary():
    assert bin_has("/nonexistent/ffmpeg-fake", "libx264") is False


@pytest.mark.asyncio
async def test_run_media_bin_success_returns_stderr():
    text = await run_media_bin(resolve_ffmpeg_exe(), ["-hide_banner", "-version"], label="smoke")
    assert isinstance(text, str)


@pytest.mark.asyncio
async def test_run_media_bin_failure_raises_with_tail():
    with pytest.raises(MediaToolError, match="probe_fail"):
        await run_media_bin(
            resolve_ffmpeg_exe(), ["-i", str(_MISSING), "-f", "null", "-"],
            label="probe_fail",
        )


def test_probe_duration_s_sync_real_chain(tone_wav):
    assert 0.5 < probe_duration_s_sync(tone_wav) < 2.0


def test_probe_duration_s_sync_missing_file():
    with pytest.raises(MediaToolError, match="不存在"):
        probe_duration_s_sync(_MISSING)


@pytest.mark.asyncio
async def test_probe_duration_s_async_real_chain(tone_wav):
    assert 0.5 < await probe_duration_s(tone_wav) < 2.0


def test_probe_format_tags_real_chain(tone_wav):
    assert isinstance(probe_format_tags(tone_wav), dict)


def test_probe_media_quality_clean_video(flat_mp4):
    events = asyncio.run(probe_media_quality(flat_mp4, duration_hint=1.0))
    assert events.probe_ok is True
    assert events.black_segments == []
    assert events.freeze_segments == []
    assert events.silence_segments == []


def test_probe_media_quality_missing_file():
    events = asyncio.run(probe_media_quality(_MISSING))
    assert events.probe_ok is False
    assert events.error


def test_probe_media_quality_parse_from_synthetic_stderr(tmp_path, monkeypatch):
    import nexus.media_ffmpeg as mf

    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"x")
    synthetic = (
        "[blackdetect @ 0x1] black_start:0.5 black_end:2.7 black_duration:2.2\n"
        "[freezedetect @ 0x2] freeze_start: 3.0\n"
        "[freezedetect @ 0x2] freeze_duration: 2.5\n"
        "[silencedetect @ 0x3] silence_end: 5.5 | silence_duration: 3.1\n"
    )

    async def fake_run(bin_path, args, **kwargs):
        return synthetic

    monkeypatch.setattr(mf, "run_media_bin", fake_run)
    events = asyncio.run(probe_media_quality(fake, duration_hint=6.0))
    assert events.black_segments == [(0.5, 2.7, 2.2)]
    assert events.freeze_segments == [(3.0, 5.5, 2.5)]
    assert events.silence_segments == [(2.4, 5.5, 3.1)]


def test_probe_media_quality_freeze_tail_uses_duration_hint(tmp_path, monkeypatch):
    import nexus.media_ffmpeg as mf

    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"x")

    async def fake_run(bin_path, args, **kwargs):
        return "[freezedetect @ 0x2] freeze_start: 4.0\n"

    monkeypatch.setattr(mf, "run_media_bin", fake_run)
    events = asyncio.run(probe_media_quality(fake, duration_hint=7.5))
    assert events.freeze_segments == [(4.0, 7.5, 3.5)]


def test_probe_media_quality_run_failure_is_honest_skip(tmp_path, monkeypatch):
    import nexus.media_ffmpeg as mf

    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"x")

    async def fake_run(bin_path, args, **kwargs):
        raise MediaToolError("quality_probe 失败: boom")

    monkeypatch.setattr(mf, "run_media_bin", fake_run)
    events = asyncio.run(probe_media_quality(fake))
    assert events.probe_ok is False
    assert "boom" in events.error


def test_probe_media_quality_events_default_shape():
    events = MediaQualityEvents()
    assert events.black_segments == []
    assert events.probe_ok is True
    assert events.error == ""

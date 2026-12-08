from pathlib import Path

import pytest

from director.config import OutputSpec, SectionPlan
from director.loop import build_filter, expected_duration


def test_filter_none():
    f = build_filter("none", 6.0, 24, (1440, 1080))
    assert f == "[0:v]scale=1440:1080:flags=lanczos,fps=24,format=yuv420p[v]"


def test_filter_crossfade():
    f = build_filter("crossfade", 6.0, 24, (1440, 1080), crossfade=1.0)
    assert "trim=start=1.000000" in f
    assert "trim=duration=1.000000" in f
    # 主體長 5s，交疊 1s → offset 4s
    assert "xfade=transition=fade:duration=1.000000:offset=4.000000" in f
    assert f.endswith("format=yuv420p[v]")


def test_filter_pingpong():
    f = build_filter("pingpong", 6.0, 24, (1440, 1080))
    assert "reverse" in f and "concat=n=2:v=1:a=0" in f
    assert "trim=start=0.041667" in f  # 去掉折返點重複幀


@pytest.mark.parametrize(
    "mode, dur, xf, msg",
    [
        ("crossfade", 2.0, 1.0, "crossfade_seconds"),
        ("pingpong", 0.05, 1.0, "太短"),
        ("spin", 6.0, 1.0, "未知"),
    ],
)
def test_filter_errors(mode, dur, xf, msg):
    with pytest.raises(ValueError, match=msg):
        build_filter(mode, dur, 24, (1440, 1080), xf)


def test_filter_odd_size():
    with pytest.raises(ValueError, match="偶數"):
        build_filter("none", 6.0, 24, (1441, 1080))


def test_expected_duration():
    assert expected_duration("crossfade", 6.0, 24, 1.0) == 5.0
    assert expected_duration("pingpong", 6.0, 24) == pytest.approx(12 - 2 / 24)
    assert expected_duration("none", 6.0, 24) == 6.0


# --------------------------------------------------------------------------- #
# 需要 ffmpeg 的整合測試：假片段 → loop → 驗證長度與尺寸
# --------------------------------------------------------------------------- #

def _ffmpeg_available() -> bool:
    try:
        from director.ffmpeg import ffmpeg_exe

        ffmpeg_exe()
        return True
    except Exception:  # noqa: BLE001
        return False


needs_ffmpeg = pytest.mark.skipif(not _ffmpeg_available(), reason="找不到 ffmpeg")


@pytest.fixture(scope="module")
def fake_clip(tmp_path_factory) -> Path:
    from director.fake import make_fake_clip

    p = tmp_path_factory.mktemp("clips") / "fake.mp4"
    make_fake_clip(p, seconds=2.0, size=(320, 240), fps=12, seed=3, log=lambda *_: None)
    return p


@needs_ffmpeg
@pytest.mark.parametrize("mode", ["crossfade", "pingpong", "none"])
def test_make_loop_roundtrip(tmp_path: Path, fake_clip: Path, mode):
    from director.ffmpeg import probe
    from director.loop import make_loop

    out = OutputSpec(final_size=(640, 480), fps=12)
    plan = SectionPlan(id="x", loop_mode=mode, crossfade_seconds=0.5)
    dst = tmp_path / f"{mode}.mp4"
    assert make_loop(fake_clip, dst, plan, out, log=lambda *_: None) == dst

    info = probe(dst)
    assert (info.width, info.height) == (640, 480)
    assert info.fps == pytest.approx(12, abs=0.01)
    assert info.duration == pytest.approx(expected_duration(mode, 2.0, 12, 0.5), abs=0.15)

    # 已存在 → 略過
    assert make_loop(fake_clip, dst, plan, out, log=lambda *_: None) is None
    assert make_loop(fake_clip, dst, plan, out, force=True, log=lambda *_: None) == dst


@needs_ffmpeg
def test_make_loop_missing_source(tmp_path: Path):
    from director.ffmpeg import FFmpegError
    from director.loop import make_loop

    with pytest.raises(FFmpegError, match="找不到片段"):
        make_loop(tmp_path / "nope.mp4", tmp_path / "out.mp4", SectionPlan(id="x"), OutputSpec())

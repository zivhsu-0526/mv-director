from pathlib import Path

import pytest

from director.config import ConfigError, parse_song
from director.film import build_film_filter, make_film, stretch_filter


def test_film_filter_offsets_and_lengths():
    filt, in_len = build_film_filter([(20, "dissolve"), (7, "cut"), (16, "dissolve")], 24, dissolve=1.5)
    # 轉場從下一段的時間碼開始：第 2 段 0:20、第 3 段 0:27
    assert "xfade=transition=fade:duration=1.500000:offset=20.000000" in filt
    assert "xfade=transition=fade:duration=0.041667:offset=27.000000" in filt   # cut = 一幀
    assert in_len == pytest.approx([21.5, 7 + 1 / 24, 16])
    assert "fade=t=in:st=0:d=2.000000" in filt
    assert "fade=t=out:st=38.000000:d=5.000000" in filt
    assert filt.endswith("[v]")


def test_film_filter_short_shot_limits_dissolve():
    filt, _ = build_film_filter([(2, "dissolve"), (10, "dissolve")], 24, dissolve=1.5)
    assert "duration=1.000000:offset=2.000000" in filt


def test_stretch_filter_slows_short_clips_and_trims_long_ones():
    slow = stretch_filter(6.0, 13.0, 24)   # 6s → 13s：補幀放慢，只播一次
    assert slow.startswith("setpts=2.166667*(PTS-STARTPTS),minterpolate=fps=24")
    assert "trim=duration=13.000000" in slow
    cut = stretch_filter(6.0, 4.0, 24)     # 比片段短：不加速，只裁切
    assert "minterpolate" not in cut and "trim=duration=4.000000" in cut


def test_film_filter_scales_to_final_size():
    filt, _ = build_film_filter([(3, "cut"), (3, "cut")], 24, size=(1440, 1080))
    assert filt.count("scale=1440:1080:flags=lanczos") == 2


def _song(tmp_path: Path, sections):
    root = tmp_path / "demo"
    root.mkdir()
    return parse_song({"id": "demo", "output": {"final_size": [320, 240], "fps": 12}, "sections": sections}, root)


def test_section_seconds_validation(tmp_path: Path):
    with pytest.raises(ConfigError, match="seconds"):
        _song(tmp_path, [{"id": "a", "seconds": 0}])


def test_section_transition_validation(tmp_path: Path):
    with pytest.raises(ConfigError, match="transition"):
        _song(tmp_path, [{"id": "a", "transition": "wipe"}])


def test_film_needs_seconds(tmp_path: Path):
    song = _song(tmp_path, [{"id": "a", "seconds": 3}, {"id": "b"}])
    with pytest.raises(ConfigError, match="seconds"):
        make_film(song)


def test_make_film_roundtrip(tmp_path: Path):
    from director.fake import make_fake_clip
    from director.ffmpeg import probe

    song = _song(tmp_path, [
        {"id": "a", "seconds": 3, "transition": "dissolve"},
        {"id": "b", "seconds": 2, "transition": "cut"},
        {"id": "c", "seconds": 4},
    ])
    for i, sec in enumerate(song.sections):   # 1 秒的假 loop，比每段都短 → 一定會重複播放
        make_fake_clip(song.loop_path(sec.id), seconds=1.0, size=(320, 240), fps=12, seed=i, log=lambda *_: None)
    dst = make_film(song, dissolve=0.5, fade_in=0.5, fade_out=1.0, repeat=True, log=lambda *_: None)
    info = probe(dst)
    assert (info.width, info.height) == (320, 240)
    assert info.duration == pytest.approx(9.0, abs=0.15)
    assert make_film(song, repeat=True, log=lambda *_: None) is None   # 已存在 → 略過


def test_make_film_stretch_roundtrip(tmp_path: Path):
    from director.fake import make_fake_clip
    from director.ffmpeg import probe

    song = _song(tmp_path, [
        {"id": "a", "seconds": 3, "transition": "dissolve"},
        {"id": "b", "seconds": 0.5, "transition": "cut"},
        {"id": "c", "seconds": 2},
    ])
    for i, sec in enumerate(song.sections):   # 1 秒、較小的假片段 → a、c 放慢，b 裁切，全部放大
        make_fake_clip(song.clip_path(sec.id), seconds=1.0, size=(160, 120), fps=12, seed=i, log=lambda *_: None)
    dst = make_film(song, dissolve=0.5, fade_in=0.5, fade_out=1.0, log=lambda *_: None)
    info = probe(dst)
    assert (info.width, info.height) == (320, 240)
    assert info.duration == pytest.approx(5.5, abs=0.15)

    # 重跑：片段沒變的段落沿用中繼檔；改了片段的那段才重算
    make_fake_clip(song.clip_path("b"), seconds=1.0, size=(160, 120), fps=12, seed=9, force=True, log=lambda *_: None)
    lines: list[str] = []
    make_film(song, dissolve=0.5, force=True, log=lines.append)
    assert sum("沿用" in x and x.startswith("  ") for x in lines) == 2
    assert any(x.startswith("  b:") and "沿用" not in x for x in lines)

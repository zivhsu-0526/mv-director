import numpy as np
import pytest

from director.animate import build_prompt, num_frames_for
from director.config import SectionPlan, Storyboard


@pytest.mark.parametrize("seconds, fps, expected", [(6, 24, 145), (5, 24, 121), (6, 30, 177), (0.1, 24, 9)])
def test_num_frames_is_8k_plus_1(seconds, fps, expected):
    n = num_frames_for(seconds, fps)
    assert n == expected and (n - 1) % 8 == 0


def test_build_prompt_order():
    sb = Storyboard(visual_style="film look")
    plan = SectionPlan(id="x", image_prompt="a room", motion_prompt="slow push-in")
    assert build_prompt(sb, plan) == "a room. slow push-in. film look"


def test_write_video_roundtrip(tmp_path):
    from director.ffmpeg import probe, write_video

    frames = (np.full((48, 64, 3), i * 20, dtype=np.uint8) for i in range(12))
    dst = write_video(frames, 12, tmp_path / "v.mp4")
    info = probe(dst)
    assert (info.width, info.height) == (64, 48)
    assert info.fps == pytest.approx(12)
    assert info.duration == pytest.approx(1.0, abs=0.1)

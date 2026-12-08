from pathlib import Path

import pytest
import yaml

from director.config import ConfigError, Storyboard, load_storyboard, parse_song
from director.keyframe import build_prompt, existing_candidates, pick_keyframe

STORYBOARD = """\
# 註解要保留
global:
  visual_style: film look
sections:
  - id: intro
    # 前奏
    image_prompt: a room
    selected_keyframe: null
  - id: chorus1
    image_prompt: sky
    loop_mode: crossfade
"""


@pytest.fixture
def song(tmp_path: Path):
    root = tmp_path / "demo"
    root.mkdir()
    (root / "song.yaml").write_text(
        yaml.safe_dump({"id": "demo", "sections": [{"id": "intro", "name": "前奏"}, {"id": "chorus1", "name": "副歌"}]}),
        encoding="utf-8",
    )
    (root / "storyboard.yaml").write_text(STORYBOARD, encoding="utf-8")
    for sec, seeds in (("intro", (11, 22)), ("chorus1", (33,))):
        d = root / "keyframes" / sec
        d.mkdir(parents=True)
        for s in seeds:
            (d / f"{s}.png").write_bytes(b"x")
        (d / "_contact.jpg").write_bytes(b"x")
    return parse_song(yaml.safe_load((root / "song.yaml").read_text(encoding="utf-8")), root)


def test_build_prompt():
    sb = Storyboard(visual_style="film look")
    assert build_prompt(sb, "a room") == "film look, a room"
    assert build_prompt(Storyboard(), "a room") == "a room"


def test_existing_candidates_ignores_contact_sheet(song):
    names = [p.name for p in existing_candidates(song.keyframes_dir / "intro")]
    assert names == ["11.png", "22.png"]
    assert existing_candidates(song.keyframes_dir / "nope") == []


def test_pick_replaces_existing_key_and_keeps_comments(song):
    pick_keyframe(song, "intro", "22", log=lambda *_: None)
    text = song.storyboard_path.read_text(encoding="utf-8")
    assert "# 註解要保留" in text and "# 前奏" in text
    assert "selected_keyframe: intro/22.png" in text
    assert load_storyboard(song).plan("intro").selected_keyframe == "intro/22.png"
    # 其他段不受影響
    assert load_storyboard(song).plan("chorus1").selected_keyframe is None


def test_pick_inserts_key_when_missing(song):
    pick_keyframe(song, "chorus1", "33.png", log=lambda *_: None)
    sb = load_storyboard(song)
    assert sb.plan("chorus1").selected_keyframe == "chorus1/33.png"
    assert sb.plan("chorus1").loop_mode == "crossfade"
    assert sb.plan("intro").selected_keyframe is None


def test_effective_keyframe_auto_then_picked(song):
    from director.keyframe import effective_keyframe

    sb = load_storyboard(song)
    # 沒挑選 → 自動用第一張候選
    path, picked = effective_keyframe(song, sb.plan("intro"))
    assert path.name == "11.png" and picked is False
    # 沒候選 → None
    (song.keyframes_dir / "chorus1" / "33.png").unlink()
    assert effective_keyframe(song, sb.plan("chorus1")) == (None, False)
    # 挑選後 → 人工
    pick_keyframe(song, "intro", "22", log=lambda *_: None)
    path, picked = effective_keyframe(song, load_storyboard(song).plan("intro"))
    assert path.name == "22.png" and picked is True


def test_effective_keyframe_missing_selected_file(song):
    from director.keyframe import effective_keyframe

    pick_keyframe(song, "intro", "22", log=lambda *_: None)
    (song.keyframes_dir / "intro" / "22.png").unlink()
    with pytest.raises(ConfigError, match="不存在"):
        effective_keyframe(song, load_storyboard(song).plan("intro"))


def test_pick_errors(song):
    with pytest.raises(ConfigError, match="候選：11, 22"):
        pick_keyframe(song, "intro", "99", log=lambda *_: None)
    with pytest.raises(ConfigError, match="找不到段落"):
        pick_keyframe(song, "nope", "11", log=lambda *_: None)

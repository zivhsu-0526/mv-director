from pathlib import Path

import pytest
import yaml

from director.config import ConfigError, load_song, load_storyboard, parse_song, parse_storyboard


def _song_data(**over):
    d = {
        "id": "demo",
        "title": "Demo",
        "artist": "Band",
        "output": {"aspect": "4:3", "gen_size": [1024, 768], "final_size": [1440, 1080], "fps": 24},
        "sections": [
            {"id": "intro", "name": "前奏", "lyrics_ref": None},
            {"id": "chorus1", "name": "副歌", "lyrics_ref": "chorus"},
        ],
    }
    d.update(over)
    return d


def test_parse_song_ok(tmp_path: Path):
    root = tmp_path / "demo"
    root.mkdir()
    song = parse_song(_song_data(), root)
    assert song.id == "demo"
    assert song.section_ids == ["intro", "chorus1"]
    assert song.output.final_size == (1440, 1080)
    assert song.loop_path("chorus1") == root / "loops" / "chorus1.mp4"
    assert [s.id for s in song.select_sections(["chorus1"])] == ["chorus1"]
    assert [s.id for s in song.select_sections(None)] == ["intro", "chorus1"]


def test_song_id_must_match_folder(tmp_path: Path):
    with pytest.raises(ConfigError, match="資料夾"):
        parse_song(_song_data(id="other"), tmp_path / "demo")


@pytest.mark.parametrize(
    "output, msg",
    [
        ({"gen_size": [1000, 750]}, "32"),
        ({"gen_size": [1024, 576]}, "比例"),
        ({"final_size": [1920, 1080]}, "比例"),
        ({"fps": 0}, "fps"),
    ],
)
def test_song_output_validation(tmp_path: Path, output, msg):
    base = _song_data()["output"]
    base.update(output)
    with pytest.raises(ConfigError, match=msg):
        parse_song(_song_data(output=base), tmp_path / "demo")


def test_animate_size_defaults_to_gen_size(tmp_path: Path):
    song = parse_song(_song_data(), tmp_path / "demo")
    assert song.output.animate_size is None and song.output.clip_size == (1024, 768)
    out = _song_data()["output"]
    out["animate_size"] = [768, 576]
    song = parse_song(_song_data(output=out), tmp_path / "demo")
    assert song.output.clip_size == (768, 576)
    out["animate_size"] = [800, 600]
    with pytest.raises(ConfigError, match="animate_size"):
        parse_song(_song_data(output=out), tmp_path / "demo")


def test_song_duplicate_section(tmp_path: Path):
    d = _song_data()
    d["sections"].append({"id": "intro", "name": "again"})
    with pytest.raises(ConfigError, match="重複"):
        parse_song(d, tmp_path / "demo")


def test_unknown_section_selection(tmp_path: Path):
    song = parse_song(_song_data(), tmp_path / "demo")
    with pytest.raises(ConfigError, match="找不到段落"):
        song.select_sections(["nope"])


def test_load_song_by_id_and_path(tmp_path: Path):
    songs = tmp_path / "songs" / "demo"
    songs.mkdir(parents=True)
    (songs / "song.yaml").write_text(yaml.safe_dump(_song_data(), allow_unicode=True), encoding="utf-8")
    assert load_song("demo", tmp_path).id == "demo"
    assert load_song(songs / "song.yaml").id == "demo"
    assert load_song(songs).id == "demo"
    with pytest.raises(ConfigError, match="找不到"):
        load_song("missing", tmp_path)


def test_storyboard_defaults_when_missing(tmp_path: Path):
    song = parse_song(_song_data(), tmp_path / "demo")
    sb = load_storyboard(song)
    plan = sb.plan("chorus1")
    assert plan.loop_mode == "crossfade" and plan.clip_seconds == 6.0 and plan.crossfade_seconds == 1.0
    with pytest.raises(ConfigError, match="mvd storyboard"):
        load_storyboard(song, required=True)


def test_storyboard_parse(tmp_path: Path):
    song = parse_song(_song_data(), tmp_path / "demo")
    sb = parse_storyboard(
        {
            "global": {"visual_style": "grainy film", "palette": ["#112233"]},
            "sections": [
                {"id": "chorus1", "image_prompt": "x", "loop_mode": "pingpong", "clip_seconds": 5, "seed": 7,
                 "selected_keyframe": "chorus1/7.png"},
            ],
        },
        song,
    )
    assert sb.visual_style == "grainy film"
    assert sb.palette == ("#112233",)
    assert sb.plan("chorus1").loop_mode == "pingpong"
    assert sb.plan("chorus1").seed == 7
    assert sb.plan("chorus1").selected_keyframe == "chorus1/7.png"
    assert sb.plan("intro").loop_mode == "crossfade"  # 沒寫 → 預設


@pytest.mark.parametrize(
    "section, msg",
    [
        ({"id": "nope"}, "不在 song.yaml"),
        ({"id": "intro", "loop_mode": "spin"}, "loop_mode"),
        ({"id": "intro", "clip_seconds": 2, "crossfade_seconds": 1}, "crossfade_seconds"),
        ({"id": "intro", "clip_seconds": 0}, "clip_seconds"),
    ],
)
def test_storyboard_validation(tmp_path: Path, section, msg):
    song = parse_song(_song_data(), tmp_path / "demo")
    with pytest.raises(ConfigError, match=msg):
        parse_storyboard({"sections": [section]}, song)


def test_repo_feifei_song_is_valid():
    """repo 內附的《廢廢》song.yaml 必須永遠可讀。"""
    root = Path(__file__).resolve().parents[1]
    song = load_song("feifei", root)
    assert song.title == "廢廢"
    assert len(song.sections) >= 5

from pathlib import Path

import pytest
import yaml

from director.auto import auto_song, check_plan, find_script, validate_dir, write_plan_from_script
from director.config import ConfigError

SONG = {
    "id": "demo", "title": "Demo", "output": {"final_size": [320, 240], "fps": 12},
    "sections": [{"id": "s01-a", "seconds": 3}, {"id": "s02-b", "seconds": 2, "transition": "cut"}],
}
BOARD = {"sections": [
    {"id": "s01-a", "image_prompt": "a greenhouse", "motion_prompt": "slow push-in", "loop_mode": "pingpong"},
    {"id": "s02-b", "image_prompt": "snow", "motion_prompt": "snow falling", "loop_mode": "none"},
]}


def _song_dir(tmp_path: Path) -> Path:
    d = tmp_path / "songs" / "demo"
    d.mkdir(parents=True)
    (d / "script.md").write_text("# 腳本", encoding="utf-8")
    return d


def _write(d: Path, song=SONG, board=BOARD) -> None:
    (d / "song.yaml").write_text(yaml.safe_dump(song, allow_unicode=True), encoding="utf-8")
    (d / "storyboard.yaml").write_text(yaml.safe_dump(board, allow_unicode=True), encoding="utf-8")


def test_find_script(tmp_path: Path):
    d = _song_dir(tmp_path)
    assert find_script(d).name == "script.md"
    (d / "other.md").write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError, match="--script"):
        find_script(d)
    assert find_script(d, "other.md").name == "other.md"


def test_validate_dir_reports_missing_prompts_and_seconds(tmp_path: Path):
    d = _song_dir(tmp_path)
    assert validate_dir(d)[2] == ["沒有寫出 song.yaml"]
    song = {**SONG, "sections": [{"id": "s01-a"}, {"id": "s02-b", "seconds": 2}]}
    _write(d, song, {"sections": [{"id": "s01-a", "image_prompt": "x"}]})
    errors = validate_dir(d)[2]
    assert any("seconds" in e and "s01-a" in e for e in errors)
    assert any("s01-a 沒有 motion_prompt" in e for e in errors)
    assert any("缺少段落 s02-b" in e for e in errors)
    _write(d)
    song, board, errors = validate_dir(d)
    assert errors == [] and check_plan(song, board) == []


def test_write_plan_asks_agent_to_fix_until_valid(tmp_path: Path):
    d = _song_dir(tmp_path)
    prompts: list[str] = []

    def agent(prompt, cwd, *, log=print):
        prompts.append(prompt)
        if len(prompts) == 1:   # 第一次寫壞：id 跟資料夾不一樣
            _write(cwd, {**SONG, "id": "wrong"})
        else:
            _write(cwd)

    song, _ = write_plan_from_script(d, d / "script.md", agent=agent, log=lambda *_: None)
    assert song.id == "demo" and len(prompts) == 2
    assert "script.md" in prompts[0] and "`demo`" in prompts[0]
    assert "資料夾名稱" in prompts[1]   # 檢查的錯誤訊息有帶回去


def test_write_plan_gives_up_after_retries(tmp_path: Path):
    d = _song_dir(tmp_path)
    with pytest.raises(ConfigError, match="沒有通過檢查"):
        write_plan_from_script(d, d / "script.md", agent=lambda *a, **k: None, log=lambda *_: None)


def test_auto_song_runs_whole_pipeline_from_existing_assets(tmp_path: Path):
    """分鏡由假的 agent 寫、關鍵畫面與片段已存在（不需要 GPU）：auto 應該補完 loop、歌單和整支影片。"""
    from director.config import load_song
    from director.fake import make_fake_clip
    from director.ffmpeg import probe

    d = _song_dir(tmp_path)
    (tmp_path / "player").mkdir()
    calls = []

    def agent(prompt, cwd, *, log=print):
        calls.append(prompt)
        _write(cwd, board={"sections": [{**s, "selected_keyframe": f"{s['id']}/1.png"} for s in BOARD["sections"]]})
        song = load_song(cwd)
        for i, sec in enumerate(song.sections):
            kf = song.keyframes_dir / sec.id / "1.png"
            kf.parent.mkdir(parents=True)
            kf.write_bytes(b"png")
            make_fake_clip(song.clip_path(sec.id), seconds=1.0, size=(160, 120), fps=12, seed=i, log=lambda *_: None)

    film = auto_song("demo", tmp_path, agent=agent, review=False, log=lambda *_: None)
    assert probe(film).duration == pytest.approx(5.0, abs=0.15)
    assert (d / "loops" / "s01-a.mp4").is_file()
    auto_song("demo", tmp_path, agent=agent, review=False, log=lambda *_: None)   # 重跑：分鏡已存在，不再呼叫 agent
    assert len(calls) == 1


def test_progress_goes_from_zero_to_done(tmp_path: Path):
    from director.config import load_song
    from director.fake import make_fake_clip
    from director.progress import song_progress

    d = _song_dir(tmp_path)
    (tmp_path / "player").mkdir()
    p0 = song_progress(d)
    assert p0.percent == 0 and p0.current.name == "分鏡" and "估計還要" in p0.line()

    _write(d)
    song = load_song(d)
    p1 = song_progress(d, count=2)
    assert p1.current.name == "關鍵畫面" and (p1.current.done, p1.current.total) == (0, 4)
    kf = song.keyframes_dir / "s01-a"
    kf.mkdir(parents=True)
    (kf / "1.png").write_bytes(b"x")
    p2 = song_progress(d, count=2)
    assert p2.current.done == 1 and p2.percent >= p1.percent and p2.remaining_seconds < p1.remaining_seconds

    for i, sec in enumerate(song.sections):   # 片段做出來 → 關鍵畫面算完成，換片段之後的階段
        make_fake_clip(song.clip_path(sec.id), seconds=1.0, size=(160, 120), fps=12, seed=i, log=lambda *_: None)
    p3 = song_progress(d, count=2)
    assert p3.current.name == "查片段" and p3.percent > p2.percent

    lines: list[str] = []
    auto_song("demo", tmp_path, count=2, review=False, log=lines.append)
    done = song_progress(d, count=2)
    assert done.percent == 100 and done.current is None and done.line() == "進度 100%｜全部完成"
    assert any(x.startswith("── 進度") for x in lines)


def test_cli_progress_and_auto_are_wired(tmp_path: Path, capsys):
    from director.cli import main

    d = _song_dir(tmp_path)
    _write(d)
    assert main(["--root", str(tmp_path), "progress", "demo"]) == 0
    assert "進度" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "auto", "nope"]) == 1   # 資料夾不存在 → 錯誤訊息，不是例外


def test_review_picks_keyframes_and_falls_back_to_still_clip(tmp_path: Path, monkeypatch):
    """挑圖結果寫回 storyboard；片段一直不合格 → 重生 CLIP_RETRIES 次後改用關鍵畫面慢推。舊素材在重寫分鏡時被歸檔。"""
    import json

    from PIL import Image

    import director.animate as animate
    from director.auto import CLIP_RETRIES
    from director.config import load_song, load_storyboard
    from director.fake import make_fake_clip
    from director.ffmpeg import probe

    d = _song_dir(tmp_path)
    (tmp_path / "player").mkdir()
    (d / "clips").mkdir()
    (d / "clips" / "old.mp4").write_bytes(b"old")     # 上一版留下的素材
    _write(d)
    calls = {"keyframes": 0, "clips": 0, "regen": []}

    def fake_animate(song, storyboard, ids, *, force=False, seed=None, seamless=None, backend=None, log=print):
        calls["regen"].append((list(ids), seamless))
        for sid in ids:
            make_fake_clip(song.clip_path(sid), seconds=1.0, size=(160, 120), fps=12, seed=len(calls["regen"]), force=True,
                           log=lambda *_: None)

    monkeypatch.setattr(animate, "animate_song", fake_animate)
    monkeypatch.setattr(animate, "LTXV", lambda log=print: object())

    def agent(prompt, cwd, *, log=print):
        if "_review_keyframes.json" in prompt:
            calls["keyframes"] += 1
            (cwd / "_review_keyframes.json").write_text(json.dumps({
                "s01-a": {"pick": "2", "ok": True, "reason": "好"}, "s02-b": {"pick": "1.png", "ok": True, "reason": "好"},
            }), encoding="utf-8")
        elif "_review_clips.json" in prompt:
            calls["clips"] += 1
            assert (cwd / "clips" / "_review" / "s01-a.jpg").is_file()
            (cwd / "_review_clips.json").write_text(json.dumps({
                "s01-a": {"ok": False, "reason": "第 5 格轉成側臉"}, "s02-b": {"ok": True, "reason": "合格"},
            }), encoding="utf-8")
        else:
            assert not (cwd / "clips").exists()          # 舊素材已經先移走
            _write(cwd)
            song = load_song(cwd)
            for i, sec in enumerate(song.sections):
                for n in (1, 2):
                    kf = song.keyframes_dir / sec.id / f"{n}.png"
                    kf.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (160, 120), (40 * n, 90, 120)).save(kf)

    lines: list[str] = []
    film = auto_song("demo", tmp_path, count=2, redo_storyboard=True, agent=agent, log=lines.append)

    assert [p.name for p in (d / "_old").glob("*/clips/*")] == ["old.mp4"]
    song = load_song(d)
    board = load_storyboard(song)
    assert board.plan("s01-a").selected_keyframe == "s01-a/2.png"
    assert board.plan("s02-b").selected_keyframe == "s02-b/1.png"
    # s01-a：審 1 次 + 重生後各再審 1 次；每次重生都鎖首尾幀；最後改用慢推
    assert calls["regen"][0] == (["s01-a", "s02-b"], None)      # 第一次：全部段落照分鏡設定生成
    assert calls["clips"] == CLIP_RETRIES + 1 and calls["regen"][1:] == [(["s01-a"], True)] * CLIP_RETRIES
    state = json.loads((d / "clips" / "_review.json").read_text(encoding="utf-8"))
    assert state["s01-a"]["still"] is True and state["s02-b"]["ok"] is True
    assert probe(song.clip_path("s01-a")).duration == pytest.approx(6.0, abs=0.1)   # 慢推片段 = clip_seconds
    assert probe(film).duration == pytest.approx(5.0, abs=0.15)
    assert any("請你看一下" in x and "s01-a" in x for x in lines)

    n = dict(calls)
    auto_song("demo", tmp_path, count=2, agent=agent, log=lambda *_: None)   # 重跑：都審過了，不再呼叫
    assert (calls["keyframes"], calls["clips"]) == (n["keyframes"], n["clips"])


# --------------------------------------------------------------------------- #
# 不使用 Claude Code
# --------------------------------------------------------------------------- #

def _sample_song(tmp_path: Path, song_id: str = "mysong") -> Path:
    """把 repo 的 sample/ 分鏡複製成一首歌，id 改成資料夾名稱。"""
    sample = Path(__file__).resolve().parent.parent / "songs" / "sample"
    song_dir = tmp_path / "songs" / song_id
    song_dir.mkdir(parents=True)
    text = (sample / "song.yaml").read_text(encoding="utf-8")
    (song_dir / "song.yaml").write_text(text.replace("id: sample", f"id: {song_id}", 1), encoding="utf-8")
    (song_dir / "storyboard.yaml").write_text((sample / "storyboard.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return song_dir


def test_sample_plan_is_valid(tmp_path):
    from director.auto import validate_dir

    song, storyboard, errors = validate_dir(_sample_song(tmp_path))
    assert errors == []
    assert all(storyboard.plan(s.id).image_prompt for s in song.sections)
    assert sum(s.seconds for s in song.sections) == 300


def test_no_claude_without_plan_points_to_sample(tmp_path):
    from director.auto import auto_song

    (tmp_path / "songs" / "mysong").mkdir(parents=True)
    (tmp_path / "songs" / "mysong" / "script.md").write_text("# 腳本", encoding="utf-8")

    def agent(*a, **k):
        raise AssertionError("不應該呼叫 Claude Code")

    with pytest.raises(ConfigError, match="songs/sample/song.yaml"):
        auto_song("mysong", tmp_path, use_claude=False, agent=agent, log=lambda *_: None)


def test_no_claude_rejects_redo_storyboard(tmp_path):
    from director.auto import auto_song

    _sample_song(tmp_path)
    with pytest.raises(ConfigError, match="--redo-storyboard"):
        auto_song("mysong", tmp_path, use_claude=False, redo_storyboard=True, log=lambda *_: None)

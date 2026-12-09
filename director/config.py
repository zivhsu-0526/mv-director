"""讀取與驗證 song.yaml / storyboard.yaml。

設計：
- `Song` 對應 songs/<歌曲名字>/song.yaml（手寫輸入），同時提供該首歌各資料夾的路徑。
- `Storyboard` 對應 songs/<歌曲名字>/storyboard.yaml（① 產生、可手改）。
  storyboard 可以不存在（例如先用假素材跑 ④⑤），此時每段使用 `SectionPlan` 的預設值。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

LOOP_MODES = ("crossfade", "pingpong", "none")
TRANSITIONS = ("dissolve", "cut")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ConfigError(Exception):
    """設定檔格式錯誤。"""


# --------------------------------------------------------------------------- #
# repo 根目錄
# --------------------------------------------------------------------------- #

def repo_root(explicit: str | os.PathLike | None = None) -> Path:
    """決定 repo 根目錄：--root 參數 > MVD_ROOT 環境變數 > 從 cwd 往上找 songs/ > 套件所在 repo。"""
    if explicit:
        return Path(explicit).resolve()
    if env := os.environ.get("MVD_ROOT"):
        return Path(env).resolve()
    cur = Path.cwd().resolve()
    for p in (cur, *cur.parents):
        if (p / "songs").is_dir():
            return p
    return Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# song.yaml
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class OutputSpec:
    aspect: str = "4:3"
    gen_size: tuple[int, int] = (1024, 768)         # ② 關鍵畫面解析度
    animate_size: tuple[int, int] | None = None     # ③ 影片生成解析度；None = 同 gen_size
    final_size: tuple[int, int] = (1440, 1080)      # ④ 播放檔解析度
    fps: int = 24

    @property
    def clip_size(self) -> tuple[int, int]:
        return self.animate_size or self.gen_size


@dataclass(frozen=True)
class Section:
    id: str
    name: str
    lyrics_ref: str | None = None
    mood: str = ""
    seconds: float | None = None    # 這段在整支影片裡的長度（只有 `mvd film` 用）
    transition: str = "dissolve"    # 接到下一段的轉場：dissolve | cut（只有 `mvd film` 用）


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    artist: str
    style: str
    output: OutputSpec
    sections: tuple[Section, ...]
    root: Path  # songs/<歌曲名字>/

    # -- 路徑 ---------------------------------------------------------------
    @property
    def song_path(self) -> Path:
        return self.root / "song.yaml"

    @property
    def lyrics_path(self) -> Path:
        return self.root / "lyrics.txt"

    @property
    def storyboard_path(self) -> Path:
        return self.root / "storyboard.yaml"

    @property
    def keyframes_dir(self) -> Path:
        return self.root / "keyframes"

    @property
    def clips_dir(self) -> Path:
        return self.root / "clips"

    @property
    def loops_dir(self) -> Path:
        return self.root / "loops"

    def clip_path(self, section_id: str) -> Path:
        return self.clips_dir / f"{section_id}.mp4"

    def loop_path(self, section_id: str) -> Path:
        return self.loops_dir / f"{section_id}.mp4"

    # -- 查詢 ---------------------------------------------------------------
    @property
    def section_ids(self) -> list[str]:
        return [s.id for s in self.sections]

    def section(self, section_id: str) -> Section:
        for s in self.sections:
            if s.id == section_id:
                return s
        raise ConfigError(f"{self.id}: 找不到段落 '{section_id}'，可用：{', '.join(self.section_ids)}")

    def select_sections(self, ids: list[str] | None) -> list[Section]:
        """依 --section 參數篩選；None 代表全部。保持 song.yaml 的順序。"""
        if not ids:
            return list(self.sections)
        for i in ids:
            self.section(i)  # 驗證存在
        return [s for s in self.sections if s.id in ids]


def _require(d: dict, key: str, ctx: str) -> Any:
    if key not in d or d[key] is None:
        raise ConfigError(f"{ctx}: 缺少必要欄位 '{key}'")
    return d[key]


def _size(value: Any, ctx: str) -> tuple[int, int]:
    if not (isinstance(value, (list, tuple)) and len(value) == 2):
        raise ConfigError(f"{ctx}: 必須是 [寬, 高]")
    w, h = value
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
        raise ConfigError(f"{ctx}: 寬高必須是正整數")
    return (w, h)


def _check_aspect(aspect: str, size: tuple[int, int], ctx: str) -> None:
    m = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", aspect)
    if not m:
        raise ConfigError(f"{ctx}: aspect 格式應為 '4:3'")
    aw, ah = int(m.group(1)), int(m.group(2))
    w, h = size
    if abs(w / h - aw / ah) > 0.01:
        raise ConfigError(f"{ctx}: 尺寸 {w}x{h} 不符合比例 {aspect}")


def parse_song(data: Any, root: Path) -> Song:
    ctx = str(root / "song.yaml")
    if not isinstance(data, dict):
        raise ConfigError(f"{ctx}: 頂層必須是 mapping")

    song_id = str(_require(data, "id", ctx))
    if not _ID_RE.match(song_id):
        raise ConfigError(f"{ctx}: 歌曲名字（id）'{song_id}' 只能用小寫英數、'-'、'_'")
    if song_id != root.name:
        raise ConfigError(f"{ctx}: id '{song_id}' 必須和歌曲名字（資料夾名稱 '{root.name}'）一樣")

    out_raw = data.get("output") or {}
    if not isinstance(out_raw, dict):
        raise ConfigError(f"{ctx}: output 必須是 mapping")
    defaults = OutputSpec()
    animate_raw = out_raw.get("animate_size")
    output = OutputSpec(
        aspect=str(out_raw.get("aspect", defaults.aspect)),
        gen_size=_size(out_raw.get("gen_size", list(defaults.gen_size)), f"{ctx}: output.gen_size"),
        animate_size=None if animate_raw is None else _size(animate_raw, f"{ctx}: output.animate_size"),
        final_size=_size(out_raw.get("final_size", list(defaults.final_size)), f"{ctx}: output.final_size"),
        fps=int(out_raw.get("fps", defaults.fps)),
    )
    if output.fps <= 0:
        raise ConfigError(f"{ctx}: output.fps 必須大於 0")
    for key, size in (("gen_size", output.gen_size), ("animate_size", output.animate_size)):
        if size is None:
            continue
        for n, v in zip(("寬", "高"), size):
            if v % 32:
                raise ConfigError(f"{ctx}: output.{key} {n} {v} 必須是 32 的倍數")
        _check_aspect(output.aspect, size, f"{ctx}: output.{key}")
    _check_aspect(output.aspect, output.final_size, f"{ctx}: output.final_size")

    secs_raw = _require(data, "sections", ctx)
    if not isinstance(secs_raw, list) or not secs_raw:
        raise ConfigError(f"{ctx}: sections 必須是非空清單")
    sections: list[Section] = []
    seen: set[str] = set()
    for i, s in enumerate(secs_raw):
        sctx = f"{ctx}: sections[{i}]"
        if not isinstance(s, dict):
            raise ConfigError(f"{sctx}: 必須是 mapping")
        sid = str(_require(s, "id", sctx))
        if not _ID_RE.match(sid):
            raise ConfigError(f"{sctx}: id '{sid}' 只能用小寫英數、'-'、'_'")
        if sid in seen:
            raise ConfigError(f"{sctx}: 段落 id '{sid}' 重複")
        seen.add(sid)
        lyrics_ref = s.get("lyrics_ref")
        seconds = s.get("seconds")
        if seconds is not None:
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds <= 0:
                raise ConfigError(f"{sctx}: seconds 必須是大於 0 的數字")
            seconds = float(seconds)
        transition = str(s.get("transition", "dissolve"))
        if transition not in TRANSITIONS:
            raise ConfigError(f"{sctx}: transition '{transition}' 必須是 {', '.join(TRANSITIONS)}")
        sections.append(
            Section(
                id=sid,
                name=str(s.get("name", sid)),
                lyrics_ref=None if lyrics_ref is None else str(lyrics_ref),
                mood=str(s.get("mood") or ""),
                seconds=seconds,
                transition=transition,
            )
        )

    return Song(
        id=song_id,
        title=str(data.get("title", song_id)),
        artist=str(data.get("artist", "")),
        style=str(data.get("style") or ""),
        output=output,
        sections=tuple(sections),
        root=root,
    )


def load_song(song: str | os.PathLike, root: Path | None = None) -> Song:
    """`song` 可以是歌曲名字（在 <root>/songs/ 下找）或 song.yaml / 歌曲資料夾的路徑。"""
    p = Path(song)
    if p.suffix in (".yaml", ".yml") and p.is_file():
        song_dir = p.resolve().parent
    elif p.is_dir() and (p / "song.yaml").is_file():
        song_dir = p.resolve()
    else:
        song_dir = (repo_root(root) / "songs" / str(song)).resolve()
    path = song_dir / "song.yaml"
    if not path.is_file():
        raise ConfigError(f"找不到 {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return parse_song(data, song_dir)


def list_songs(root: Path | None = None) -> list[Song]:
    songs_dir = repo_root(root) / "songs"
    if not songs_dir.is_dir():
        return []
    return [load_song(d, root) for d in sorted(songs_dir.iterdir()) if (d / "song.yaml").is_file()]


# --------------------------------------------------------------------------- #
# storyboard.yaml
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class SectionPlan:
    id: str
    image_prompt: str = ""
    motion_prompt: str = ""
    clip_seconds: float = 6.0
    loop_mode: str = "crossfade"
    crossfade_seconds: float = 1.0
    seed: int | None = None
    selected_keyframe: str | None = None
    seamless: bool = False   # ③ 生成時尾幀也用關鍵畫面，讓片段天然可循環


@dataclass(frozen=True)
class Storyboard:
    visual_style: str = ""
    negative: str = "text, letters, watermark, logo"
    palette: tuple[str, ...] = ()
    sections: dict[str, SectionPlan] = field(default_factory=dict)

    def plan(self, section_id: str) -> SectionPlan:
        """取得某段的設定；storyboard 沒寫的段落回傳預設值。"""
        return self.sections.get(section_id) or SectionPlan(id=section_id)


def parse_storyboard(data: Any, song: Song) -> Storyboard:
    ctx = str(song.storyboard_path)
    data = data or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{ctx}: 頂層必須是 mapping")

    g = data.get("global") or {}
    if not isinstance(g, dict):
        raise ConfigError(f"{ctx}: global 必須是 mapping")
    palette = g.get("palette") or []
    if not isinstance(palette, list):
        raise ConfigError(f"{ctx}: global.palette 必須是清單")

    plans: dict[str, SectionPlan] = {}
    for i, s in enumerate(data.get("sections") or []):
        sctx = f"{ctx}: sections[{i}]"
        if not isinstance(s, dict):
            raise ConfigError(f"{sctx}: 必須是 mapping")
        sid = str(_require(s, "id", sctx))
        if sid not in song.section_ids:
            raise ConfigError(f"{sctx}: 段落 '{sid}' 不在 song.yaml 的 sections 裡")
        if sid in plans:
            raise ConfigError(f"{sctx}: 段落 '{sid}' 重複")
        d = SectionPlan(id=sid)
        mode = str(s.get("loop_mode", d.loop_mode))
        if mode not in LOOP_MODES:
            raise ConfigError(f"{sctx}: loop_mode '{mode}' 必須是 {', '.join(LOOP_MODES)}")
        clip_seconds = float(s.get("clip_seconds", d.clip_seconds))
        xfade = float(s.get("crossfade_seconds", d.crossfade_seconds))
        if clip_seconds <= 0:
            raise ConfigError(f"{sctx}: clip_seconds 必須大於 0")
        if mode == "crossfade" and not (0 < xfade and 2 * xfade < clip_seconds):
            raise ConfigError(
                f"{sctx}: crossfade_seconds ({xfade}) 必須大於 0 且小於 clip_seconds 的一半 ({clip_seconds / 2})"
            )
        seed = s.get("seed")
        plans[sid] = SectionPlan(
            id=sid,
            image_prompt=str(s.get("image_prompt") or ""),
            motion_prompt=str(s.get("motion_prompt") or ""),
            clip_seconds=clip_seconds,
            loop_mode=mode,
            crossfade_seconds=xfade,
            seed=None if seed is None else int(seed),
            selected_keyframe=None if s.get("selected_keyframe") is None else str(s["selected_keyframe"]),
            seamless=bool(s.get("seamless", False)),
        )

    return Storyboard(
        visual_style=str(g.get("visual_style") or ""),
        negative=str(g.get("negative") or Storyboard.negative),
        palette=tuple(str(c) for c in palette),
        sections=plans,
    )


def load_storyboard(song: Song, required: bool = False) -> Storyboard:
    """讀取 storyboard.yaml；不存在時回傳全預設的 Storyboard（required=True 則報錯）。"""
    path = song.storyboard_path
    if not path.is_file():
        if required:
            raise ConfigError(f"找不到 {path}，請先執行 `mvd storyboard {song.id}`")
        return Storyboard()
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return parse_storyboard(data, song)

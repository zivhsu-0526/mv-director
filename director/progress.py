"""`mvd auto` 的整體進度：從歌曲資料夾裡已經有哪些輸出，推算完成百分比與剩餘時間。

進度只看檔案，不靠執行中的程式回報，所以另開一個終端機執行 `mvd progress <song> --watch`
也能看正在跑的那一次。各步驟的權重是 RTX 4060 Ti 8GB 上實測的大約秒數（見 SECONDS），
百分比 = 已完成的權重 ÷ 全部權重；剩餘時間是用同一組數字估的，機器不同會有落差。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import load_song, load_storyboard
from .keyframe import existing_candidates

# 每個單位大約幾秒（2026-12 實測）
SECONDS = {
    "storyboard": 240.0,   # Claude Code 讀腳本寫分鏡
    "keyframe_load": 300.0,   # 載入 FLUX ＋ 啟動後第一張特別慢
    "keyframe": 8.0,       # 每張
    "pick": 240.0,         # Claude 看候選挑圖
    "clip_review": 300.0,  # Claude 檢查片段（不含重生）
    "clip_load": 330.0,    # 載入 LTX ＋ 啟動後第一段特別慢
    "clip": 55.0,          # 每段
    "loop": 6.0,           # 每段
    "film_part": 10.0,     # 每段補幀（多段同時跑，攤下來的時間）
    "film": 120.0,         # 組片
}
GUESS_SECTIONS = 22        # 分鏡還沒寫出來時，先假設這麼多段


@dataclass(frozen=True)
class Stage:
    name: str
    done: int
    total: int
    unit_seconds: float
    overhead: float = 0.0   # 這個階段只要還有東西要做就得付一次的固定時間（載入模型）

    @property
    def weight(self) -> float:
        return self.total * self.unit_seconds + self.overhead

    @property
    def remaining(self) -> float:
        left = self.total - self.done
        if left <= 0:
            return 0.0
        # 已經做出東西就代表模型載入完了
        return left * self.unit_seconds + (self.overhead if self.done == 0 else 0.0)


@dataclass(frozen=True)
class Progress:
    stages: tuple[Stage, ...]

    @property
    def percent(self) -> int:
        total = sum(s.weight for s in self.stages)
        left = sum(s.remaining for s in self.stages)
        pct = 100.0 * (total - left) / total if total else 100.0
        return 100 if left == 0 else min(99, int(pct))

    @property
    def remaining_seconds(self) -> float:
        return sum(s.remaining for s in self.stages)

    @property
    def current(self) -> Stage | None:
        return next((s for s in self.stages if s.done < s.total), None)

    def line(self) -> str:
        cur = self.current
        if cur is None:
            return "進度 100%｜全部完成"
        where = f"{cur.name} {cur.done}/{cur.total}" if cur.total > 1 else cur.name
        return f"進度 {self.percent:3d}%｜{where}｜估計還要 {fmt_duration(self.remaining_seconds)}"

    def table(self) -> str:
        rows = [self.line()]
        for s in self.stages:
            mark = "✓" if s.done >= s.total else ("▶" if s is self.current else "·")
            rows.append(f"  {mark} {s.name:<6} {s.done}/{s.total}")
        return "\n".join(rows)


def fmt_duration(seconds: float) -> str:
    if seconds < 60:
        return "不到 1 分鐘"
    m = round(seconds / 60)
    return f"{m // 60} 小時 {m % 60:02d} 分" if m >= 60 else f"{m} 分鐘"


def song_progress(song_dir: Path, count: int = 4) -> Progress:
    """count：每段關鍵畫面候選張數（和 `mvd auto --count` 一致）。"""
    S = SECONDS
    try:
        if not (song_dir / "storyboard.yaml").is_file():
            raise FileNotFoundError
        song = load_song(song_dir)
        storyboard = load_storyboard(song)
    except Exception:  # noqa: BLE001  （分鏡還沒寫好或寫到一半）
        n = GUESS_SECTIONS
        return Progress((
            Stage("分鏡", 0, 1, S["storyboard"]),
            Stage("關鍵畫面", 0, n * count, S["keyframe"], S["keyframe_load"]),
            Stage("挑圖", 0, 1, S["pick"]),
            Stage("片段", 0, n, S["clip"], S["clip_load"]),
            Stage("查片段", 0, 1, S["clip_review"]),
            Stage("loop", 0, n, S["loop"]),
            Stage("整支影片", 0, n + 1, S["film_part"], S["film"]),
        ))

    ids = song.section_ids
    n = len(ids)
    clips = [song.clip_path(i) for i in ids]
    n_clip = sum(p.is_file() for p in clips)
    kf_done = kf_total = 0
    for i, clip in zip(ids, clips):
        kf_total += count
        # 已經挑好圖、或片段已經做出來的段落不會再補候選，算完成
        settled = bool(storyboard.plan(i).selected_keyframe) or clip.is_file()
        kf_done += count if settled else min(count, len(existing_candidates(song.keyframes_dir / i)))
    picked = all(bool(storyboard.plan(i).selected_keyframe) or c.is_file() for i, c in zip(ids, clips))
    n_loop = sum(song.loop_path(i).is_file() for i in ids)

    film = song.root / "film.mp4"
    newest_clip = max((p.stat().st_mtime for p in clips if p.is_file()), default=0.0)
    film_done = n_clip == n and film.is_file() and film.stat().st_mtime >= newest_clip
    parts_dir = song.root / "film_parts"
    n_part = sum(
        (parts_dir / f"{i}.json").is_file() and c.is_file() and (parts_dir / f"{i}.json").stat().st_mtime >= c.stat().st_mtime
        for i, c in zip(ids, clips)
    )
    film_stage = Stage("整支影片", n + 1 if film_done else n_part, n + 1, S["film_part"])
    # 組片的固定時間算在最後一個單位上
    film_stage = Stage("整支影片", film_stage.done, n + 1, (n * S["film_part"] + S["film"]) / (n + 1))

    from .auto import clips_to_review

    reviewed = film_done or (n_clip == n and not clips_to_review(song))
    return Progress((
        Stage("分鏡", 1, 1, S["storyboard"]),
        Stage("關鍵畫面", kf_done, kf_total, S["keyframe"], S["keyframe_load"] if kf_total else 0.0),
        Stage("挑圖", int(picked or film_done), 1, S["pick"]),
        Stage("片段", n_clip, n, S["clip"], S["clip_load"]),
        Stage("查片段", int(reviewed), 1, S["clip_review"]),
        Stage("loop", n_loop, n, S["loop"]),
        film_stage,
    ))

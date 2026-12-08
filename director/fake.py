"""產生假片段（純 ffmpeg 合成動態漸層），用來在沒有大模型時跑通 ④ loop 與 ⑤ player。

每段用不同 seed 與漸層類型，方便在播放器裡一眼看出有沒有切到正確的段落。
"""

from __future__ import annotations

from pathlib import Path

from .config import OutputSpec, Song, Storyboard
from .ffmpeg import run

_TYPES = ("spiral", "radial", "circular", "linear")


def make_fake_clip(
    dst: Path,
    *,
    seconds: float,
    size: tuple[int, int],
    fps: int,
    seed: int,
    force: bool = False,
    log=print,
) -> Path | None:
    if dst.exists() and not force:
        log(f"  略過 {dst.name}（已存在，加 --force 重做）")
        return None
    w, h = size
    src = (
        f"gradients=s={w}x{h}:r={fps}:d={seconds}:seed={seed}:speed=0.05"
        f":type={_TYPES[seed % len(_TYPES)]}:nb_colors=3"
    )
    dst.parent.mkdir(parents=True, exist_ok=True)
    run([
        "-y", "-f", "lavfi", "-i", src, "-t", f"{seconds}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
        str(dst),
    ])
    log(f"  {dst.name}: 假片段 {seconds:g}s {w}x{h} @ {fps}fps (seed {seed})")
    return dst


def fake_song(
    song: Song,
    storyboard: Storyboard,
    section_ids: list[str] | None = None,
    *,
    force: bool = False,
    log=print,
) -> list[Path]:
    """為每段產生假的 clips/<section>.mp4，尺寸與長度依 song.yaml / storyboard.yaml。"""
    made: list[Path] = []
    out: OutputSpec = song.output
    for i, sec in enumerate(song.select_sections(section_ids)):
        plan = storyboard.plan(sec.id)
        log(f"[{song.id}/{sec.id}] {sec.name}")
        seed = plan.seed if plan.seed is not None else (song.section_ids.index(sec.id) + 1) * 7
        p = make_fake_clip(
            song.clip_path(sec.id),
            seconds=plan.clip_seconds, size=out.gen_size, fps=out.fps, seed=seed,
            force=force, log=log,
        )
        if p:
            made.append(p)
    return made

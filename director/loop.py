"""④ 循環化：把 LTX 輸出的片段做成無縫 loop，放大到播放解析度，輸出 H.264。

三種 loop 模式：
- crossfade：取片段 [X, D) 當主體，把開頭 X 秒疊在尾端淡接。輸出長度 D - X，
             最後一幀 ≈ 第一幀（都是原片 t=X 附近），循環時無接縫。
- pingpong ：正播 + 倒播（去掉折返點與接點各一幀避免頓住），輸出長度 ≈ 2D。
- none     ：只放大、重新編碼，不處理接縫。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .config import OutputSpec, SectionPlan, Song, Storyboard
from .ffmpeg import FFmpegError, probe, run

# 讓任何電腦、瀏覽器、投影播放器都能順播的保守參數
ENCODE_ARGS = [
    "-c:v", "libx264",
    "-preset", "slow",
    "-crf", "16",
    "-pix_fmt", "yuv420p",
    "-profile:v", "high",
    "-movflags", "+faststart",
    "-an",
]


def build_filter(
    mode: str,
    duration: float,
    fps: int,
    final_size: tuple[int, int],
    crossfade: float = 1.0,
) -> str:
    """產生 -filter_complex 字串，輸出 pad 名為 [v]。"""
    w, h = final_size
    if w % 2 or h % 2:
        raise ValueError(f"final_size {w}x{h} 寬高必須是偶數（yuv420p 限制）")
    post = f"scale={w}:{h}:flags=lanczos,fps={fps},format=yuv420p"

    if mode == "none":
        return f"[0:v]{post}[v]"

    if mode == "pingpong":
        step = 1.0 / fps
        rev_len = duration - 2 * step
        if rev_len <= 0:
            raise ValueError(f"片段太短（{duration:.3f}s）無法做 pingpong")
        return (
            f"[0:v]fps={fps},split[a][b];"
            f"[b]reverse,trim=start={step:.6f}:duration={rev_len:.6f},setpts=PTS-STARTPTS[r];"
            f"[a][r]concat=n=2:v=1:a=0,{post}[v]"
        )

    if mode == "crossfade":
        x = crossfade
        if not (0 < x and 2 * x < duration):
            raise ValueError(
                f"crossfade_seconds ({x}) 必須大於 0 且小於片段長度的一半（片段 {duration:.3f}s）"
            )
        main_len = duration - x
        return (
            f"[0:v]fps={fps},split[s0][s1];"
            f"[s0]trim=start={x:.6f},setpts=PTS-STARTPTS[main];"
            f"[s1]trim=duration={x:.6f},setpts=PTS-STARTPTS[head];"
            f"[main][head]xfade=transition=fade:duration={x:.6f}:offset={main_len - x:.6f},{post}[v]"
        )

    raise ValueError(f"未知的 loop_mode：{mode}")


def expected_duration(mode: str, duration: float, fps: int, crossfade: float = 1.0) -> float:
    if mode == "crossfade":
        return duration - crossfade
    if mode == "pingpong":
        return 2 * duration - 2.0 / fps
    return duration


def make_loop(
    src: Path,
    dst: Path,
    plan: SectionPlan,
    output: OutputSpec,
    *,
    force: bool = False,
    log=print,
) -> Path | None:
    """把 src 片段做成 loop 寫到 dst。已存在且未 --force 時略過並回傳 None。"""
    if dst.exists() and not force:
        log(f"  略過 {dst.name}（已存在，加 --force 重做）")
        return None
    if not src.is_file():
        raise FFmpegError(f"找不到片段 {src}，請先執行 animate（或用 `mvd fake` 產生測試片段）")

    info = probe(src)
    filt = build_filter(plan.loop_mode, info.duration, output.fps, output.final_size, plan.crossfade_seconds)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.mp4")
    try:
        run([
            "-y", "-i", str(src),
            "-filter_complex", filt, "-map", "[v]",
            "-g", str(output.fps),
            *ENCODE_ARGS,
            str(tmp),
        ])
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    out = probe(dst)
    log(
        f"  {dst.name}: {plan.loop_mode} {info.duration:.2f}s → {out.duration:.2f}s, "
        f"{out.width}x{out.height} @ {out.fps:g}fps"
    )
    return dst


def loop_song(
    song: Song,
    storyboard: Storyboard,
    section_ids: list[str] | None = None,
    *,
    force: bool = False,
    log=print,
) -> list[Path]:
    """對一首歌的（部分）段落執行 ④。回傳實際產生的檔案。"""
    made: list[Path] = []
    for sec in song.select_sections(section_ids):
        plan = storyboard.plan(sec.id)
        log(f"[{song.id}/{sec.id}] {sec.name}")
        out = make_loop(song.clip_path(sec.id), song.loop_path(sec.id), plan, song.output, force=force, log=log)
        if out:
            made.append(out)
    return made


if __name__ == "__main__":  # 方便單獨測一個檔：python -m director.loop in.mp4 out.mp4 [mode]
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    mode = sys.argv[3] if len(sys.argv) > 3 else "crossfade"
    make_loop(src, dst, SectionPlan(id="x", loop_mode=mode), OutputSpec(), force=True)

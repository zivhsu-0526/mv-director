"""整支影片：把各段依 song.yaml 的 `seconds` 與 `transition` 接成一支有固定時間軸的影片。

現場主要還是用播放器手動切段（每段一個 loop）；這支影片給彩排對照、給樂團看整體節奏，
或速度固定（跟 click／原曲）時直接播放。

做法（預設）：每段用 clips/ 的原始片段，補幀放慢到該段的長度，從頭到尾只播一次，
不會看到動作倒帶或重複。片段比鏡頭長時不加速，直接取前段。
補幀是單執行緒的慢工，所以每段各自算成 film_parts/<section>.mp4（多段同時跑），
片段和長度沒變的段落下次直接重用，改一段的秒數或重生一段只要重算那一段。
`repeat=True`（`mvd film --repeat`）則是舊做法：loops/ 的 loop 重複播放到該段的長度。
段與段之間用 xfade 溶接（`cut` 則是一幀的溶接，等同直接切）。
第 i 段的輸入長度 = seconds[i] + 接到下一段的轉場長度，xfade 的 offset = 下一段的起點，
所以每個轉場從分鏡表的時間碼開始，總長度剛好是所有 seconds 的總和。
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import ConfigError, Song
from .ffmpeg import FFmpegError, probe, run
from .loop import ENCODE_ARGS

# 中繼檔：畫質接近無損、編碼快；最後組片時才用 ENCODE_ARGS 壓成播放檔
PART_ENCODE_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-pix_fmt", "yuv420p", "-threads", "2", "-an"]


def build_film_filter(
    shots: list[tuple[float, str]],
    fps: int,
    *,
    dissolve: float = 1.5,
    fade_in: float = 2.0,
    fade_out: float = 5.0,
    size: tuple[int, int] | None = None,
) -> tuple[str, list[float]]:
    """shots：[(seconds, 接到下一段的 transition), ...]。回傳 (filter_complex, 每個輸入要佔的長度)。

    每個輸入都要至少有「要佔的長度」那麼長。size：輸出寬高，有給就放大。
    """
    if not shots:
        raise ValueError("沒有任何段落")
    frame = 1.0 / fps
    trans: list[float] = []      # 第 i 段接到第 i+1 段的轉場長度
    for i, (seconds, transition) in enumerate(shots[:-1]):
        nxt = shots[i + 1][0]
        d = frame if transition == "cut" else min(dissolve, seconds / 2, nxt / 2)
        trans.append(max(frame, d))
    in_len = [seconds + (trans[i] if i < len(trans) else 0.0) for i, (seconds, _) in enumerate(shots)]
    total = sum(s for s, _ in shots)

    scale = f"scale={size[0]}:{size[1]}:flags=lanczos," if size else ""
    parts = [f"[{i}:v]{scale}fps={fps},settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[i{i}]" for i in range(len(shots))]
    cur, start = "i0", 0.0
    for i in range(1, len(shots)):
        start += shots[i - 1][0]
        parts.append(f"[{cur}][i{i}]xfade=transition=fade:duration={trans[i - 1]:.6f}:offset={start:.6f}[x{i}]")
        cur = f"x{i}"
    fades = []
    if fade_in > 0:
        fades.append(f"fade=t=in:st=0:d={min(fade_in, total / 2):.6f}")
    if fade_out > 0:
        d = min(fade_out, total / 2)
        fades.append(f"fade=t=out:st={total - d:.6f}:d={d:.6f}")
    parts.append(f"[{cur}]{','.join(fades) or 'null'}[v]")
    return ";".join(parts), in_len


def stretch_filter(src_len: float, need: float, fps: int) -> str:
    """把 src_len 秒的片段變成剛好 need 秒：比較短就補幀放慢，比較長就只取前段（不加速）。"""
    chain = ""
    factor = need / src_len
    if factor > 1.0 + 1e-6:
        # scd=none：整段是同一個鏡頭，不做場景切換偵測
        chain = (f"setpts={factor:.6f}*(PTS-STARTPTS),"
                 f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=none,")
    # 補幀後尾端會差一點點，用最後一幀補滿再裁到剛好的長度
    return chain + f"fps={fps},tpad=stop_mode=clone:stop_duration=1,trim=duration={need:.6f},format=yuv420p"


def make_part(src: Path, dst: Path, need: float, fps: int, *, force: bool = False) -> tuple[bool, float]:
    """把片段 src 放慢成 need 秒的中繼檔 dst（維持片段解析度）。回傳 (是否重算, 原始長度)。

    dst 旁的 .json 記錄來源檔與參數；都沒變就重用。
    """
    st = src.stat()
    key = {"src": src.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "need": round(need, 6), "fps": fps}
    meta = dst.with_suffix(".json")
    if not force and dst.is_file() and meta.is_file():
        try:
            old = json.loads(meta.read_text(encoding="utf-8"))
            if {k: old.get(k) for k in key} == key:
                return False, float(old["src_len"])
        except (ValueError, KeyError, TypeError):
            pass
    src_len = probe(src).duration
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.mp4")
    try:
        run(["-y", "-i", str(src), "-vf", stretch_filter(src_len, need, fps), *PART_ENCODE_ARGS, str(tmp)])
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    meta.write_text(json.dumps({**key, "src_len": src_len}), encoding="utf-8")
    return True, src_len


def make_film(
    song: Song,
    dst: Path | None = None,
    *,
    dissolve: float = 1.5,
    fade_in: float = 2.0,
    fade_out: float = 5.0,
    repeat: bool = False,
    force: bool = False,
    jobs: int | None = None,
    log=print,
) -> Path | None:
    dst = dst or song.root / "film.mp4"
    if dst.exists() and not force:
        log(f"略過 {dst}（已存在，加 --force 重做）")
        return None
    no_len = [s.id for s in song.sections if s.seconds is None]
    if no_len:
        raise ConfigError(f"{song.id}: 這些段落在 song.yaml 沒有 seconds，無法排時間軸：{', '.join(no_len)}")
    src = song.loop_path if repeat else song.clip_path
    missing = [s.id for s in song.sections if not src(s.id).is_file()]
    if missing:
        what = "loop 檔，請先執行 build" if repeat else "片段（clips/），請先執行 animate 或 build"
        raise FFmpegError(f"{song.id}: 這些段落還沒有{what}：{', '.join(missing)}")

    fps = song.output.fps
    filt, in_len = build_film_filter(
        [(s.seconds, s.transition) for s in song.sections], fps,
        dissolve=dissolve, fade_in=fade_in, fade_out=fade_out, size=song.output.final_size,
    )
    args = ["-y"]
    if repeat:
        for sec, length in zip(song.sections, in_len):
            args += ["-stream_loop", "-1", "-t", f"{length:.6f}", "-i", str(song.loop_path(sec.id))]
    else:
        parts_dir = song.root / "film_parts"
        jobs = jobs or max(1, min(8, (os.cpu_count() or 2) // 2))
        t0 = time.time()

        def work(item):
            sec, length = item
            made, src_len = make_part(song.clip_path(sec.id), parts_dir / f"{sec.id}.mp4", length, fps)
            state = f"放慢 {max(1.0, length / src_len):.1f} 倍" if made else "沿用上次的結果"
            log(f"  {sec.id}: {src_len:.1f}s → {length:.1f}s（{state}）")
            return made

        with ThreadPoolExecutor(max_workers=jobs) as pool:   # 重活在 ffmpeg 子行程，執行緒只是等它
            n_made = sum(pool.map(work, zip(song.sections, in_len)))
        log(f"補幀：重算 {n_made} 段、沿用 {len(in_len) - n_made} 段（{time.time() - t0:.0f}s，同時 {jobs} 段）")
        for sec in song.sections:
            args += ["-i", str(parts_dir / f"{sec.id}.mp4")]
    total = sum(s.seconds for s in song.sections)
    tmp = dst.with_suffix(".tmp.mp4")
    t0 = time.time()
    try:
        run([*args, "-filter_complex", filt, "-map", "[v]", "-t", f"{total:.6f}", "-g", str(fps * 2), *ENCODE_ARGS, str(tmp)])
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    info = probe(dst)
    m, s = divmod(round(info.duration), 60)
    log(f"{dst}: {len(song.sections)} 段 → {m}:{s:02d}，{info.width}x{info.height} @ {info.fps:g}fps（組片 {time.time() - t0:.0f}s）")
    return dst

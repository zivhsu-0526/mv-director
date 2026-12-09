"""`mvd` 指令入口。

  mvd auto   <song> [--script FILE]     一鍵全自動：MV 腳本 → 分鏡 → 關鍵畫面 → 片段 → loop → 整支影片
  mvd progress <song> [--watch]         看 auto 的整體完成度與估計剩餘時間（可另開終端機看正在跑的那一次）
  mvd status  [song]                    各首歌每段的 keyframe / clip / loop 狀態
  mvd validate <song>                   檢查 song.yaml 與 storyboard.yaml
  mvd storyboard <song> [--force]       ① 產生 storyboard.yaml 範本（自動化待之後）
  mvd keyframe <song> [--section ..]    ② 關鍵畫面（尚未實作）
  mvd animate  <song> [--section ..]    ③ 圖轉影片（尚未實作）
  mvd loop     <song> [--section ..]    ④ 無縫 loop、放大、H.264
  mvd fake     <song> [--section ..]    產生假片段到 clips/，用來測 ④⑤
  mvd build    <song>                   ①→④ 全跑，已存在的輸出自動略過
  mvd film     <song>                   各段片段補幀放慢到 song.yaml 的 seconds，依 transition 接成一支完整影片
  mvd setlist  [song ..]                產生 player/setlist.json
  mvd play     [--port N]               起本機伺服器並開啟播放器

共用參數：--root（repo 根目錄）、--section（可重複）、--force（覆蓋既有輸出）。
"""

from __future__ import annotations

import argparse
import http.server
import os
import re
import sys
import threading
import webbrowser
from functools import partial
from pathlib import Path

from . import __version__
from .config import ConfigError, Song, list_songs, load_song, load_storyboard, repo_root
from .ffmpeg import FFmpegError


def _add_song_args(p: argparse.ArgumentParser, *, sections: bool = True, force: bool = True) -> None:
    p.add_argument("song", help="歌曲名字（songs/<歌曲名字>/）或 song.yaml 路徑")
    if sections:
        p.add_argument("--section", "-s", action="append", dest="sections", metavar="ID", help="只處理這些段落（可重複）")
    if force:
        p.add_argument("--force", "-f", action="store_true", help="覆蓋已存在的輸出")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mvd", description="mv-director：樂團現場投影 loop 生成管線")
    ap.add_argument("--version", action="version", version=f"mvd {__version__}")
    ap.add_argument("--root", help="repo 根目錄（預設：MVD_ROOT 或自動偵測）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("auto", help="一鍵全自動：songs/<歌曲名字>/ 裡的 MV 腳本（.md）→ 分鏡 → 關鍵畫面 → 片段 → loop → 整支影片")
    p.add_argument("song", help="歌曲名字（songs/<歌曲名字>/ 資料夾，裡面放 MV 腳本）")
    p.add_argument("--script", help="MV 腳本檔（資料夾裡只有一個 .md 時可省略）")
    p.add_argument("--redo-storyboard", action="store_true",
                   help="從腳本重寫分鏡並全部重做；舊的分鏡與素材會移到 songs/<歌曲名字>/_old/<時間>/，不會刪除")
    p.add_argument("--no-review", action="store_true", help="跳過自動審查（挑圖、檢查片段有沒有露臉）")
    p.add_argument("--no-claude", action="store_true",
                   help="完全不使用 Claude Code：分鏡自己寫好（範例在 sample/），不做自動挑圖和檢查")
    p.add_argument("--count", "-n", type=int, default=4, help="每段關鍵畫面候選張數（預設 4；設 1 最快）")

    p = sub.add_parser("progress", help="auto 的整體完成度與估計剩餘時間")
    p.add_argument("song", help="歌曲名字")
    p.add_argument("--count", "-n", type=int, default=4, help="每段關鍵畫面候選張數（和 auto 用的一樣，預設 4）")
    p.add_argument("--watch", "-w", action="store_true", help="每 5 秒更新一次，直到完成（Ctrl+C 離開）")

    p = sub.add_parser("status", help="列出歌曲與各段素材狀態")
    p.add_argument("song", nargs="?")

    p = sub.add_parser("validate", help="檢查 song.yaml / storyboard.yaml")
    _add_song_args(p, sections=False, force=False)

    p = sub.add_parser("storyboard", help="① 產生 storyboard.yaml 範本")
    _add_song_args(p, sections=False)

    p = sub.add_parser("keyframe", help="② 生成關鍵畫面候選（FLUX.1 schnell）")
    _add_song_args(p)
    p.add_argument("--count", "-n", type=int, default=4, help="每段候選張數（預設 4；--force 則再多生這麼多張）")
    p.add_argument("--seed", type=int, help="第一張的 seed（之後依序 +1），省略則隨機")

    p = sub.add_parser("pick", help="② 挑選關鍵畫面，寫回 storyboard.yaml 的 selected_keyframe")
    _add_song_args(p, sections=False, force=False)
    p.add_argument("section", help="段落 id")
    p.add_argument("choice", help="seed 或檔名（keyframes/<section>/ 下）")

    p = sub.add_parser("animate", help="③ 關鍵畫面 → 片段（LTX-Video 2B）")
    _add_song_args(p)
    p.add_argument("--seed", type=int, help="固定 seed（省略則用 storyboard 的 seed 或隨機）")
    p.add_argument("--seamless", action="store_true", help="尾幀也用關鍵畫面，片段天然可循環（覆蓋 storyboard 的 seamless）")
    p.add_argument("--size", type=int, nargs=2, metavar=("W", "H"), help="覆蓋生成解析度（測試用，需為 32 的倍數）")

    p = sub.add_parser("loop", help="④ 片段 → 無縫 loop")
    _add_song_args(p)

    p = sub.add_parser("fake", help="產生假片段到 clips/（測試用）")
    _add_song_args(p)

    p = sub.add_parser("build", help="①→④ 全部執行，略過已存在的輸出")
    _add_song_args(p, sections=False)

    p = sub.add_parser("film", help="各段片段補幀放慢到 seconds、依 transition 接成一支完整影片（songs/<歌曲名字>/film.mp4）")
    _add_song_args(p, sections=False)
    p.add_argument("--dissolve", type=float, default=1.5, help="溶接秒數（預設 1.5）")
    p.add_argument("--fade-in", type=float, default=2.0, help="開頭從黑淡入秒數（預設 2）")
    p.add_argument("--fade-out", type=float, default=5.0, help="結尾淡黑秒數（預設 5）")
    p.add_argument("--repeat", action="store_true", help="舊做法：不放慢，改用 loop 重複播放填滿每段")

    p = sub.add_parser("setlist", help="產生 player/setlist.json")
    p.add_argument("songs", nargs="*", help="歌曲名字，省略則包含所有有 loop 的歌")

    p = sub.add_parser("play", help="起本機伺服器並開啟播放器")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--no-setlist", action="store_true", help="不先重新產生 setlist.json")

    return ap


# --------------------------------------------------------------------------- #

def _mark(path: Path) -> str:
    return "✓" if path.exists() else "·"


def cmd_status(args) -> int:
    root = repo_root(args.root)
    songs = [load_song(args.song, root)] if args.song else list_songs(root)
    if not songs:
        print(f"{root / 'songs'} 下沒有任何歌曲")
        return 0
    from .keyframe import effective_keyframe, existing_candidates

    for song in songs:
        sb = load_storyboard(song)
        print(f"{song.id}  《{song.title}》 {song.artist}  "
              f"[lyrics {_mark(song.lyrics_path)}  storyboard {_mark(song.storyboard_path)}]")
        print("  段落        keyframe        clip loop  模式")
        for sec in song.sections:
            plan = sb.plan(sec.id)
            n = len(existing_candidates(song.keyframes_dir / sec.id))
            try:
                kf, picked = effective_keyframe(song, plan)
            except ConfigError:
                kf, picked = None, False
            if kf is None:
                kf_mark = "·"
            elif picked:
                kf_mark = f"✓ {kf.stem}"
            else:
                kf_mark = f"自動 {kf.stem}"
            kf_mark += f" ({n})" if n else ""
            print(f"  {sec.id:<10}  {kf_mark:<15} {_mark(song.clip_path(sec.id)):^4} "
                  f"{_mark(song.loop_path(sec.id)):^4}  {plan.loop_mode} {plan.clip_seconds:g}s  {sec.name}")
    print("  keyframe 欄：「自動」= 尚未人工挑選，管線用第一張候選；用 `mvd pick` 可覆蓋。括號內是候選張數。")
    return 0


def cmd_validate(args) -> int:
    song = load_song(args.song, repo_root(args.root))
    sb = load_storyboard(song)
    o = song.output
    print(f"song.yaml OK：{song.id}《{song.title}》，{len(song.sections)} 段，"
          f"keyframe {o.gen_size[0]}x{o.gen_size[1]} → clip {o.clip_size[0]}x{o.clip_size[1]} → loop {o.final_size[0]}x{o.final_size[1]} @ {o.fps}fps")
    if song.storyboard_path.exists():
        missing = [s.id for s in song.sections if s.id not in sb.sections]
        print(f"storyboard.yaml OK：{len(sb.sections)} 段有設定" + (f"，未設定（用預設）：{', '.join(missing)}" if missing else ""))
    else:
        print("storyboard.yaml 不存在（loop 會用預設值）")
    if not song.lyrics_path.exists():
        print(f"提醒：{song.lyrics_path} 不存在（① 分鏡需要）")
    return 0


def cmd_storyboard(args) -> int:
    from .storyboard import write_template

    song = load_song(args.song, repo_root(args.root))
    write_template(song, force=args.force)
    return 0


def cmd_keyframe(args) -> int:
    from .keyframe import keyframe_song

    song = load_song(args.song, repo_root(args.root))
    made = keyframe_song(song, load_storyboard(song, required=True), args.sections,
                         count=args.count, force=args.force, seed=args.seed)
    print(f"產生 {len(made)} 張 → {song.keyframes_dir}（看各段的 _contact.jpg，再用 `mvd pick` 挑選）")
    return 0


def cmd_pick(args) -> int:
    from .keyframe import pick_keyframe

    song = load_song(args.song, repo_root(args.root))
    pick_keyframe(song, args.section, args.choice)
    return 0


def cmd_animate(args) -> int:
    from .animate import animate_song

    song = load_song(args.song, repo_root(args.root))
    made = animate_song(song, load_storyboard(song, required=True), args.sections, force=args.force,
                        seed=args.seed, seamless=True if args.seamless else None,
                        size=tuple(args.size) if args.size else None)
    print(f"產生 {len(made)} 段片段 → {song.clips_dir}")
    return 0


def cmd_loop(args) -> int:
    from .loop import loop_song

    song = load_song(args.song, repo_root(args.root))
    made = loop_song(song, load_storyboard(song), args.sections, force=args.force)
    print(f"完成 {len(made)} 段 → {song.loops_dir}")
    return 0


def cmd_fake(args) -> int:
    from .fake import fake_song

    song = load_song(args.song, repo_root(args.root))
    made = fake_song(song, load_storyboard(song), args.sections, force=args.force)
    print(f"產生 {len(made)} 段假片段 → {song.clips_dir}")
    return 0


def cmd_build(args) -> int:
    """①→④ 自動跑出一版：每個階段只處理「輸出不存在」的段落，沒人工挑選的段落用第一張候選。

    原則：先自動出一版，人看了再決定要改哪段（`mvd pick` / 改 storyboard 後對該段 --force 重跑）。
    """
    from .animate import animate_song
    from .keyframe import NotImplementedStage, effective_keyframe, keyframe_song
    from .loop import loop_song
    from .storyboard import write_template

    root = repo_root(args.root)
    song = load_song(args.song, root)
    if not song.storyboard_path.exists():
        write_template(song)
        print("storyboard.yaml 不存在，已產生範本；請先填好 image_prompt 再重新執行 build")
        return 1
    sb = load_storyboard(song)

    need_kf = [s.id for s in song.sections if effective_keyframe(song, sb.plan(s.id))[0] is None]
    need_clip = [s.id for s in song.sections if not song.clip_path(s.id).exists()]
    try:
        if need_kf:
            keyframe_song(song, sb, need_kf, force=args.force)
        if need_clip:
            animate_song(song, sb, need_clip, force=args.force)
    except NotImplementedStage as e:
        print(f"停在：{e}")
        return 1
    loop_song(song, sb, None, force=args.force)
    _write_setlist(None, root)
    return 0


def cmd_auto(args) -> int:
    from .auto import auto_song

    root = repo_root(args.root)
    log_path = root / "songs" / args.song / "build.log"

    def log(msg="") -> None:   # 螢幕和 build.log 都留一份，方便事後看哪一步花多久
        print(msg, flush=True)
        if log_path.parent.is_dir():
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{msg}\n")

    auto_song(args.song, root, script=args.script, redo_storyboard=args.redo_storyboard, count=args.count,
              review=not args.no_review, use_claude=not args.no_claude, log=log)
    return 0


def cmd_progress(args) -> int:
    import time

    from .progress import song_progress

    song_dir = repo_root(args.root) / "songs" / args.song
    if not song_dir.is_dir():
        raise ConfigError(f"找不到 {song_dir}")
    last = None
    while True:
        prog = song_progress(song_dir, args.count)
        text = prog.table()
        if text != last:
            print(text + ("\n" if args.watch else ""), flush=True)
            last = text
        if not args.watch or prog.current is None:
            return 0
        try:
            time.sleep(5)
        except KeyboardInterrupt:
            return 0


def cmd_film(args) -> int:
    from .film import make_film

    song = load_song(args.song, repo_root(args.root))
    make_film(song, dissolve=args.dissolve, fade_in=args.fade_in, fade_out=args.fade_out, repeat=args.repeat, force=args.force)
    return 0


def _write_setlist(song_ids, root) -> None:
    from .setlist import write_setlist

    write_setlist(song_ids, root)


def cmd_setlist(args) -> int:
    _write_setlist(args.songs or None, repo_root(args.root))
    return 0


def cmd_play(args) -> int:
    root = repo_root(args.root)
    if not args.no_setlist:
        _write_setlist(None, root)
    handler = partial(_QuietHandler, directory=str(root))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    url = f"http://127.0.0.1:{args.port}/player/"
    print(f"播放器：{url}   （Ctrl+C 結束）")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler + HTTP Range（瀏覽器 <video> seek / loop 需要 206）。"""

    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".mp4": "video/mp4", ".json": "application/json"}

    def log_message(self, fmt, *a):  # 只印錯誤，不印每個 request
        if a and str(a[1]).startswith(("4", "5")):
            super().log_message(fmt, *a)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def do_GET(self):
        rng = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        if not rng or not path.is_file():
            return super().do_GET()
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
        size = path.stat().st_size
        if not m or (m.group(1) == "" and m.group(2) == ""):
            return super().do_GET()
        start = int(m.group(1)) if m.group(1) else max(0, size - int(m.group(2)))
        end = min(int(m.group(2)), size - 1) if (m.group(1) and m.group(2)) else size - 1
        if start >= size or start > end:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with path.open("rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1 << 16, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return
                remaining -= len(chunk)


COMMANDS = {
    "auto": cmd_auto,
    "progress": cmd_progress,
    "status": cmd_status,
    "validate": cmd_validate,
    "storyboard": cmd_storyboard,
    "keyframe": cmd_keyframe,
    "pick": cmd_pick,
    "animate": cmd_animate,
    "loop": cmd_loop,
    "fake": cmd_fake,
    "build": cmd_build,
    "film": cmd_film,
    "setlist": cmd_setlist,
    "play": cmd_play,
}


def main(argv: list[str] | None = None) -> int:
    # 模型權重一律放 <repo>/models/hf/hub（或 MVD_MODELS），避免塞爆 C: 的預設快取。
    # 要在任何 huggingface_hub 被 import 之前設定，所以放在最前面。
    from .keyframe import models_dir

    os.environ.setdefault("HF_HUB_CACHE", str(models_dir() / "hf" / "hub"))
    if os.name == "nt":  # Windows 主控台預設編碼常常不是 UTF-8
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.cmd](args)
    except (ConfigError, FFmpegError, NotImplementedError) as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

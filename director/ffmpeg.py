"""尋找並執行 ffmpeg / ffprobe。

尋找順序：環境變數 `MVD_FFMPEG` → PATH 上的 ffmpeg → `imageio-ffmpeg` 套件自帶的執行檔。
ffprobe 不一定存在（imageio-ffmpeg 不附），所以 `probe()` 會在沒有 ffprobe 時改解析 `ffmpeg -i` 的輸出。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class FFmpegError(Exception):
    pass


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    if env := os.environ.get("MVD_FFMPEG"):
        if Path(env).is_file():
            return env
        raise FFmpegError(f"MVD_FFMPEG 指向的檔案不存在：{env}")
    if found := shutil.which("ffmpeg"):
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # noqa: BLE001
        raise FFmpegError(
            "找不到 ffmpeg。請安裝 ffmpeg 並加入 PATH、設定 MVD_FFMPEG，或 `pip install imageio-ffmpeg`。"
        ) from e


@lru_cache(maxsize=1)
def ffprobe_exe() -> str | None:
    if env := os.environ.get("MVD_FFPROBE"):
        return env if Path(env).is_file() else None
    if found := shutil.which("ffprobe"):
        return found
    # 與 ffmpeg 同一個資料夾
    sibling = Path(ffmpeg_exe()).with_name("ffprobe" + Path(ffmpeg_exe()).suffix)
    return str(sibling) if sibling.is_file() else None


def run(args: list[str], *, quiet: bool = True) -> subprocess.CompletedProcess[str]:
    """執行 ffmpeg；失敗時把 stderr 尾端帶進例外訊息。"""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", *args]
    if quiet:
        cmd[1:1] = ["-loglevel", "error"]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise FFmpegError(f"ffmpeg 失敗 (exit {proc.returncode})：\n  {' '.join(cmd)}\n{tail}")
    return proc


def write_video(frames, fps: float, dst: str | os.PathLike, *, crf: int = 14) -> Path:
    """把 RGB uint8 幀（H×W×3 的 numpy array 序列）用 rawvideo 餵給 ffmpeg 編成 H.264 mp4。"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    it = iter(frames)
    first = next(it)
    h, w = first.shape[:2]
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-an",
        str(dst),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        proc.stdin.write(first.tobytes())
        for fr in it:
            proc.stdin.write(fr.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise FFmpegError(f"ffmpeg 編碼失敗 (exit {proc.returncode})：\n{err.decode('utf-8', 'replace')[-800:]}")
    return dst


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float


_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_SIZE_RE = re.compile(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")


def _parse_rate(s: str) -> float:
    if "/" in s:
        n, d = s.split("/", 1)
        return float(n) / float(d) if float(d) else 0.0
    return float(s)


def probe(path: str | os.PathLike) -> MediaInfo:
    path = str(path)
    if not Path(path).is_file():
        raise FFmpegError(f"檔案不存在：{path}")

    if ffprobe := ffprobe_exe():
        cmd = [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate:format=duration",
            "-of", "json", path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            st = (data.get("streams") or [{}])[0]
            rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0"
            return MediaInfo(
                duration=float((data.get("format") or {}).get("duration") or 0.0),
                width=int(st.get("width", 0)),
                height=int(st.get("height", 0)),
                fps=_parse_rate(rate),
            )

    # fallback：解析 ffmpeg -i 的 stderr（它會以 exit 1 結束，屬正常）
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    err = proc.stderr
    m_dur, m_size, m_fps = _DUR_RE.search(err), _SIZE_RE.search(err), _FPS_RE.search(err)
    if not (m_dur and m_size):
        raise FFmpegError(f"無法解析媒體資訊：{path}\n{err[-800:]}")
    h, m, s = m_dur.groups()
    return MediaInfo(
        duration=int(h) * 3600 + int(m) * 60 + float(s),
        width=int(m_size.group(1)),
        height=int(m_size.group(2)),
        fps=float(m_fps.group(1)) if m_fps else 0.0,
    )

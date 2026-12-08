"""① 分鏡：歌詞＋風格 → storyboard.yaml。

目前做法（見 docs/architecture.md）：由 Claude Code 在對話中讀 lyrics.txt 與 song.yaml 的風格說明，
直接寫出 storyboard.yaml，再由人修改定稿。此模組先提供範本輸出，自動化（本地 LLM）留到之後。
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .config import Song


def storyboard_template(song: Song) -> dict:
    """依 song.yaml 的段落，產生一份待填的 storyboard 結構。"""
    return {
        "global": {
            "visual_style": "",
            "negative": "text, letters, words, watermark, logo, subtitles",
            "palette": [],
        },
        "sections": [
            {
                "id": sec.id,
                "image_prompt": "",
                "motion_prompt": "",
                "clip_seconds": 6,
                "loop_mode": "crossfade",
                "crossfade_seconds": 1.0,
                "seed": None,
                "selected_keyframe": None,
            }
            for sec in song.sections
        ],
    }


def write_template(song: Song, *, force: bool = False, log=print) -> Path | None:
    dst = song.storyboard_path
    if dst.exists() and not force:
        log(f"略過 {dst}（已存在，加 --force 覆蓋）")
        return None
    dst.write_text(
        "# 由 mvd storyboard 產生的範本，請填入每段的畫面意象、提示詞、運鏡與 loop 方式\n"
        + yaml.safe_dump(storyboard_template(song), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    log(f"寫入範本 {dst}")
    return dst

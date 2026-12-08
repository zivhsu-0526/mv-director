"""產生 player/setlist.json：演出歌單 → 每首歌的段落 loop 檔。

路徑一律寫成相對於 player/ 的 POSIX 路徑（例如 ../songs/feifei/loops/chorus1.mp4），
搭配 `mvd play` 從 repo 根目錄起本機伺服器就能直接播。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .config import Song, list_songs, load_song, repo_root


def build_setlist(songs: list[Song], player_dir: Path, *, log=print) -> dict:
    entries = []
    for song in songs:
        sections = []
        for sec in song.sections:
            loop = song.loop_path(sec.id)
            if not loop.is_file():
                log(f"  [{song.id}/{sec.id}] 尚無 loop 檔，略過：{loop}")
                continue
            rel_path = "../" + loop.relative_to(player_dir.parent).as_posix()
            sections.append({"id": sec.id, "name": sec.name, "file": rel_path})
        if not sections:
            log(f"  [{song.id}] 沒有任何 loop 檔，整首略過")
            continue
        entries.append({"id": song.id, "title": song.title, "artist": song.artist, "sections": sections})
    return {
        "generated": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "songs": entries,
    }


def write_setlist(song_ids: list[str] | None, root: Path | None = None, *, log=print) -> Path:
    base = repo_root(root)
    player_dir = base / "player"
    songs = [load_song(s, base) for s in song_ids] if song_ids else list_songs(base)
    data = build_setlist(songs, player_dir, log=log)
    player_dir.mkdir(parents=True, exist_ok=True)
    out = player_dir / "setlist.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n_sec = sum(len(s["sections"]) for s in data["songs"])
    log(f"寫入 {out}：{len(data['songs'])} 首歌、{n_sec} 段")
    return out

"""自動審查：讓 Claude Code 看圖，替「人看一輪再決定」先把明顯不能用的擋掉。

兩道關卡（`mvd auto` 會自動跑，`--no-review` 可跳過）：

1. 挑圖：每段看關鍵畫面候選的總表，挑一張最好的寫回 storyboard.yaml 的 selected_keyframe；
   全部候選都違反硬性規則（露臉、人物比例或站位不自然、有文字）就回報不合格，由呼叫端再多生幾張。
2. 查片段：每段動畫平均抽 6 格排成一張圖，檢查有沒有任何一格露出臉（含側臉）、人物轉身或變形；
   不合格的由呼叫端換 seed 重生，再不行就改用 `still_clip`（關鍵畫面慢推，沒有 AI 動畫，保證不會轉頭）。

審查結果寫在歌曲資料夾的 JSON 裡再讀回來，不去解析模型的文字輸出。
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import Song
from .ffmpeg import run
from .keyframe import existing_candidates, write_contact_sheet

KEYFRAME_RESULT = "_review_keyframes.json"
CLIP_RESULT = "_review_clips.json"
REVIEW_TOOLS = ["Read", "Write", "Glob"]

RULES = """\
硬性規則（違反任何一條就是不合格）：
- 畫面裡不能看到人的臉，側臉也不行。只允許：背影（後腦勺與背）、很遠很小的人影、手／肩膀／腳這類局部特寫。
- 有人物時，身體比例要正常（頭、肩、手的大小合理，沒有多出來或融在一起的肢體、手指不能明顯畸形），
  站的位置要合理：腳踩在地上、和周圍物件的大小關係正確，不是像去背貼上去的，也不是兩個人並排僵直地對著鏡頭擺拍。
- 不能有文字、招牌、浮水印、Logo。
加分條件（用來在合格的候選之間排序）：看起來像真實攝影而不是擺拍或插畫；符合該段在 storyboard.yaml 註解裡寫的畫面；
主體在畫面上方三分之二或左右兩側（下方中央要留給歌手）；沒有人物的候選優先於有人物的。
"""

KEYFRAME_PROMPT = """\
你在一個 MV 生成管線的歌曲資料夾裡（目前工作目錄）。請替下面這些段落各挑一張關鍵畫面。不要問問題，不要修改任何現有檔案。

先讀 storyboard.yaml，知道每一段想要的畫面（每段 id 下方的中文註解與 image_prompt）。
然後逐段讀 `keyframes/<段落 id>/_contact.jpg`：這是該段所有候選的縮圖總表，每張縮圖左下角標著它的編號（seed）。
縮圖看不清楚、拿不定主意時，可以直接讀原圖 `keyframes/<段落 id>/<編號>.png`。

要審的段落：{sections}

{rules}
每一段選出最好的一張。如果連最好的那張都違反硬性規則，ok 填 false（仍然要填 pick，選問題最小的）。

最後把結果寫到 `{result}`（只寫這一個檔），格式：

```json
{{"<段落 id>": {{"pick": "<編號>", "ok": true, "reason": "一句中文：為什麼選它，或哪裡不合格"}}}}
```

每個要審的段落都要有一筆。寫完用一句話回報幾段合格、幾段不合格。
"""

CLIP_PROMPT = """\
你在一個 MV 生成管線的歌曲資料夾裡（目前工作目錄）。請檢查下面這些段落的動畫片段。不要問問題，不要修改任何現有檔案。

逐段讀 `clips/_review/<段落 id>.jpg`：每張圖是該段 6 秒動畫平均抽出的 6 格，由左到右、由上到下依時間排列。
每一格都要看，特別是後面幾格，人物常常在片段後半轉頭。

要審的段落：{sections}

{rules}
另外，片段裡只要有任何一格出現上面的問題（例如前幾格是背影、後面轉成側臉），整段就是不合格。
畫面嚴重崩壞（物體融化、變形成別的東西）也算不合格；單純動得很少不算問題。

最後把結果寫到 `{result}`（只寫這一個檔），格式：

```json
{{"<段落 id>": {{"ok": true, "reason": "一句中文：哪一格有什麼問題，合格就寫合格"}}}}
```

每個要審的段落都要有一筆。寫完用一句話回報幾段合格、幾段不合格。
"""


def _read_result(path: Path, section_ids: list[str]) -> dict[str, dict]:
    """讀審查結果；沒寫、寫壞或漏掉的段落一律當作「沒審到」（不在回傳值裡）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {sid: v for sid, v in data.items() if sid in section_ids and isinstance(v, dict)}


def review_keyframes(song: Song, section_ids: list[str], agent, *, log=print) -> dict[str, dict]:
    """回傳 {段落: {"pick": 檔名（不含資料夾）, "ok": bool, "reason": str}}；沒審到的段落不在裡面。"""
    if not section_ids:
        return {}
    for sid in section_ids:
        write_contact_sheet(song.keyframes_dir / sid, log=lambda *_: None)
    result = song.root / KEYFRAME_RESULT
    result.unlink(missing_ok=True)
    agent(KEYFRAME_PROMPT.format(sections="、".join(section_ids), rules=RULES, result=KEYFRAME_RESULT), song.root, log=log)
    out: dict[str, dict] = {}
    for sid, v in _read_result(result, section_ids).items():
        names = {p.stem: p.name for p in existing_candidates(song.keyframes_dir / sid)}
        pick = str(v.get("pick", "")).removesuffix(".png")
        if pick in names:
            out[sid] = {"pick": names[pick], "ok": bool(v.get("ok")), "reason": str(v.get("reason", ""))}
    return out


def clip_strip(clip: Path, dst: Path, duration: float, *, fps: float = 24.0, frames: int = 6, cols: int = 3,
               width: int = 512) -> Path:
    """把片段平均抽 `frames` 格排成一張圖（第一格是開頭、最後一格是片尾前兩格），給審查用。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    # 直接指定要哪幾格：用 fps 濾鏡抽樣時最後一格常落在片尾之外，審查圖會少一格
    last = max(0, round(duration * fps) - 3)
    picks = sorted({round(last * i / max(1, frames - 1)) for i in range(frames)})
    expr = "+".join(f"eq(n,{n})" for n in picks)  # 整個運算式包在單引號裡，逗號不用跳脫
    rows = -(-frames // cols)
    run(["-y", "-i", str(clip), "-vf", f"select='{expr}',scale={width}:-2,tile={cols}x{rows}",
         "-frames:v", "1", "-q:v", "3", str(dst)])
    return dst


def review_clips(song: Song, section_ids: list[str], agent, *, log=print) -> dict[str, dict]:
    """回傳 {段落: {"ok": bool, "reason": str}}；沒審到的段落不在裡面。"""
    from .ffmpeg import probe

    if not section_ids:
        return {}
    for sid in section_ids:
        clip = song.clip_path(sid)
        clip_strip(clip, song.clips_dir / "_review" / f"{sid}.jpg", (info := probe(clip)).duration, fps=info.fps)
    result = song.root / CLIP_RESULT
    result.unlink(missing_ok=True)
    agent(CLIP_PROMPT.format(sections="、".join(section_ids), rules=RULES, result=CLIP_RESULT), song.root, log=log)
    return {sid: {"ok": bool(v.get("ok")), "reason": str(v.get("reason", ""))}
            for sid, v in _read_result(result, section_ids).items()}


def still_clip(keyframe: Path, dst: Path, size: tuple[int, int], fps: int, seconds: float, *, zoom: float = 0.06) -> Path:
    """保底片段：不經過影片模型，只對關鍵畫面做很慢的推近。畫面內容不會變，所以關鍵畫面沒露臉就一定不會露臉。"""
    w, h = size
    n = max(2, round(seconds * fps))
    dst.parent.mkdir(parents=True, exist_ok=True)
    # 先放大 4 倍再 zoompan，避免低解析度下每格位移取整造成的抖動
    vf = (f"scale={w * 4}:{h * 4}:flags=lanczos,"
          f"zoompan=z='1+{zoom}*on/{n - 1}':x='iw/2-(iw/zoom/2)':y='ih/3-(ih/zoom/3)':d={n}:s={w}x{h}:fps={fps},format=yuv420p")
    run(["-y", "-i", str(keyframe), "-vf", vf, "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p", "-an", str(dst)])
    return dst

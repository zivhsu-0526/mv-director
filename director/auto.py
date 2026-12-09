"""一鍵全自動：MV 腳本（.md）→ song.yaml / storyboard.yaml → 關鍵畫面 → 片段 → loop → 整支影片。

`mvd auto <song>` 依序做下面的事，每一步都只補「還沒有的輸出」，所以中斷後重跑同一個指令就會接著做：

  ⓪ 分鏡   songs/<歌曲名字>/ 裡沒有 song.yaml 或 storyboard.yaml 時，把資料夾裡的 MV 腳本交給 Claude Code
            （無互動模式 `claude -p`）寫出這兩個檔，寫完用 mvd 自己的檢查驗證，不合格就把錯誤丟回去請它修。
  ② 關鍵畫面 → 挑圖（Claude 看候選，挑掉露臉、人物比例或站位不對的）
  ③ 片段 → 查片段（露臉、轉身、變形的換 seed 重生，再不行改用關鍵畫面慢推）
  ④ loop、歌單
  ⑤ 整支影片 film.mp4（同 `mvd film --force`；補幀有快取，沒變的段落不會重算）

原則仍然是「先自動出一版，人再決定改不改」：看完成品後改 storyboard.yaml、對該段 `--force` 重跑即可。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .config import ConfigError, Song, Storyboard, load_song, load_storyboard, repo_root

MAX_FIX_ROUNDS = 2
CLIP_RETRIES = 2          # 片段審查不合格時最多重生幾次，之後改用關鍵畫面慢推
AGENT_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]

AGENT_PROMPT = """\
你在一個「樂團現場投影 MV」生成管線的歌曲資料夾裡（目前工作目錄，資料夾名稱是 `{song_id}`）。
請讀 MV 腳本 `{script}`（同資料夾若有 lyrics.txt 也一起讀），把它拆成分鏡，然後在這個資料夾寫出兩個檔：
`song.yaml` 和 `storyboard.yaml`。只寫這兩個檔，不要動其他檔案，不要問問題，寫完用一兩句話回報拆成幾段、總長多少。

管線怎麼用這兩個檔：每一段先用 FLUX.1 schnell 依 image_prompt 生成一張 4:3 關鍵畫面，
再用 LTX-Video（圖轉影片）依 motion_prompt 讓它動 6 秒，最後補幀放慢到該段的 seconds，各段溶接成整支影片。
所以「一段 = 一張靜態構圖 + 一個很慢、很單純的動作」。腳本裡一個鏡頭如果有兩個構圖（例如回憶切回現在），拆成兩段。

## song.yaml 格式

```yaml
id: {song_id}                 # 歌曲名字，必須和資料夾名稱一樣
title: 歌名
artist: 原唱（cover）
style: |
  幾行中文：核心隱喻、人物設定（外觀固定用同一組描述）、場景、色調、亮度曲線、禁止事項。
output:
  aspect: "4:3"
  gen_size: [768, 576]
  animate_size: [768, 576]
  final_size: [1440, 1080]
  fps: 24
sections:
  - {{id: s01-intro, name: "01 前奏", seconds: 14, transition: dissolve}}
  - {{id: s02-tending, name: "02 主歌一 各自澆水", seconds: 12, transition: cut}}
```

- output 區塊照抄上面的數字，不要改。
- 段落 id：小寫英數與 `-`，格式 `s<兩位數序號>-<英文短名>`，依時間順序。
- seconds：這一段在整支影片裡的長度。每段 8～18 秒（片段只有 6 秒，放慢超過 3 倍會糊），
  動作多的段落給短一點；全部加起來要等於腳本的總長度（腳本沒寫就用 300 秒）。
  腳本每一幕的時間碼範圍要對得上：那一幕的各段 seconds 加起來等於那一幕的長度。
- transition：接到下一段的轉場，`dissolve`（預設）或 `cut`（情緒突然轉折、回憶切入時才用）。
- 通常會拆成 18～26 段。

## storyboard.yaml 格式

```yaml
global:
  visual_style: >-
    英文，一句話，只放整支片共用的色調、光線、質感（例如 cinematic film still, muted palette of ..., soft natural light, subtle film grain）。
    不要放人物或場景，空景也會套用這一句。
  negative: "text, letters, words, typography, watermark, logo, subtitles, human face, portrait, front view, deformed hands, fast motion, flicker, strobe"
  palette: ["#5B6B7A", "#D9DCD6"]
sections:
  - id: s01-intro            # 要和 song.yaml 的每一段一一對應、順序相同
    # 中文註解：這一段對應腳本的哪一句、畫面是什麼
    image_prompt: >-
      英文，描述一張靜態畫面：主體、構圖、視角、光線、時間。
    motion_prompt: >-
      英文，一個很慢的動作加上鏡頭運動。
    clip_seconds: 6
    loop_mode: pingpong
    crossfade_seconds: 1.0
    seed: 1208
    seamless: false          # 畫面裡有人（含手部特寫）才設 true，並把 loop_mode 改成 none
```

寫提示詞的規則（這些都是踩過的坑）：

- 全部用英文。image_prompt 45～70 個英文單字，motion_prompt 15～30 個單字，visual_style 25 個單字以內
  （影片模型只讀前 128 個 token，順序是 image_prompt、motion_prompt、visual_style，太長後面會被截掉）。
- **預設不放人。** 這套模型畫的人很容易看起來像擺拍的假人，所以故事盡量用場景、物件、天氣和光線來說：
  兩個人可以用「兩把並排的澆水壺、兩雙靴子、兩件掛著的外套、門上兩個手印、雪地上兩排腳印」這類成對的物件暗示。
  腳本裡寫到人的鏡頭，先想能不能改拍他們留下的痕跡或正在看的東西。
- 真的需要人時，整支片有人的段落不要超過四分之一，而且只能用下面三種拍法之一：
  (a) 單獨一個人的背影，全身或半身，站在場景深處或畫面一側，佔畫面高度三分之一以下，正在做一件具體的事
      （例如手放在植栽台上、扶著門框），腳踩在地上；
  (b) 局部特寫：手、手臂、肩膀、鞋，畫面裡完全沒有頭；
  (c) 大遠景裡很小的人影（佔畫面高度十分之一以下）。兩個人同時入鏡只能用 (c)。
  禁止：兩個人並排站在鏡頭前、俯拍人、正面、側面、任何看得到臉或側臉的角度、人站在畫面下方中央。
- 圖片模型沒有 negative prompt，也沒有角色參考圖。「不拍臉」要用正面寫法：seen from directly behind、
  back of the head、distant tiny figure、close-up of hands only, no head in frame。有人的段落都要寫，並加上 face not visible。
- 人物外觀寫在每一段的 image_prompt 裡，而且每次用完全相同的一組字（髮型、衣服顏色與款式），
  例如 "a person with shoulder-length dark hair in an oversized oatmeal knit sweater"；一律寫明 adult。空景不要寫人。
- 影片模型很容易讓人轉頭露臉或走出畫面。有人（含手部特寫）的段落：加上 `seamless: true`（片段首尾都鎖在同一張
  關鍵畫面，人不容易轉身）、loop_mode 用 `none`；motion_prompt 寫明人完全不動、
  stays completely still, keeps facing away from the camera, never turns around，動的只有環境：風、霧、水氣、光影、雪、布、葉子、雨。
- 動作要慢而且單一：slow push-in、locked-off camera、gently swaying、drifting。不要寫需要連續劇情的動作
  （走過去拿起東西再放下）、不要寫快速動作、不要鏡頭切換。延時攝影這類「時間流逝」的段落，
  拆成兩三段各自是靜態的季節畫面，交給轉場溶接。
- 畫面下方中央是歌手站的位置：主體和亮點放在畫面上方三分之二或左右兩側。
- 不要出現文字、招牌、字幕、Logo；不要閃爍或頻閃。
- 亮度照腳本的亮度曲線寫進每段的光線描述；投影機暗部會糊，最暗的段落也要有清楚的亮部輪廓。
- loop_mode：來回播放都成立的動態（風吹、光影、霧、靜坐）用 `pingpong`；有方向的動態（走路、下雨、下雪、
  落葉、水滴滑落）用 `crossfade`，並把 crossfade_seconds 設成 1.5。clip_seconds 一律 6，seed 一律 1208。
- 不要寫 selected_keyframe 這個欄位。
"""

FIX_PROMPT = """\
你剛才在這個資料夾寫的 song.yaml / storyboard.yaml 沒有通過管線的檢查。請直接修改這兩個檔來修正，
其他內容不要動，不要問問題，修完用一句話回報。

檢查結果：
{errors}

原本的任務說明如下，格式規則以它為準：

{task}
"""


NO_CLAUDE_HELP = """不使用 Claude Code 時，分鏡要自己準備：{dir} 裡需要 song.yaml 和 storyboard.yaml。
  1. 把 songs/sample/song.yaml 和 songs/sample/storyboard.yaml 複製到 {dir}
  2. 把 song.yaml 的 id 改成 {id}，再依你的歌改寫段落、秒數和每段的英文提示詞（檔案開頭有欄位說明）
  3. 執行 `mvd validate {id}` 檢查格式，沒問題後重跑這個指令"""


def find_claude() -> str:
    if env := os.environ.get("MVD_CLAUDE"):
        if Path(env).is_file():
            return env
        raise ConfigError(f"MVD_CLAUDE 指向的檔案不存在：{env}")
    if found := shutil.which("claude"):
        return found
    raise ConfigError(
        "找不到 Claude Code（`claude` 指令），無法從腳本自動寫分鏡。"
        "請安裝 Claude Code，或自己準備好 song.yaml 與 storyboard.yaml 再執行。"
    )


def find_script(song_dir: Path, explicit: str | None = None) -> Path:
    """MV 腳本：--script 指定的檔，或歌曲資料夾裡唯一的 .md。"""
    if explicit:
        p = Path(explicit)
        if not p.is_file():
            p = song_dir / explicit
        if not p.is_file():
            raise ConfigError(f"找不到腳本 {explicit}")
        return p.resolve()
    mds = sorted(p for p in song_dir.glob("*.md") if p.is_file())
    if not mds:
        raise ConfigError(f"{song_dir} 裡沒有 MV 腳本（.md）。把腳本放進這個資料夾，或用 --script 指定。")
    if len(mds) > 1:
        names = "、".join(p.name for p in mds)
        raise ConfigError(f"{song_dir} 裡有多個 .md（{names}），請用 --script 指定要用哪一份腳本。")
    return mds[0]


def check_plan(song: Song, storyboard: Storyboard) -> list[str]:
    """`mvd auto` 需要、但 song.yaml / storyboard.yaml 的格式檢查不會擋的條件。"""
    errors: list[str] = []
    no_len = [s.id for s in song.sections if s.seconds is None]
    if no_len:
        errors.append(f"song.yaml：這些段落沒有 seconds：{', '.join(no_len)}")
    for sec in song.sections:
        plan = storyboard.sections.get(sec.id)
        if plan is None:
            errors.append(f"storyboard.yaml：缺少段落 {sec.id}")
        elif not plan.image_prompt.strip():
            errors.append(f"storyboard.yaml：段落 {sec.id} 沒有 image_prompt")
        elif not plan.motion_prompt.strip():
            errors.append(f"storyboard.yaml：段落 {sec.id} 沒有 motion_prompt")
    return errors


def validate_dir(song_dir: Path) -> tuple[Song | None, Storyboard | None, list[str]]:
    for name in ("song.yaml", "storyboard.yaml"):
        if not (song_dir / name).is_file():
            return None, None, [f"沒有寫出 {name}"]
    try:
        song = load_song(song_dir)
        storyboard = load_storyboard(song, required=True)
    except ConfigError as e:
        return None, None, [str(e)]
    except Exception as e:  # noqa: BLE001  （YAML 語法錯誤等）
        return None, None, [f"{type(e).__name__}: {e}"]
    return song, storyboard, check_plan(song, storyboard)


def run_agent(prompt: str, cwd: Path, *, log=print) -> None:
    """用 Claude Code 無互動模式執行一次；只允許讀寫檔，工作目錄是歌曲資料夾。"""
    cmd = [find_claude(), "-p", "--permission-mode", "acceptEdits", "--allowedTools", *AGENT_TOOLS]
    proc = subprocess.run(cmd, input=prompt.encode("utf-8"), cwd=cwd, capture_output=True)
    out = proc.stdout.decode("utf-8", "replace").strip()
    if out:
        log("  Claude：" + out.replace("\n", "\n  "))
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()[-800:]
        raise ConfigError(f"Claude Code 執行失敗（exit {proc.returncode}）：{err or out[-800:]}")


def write_plan_from_script(song_dir: Path, script: Path, *, agent=run_agent, log=print) -> tuple[Song, Storyboard]:
    """腳本 → song.yaml + storyboard.yaml，並驗證；不合格最多請它修 MAX_FIX_ROUNDS 次。"""
    try:
        script_ref = script.relative_to(song_dir).as_posix()
    except ValueError:
        script_ref = str(script)
    task = AGENT_PROMPT.format(song_id=song_dir.name, script=script_ref)
    log(f"⓪ 分鏡：把腳本「{script.name}」交給 Claude Code 寫 song.yaml 與 storyboard.yaml（通常要幾分鐘）…")
    agent(task, song_dir, log=log)
    for attempt in range(MAX_FIX_ROUNDS + 1):
        song, storyboard, errors = validate_dir(song_dir)
        if not errors:
            total = sum(s.seconds for s in song.sections)
            m, s = divmod(round(total), 60)
            log(f"  分鏡通過檢查：{len(song.sections)} 段，總長 {m}:{s:02d}")
            return song, storyboard
        if attempt == MAX_FIX_ROUNDS:
            raise ConfigError("自動寫出的分鏡沒有通過檢查，請手動修正後重跑：\n  " + "\n  ".join(errors))
        log("  分鏡沒通過檢查，請 Claude 修正：\n    " + "\n    ".join(errors))
        agent(FIX_PROMPT.format(errors="\n".join(f"- {e}" for e in errors), task=task), song_dir, log=log)
    raise AssertionError("unreachable")


GENERATED = ("song.yaml", "storyboard.yaml", "keyframes", "clips", "loops", "film_parts", "film.mp4",
             "_review_keyframes.json", "_review_clips.json")


def archive_outputs(song_dir: Path) -> Path | None:
    """重寫分鏡前，把舊的分鏡與生成素材整批移到 _old/<時間>/（不刪除）。沒有東西可移就回傳 None。"""
    items = [song_dir / n for n in GENERATED if (song_dir / n).exists()]
    if not items:
        return None
    dst = song_dir / "_old" / time.strftime("%Y%m%d-%H%M%S")
    dst.mkdir(parents=True)
    for p in items:
        p.rename(dst / p.name)
    return dst


def auto_song(
    song_id: str,
    root: Path | None = None,
    *,
    script: str | None = None,
    redo_storyboard: bool = False,
    count: int = 4,
    review: bool = True,
    use_claude: bool = True,
    agent=run_agent,
    log=print,
) -> Path:
    """整條管線跑一遍，回傳 film.mp4 的路徑。

    `use_claude=False`：完全不呼叫 Claude Code。分鏡要自己寫好（song.yaml、storyboard.yaml），
    也不做自動挑圖和檢查片段。
    """
    from .animate import LTXV, animate_song
    from .film import make_film
    from .keyframe import Flux, effective_keyframe, existing_candidates, keyframe_song, pick_keyframe
    from .review import review_keyframes
    from .loop import loop_song
    from .setlist import write_setlist

    root = repo_root(root)
    song_dir = (root / "songs" / song_id).resolve()
    if not song_dir.is_dir():
        raise ConfigError(f"找不到 {song_dir}。先建立這個資料夾並把 MV 腳本（.md）放進去。")

    t_start = time.time()
    timings: list[tuple[str, float]] = []
    log = _with_progress(log, song_dir, count)

    def stage(name: str, t0: float) -> None:
        timings.append((name, time.time() - t0))

    t0 = time.time()
    have_plan = (song_dir / "song.yaml").is_file() and (song_dir / "storyboard.yaml").is_file()
    if use_claude and agent is run_agent:
        try:
            find_claude()
        except ConfigError:
            use_claude = False
            log("找不到 Claude Code（`claude` 指令）：改用不需要它的流程，不會自動寫分鏡、挑圖和檢查片段。")
    if not use_claude:
        if review:
            log("不使用 Claude Code：略過自動挑圖和檢查片段，每段用第一張候選（或你用 mvd pick 挑的那張），成品請自己檢查。")
        review = False
        if redo_storyboard:
            raise ConfigError("--redo-storyboard 需要 Claude Code 從腳本重寫分鏡，不能和 --no-claude 一起用。")
        if not have_plan:
            raise ConfigError(NO_CLAUDE_HELP.format(dir=song_dir, id=song_id))
    if have_plan and not redo_storyboard:
        song, storyboard, errors = validate_dir(song_dir)
        if errors:
            raise ConfigError("現有的 song.yaml / storyboard.yaml 有問題（修正後重跑，或加 --redo-storyboard 從腳本重寫）：\n  "
                              + "\n  ".join(errors))
        log(f"⓪ 分鏡：沿用現有的 song.yaml 與 storyboard.yaml（{len(song.sections)} 段）")
    else:
        script_path = find_script(song_dir, script)
        archived = archive_outputs(song_dir)
        if archived:
            log(f"⓪ 舊的分鏡與素材已移到 {archived}（沒有刪除）")
        song, storyboard = write_plan_from_script(song_dir, script_path, agent=agent, log=log)
    stage("分鏡", t0)

    warnings: list[str] = []   # 自動審查處理不了、需要人看的段落

    t0 = time.time()
    # 人工或審查挑過圖、或片段已經做好的段落，不必再補候選
    open_ids = [s.id for s in song.sections
                if not storyboard.plan(s.id).selected_keyframe and not song.clip_path(s.id).exists()]
    need_kf = [sid for sid in open_ids if len(existing_candidates(song.keyframes_dir / sid)) < count]
    log(f"② 關鍵畫面：{len(need_kf)} 段要生成（每段 {count} 張候選）")
    flux = None
    if need_kf:
        flux = Flux(log=log)
        keyframe_song(song, storyboard, need_kf, count=count, flux=flux, log=log)
    stage("關鍵畫面", t0)

    if review and open_ids:
        t0 = time.time()
        log(f"② 挑圖：請 Claude 看 {len(open_ids)} 段的候選，挑掉露臉、人物比例或站位不對的（通常要幾分鐘）…")
        picks = review_keyframes(song, open_ids, agent, log=log)
        bad = [sid for sid in open_ids if sid in picks and not picks[sid]["ok"]]
        if bad:
            log(f"  {len(bad)} 段的候選都不合格，各再生成 {count} 張：{', '.join(bad)}")
            for sid in bad:
                log(f"    {sid}: {picks[sid]['reason']}")
            flux = flux or Flux(log=log)
            keyframe_song(song, storyboard, bad, count=count, force=True, flux=flux, log=log)
            picks.update(review_keyframes(song, bad, agent, log=log))
        for sid in open_ids:
            r = picks.get(sid)
            if r is None:
                log(f"  {sid}: 沒審到，用第一張候選")
                continue
            pick_keyframe(song, sid, r["pick"], log=lambda *_: None)
            log(f"  {sid}: 選 {r['pick']}" + ("" if r["ok"] else f"（仍不理想：{r['reason']}）"))
            if not r["ok"]:
                warnings.append(f"{sid} 關鍵畫面：{r['reason']}")
        storyboard = load_storyboard(song, required=True)
        stage("挑圖", t0)
    del flux   # 放掉 FLUX 才有記憶體給 LTX
    _free_gpu()

    t0 = time.time()
    need_clip = [s.id for s in song.sections if not song.clip_path(s.id).exists()]
    log(f"③ 片段：{len(need_clip)} 段要生成")
    backend = None
    if need_clip:
        missing = [sid for sid in need_clip if effective_keyframe(song, storyboard.plan(sid))[0] is None]
        if missing:
            raise ConfigError(f"這些段落沒有關鍵畫面，無法生成片段：{', '.join(missing)}")
        backend = LTXV(log=log)
        animate_song(song, storyboard, need_clip, backend=backend, log=log)
    stage("片段", t0)

    if review:
        t0 = time.time()
        backend = _review_clip_rounds(song, storyboard, agent, backend, warnings, log)
        stage("檢查片段", t0)
    del backend
    _free_gpu()

    t0 = time.time()
    log("④ loop（現場播放器用）")
    loop_song(song, storyboard, None, log=log)
    write_setlist(None, root)
    stage("loop", t0)

    t0 = time.time()
    log("⑤ 整支影片")
    film = song.root / "film.mp4"
    make_film(song, film, force=True, log=log)
    stage("整支影片", t0)

    log("完成：" + "、".join(f"{n} {_fmt(t)}" for n, t in timings) + f"，共 {_fmt(time.time() - t_start)}")
    log(f"整支影片：{film}")
    log("現場播放器：mvd play　　各段關鍵畫面候選：" + str(song.keyframes_dir))
    if warnings:
        log("自動審查處理不了、請你看一下的段落：\n  " + "\n  ".join(warnings))
    return film


def _clip_review_state(song: Song) -> tuple[Path, dict]:
    path = song.clips_dir / "_review.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return path, data if isinstance(data, dict) else {}


def clips_to_review(song: Song) -> list[str]:
    """還沒審過（或審過之後又重生過）的片段。"""
    _, state = _clip_review_state(song)
    todo = []
    for sec in song.sections:
        clip = song.clip_path(sec.id)
        if clip.is_file() and state.get(sec.id, {}).get("mtime_ns") != clip.stat().st_mtime_ns:
            todo.append(sec.id)
    return todo


def _review_clip_rounds(song: Song, storyboard: Storyboard, agent, backend, warnings: list[str], log):
    """③ 查片段：不合格的換 seed、鎖首尾幀重生，最多 CLIP_RETRIES 次；還是不行就改用關鍵畫面慢推。回傳 backend。"""
    import random

    from .animate import LTXV, animate_song
    from .keyframe import effective_keyframe
    from .review import review_clips, still_clip

    path, state = _clip_review_state(song)

    def mark(sid: str, **extra) -> None:
        state[sid] = {**state.get(sid, {}), "mtime_ns": song.clip_path(sid).stat().st_mtime_ns, **extra}

    def save() -> None:
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    for attempt in range(CLIP_RETRIES + 1):
        todo = clips_to_review(song)
        if not todo:
            break
        log(f"③ 查片段：請 Claude 檢查 {len(todo)} 段有沒有露臉、轉身或變形（通常要幾分鐘）…")
        result = review_clips(song, todo, agent, log=log)
        failed = []
        for sid in todo:
            r = result.get(sid)
            if r is None:
                log(f"  {sid}: 沒審到，先當作合格")
                mark(sid, ok=True, reason="沒審到")
            elif r["ok"]:
                mark(sid, ok=True, reason=r["reason"])
            else:
                failed.append(sid)
                log(f"  {sid}: 不合格：{r['reason']}")
        save()
        if not failed:
            break
        if attempt < CLIP_RETRIES:
            log(f"  重生 {len(failed)} 段（換 seed、首尾鎖在關鍵畫面，第 {attempt + 1}/{CLIP_RETRIES} 次）")
            backend = backend or LTXV(log=log)
            animate_song(song, storyboard, failed, force=True, seed=random.SystemRandom().randrange(2**31),
                         seamless=True, backend=backend, log=log)
            for sid in failed:
                state[sid] = {"tries": state.get(sid, {}).get("tries", 0) + 1}
        else:
            for sid in failed:   # 保底：不用 AI 動畫，只對關鍵畫面慢推，內容不會變
                kf, _ = effective_keyframe(song, storyboard.plan(sid))
                still_clip(kf, song.clip_path(sid), song.output.clip_size, song.output.fps, storyboard.plan(sid).clip_seconds)
                mark(sid, ok=True, still=True, reason=result[sid]["reason"])
                log(f"  {sid}: 重生 {CLIP_RETRIES} 次仍不合格，改用關鍵畫面慢推（畫面不會動，但保證不會轉頭）")
                warnings.append(f"{sid} 片段：改用關鍵畫面慢推（{result[sid]['reason']}）")
        save()
    return backend


def _with_progress(log, song_dir: Path, count: int):
    """包一層 log：每當整體完成度的百分比有變，就多印一行「進度 xx%｜目前階段｜估計還要多久」。"""
    from .progress import song_progress

    last = {"pct": -1, "t": 0.0}

    def wrapped(msg="") -> None:
        log(msg)
        now = time.time()
        if now - last["t"] < 2.0:      # 進度是掃資料夾算的，不必每一行都算
            return
        last["t"] = now
        try:
            prog = song_progress(song_dir, count)
        except Exception:  # noqa: BLE001  （進度顯示不能害主流程失敗）
            return
        if prog.percent != last["pct"]:
            last["pct"] = prog.percent
            log(f"── {prog.line()} ──")

    return wrapped


def _fmt(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    return f"{m} 分 {s:02d} 秒" if m else f"{s} 秒"


def _free_gpu() -> None:
    import gc

    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass

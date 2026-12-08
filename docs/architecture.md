# 架構與流程

## 目錄結構（規劃）

```
mv-director/
├── director/                # Python 套件：各階段的實作
│   ├── cli.py               # 指令入口：mvd storyboard|keyframe|animate|loop|build
│   ├── config.py            # 讀取／驗證 song.yaml、storyboard.yaml
│   ├── storyboard.py        # ① 歌詞＋風格 → 分鏡
│   ├── keyframe.py          # ② FLUX.1 [schnell] 生成關鍵畫面
│   ├── animate.py           # ③ LTX-2 image-to-video
│   └── loop.py              # ④ ffmpeg 無縫 loop、放大、輸出
├── player/                  # ⑤ 現場播放器（純靜態網頁，可離線）
│   ├── index.html
│   └── setlist.json         # 演出歌單 → 每首歌的段落 loop 檔（mvd setlist 產生）[gitignore]
├── tests/                   # pytest；含實際呼叫 ffmpeg 的 loop 整合測試
├── pyproject.toml           # uv / pip 安裝，提供 `mvd` 指令
├── songs/
│   └── feifei/              # 一首歌一個資料夾（以《廢廢》為例）
│       ├── song.yaml        # 手寫：風格、段落結構、輸出規格        [commit]
│       ├── lyrics.txt       # 手寫：歌詞                            [gitignore]
│       ├── storyboard.yaml  # 產生後可手改：每段的畫面設計           [commit]
│       ├── keyframes/       # 每段多張候選圖＋選定的那張             [gitignore]
│       ├── clips/           # LTX 原始輸出                           [gitignore]
│       └── loops/           # 最終播放檔                             [gitignore]
├── models/                  # 模型權重（或以環境變數指到外接 SSD）   [gitignore]
└── docs/
```

設計原則：
- **先自動出一版，人再決定改不改。** 任何階段都不停下來等人挑選：`selected_keyframe` 留空時管線用第一張候選，
  `mvd build` 一路跑到 loop 與歌單。看完成品覺得哪段不對，再 `mvd pick` 或改 storyboard，對那一段 `--force` 重跑。
- **每個階段只讀上一階段的輸出、寫自己的資料夾**，可以單獨重跑某一段（例如只重做「副歌」）。
- **已存在的輸出預設不覆蓋**，要加 `--force` 才重新生成，避免誤刪挑好的素材。
- 大檔案（圖、影片、模型）一律不進 git；可重現的設定（song.yaml、storyboard.yaml、seed）才進 git。

## 資料格式

### song.yaml（手寫輸入）

```yaml
id: feifei
title: 廢廢
artist: 麋先生（cover）
style: |
  # 風格說明，例如：色調、寫實或插畫、情緒、參考意象
output:
  aspect: "4:3"
  gen_size: [1024, 768]      # 生成解析度（長寬需為 32 的倍數）
  final_size: [1440, 1080]   # 播放檔解析度
  fps: 24
sections:                    # 依「我們的 cover 版本」順序
  - id: intro
    name: 前奏
    lyrics_ref: null         # 對應 lyrics.txt 的段落標記
    mood: ""
  - id: verse1
    name: 主歌 1
    lyrics_ref: verse1
  - id: chorus1
    name: 副歌
    lyrics_ref: chorus
  # ...
```

### storyboard.yaml（① 產生，可手改）

```yaml
global:
  visual_style: "統一的風格提示詞，加在每段 prompt 前"
  negative: "text, letters, watermark, logo"   # 確保畫面不出現文字
  palette: ["#...", "#..."]
sections:
  - id: chorus1
    image_prompt: "關鍵畫面的描述"
    motion_prompt: "鏡頭與動態，例如 slow push-in, drifting particles"
    clip_seconds: 6
    loop_mode: crossfade     # crossfade | pingpong | none
    crossfade_seconds: 1.0   # crossfade 模式的交疊長度，須小於 clip_seconds 的一半
    seed: 12345
    selected_keyframe: null  # ② 挑選後填入檔名
```

storyboard.yaml 不存在時，④ 會用每段的預設值（crossfade、6 秒、交疊 1 秒），所以可以先用假素材跑通 ④⑤。
沒列在 storyboard 裡的段落同樣用預設值。

## 各階段說明

### ① 分鏡 storyboard
- 輸入：`song.yaml` + `lyrics.txt`
- 做法：一開始先由 Claude Code 在對話中讀歌詞與風格，產生 `storyboard.yaml`，再由人調整。之後可以換成本地 LLM（MLX / Ollama）自動化。
- 重點：整首歌共用一組 `visual_style` 與色票；主歌較收、副歌較滿，畫面張力要跟著段落起伏。

### ② 關鍵畫面 keyframe
- 模型：FLUX.1 [schnell]（Apache 2.0），Mac 上以 MLX 版本執行（候選：mflux）。
- 每段生成 4–8 張候選（不同 seed），存在 `keyframes/<section>/`，人工挑一張寫回 `selected_keyframe`。
- 直接用 4:3 比例生成，避免事後裁切。

### ③ 動態化 animate
- **第一版後端（Windows / 8GB VRAM）**：LTX-Video 2B 0.9.8 distilled，diffusers `LTXConditionPipeline`，
  transformer 與 VAE 從官方單檔載入，T5-XXL 重用 FLUX 的 NF4 量化版（兩者是同一個編碼器）。
  8 步、CFG=1，幀數需為 8k+1（6 秒 @ 24fps → 145 幀），長寬為 32 的倍數。
- **升級版**：LTX-2.3 / 2.5（22B）。bf16 transformer 43GB、文字編碼器是 Gemma，8GB VRAM 加 32GB RAM 的機器放不下。
  Mac 上以 MLX 版本執行（候選：`Blaizzy/mlx-video`、`dgrauet/ltx-2-mlx`、Lightricks 官方 LTX Desktop，待實測比較）。
  Apple Silicon 的 Metal 不支援 FP8 權重，要用 BF16 或專門的 MLX 量化版本。
- 輸入：`selected_keyframe`（空則用第一張候選）＋ `image_prompt`、`motion_prompt`、`visual_style` 合成的 prompt。
- `seamless: true`（或 `--seamless`）：尾幀條件也用同一張關鍵畫面，片段頭尾相同，④ 可用 `loop_mode: none`。
- 每段輸出 `clips/<section>.mp4` 與同名 `.json`（seed、步數、解析度、prompt），可重現。

### ④ 循環化 loop
- `crossfade`：取片段 [X, D) 當主體，把開頭 X 秒疊在尾端淡接（ffmpeg `xfade`）。輸出長度 D − X，
  首尾都是原片 t≈X 的畫面，循環無接縫。適合大部分畫面。
- `pingpong`：正播＋倒播（去掉折返點與接點各一幀），輸出長度 ≈ 2D。適合緩慢、無明確方向的動態（煙、光、水）。
- `none`：只放大、重新編碼。
- 放大到 `final_size`（lanczos），輸出 H.264（`crf 16`、`yuv420p`、GOP = fps、`-movflags +faststart`），確保任何電腦或瀏覽器都能順播。
- ffmpeg 尋找順序：`MVD_FFMPEG` → PATH → `imageio-ffmpeg` 自帶執行檔；沒有 ffprobe 時改解析 `ffmpeg -i` 的輸出。

### ⑤ 現場播放 player
- 單一 HTML 檔，離線可用，讀 `setlist.json`。瀏覽器不允許 `file://` 下 fetch，所以用 `mvd play`
  從 repo 根目錄起一個本機 HTTP 伺服器（支援 Range request，`<video>` 才能順利 seek / loop）並自動開瀏覽器。
- 兩個 `<video>` 交替：一個播放中，另一個預先載入下一段；切換時做 0.5 秒交叉淡化。
- 操作：`空白鍵`／`→` 下一段、`←` 上一段、`B` 全黑、`1–9` 跳段、`N`／`P` 下／上一首歌、`H` 顯示資訊、`F` 全螢幕。
- 到一首歌的最後一段時按下一段不會自動跳到下一首（避免誤按），要換歌按 `N`。
- 目前段落持續循環，直到手動切換；段落間短暫交叉淡化。
- 預先載入下一段，避免切換時出現黑畫面。
- 4:3 置中、四周黑邊，直接接投影機延伸螢幕全螢幕播放。

## 現場投影注意事項
- 投影機會讓暗部糊掉，畫面整體亮度、對比要比在螢幕上看時高一些，一定要在實際投影機上測試。
- 避免快速閃爍（每秒超過 3 次的強烈明暗變化），以免觀眾光敏感不適。
- 準備備案：把所有 loop 檔另外放一份在 USB，任何播放器都能直接播放。

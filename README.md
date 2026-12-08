# mv-director

為 cover 樂團的現場演出，用 **開源 AI 模型在本機** 生成投影動畫的工具。

給它一首歌的「歌詞＋風格說明＋段落結構」，它會產出一組 **4:3、無聲、可無縫循環** 的影片片段（每個段落一段），演出時用內建的網頁播放器依現場節奏手動切換。

> 第一首目標曲目：麋先生《廢廢》

## 核心概念

| 決策 | 原因 |
|---|---|
| **做成「每段一個 loop」，而不是一支整首長片** | 現場演奏速度每次不同，副歌可能拉長、solo 可能加段。片段循環＋人工切段，畫面永遠跟得上樂團 |
| **無聲、無字幕** | 聲音來自現場樂團；歌詞只用來抓意象與情緒，不上畫面 |
| **先出關鍵畫面（圖），再讓圖動起來** | 圖片生成快、好挑選，先鎖定風格再轉影片，比直接文字轉影片更容易維持整首歌的視覺一致 |
| **全部本機、開源模型** | 免費、素材不外流；只從官方來源下載權重 |
| **先自動出一版，人再決定改不改** | 管線不停下來等人挑選：沒挑的段落用第一張候選一路跑到可播放；看成品再針對不滿意的段落 `mvd pick`、改分鏡、`--force` 重跑那一段 |

## 流程總覽

```
song.yaml（風格、段落、規格）+ lyrics.txt
        │
        ▼
 ① 分鏡 storyboard     每段的畫面意象、提示詞、運鏡、loop 方式  → storyboard.yaml（可手改）
        │
        ▼
 ② 關鍵畫面 keyframe   FLUX.1 [schnell]，每段抽多張，人工挑選   → keyframes/
        │
        ▼
 ③ 動態化 animate      LTX-2 image-to-video，1024×768           → clips/
        │
        ▼
 ④ 循環化 loop         ffmpeg 首尾交疊成無縫 loop，放大到 1440×1080 → loops/
        │
        ▼
 ⑤ 現場播放 player     4:3 全螢幕網頁，空白鍵切下一段
```

詳細架構、資料格式與技術選型見 [docs/architecture.md](docs/architecture.md)，待辦事項見 [TODO.md](TODO.md)。

## 快速開始

```bash
uv sync --all-groups          # 建立 .venv、安裝依賴（含自帶 ffmpeg 的 imageio-ffmpeg）
uv run pytest                 # 跑測試

uv run mvd status             # 看每首歌各段的素材狀態
uv run mvd validate feifei    # 檢查 song.yaml / storyboard.yaml
uv run mvd fake feifei        # 沒有模型時，先產生假片段到 clips/
uv run mvd loop feifei        # ④ 片段 → 無縫 loop（loops/）
uv run mvd play               # ⑤ 產生歌單並以本機伺服器開啟播放器
```

所有子指令都支援 `--section <id>`（可重複）只處理部分段落，以及 `--force` 覆蓋已存在的輸出。

```bash
uv run mvd animate feifei               # ③ 關鍵畫面 → clips/（LTX-Video 2B，沒挑圖的段落用第一張候選）
uv run mvd animate feifei -s chorus1 --seamless --force   # 尾幀也用關鍵畫面，片段天然可循環
uv run mvd build feifei                 # ②→④ 全自動出一版，再看成品決定改哪段
```

### ② 關鍵畫面（FLUX.1 schnell）

```bash
uv sync --all-groups --extra gen       # 多裝 torch（CUDA）、diffusers、bitsandbytes
uv run hf auth login                   # FLUX.1 schnell 的 HF repo 是 gated：先到模型頁同意條款，再用 token 登入
uv run mvd keyframe feifei             # 每段 4 張候選 → songs/feifei/keyframes/<section>/，看 _contact.jpg 挑
uv run mvd pick feifei chorus1 123456  # 把 seed 123456 那張寫回 storyboard.yaml 的 selected_keyframe
```

權重快取在 `models/hf/hub/`（已 gitignore；可用 `MVD_MODELS` 或 `HF_HUB_CACHE` 改位置）。
8GB VRAM 的 CUDA 機器會自動用 NF4 4-bit 量化加 CPU offload，第一次載入會把量化後的權重存到 `models/flux-schnell-nf4/`。

ffmpeg 的尋找順序：環境變數 `MVD_FFMPEG` → PATH → `imageio-ffmpeg` 自帶的執行檔。

## 模型與授權

| 用途 | 模型 | 授權 | 備註 |
|---|---|---|---|
| 關鍵畫面 | FLUX.1 [schnell] | Apache 2.0 | 可商用 |
| 圖轉影片（8GB VRAM 第一版） | LTX-Video 2B 0.9.8 distilled（Lightricks） | LTX-Video Open Weights License | 6.3GB，RTX 4060 Ti 8GB 跑得動；支援首幀＋尾幀條件，可直接生成可循環片段。畫質較 LTX-2 低，先用它把整首跑通 |
| 圖轉影片（升級版） | LTX-2.3 / 2.5（Lightricks） | LTX-2 Community License | 22B，bf16 權重 43GB 以上，8GB VRAM 機器放不下；留給 Mac（MLX）或雲端 GPU。年營收未滿 1,000 萬美元的個人／組織可免費商用。以**樂團名義**使用；若改以公司名義或公司資源製作，營收門檻會以公司整體計算，需改用備案 |
| 圖轉影片（備案） | Wan 2.2 | Apache 2.0 | 畫質較好，但在 Mac 上極慢，需租雲端 GPU |

## 版權注意

- 本 repo **不提交歌詞**：`songs/*/lyrics.txt` 已列入 `.gitignore`，只存在本機。
- 投影畫面為原創生成內容，不使用原曲 MV、劇集或樂團官方素材。

## 硬體需求

兩台開發機，生成管線要能在兩邊跑：

| 機器 | 生成後端 | 備註 |
|---|---|---|
| Apple M4、24GB 統一記憶體 | MLX | 可跑 LTX-2 的 MLX 版本（約需 15–16GB 可用記憶體），生成時請關閉其他大型程式 |
| Windows 11、RTX 4060 Ti 8GB VRAM | CUDA | 8GB VRAM 跑 LTX-2 需要 FP8／量化版本與 CPU offload，待實測 |

- 硬碟：模型檔約 20–40GB，建議預留 **60GB 以上**
- ffmpeg：Mac `brew install ffmpeg`；Windows `winget install Gyan.FFmpeg`；或不裝，直接用 `imageio-ffmpeg` 自帶的

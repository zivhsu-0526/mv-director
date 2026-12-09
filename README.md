# mv-director

為 cover 樂團的現場演出，用**開源 AI 模型在本機**生成投影動畫的工具。

給它一份 MV 腳本，它會自動產出：

- **整支影片** `film.mp4`：4:3、無聲、照腳本的秒數接好，可以直接投影。
- **每段一個無縫 loop**：搭配內建的網頁播放器，現場依樂團的節奏手動切段。

畫面全部是原創生成，不上字幕、不放歌詞。

## 兩種系統能做的事

| 步驟 | Windows（NVIDIA 顯卡） | Mac（Apple Silicon） |
|---|---|---|
| ⓪ 腳本 → 分鏡 | ✓ | ✓ |
| ② 關鍵畫面（FLUX.1 schnell） | ✓ 8GB VRAM 即可 | ✓ 需要 24GB 以上記憶體，較慢 |
| ③ 圖 → 動畫（LTX-Video） | ✓ | ✗ 目前只支援 CUDA |
| ④ loop、⑤ 整支影片 | ✓ | ✓ |
| 現場播放器 | ✓ | ✓ |

**完整的一鍵流程只能在 Windows（或有 NVIDIA 顯卡的 Linux）上跑。** Mac 適合寫腳本、改分鏡、調秒數重組影片，以及演出當天播放；動畫片段要先在 Windows 上生成，再把歌曲資料夾複製過去（見[把素材帶到另一台機器](#把素材帶到另一台機器)）。

## 安裝

兩種系統都需要：

- [uv](https://docs.astral.sh/uv/)（管理 Python 與依賴，不必另外裝 Python）
- Hugging Face 帳號和 token（要生成關鍵畫面的機器才需要，取得方式見下一節）

選用：

- [Claude Code](https://claude.com/claude-code)，並且已登入。有它就能從 MV 腳本自動寫分鏡、自動挑圖和檢查動畫；沒有也能用，但分鏡要自己寫（見[選一種做法](#選一種做法)）。

ffmpeg 不用另外安裝，依賴裡已經自帶。

### 取得 Hugging Face token

[Hugging Face](https://huggingface.co) 是放 AI 模型的網站，類似模型版的 GitHub。這個工具用的模型都從那裡下載，免費。其中畫關鍵畫面的 FLUX.1 schnell 要登入並同意使用條款才能下載，所以需要一組 token（存取權杖，作用像密碼）讓程式代表你的帳號去下載。

只需要做一次：

1. 到 <https://huggingface.co/join> 註冊帳號，並到信箱點確認信。
2. 登入後打開 [FLUX.1 schnell 的模型頁](https://huggingface.co/black-forest-labs/FLUX.1-schnell)，頁面上方會有一個要求同意條款的區塊，按下同意（Agree and access repository）。沒做這一步，下載時會出現 403 或 gated repo 的錯誤。
3. 打開 <https://huggingface.co/settings/tokens>（右上角頭像 → Access Tokens），按 **Create new token**。
4. Token type 選 **Read**，名稱隨意（例如 `mv-director`），按建立。
5. 畫面會顯示一串 `hf_` 開頭的文字，這就是 token。**它只顯示這一次**，先複製起來。
6. 在安裝步驟執行 `uv run hf auth login` 時把它貼上、按 Enter。貼上時畫面不會顯示任何字，這是正常的。接著若問要不要存成 git credential，回答 `n` 即可。

token 等同你的帳號密碼，不要貼給別人，也不要寫進任何會提交的檔案。外流的話回到同一個頁面把它刪掉，再建一組新的。

### Windows

需要 NVIDIA 顯卡（8GB VRAM 以上）和新版驅動程式。在 PowerShell 執行：

```powershell
winget install astral-sh.uv
git clone <這個 repo 的網址>
cd mv-director
uv sync --all-groups --extra gen     # 安裝依賴，含 CUDA 版 torch
uv run hf auth login                 # 貼上 Hugging Face 的 token（取得方式見上一節）
uv run pytest                        # 確認安裝正常
```

- 模型權重約 30GB，預設下載到 repo 裡的 `models/`。想放到別的磁碟，先設定環境變數：`$env:MVD_MODELS = "E:\mvd-models"`。
- 8GB VRAM 的機器，生成時請關掉瀏覽器、遊戲等會吃顯示記憶體的程式。VRAM 不夠時不會報錯，但速度會慢 5～40 倍。

### Mac

需要 Apple Silicon。在終端機執行：

```bash
brew install uv
git clone <這個 repo 的網址>
cd mv-director
uv sync --all-groups                 # 只組片和播放的話，裝到這裡就夠
uv run pytest                        # 確認安裝正常
```

要在 Mac 上生成關鍵畫面，再多做這兩步（需要 24GB 以上記憶體，生成時請關掉其他大型程式）：

```bash
uv sync --all-groups --extra gen
uv run hf auth login
```

## 做一支新的 MV

### 選一種做法

| | 做法 A：用 Claude Code | 做法 B：不用 Claude Code |
|---|---|---|
| 你要準備的 | 一份中文的 MV 腳本（`.md`） | 自己寫好分鏡：`song.yaml` 和 `storyboard.yaml`（提示詞要用英文） |
| 範例 | [`songs/sample/sample.md`](songs/sample/sample.md) | [`songs/sample/song.yaml`](songs/sample/song.yaml)、[`songs/sample/storyboard.yaml`](songs/sample/storyboard.yaml) |
| 挑圖 | 自動挑，並淘汰露臉、比例不自然的圖 | 每段用第一張候選，或自己用 `mvd pick` 挑 |
| 檢查動畫有沒有露臉 | 自動檢查，不合格會重生 | 自己看片 |
| 資料會傳到哪裡 | 腳本、候選圖和動畫抽格會送到 Anthropic | 全部留在本機 |
| 指令 | `uv run mvd auto mysong` | `uv run mvd auto mysong --no-claude` |

兩種做法的出圖、動畫和組片都在本機完成，差別只在分鏡由誰寫、成品由誰檢查。沒有安裝 Claude Code 時，`mvd auto` 會自動改走做法 B。

下面的三個範例檔是同一支 MV：`sample.md` 是輸入的腳本，兩個 yaml 是它拆出來的分鏡。想知道腳本會被拆成什麼樣子，可以對照著看。

### 做法 A：1. 準備腳本

建一個資料夾 `songs/<歌曲名字>/`，例如 `songs/mysong/`。把 MV 腳本（`.md`）放進去。

**不知道腳本要寫什麼，就從範例開始：** [`songs/sample/sample.md`](songs/sample/sample.md) 。把它複製到你的歌曲資料夾，再依自己的歌改寫內容：

```bash
cp songs/sample/sample.md songs/mysong/mysong.md        # Mac
copy songs\sample\sample.md songs\mysong\mysong.md      # Windows
```

腳本沒有固定格式，用中文自由書寫即可，程式會交給 Claude Code 讀懂後拆成分鏡。範例裡有這幾個部分，照著準備就夠：

| 部分 | 內容 | 必要嗎 |
|---|---|---|
| 這首歌在說什麼 | 你對歌詞的解讀、想傳達的情緒 | 建議有 |
| 核心隱喻 | 整支 MV 用什麼場景或意象貫穿（範例是一座玻璃溫室） | 建議有 |
| **分幕腳本** | 每一幕的時間範圍（例如 0:00–0:50）和畫面上發生什麼事 | **必要** |
| 舞台投影與下一步 | 投影時的注意事項：色調、亮度、構圖要避開的位置 | 可省略 |

寫的時候注意：

- 每一幕標上時間範圍，全部加起來就是影片總長。
- 畫面盡量寫看得見的東西（場景、物件、天氣、光線），少寫抽象的心情。
- 人物會被自動改寫成背影、局部特寫或用物件暗示，不會出現臉（見[畫面規則](#畫面規則)）。
- 有歌詞的話可以另外放一份 `lyrics.txt`。

> `songs/` 底下除了範例 `songs/sample/` 之外都不會進 git，你的腳本、歌詞和生成的素材只留在本機。

### 做法 A：2. 一鍵執行（Windows）

```powershell
uv run mvd auto mysong
```

它會依序做完下面的事，中途不需要操作：

| 步驟 | 做什麼 | 輸出（在 `songs/mysong/` 裡） |
|---|---|---|
| ⓪ 分鏡 | Claude Code 把腳本拆成 18～26 段，寫出每段的秒數、轉場和英文提示詞 | `song.yaml`、`storyboard.yaml` |
| ② 關鍵畫面 | 每段生成 4 張候選圖 | `keyframes/` |
| ② 挑圖 | Claude Code 每段挑一張；露臉、人物比例不自然、有文字的會被淘汰 | 寫回 `storyboard.yaml` |
| ③ 動畫 | 挑中的圖變成 6 秒動畫 | `clips/` |
| ③ 查動畫 | 檢查有沒有露臉、轉身、變形；不合格的自動重生，重生 2 次仍不合格就改成圖片慢推 | `clips/_review.json` |
| ④ loop | 現場播放器用的無縫循環 | `loops/` |
| ⑤ 整支影片 | 各段放慢到分鏡的秒數、接成一支 | `film.mp4` |

以 RTX 4060 Ti 8GB 實測，26 段、5 分鐘的歌大約 50 分鐘跑完。第一次執行還要下載模型，會更久。

- **看進度**：執行中會印出 `── 進度 67%｜片段 15/27｜估計還要 20 分鐘 ──`。也可以另開一個視窗執行 `uv run mvd progress mysong --watch`。
- **中斷了**：重跑同一個指令，它會從斷掉的地方接著做，不會重做已完成的部分。
- **紀錄**：所有訊息會同時寫進 `songs/mysong/build.log`。

常用選項：

| 選項 | 用途 |
|---|---|
| `--count 1` | 每段只出 1 張候選圖，最快 |
| `--no-review` | 跳過自動挑圖和檢查動畫（分鏡仍由 Claude Code 寫） |
| `--no-claude` | 完全不使用 Claude Code（做法 B） |
| `--script 檔名.md` | 資料夾裡有多個 `.md` 時指定用哪一個 |
| `--redo-storyboard` | 腳本大改後整個重來（見下方） |

### 做法 B：自己寫分鏡

1. 建一個資料夾 `songs/<歌曲名字>/`，例如 `songs/mysong/`，把兩個範例檔複製進去：

   ```bash
   cp songs/sample/song.yaml songs/sample/storyboard.yaml songs/mysong/          # Mac
   copy songs\sample\song.yaml songs\mysong\ ; copy songs\sample\storyboard.yaml songs\mysong\    # Windows（PowerShell）
   ```

2. 改 `song.yaml`：
   - `id` 改成資料夾的名稱（`mysong`），`title`、`artist` 改成你的歌。
   - `sections` 是段落時間表：每段一行，寫 `id`、名稱、`seconds`（秒數）和 `transition`（接到下一段用溶接 `dissolve` 或硬切 `cut`）。所有 `seconds` 加起來就是影片總長。

3. 改 `storyboard.yaml`：`song.yaml` 的每個段落在這裡都要有一筆同樣 `id` 的設定，最重要的是兩個**英文**提示詞：
   - `image_prompt`：這一段的畫面長什麼樣子。寫看得見的東西：場景、物件、光線、鏡位。
   - `motion_prompt`：畫面怎麼動。動作越少越穩，例如 `Locked-off camera, snow falls slowly`。
   - 其他欄位（循環方式、seed 等）照範例填即可，兩個檔案開頭都有每個欄位的說明。

4. 檢查格式，然後執行：

   ```bash
   uv run mvd validate mysong
   uv run mvd auto mysong --no-claude
   ```

寫提示詞的建議：

- 一段只寫一個畫面，20～60 個英文字。太長的部分會被模型截掉。
- 要真實就不要放人。一定要放時只寫背影（`seen from directly behind, face not visible`）或沒有頭的局部特寫，並把該段的 `seamless` 設成 `true`，動畫才不會轉頭。
- 不會寫英文提示詞的話，可以把中文的畫面描述貼給任何一個 AI 聊天工具，請它翻成圖片生成用的英文提示詞。
- 這個做法沒有自動檢查，跑完請自己看一遍 `film.mp4`，不滿意的段落照[看完想修改](#看完想修改)處理。

### 看成品

- 整支影片：`songs/mysong/film.mp4`
- 現場播放器：`uv run mvd play`，會開啟瀏覽器。

播放器按鍵：`空白鍵`／`→` 下一段、`←` 上一段、`1`–`9` 跳段、`N`／`P` 下一首／上一首、`B` 黑畫面、`F` 全螢幕、`H` 顯示資訊。

## 看完想修改

| 想改什麼 | 怎麼做 | 花多久 |
|---|---|---|
| **只改每段的時間** | 改 `song.yaml` 裡各段的 `seconds`，然後 `uv run mvd film mysong` | 1～4 分鐘 |
| **刪掉某幾段** | 在 `song.yaml` 和 `storyboard.yaml` 都刪掉那一段，調整其他段的 `seconds` 補回總長，然後 `uv run mvd auto mysong` | 約 4 分鐘 |
| **某一段換一張候選圖** | `uv run mvd pick mysong <段落 id> <seed>`，刪掉 `clips/<段落 id>.mp4`，再 `uv run mvd auto mysong` | 每段約 2 分鐘 |
| **某一段改畫面內容** | 改 `storyboard.yaml` 那一段的 `image_prompt`／`motion_prompt`，刪掉 `keyframes/<段落 id>/` 和 `clips/<段落 id>.mp4`，再 `uv run mvd auto mysong` | 每段約 3 分鐘 |
| **腳本大改，整個重來** | `uv run mvd auto mysong --redo-storyboard` | 和第一次一樣 |

時間怎麼算：

- 影片總長 = `song.yaml` 裡所有段落 `seconds` 的總和。
- 某一段的開始時間 = 它前面所有段落 `seconds` 的總和。例如要某段在 1:10 出現，前面各段加起來就要是 70 秒。
- 每段的動畫素材是 6 秒，會放慢到 `seconds` 的長度。超過 18 秒左右（放慢 3 倍）動作會明顯變慢。

注意：

- 分鏡建立之後，腳本 `.md` 就不會再被讀取。只改腳本不會有任何效果，除非加 `--redo-storyboard`。
- `--redo-storyboard` 會重寫整份分鏡、重出所有圖和動畫，手動改過的分鏡也會被取代。舊的分鏡和素材會移到 `songs/mysong/_old/<時間>/`，不會刪除。

## 畫面規則

為了看起來真實，分鏡預設**不放人**，用場景、物件、天氣和光線說故事；兩個人的關係用成對的物件暗示。真的需要人物時只用單人遠景背影、沒有頭的局部特寫，或大遠景裡的小人影。任何露臉（含側臉）都會被自動審查判為不合格。

要調整規則，改這兩處：`director/auto.py` 的 `AGENT_PROMPT`（寫分鏡時遵守的規則）和 `director/review.py` 的 `RULES`（審查標準）。

## 把素材帶到另一台機器

`songs/` 不在 git 裡，換機器要自己複製：

1. 兩台機器都 clone 這個 repo 並完成安裝。
2. 把整個 `songs/<歌曲名字>/` 資料夾複製到另一台的 `songs/` 底下（隨身碟、雲端硬碟都可以）。只為了播放的話，帶 `song.yaml`、`storyboard.yaml` 和 `loops/` 就夠；要重組影片還需要 `clips/`。
3. 在另一台執行 `uv run mvd play`（播放），或改完 `seconds` 後執行 `uv run mvd film <歌曲名字>`（重組影片）。

## 單步指令

一鍵流程的每一步都可以單獨執行。`keyframe`、`animate`、`loop`、`fake`、`film` 都支援 `--section <段落 id>`（可重複）只處理部分段落，以及 `--force` 覆蓋已存在的輸出。

```bash
uv run mvd status                        # 每首歌各段的素材狀態
uv run mvd validate mysong               # 檢查 song.yaml / storyboard.yaml 格式
uv run mvd keyframe mysong               # ② 每段 4 張候選圖
uv run mvd pick mysong s03 1209          # ② 指定用 seed 1209 那張
uv run mvd animate mysong -s s03 --force # ③ 重做某一段的動畫（僅 Windows）
uv run mvd animate mysong -s s03 --seamless --force   # 首尾鎖定同一張圖，畫面較穩、可循環
uv run mvd loop mysong                   # ④ 動畫 → 無縫 loop
uv run mvd film mysong                   # ⑤ 接成整支影片；--repeat 改成不放慢、用 loop 重複播放
uv run mvd play                          # 現場播放器
uv run mvd fake mysong                   # 沒有模型時產生假片段，用來測試流程
```

## 常見問題

- **跑到一半很慢**：通常是顯示記憶體不夠。關掉其他吃 GPU 的程式；在 `song.yaml` 把 `gen_size` 和 `animate_size` 維持在 `[768, 576]`。
- **剛開始的第一張圖、第一段動畫特別久（2～3 分鐘）**：正常現象，之後每張圖約 7 秒、每段動畫約 1 分鐘。
- **Mac 上 `mvd auto` 停在動畫那一步**：動畫生成目前需要 CUDA，請在 Windows 上跑完再把資料夾複製過來。
- **出現「找不到 Claude Code」**：程式會自動改走做法 B。想用做法 A，確認 Claude Code 已安裝並登入，或用環境變數 `MVD_CLAUDE` 指定執行檔路徑。
- **想用自己的 ffmpeg**：設定環境變數 `MVD_FFMPEG`（以及 `MVD_FFPROBE`）。

## 模型與授權

| 用途 | 模型 | 授權 |
|---|---|---|
| 關鍵畫面 | FLUX.1 [schnell] | Apache 2.0，可商用 |
| 圖轉動畫 | LTX-Video 2B 0.9.8 distilled（Lightricks） | LTX-Video Open Weights License |

權重只從官方來源下載，存在本機的 `models/`，不進 git。

## 版權注意

- `songs/` 已列入 `.gitignore`（只有範例 `songs/sample/` 的腳本和分鏡例外），歌詞、腳本和生成素材都不會被提交。
- 投影畫面為原創生成內容，不使用原曲 MV、劇集或樂團官方素材。

架構與資料格式的細節見 [docs/architecture.md](docs/architecture.md)。

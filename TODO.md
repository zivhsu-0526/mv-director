# TODO

## Phase 0 — 環境
- [ ] 清出硬碟空間（目標 60GB 以上可用），或準備外接 SSD 放模型
      （Windows 機 2026-12-08：D: 剩 96GB、C: 剩 37GB）
- [x] ffmpeg：改為 `imageio-ffmpeg` 自帶，系統有裝則優先用（Mac `brew install ffmpeg`、Windows `winget install Gyan.FFmpeg`）
- [x] 建立 Python 環境（uv + Python 3.11+），加入 `pyproject.toml`
- [ ] 實測 LTX-2 在 M4 / 24GB 上的 MLX 方案：`mlx-video`、`ltx-2-mlx`、LTX Desktop
      比較：記憶體用量、1024×768 / 6 秒片段的生成時間、image-to-video 品質
- [ ] 實測 LTX-2 在 Windows / RTX 4060 Ti 8GB 上的 CUDA 方案（ComfyUI 或 diffusers，FP8／GGUF 量化 + CPU offload）
- [ ] 實測 FLUX.1 [schnell] 在 Mac 上的執行方式（候選：mflux），確認 4:3 輸出
- [ ] 實測 FLUX.1 [schnell] 在 RTX 4060 Ti 8GB 上的執行方式（diffusers + FP8 或 GGUF）
- [ ] 確認所有權重的下載來源都是官方 Hugging Face / GitHub，格式為 `.safetensors`

## Phase 1 — 《廢廢》素材（需要樂團提供）
- [ ] 歌詞 → `songs/feifei/lyrics.txt`（不 commit）
- [ ] 風格說明（色調、寫實或插畫、想要的感覺、參考圖）
- [ ] cover 版段落結構與每段大約長度（前奏／主歌／副歌／間奏／尾奏）
- [ ] 投影機實際解析度與場地亮度

## Phase 2 — 骨架（不需要大模型，可先做）
- [x] `song.yaml` / `storyboard.yaml` 格式與驗證（`director/config.py`）
- [x] CLI 骨架（`mvd`），各子指令與 `--section`、`--force` 參數
- [x] `loop.py`：crossfade / pingpong loop、放大到 1440×1080、H.264 輸出
- [x] `player/index.html`：讀 setlist、循環播放、鍵盤切段、預先載入、黑畫面鍵
- [x] 用假素材（`mvd fake`）跑通 ④，產出 9 段 loop 與 setlist.json
- [ ] 在瀏覽器實際操作播放器（`mvd play`）確認切段、淡化、預先載入正常
- [ ] 在投影機上測試
- [ ] 《廢廢》`song.yaml` 目前是佔位段落結構，等 Phase 1 拿到 cover 版段落後修正

## Phase 3 — 生成管線
- [ ] ① 依《廢廢》歌詞與風格產生 `storyboard.yaml`，人工修改定稿
  - [x] 2026-12-08 依歌曲主題寫出草稿 v0.1（9 段、英文 prompt、每段 loop 模式）
  - [ ] 拿到 `lyrics.txt` 後逐段校正意象；段落結構改成 cover 版實際結構
  - [ ] 風格提案給樂團看，確認色調與「不出現臉」的策略
- [ ] ② `keyframe.py`：每段 4–8 張候選，挑選流程（寫回 `selected_keyframe`）
  - [x] 2026-12-08 實作：diffusers + bitsandbytes NF4（CUDA）／bf16（MPS），`mvd keyframe`、`mvd pick`、縮圖總表
  - [x] Windows 機裝好 torch 2.11 cu128、diffusers 0.43、bitsandbytes 0.50，CUDA 可用
  - [x] FLUX.1 schnell 的 HF repo 已改成 gated：同意條款、`hf auth login`，權重 32GB 在 `models/hf/hub/`
  - [x] 實測 RTX 4060 Ti 8GB：NF4 + CPU offload + VAE tiling 可行。從量化檔載入 100s，
        暖機第一張 139s，之後 1024×768 每張約 14s，VRAM 峰值 6.7GB。
        踩到的坑：Windows 用 mmap 讀 10GB 分片會撞「分頁檔太小」(1455)，要 `disable_mmap=True`。
  - [ ] 全部 9 段各 4 張，人工挑選（`mvd pick`）
- [ ] ③ `animate.py`：image-to-video，記錄 seed 與參數以便重現
  - [x] 2026-12-08 第一版：LTX-Video 2B 0.9.8 distilled（官方 repo，6.3GB），重用 FLUX 的 NF4 T5
  - [x] 實測 RTX 4060 Ti 8GB：1024×768×145 幀可跑但 700s／段且 VRAM 7.6GB 貼上限；
        改 768×576（`output.animate_size`）約 215s／段、VRAM 6.85GB，再由 ④ 放大到 1440×1080。
        踩到的坑：repo 的 scheduler 設定 `shift_terminal=0.1` 會把 distilled 時間表拉歪 → 整段雜訊，要設 None；
        `use_dynamic_shifting` 也要關。單檔載入要 `disable_mmap=True`，否則 Windows 分頁檔暴漲（曾把 C: 吃到剩 6GB）。
  - [x] 2026-12-08 全自動第一版（九段各用第一張候選）跑完：九段 768×576 共約 31 分鐘（87–404s／段，VRAM 6.86GB），
        loop 放大到 1440×1080，setlist 已更新
  - [ ] 在播放器看整首第一版，逐段決定要重挑關鍵畫面（`mvd pick`）還是改 prompt 重生
  - [ ] 試 LTX 0.9.8 spatial upscaler（0.5GB）取代 lanczos 放大，比較清晰度
  - [ ] LTX-2.3 / 2.5（22B）在 Mac MLX 或雲端 GPU 的升級路徑
- [ ] 首尾幀條件（`seamless`）已接上 `LTXConditionPipeline`，待實測：頭尾同幀的片段會不會中間停滯
- [ ] 建議把 Windows 分頁檔移到 D:（C: 只剩 20 多 GB，生成時分頁檔會長到 30GB）
- [ ] `mvd build feifei`：從頭跑完整首，已存在的輸出自動略過

## Phase 4 — 彩排與演出
- [ ] 在實際投影機上檢查亮度、對比、色偏，回頭調整 prompt 或做後製調色
- [ ] 跟樂團彩排一次，確認切段時機與操作方式（誰負責按）
- [ ] 檢查畫面沒有快速閃爍
- [ ] 備案：所有 loop 檔複製到 USB，並準備一份可直接播放的清單

## 之後（可選）
- [ ] 本地 LLM 自動產生分鏡（MLX / Ollama）
- [ ] 即時音訊反應層：疊在 loop 上的粒子或光效，跟著現場音量或鼓點動
- [ ] MIDI 踏板或遙控器切段
- [ ] 更多歌曲：每首一個 `songs/<id>/`

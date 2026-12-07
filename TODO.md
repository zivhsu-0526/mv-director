# TODO

## Phase 0 — 環境
- [ ] 清出硬碟空間（目標 60GB 以上可用），或準備外接 SSD 放模型
- [ ] `brew install ffmpeg`
- [ ] 建立 Python 環境（uv + Python 3.11+），加入 `pyproject.toml`
- [ ] 實測 LTX-2 在 M4 / 24GB 上的 MLX 方案：`mlx-video`、`ltx-2-mlx`、LTX Desktop
      比較：記憶體用量、1024×768 / 6 秒片段的生成時間、image-to-video 品質
- [ ] 實測 FLUX.1 [schnell] 在 Mac 上的執行方式（候選：mflux），確認 4:3 輸出
- [ ] 確認所有權重的下載來源都是官方 Hugging Face / GitHub，格式為 `.safetensors`

## Phase 1 — 《廢廢》素材（需要樂團提供）
- [ ] 歌詞 → `songs/feifei/lyrics.txt`（不 commit）
- [ ] 風格說明（色調、寫實或插畫、想要的感覺、參考圖）
- [ ] cover 版段落結構與每段大約長度（前奏／主歌／副歌／間奏／尾奏）
- [ ] 投影機實際解析度與場地亮度

## Phase 2 — 骨架（不需要大模型，可先做）
- [ ] `song.yaml` / `storyboard.yaml` 格式與驗證（`director/config.py`）
- [ ] CLI 骨架（`mvd`），各子指令與 `--section`、`--force` 參數
- [ ] `loop.py`：crossfade / pingpong loop、放大到 1440×1080、H.264 輸出
- [ ] `player/index.html`：讀 setlist、循環播放、鍵盤切段、預先載入、黑畫面鍵
- [ ] 用假素材（純色或測試影片）跑通 ④⑤，在投影機上測試

## Phase 3 — 生成管線
- [ ] ① 依《廢廢》歌詞與風格產生 `storyboard.yaml`，人工修改定稿
- [ ] ② `keyframe.py`：每段 4–8 張候選，挑選流程（寫回 `selected_keyframe`）
- [ ] ③ `animate.py`：LTX-2 i2v，記錄 seed 與參數以便重現
- [ ] 研究 LTX 首尾幀條件，直接生成可循環的片段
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

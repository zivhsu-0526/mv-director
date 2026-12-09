"""② 關鍵畫面：FLUX.1 [schnell] 為每段生成多張候選圖。

- 權重只從官方 Hugging Face repo `black-forest-labs/FLUX.1-schnell`（Apache 2.0）下載，
  快取放在 <repo>/models/hf（可用 HF_HOME 或 MVD_MODELS 改）。
- CUDA（例如 RTX 4060 Ti 8GB）：transformer 與 T5 用 bitsandbytes NF4 4-bit 量化 + CPU offload。
  第一次載入會把量化後的權重另存到 models/flux-schnell-nf4/，之後載入快很多。
- Apple Silicon：走 MPS、bf16 全精度（需要 24GB 以上統一記憶體；更省的 mflux 方案見 TODO）。
- 輸出：songs/<歌曲名字>/keyframes/<section>/<seed>.png ＋ 同名 .json（prompt、參數），
  以及 _contact.jpg 縮圖總表方便挑選。挑好後用 `mvd pick` 寫回 storyboard.yaml。
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path

from .config import ConfigError, Song, Storyboard, repo_root

MODEL_ID = "black-forest-labs/FLUX.1-schnell"
STEPS = 4                 # schnell 設計為 1–4 步
GUIDANCE = 0.0            # schnell 不用 CFG，也沒有 negative prompt
MAX_SEQ_LEN = 256
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


class NotImplementedStage(NotImplementedError):
    pass


def models_dir(root: Path | None = None) -> Path:
    if env := os.environ.get("MVD_MODELS"):
        return Path(env)
    return repo_root(root) / "models"


def _setup_env(root: Path | None = None) -> None:
    # 只改權重快取位置（HF_HUB_CACHE），不動 HF_HOME，這樣 `hf auth login` 存在預設位置的 token 仍然找得到
    os.environ.setdefault("HF_HUB_CACHE", str(models_dir(root) / "hf" / "hub"))
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def build_prompt(storyboard: Storyboard, image_prompt: str) -> str:
    parts = [p.strip() for p in (storyboard.visual_style, image_prompt) if p and p.strip()]
    return ", ".join(parts)


# --------------------------------------------------------------------------- #
# pipeline
# --------------------------------------------------------------------------- #

class Flux:
    """延遲載入的 FLUX.1 [schnell] pipeline。"""

    def __init__(self, root: Path | None = None, log=print):
        self.root = root
        self.log = log
        self.pipe = None
        self.device = None
        self._embeds = None   # (提示詞, prompt_embeds, pooled_prompt_embeds)

    def load(self):
        if self.pipe is not None:
            return self.pipe
        _setup_env(self.root)
        import torch
        from diffusers import FluxPipeline

        if torch.cuda.is_available():
            self.device = "cuda"
            self.pipe = self._load_cuda_nf4(torch, FluxPipeline)
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            self.device = "mps"
            self.log("載入 FLUX.1 [schnell]（MPS, bf16）…")
            self.pipe = FluxPipeline.from_pretrained(MODEL_ID, torch_dtype=torch.bfloat16).to("mps")
        else:
            raise ConfigError("找不到 CUDA 或 MPS 裝置；FLUX 在 CPU 上不可行。")
        self.pipe.set_progress_bar_config(disable=True)
        return self.pipe

    def _load_cuda_nf4(self, torch, FluxPipeline):
        from diffusers import BitsAndBytesConfig as DiffBnb
        from diffusers import FluxTransformer2DModel
        from transformers import BitsAndBytesConfig as TfBnb
        from transformers import T5EncoderModel

        free, total = torch.cuda.mem_get_info()
        self.log(f"CUDA：{torch.cuda.get_device_name(0)}，VRAM {total / 2**30:.1f}GB（可用 {free / 2**30:.1f}GB）")

        local = models_dir(self.root) / "flux-schnell-nf4"
        t0 = time.time()
        # transformer 用 NF4 + double quant：一般 NF4 每 64 個權重存一個 float32 的縮放值，12B 參數就是 0.7GB；
        # double quant 把它再壓成 8-bit，顯存少約 0.5GB。8GB 的卡扣掉桌面佔用後只剩 7GB 左右，
        # 差這 0.5GB 就會溢到系統記憶體，每步從 1 秒變成 5～40 秒。舊的 transformer/（沒有 double quant）不再使用。
        tf_dir, t5_dir = local / "transformer-dq", local / "text_encoder_2"
        if tf_dir.is_dir():
            self.log(f"載入已量化的 transformer {tf_dir} …")
            transformer = FluxTransformer2DModel.from_pretrained(tf_dir, torch_dtype=torch.bfloat16)
        else:
            self.log(f"第一次載入：從 {MODEL_ID} 讀 bf16 權重並量化成 NF4（需要幾分鐘）…")
            # disable_mmap：Windows 會把 mmap 的整個檔案算進 commit 額度，10GB 的分片會撞到
            # 「分頁檔太小」(os error 1455)；直接讀進 RAM 比較穩。
            transformer = FluxTransformer2DModel.from_pretrained(
                MODEL_ID, subfolder="transformer", torch_dtype=torch.bfloat16, disable_mmap=True,
                quantization_config=DiffBnb(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                            bnb_4bit_compute_dtype=torch.bfloat16),
            )
            self._save_quantized(transformer, tf_dir)
        if t5_dir.is_dir():
            text_encoder_2 = T5EncoderModel.from_pretrained(t5_dir, torch_dtype=torch.bfloat16)
        else:
            text_encoder_2 = T5EncoderModel.from_pretrained(
                MODEL_ID, subfolder="text_encoder_2", torch_dtype=torch.bfloat16,
                quantization_config=TfBnb(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16),
            )
            self._save_quantized(text_encoder_2, t5_dir)

        pipe = FluxPipeline.from_pretrained(
            MODEL_ID, transformer=transformer, text_encoder_2=text_encoder_2, torch_dtype=torch.bfloat16,
        )
        pipe.enable_model_cpu_offload()
        # VAE 解碼 1024×768 一次做會多吃 2–3GB，分塊做避免超過 8GB（超過後 Windows 驅動會換到系統記憶體，慢十倍以上）
        pipe.vae.enable_slicing()
        pipe.vae.enable_tiling()
        self.log(f"pipeline 就緒（{time.time() - t0:.0f}s）")
        return pipe

    def _save_quantized(self, model, dst: Path) -> None:
        try:
            model.save_pretrained(dst)
            self.log(f"量化權重已存到 {dst}，下次載入會快很多")
        except Exception as e:  # noqa: BLE001
            self.log(f"（無法儲存量化權重，下次會重新量化：{e}）")

    def generate(self, prompt: str, size: tuple[int, int], seed: int, clip_prompt: str | None = None):
        """clip_prompt：給 CLIP（上限 77 token）的短版；完整 prompt 給 T5（256 token）。"""
        import torch

        pipe = self.load()
        w, h = size
        gen = torch.Generator("cpu").manual_seed(seed)
        # 同一段的幾張候選用同一組提示詞：文字編碼只做一次，不必每張都把 T5（3.8GB）搬上顯卡再搬走
        key = (clip_prompt or prompt, prompt)
        if self._embeds is None or self._embeds[0] != key:
            with torch.no_grad():
                pe, ppe, _ = pipe.encode_prompt(prompt=key[0], prompt_2=key[1], max_sequence_length=MAX_SEQ_LEN,
                                                device=pipe._execution_device)
            self._embeds = (key, pe, ppe)
        _, pe, ppe = self._embeds
        if self.device == "cuda":
            torch.cuda.reset_peak_memory_stats()
        out = pipe(
            prompt_embeds=pe, pooled_prompt_embeds=ppe, width=w, height=h,
            num_inference_steps=STEPS, guidance_scale=GUIDANCE, generator=gen,
        )
        if self.device == "cuda":
            self.log(f"    VRAM 峰值 {torch.cuda.max_memory_allocated() / 2**30:.2f}GB（保留 {torch.cuda.max_memory_reserved() / 2**30:.2f}GB）")
        return out.images[0]


# --------------------------------------------------------------------------- #
# 每段候選
# --------------------------------------------------------------------------- #

def existing_candidates(section_dir: Path) -> list[Path]:
    """候選圖，依產生順序（檔案修改時間）排序；第一張就是自動版會用的那張。"""
    if not section_dir.is_dir():
        return []
    imgs = [p for p in section_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("_")]
    return sorted(imgs, key=lambda p: (p.stat().st_mtime, p.name))


def effective_keyframe(song: Song, plan) -> tuple[Path | None, bool]:
    """該段實際要用的關鍵畫面：(路徑, 是否人工挑選)。

    原則：每階段先自動出一版、人再決定改不改。所以 selected_keyframe 空的時候
    回傳第一張候選（picked=False）；人用 `mvd pick` 之後才是 picked=True。
    """
    if plan.selected_keyframe:
        p = song.keyframes_dir / plan.selected_keyframe
        if not p.is_file():
            raise ConfigError(f"{plan.id}: selected_keyframe 指向的檔案不存在：{p}")
        return p, True
    cands = existing_candidates(song.keyframes_dir / plan.id)
    return (cands[0], False) if cands else (None, False)


def keyframe_song(
    song: Song,
    storyboard: Storyboard,
    section_ids: list[str] | None = None,
    *,
    count: int = 4,
    force: bool = False,
    seed: int | None = None,
    flux: Flux | None = None,
    log=print,
) -> list[Path]:
    """每段產生到 `count` 張候選（--force 則再多生 count 張，永不刪除既有圖）。"""
    flux = flux or Flux(log=log)
    made: list[Path] = []
    rng = random.SystemRandom()
    for sec in song.select_sections(section_ids):
        plan = storyboard.plan(sec.id)
        sdir = song.keyframes_dir / sec.id
        have = existing_candidates(sdir)
        n_new = count if force else max(0, count - len(have))
        log(f"[{song.id}/{sec.id}] {sec.name}：已有 {len(have)} 張，產生 {n_new} 張")
        if n_new == 0:
            continue
        if not plan.image_prompt:
            log("  略過：storyboard 沒有 image_prompt")
            continue
        prompt = build_prompt(storyboard, plan.image_prompt)
        base = seed if seed is not None else (plan.seed if plan.seed is not None and not have else rng.randrange(2**31))
        sdir.mkdir(parents=True, exist_ok=True)
        for i in range(n_new):
            s = base + i
            dst = sdir / f"{s}.png"
            if dst.exists():
                continue
            t0 = time.time()
            img = flux.generate(prompt, song.output.gen_size, s, clip_prompt=plan.image_prompt)
            img.save(dst)
            dst.with_suffix(".json").write_text(json.dumps({
                "model": MODEL_ID, "seed": s, "steps": STEPS, "guidance": GUIDANCE,
                "size": list(song.output.gen_size), "prompt": prompt,
                "device": flux.device, "created": datetime.now().isoformat(timespec="seconds"),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"  {dst.name}  ({time.time() - t0:.1f}s)")
            made.append(dst)
        write_contact_sheet(sdir, log=log)
    return made


def write_contact_sheet(section_dir: Path, *, cols: int = 4, thumb: tuple[int, int] = (384, 288), log=print) -> Path | None:
    """把一段的所有候選排成縮圖總表 _contact.jpg，標上 seed，方便挑。"""
    from PIL import Image, ImageDraw

    imgs = existing_candidates(section_dir)
    if not imgs:
        return None
    tw, th = thumb
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 18)), (16, 16, 16))
    draw = ImageDraw.Draw(sheet)
    for i, p in enumerate(imgs):
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((tw, th))
            x, y = (i % cols) * tw, (i // cols) * (th + 18)
            sheet.paste(im, (x + (tw - im.width) // 2, y))
            draw.text((x + 4, y + th + 2), p.stem, fill=(220, 220, 220))
    out = section_dir / "_contact.jpg"
    sheet.save(out, quality=85)
    log(f"  總表 {out}")
    return out


# --------------------------------------------------------------------------- #
# 挑選：寫回 storyboard.yaml（保留註解，所以用文字替換而不是重新 dump）
# --------------------------------------------------------------------------- #

def pick_keyframe(song: Song, section_id: str, choice: str, *, log=print) -> str:
    """把 keyframes/<section>/<choice>.png 設為該段的 selected_keyframe。choice 可以是 seed 或檔名。"""
    song.section(section_id)
    sdir = song.keyframes_dir / section_id
    name = choice if Path(choice).suffix else f"{choice}.png"
    if not (sdir / name).is_file():
        cands = ", ".join(p.stem for p in existing_candidates(sdir)) or "（無）"
        raise ConfigError(f"找不到 {sdir / name}；候選：{cands}")
    value = f"{section_id}/{name}"

    path = song.storyboard_path
    if not path.is_file():
        raise ConfigError(f"找不到 {path}")
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    id_re = re.compile(r"^(\s*)-\s*id:\s*(\S+)\s*$")
    start = end = None
    for i, line in enumerate(lines):
        m = id_re.match(line)
        if m and start is None and m.group(2).strip("\"'") == section_id:
            start = i
        elif m and start is not None:
            end = i
            break
    if start is None:
        raise ConfigError(f"{path}: 找不到段落 '{section_id}'")
    end = end if end is not None else len(lines)

    key_re = re.compile(r"^(\s*)selected_keyframe:\s*.*$")
    for i in range(start + 1, end):
        m = key_re.match(lines[i])
        if m:
            lines[i] = f"{m.group(1)}selected_keyframe: {value}\n"
            break
    else:
        indent = re.match(r"^(\s*)", lines[start]).group(1) + "  "
        lines.insert(start + 1, f"{indent}selected_keyframe: {value}\n")
    path.write_text("".join(lines), encoding="utf-8")
    log(f"{section_id}: selected_keyframe = {value}")
    return value

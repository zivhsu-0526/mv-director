"""③ 動態化：關鍵畫面 → clip_seconds 長的片段（image-to-video）。

目前後端：LTX-Video 2B 0.9.8 distilled（Lightricks 官方 repo `Lightricks/LTX-Video`），
在 8GB VRAM 的機器上可行。LTX-2.3 / 2.5 是 22B，這台放不下，留給 Mac（MLX）或雲端 GPU。

- 文字編碼器 T5-XXL 與 FLUX 用的是同一個，直接重用 models/flux-schnell-nf4/text_encoder_2（NF4）。
- 用 LTXConditionPipeline：首幀 = 選定的關鍵畫面；`seamless` 時尾幀也用同一張，讓片段天然可循環。
- 輸出 songs/<歌曲名字>/clips/<section>.mp4（gen_size、fps 依 song.yaml）＋同名 .json 記錄 seed 與參數。
- 原則：selected_keyframe 空的段落用第一張候選（先自動出一版，人再決定改不改）。
"""

from __future__ import annotations

import json
import os
import random
import time
from datetime import datetime
from pathlib import Path

from .config import ConfigError, SectionPlan, Song, Storyboard, repo_root
from .ffmpeg import probe, write_video
from .keyframe import NotImplementedStage, effective_keyframe, models_dir  # noqa: F401  (NotImplementedStage 供 build 用)

LTXV_REPO = "Lightricks/LTX-Video"
LTXV_FILE = "ltxv-2b-0.9.8-distilled.safetensors"
STEPS = 8            # distilled：8 步、CFG=1
GUIDANCE = 1.0
MAX_SEQ_LEN = 128
NEGATIVE = "worst quality, inconsistent motion, blurry, jittery, distorted, text, watermark, flicker"


def num_frames_for(seconds: float, fps: int) -> int:
    """LTX 的幀數必須是 8k+1；取最接近 seconds*fps 的合法值。"""
    n = max(9, round(seconds * fps))
    return 8 * round((n - 1) / 8) + 1


def build_prompt(storyboard: Storyboard, plan: SectionPlan) -> str:
    parts = [p.strip() for p in (plan.image_prompt, plan.motion_prompt, storyboard.visual_style) if p and p.strip()]
    return ". ".join(parts)


class LTXV:
    """延遲載入的 LTX-Video 2B pipeline。"""

    def __init__(self, root: Path | None = None, log=print):
        self.root = root
        self.log = log
        self.pipe = None
        self.device = None

    def load(self):
        if self.pipe is not None:
            return self.pipe
        os.environ.setdefault("HF_HUB_CACHE", str(models_dir(self.root) / "hf" / "hub"))
        import torch
        from diffusers import (
            AutoencoderKLLTXVideo,
            FlowMatchEulerDiscreteScheduler,
            LTXConditionPipeline,
            LTXVideoTransformer3DModel,
        )
        from huggingface_hub import hf_hub_download
        from transformers import T5EncoderModel, T5TokenizerFast

        if not torch.cuda.is_available():
            raise ConfigError("目前的 animate 後端需要 CUDA（Mac 的 MLX 方案見 TODO）。")
        self.device = "cuda"
        t0 = time.time()
        ckpt = hf_hub_download(LTXV_REPO, LTXV_FILE)
        self.log(f"載入 LTX-Video 2B：{ckpt}")
        # disable_mmap：Windows 會把 mmap 的整個檔案算進 commit 額度，讓分頁檔暴漲（見 keyframe.py）
        transformer = LTXVideoTransformer3DModel.from_single_file(ckpt, torch_dtype=torch.bfloat16, disable_mmap=True)
        vae = AutoencoderKLLTXVideo.from_single_file(ckpt, torch_dtype=torch.bfloat16, disable_mmap=True)

        t5_dir = models_dir(self.root) / "flux-schnell-nf4" / "text_encoder_2"
        if t5_dir.is_dir():
            self.log(f"重用 FLUX 的 NF4 T5-XXL：{t5_dir}")
            text_encoder = T5EncoderModel.from_pretrained(t5_dir, torch_dtype=torch.bfloat16)
        else:
            from transformers import BitsAndBytesConfig

            self.log("第一次載入 T5-XXL 並量化成 NF4（約 19GB 下載）…")
            text_encoder = T5EncoderModel.from_pretrained(
                LTXV_REPO, subfolder="text_encoder", torch_dtype=torch.bfloat16,
                quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16),
            )
        tokenizer = T5TokenizerFast.from_pretrained(LTXV_REPO, subfolder="tokenizer")
        # LTXConditionPipeline 自己算 linear-quadratic timesteps（8 步時剛好等於 distilled 的官方時間表
        # [1.0, 0.9937, 0.9875, 0.9812, 0.975, 0.909, 0.725, 0.42]）再交給 scheduler。
        # repo 的 scheduler 設定開著 use_dynamic_shifting（會要求 mu 而報錯）與 shift_terminal=0.1
        # （會把時間表拉成 […, 0.1]，跟模型拿到的 timestep 對不上 → 整段雜訊），兩個都要關掉。
        scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(
            LTXV_REPO, subfolder="scheduler", use_dynamic_shifting=False, shift_terminal=None,
        )

        pipe = LTXConditionPipeline(
            scheduler=scheduler, vae=vae, text_encoder=text_encoder, tokenizer=tokenizer, transformer=transformer,
        )
        pipe.enable_model_cpu_offload()
        pipe.vae.enable_tiling()
        # 首幀要先過 VAE 編碼，而 offload 只會在「下一個模型」上場時把「前一個」搬走（T5 → transformer → VAE），
        # 所以 VAE（2.3GB）會留在顯卡上陪 transformer 跑完整個去雜訊，把用量推過 8GB、
        # 溢到系統記憶體，每步從幾秒變成十幾到幾十秒。transformer 上場前先把它搬走。
        vae_hook = next((h for h in getattr(pipe, "_all_hooks", []) if getattr(h, "model", None) is pipe.vae), None)

        def _free_vae(_module, _args):
            if vae_hook is not None and next(pipe.vae.parameters()).device.type == "cuda":
                vae_hook.offload()
                torch.cuda.empty_cache()

        pipe.transformer.register_forward_pre_hook(_free_vae)
        pipe.set_progress_bar_config(disable=True)
        self.pipe = pipe
        self.log(f"pipeline 就緒（{time.time() - t0:.0f}s）")
        return pipe

    def generate(self, image, prompt: str, size: tuple[int, int], num_frames: int, fps: int, seed: int,
                 *, seamless: bool = False):
        """回傳 uint8 幀的 numpy array (F, H, W, 3)。"""
        import numpy as np
        import torch
        from diffusers.pipelines.ltx.pipeline_ltx_condition import LTXVideoCondition

        pipe = self.load()
        w, h = size
        image = image.convert("RGB").resize((w, h))
        conds = [LTXVideoCondition(image=image, frame_index=0)]
        if seamless:
            conds.append(LTXVideoCondition(image=image, frame_index=num_frames - 1))
        torch.cuda.reset_peak_memory_stats()
        out = pipe(
            conditions=conds, prompt=prompt, negative_prompt=NEGATIVE,
            width=w, height=h, num_frames=num_frames, frame_rate=fps,
            num_inference_steps=STEPS, guidance_scale=GUIDANCE, max_sequence_length=MAX_SEQ_LEN,
            image_cond_noise_scale=0.0, decode_timestep=0.05, decode_noise_scale=0.025,
            generator=torch.Generator("cpu").manual_seed(seed), output_type="np",
        )
        self.log(f"    VRAM 峰值 {torch.cuda.max_memory_allocated() / 2**30:.2f}GB")
        frames = out.frames[0]
        return (np.clip(frames, 0, 1) * 255).round().astype("uint8")


def animate_song(
    song: Song,
    storyboard: Storyboard,
    section_ids: list[str] | None = None,
    *,
    force: bool = False,
    seed: int | None = None,
    seamless: bool | None = None,
    size: tuple[int, int] | None = None,
    backend: LTXV | None = None,
    log=print,
) -> list[Path]:
    from PIL import Image

    backend = backend or LTXV(log=log)
    made: list[Path] = []
    rng = random.SystemRandom()
    out = song.output
    gen_size = size or out.clip_size
    for sec in song.select_sections(section_ids):
        plan = storyboard.plan(sec.id)
        dst = song.clip_path(sec.id)
        log(f"[{song.id}/{sec.id}] {sec.name}")
        if dst.exists() and not force:
            log(f"  略過 {dst.name}（已存在，加 --force 重做）")
            continue
        kf, picked = effective_keyframe(song, plan)
        if kf is None:
            log("  略過：沒有關鍵畫面，請先執行 keyframe")
            continue
        n_frames = num_frames_for(plan.clip_seconds, out.fps)
        s = seed if seed is not None else (plan.seed if plan.seed is not None else rng.randrange(2**31))
        loop_cond = plan.seamless if seamless is None else seamless
        prompt = build_prompt(storyboard, plan)
        log(f"  關鍵畫面 {kf.relative_to(song.keyframes_dir).as_posix()}（{'人工' if picked else '自動'}），"
            f"{n_frames} 幀 @ {out.fps}fps，{gen_size[0]}x{gen_size[1]}，seed {s}{'，首尾同幀' if loop_cond else ''}")
        t0 = time.time()
        with Image.open(kf) as im:
            frames = backend.generate(im, prompt, gen_size, n_frames, out.fps, s, seamless=loop_cond)
        write_video(frames, out.fps, dst)
        info = probe(dst)
        dst.with_suffix(".json").write_text(json.dumps({
            "backend": f"{LTXV_REPO}/{LTXV_FILE}", "keyframe": kf.relative_to(song.keyframes_dir).as_posix(),
            "keyframe_picked": picked, "seed": s, "steps": STEPS, "guidance": GUIDANCE,
            "size": list(gen_size), "num_frames": n_frames, "fps": out.fps, "seamless": loop_cond,
            "prompt": prompt, "created": datetime.now().isoformat(timespec="seconds"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"  {dst.name}: {info.duration:.2f}s {info.width}x{info.height} ({time.time() - t0:.0f}s)")
        made.append(dst)
    return made

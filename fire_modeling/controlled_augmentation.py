"""Inpainting adapter and image-space constraints, independent of orchestration."""

import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter
from .enhancement import weight_fingerprint, SafetyRejected

BACKGROUND_NEGATIVE_PROMPT = (
    "clouds on wall, sky indoors, extra furniture, extra doors, door handles, "
    "hanging frames, stains, mold, blotchy texture, oil painting, watercolor, "
    "cartoon, cgi, blurry, lowres, oversaturated, distorted objects, "
    "text, watermark, duplicate fire sources"
)

FLAME_NEGATIVE_PROMPT = (
    "cartoon fire, painting, plastic, solid orange blob, detached floating flames, "
    "blurry, lowres, oversaturated, artifacts, text, watermark, duplicate fire sources"
)


INDOOR_BACKGROUND_STYLES = (
    "a realistic indoor photograph of an old brick wall room with worn wooden floorboards, warm firelight illuminating the rough brick and wood grain, dramatic shadows, DSLR photo",
    "a realistic indoor photograph of a concrete utility room with gray tiled floor and painted cinderblock walls, realistic firelight glow and cool ambient shadows, documentary photo",
    "a realistic indoor photograph of a residential room with textured beige plaster walls and dark matte hardwood floor, warm firelight reflections and realistic shadows, DSLR photo",
    "a realistic indoor photograph of a dimly lit workshop interior with weathered concrete walls and scuffed epoxy floor, warm orange firelight cast across surfaces, documentary photo",
)

FOREST_BACKGROUND_STYLES = (
    "a realistic outdoor photograph of a pine forest floor with dry needles, dark soil and tree trunks, realistic firelight and natural shadows, documentary photo",
    "a realistic outdoor photograph of a rocky woodland clearing with dry grass, fallen twigs and dense foliage, natural lighting and realistic firelight glow, DSLR photo",
    "a realistic outdoor photograph of a dense brushland slope with weathered bark, gravel soil and shrubs, realistic outdoor lighting and shadows, DSLR photo",
)

INDUSTRIAL_BACKGROUND_STYLES = (
    "a realistic photograph of an industrial factory yard with cracked concrete pavement, corrugated metal walls and steel pipes, realistic lighting and shadows, documentary photo",
    "a realistic photograph of a logistics warehouse apron with weathered asphalt ground, concrete barriers and metal siding, realistic firelight reflections, DSLR photo",
    "a realistic photograph of a chemical plant service area with dark gravel, concrete pads and weathered steel structures, realistic lighting and shadows, documentary photo",
)

OUTDOOR_BACKGROUND_STYLES = (
    "a realistic outdoor photograph of a weathered asphalt yard with gravel edges and concrete curbs, realistic firelight glow and shadows, documentary photo",
    "a realistic outdoor photograph of a dry soil and sparse grass field with stone boundaries, realistic lighting and natural ground texture, DSLR photo",
    "a realistic outdoor photograph of a paved courtyard with worn concrete slabs and brick perimeter walls, realistic shadows and firelight reflections, DSLR photo",
)

FLAME_STYLES = (
    "a sharp realistic photograph of turbulent orange and yellow flames with a bright luminous core and wisps of dark smoke, physically plausible fire glow",
    "a realistic documentary photograph of intense flickering burner flames with layered amber and golden fire tongues and subtle rising smoke",
    "a crisp realistic photograph of natural open fire flames with rich orange gradients, bright core highlights and soft heat-lit smoke wisps",
)


def build_prompts(mode, weather, *, scene_type=None, scenario=None, seed=0):
    is_indoor = scene_type == "indoor" or scenario == "房间火灾"
    idx = abs(int(seed))
    if mode == "background":
        if is_indoor:
            base = INDOOR_BACKGROUND_STYLES[idx % len(INDOOR_BACKGROUND_STYLES)]
            indoor_weather = {
                "clear": "",
                "fog": ", light indoor smoke haze",
                "rain": ", dim overcast ambient light",
                "snow": ", cool dim ambient light",
            }
            return base + indoor_weather.get(weather, ""), BACKGROUND_NEGATIVE_PROMPT
        if scenario == "林区火灾":
            styles = FOREST_BACKGROUND_STYLES
        elif scenario == "工业区火灾":
            styles = INDUSTRIAL_BACKGROUND_STYLES
        else:
            styles = OUTDOOR_BACKGROUND_STYLES
        base = styles[idx % len(styles)]
        outdoor_weather = {
            "clear": ", clear natural daylight",
            "fog": ", misty foggy atmosphere",
            "rain": ", rainy wet surfaces, overcast sky",
            "snow": ", snowy ground, overcast winter light",
        }
        return base + outdoor_weather.get(weather, ""), BACKGROUND_NEGATIVE_PROMPT
    if mode == "flame":
        base = FLAME_STYLES[idx % len(FLAME_STYLES)]
        if not is_indoor and weather in {"fog", "rain", "snow"}:
            weather_hint = {
                "fog": ", misty atmosphere",
                "rain": ", rainy atmosphere",
                "snow": ", snowy atmosphere",
            }[weather]
            base += weather_hint
        return base, FLAME_NEGATIVE_PROMPT
    raise ValueError("未知增强模式")


def depth_model_variant(root):
    if (root / "config.json").is_file():
        for variant, filename in (
            ("fp16", "diffusion_pytorch_model.fp16.safetensors"),
            ("default", "diffusion_pytorch_model.safetensors"),
        ):
            if (root / filename).is_file():
                return variant
    return None


def edit_region(mask, mode):
    binary = mask.convert("L").point(lambda p: 255 if p > 32 else 0)
    guard = binary.filter(ImageFilter.MaxFilter(19))
    if mode == "background":
        return Image.fromarray(255 - np.asarray(guard))
    if mode == "flame":
        return guard
    raise ValueError("未知增强模式")


def constrain(original, generated, mask, mode):
    """Exact outside-region preservation with inward-feathered blending and fresh flame labels."""
    original = original.convert("RGB")
    generated = generated.convert("RGB").resize(original.size)
    region_img = edit_region(mask, mode)
    region = np.asarray(region_img) > 0
    if not (np.asarray(mask.convert("L")) > 32).any():
        raise ValueError("火焰掩码为空，不能受控增强")
    src = np.asarray(original, dtype=np.float32)
    dst = np.asarray(generated, dtype=np.float32)
    area_cap = max(1, int(math.sqrt(int(region.sum())) // 6))
    radius = max(1, min(round(min(original.size) / 64), area_cap))
    eroded = region_img.filter(ImageFilter.MinFilter(2 * radius + 1))
    if np.asarray(eroded).any():
        alpha = np.asarray(eroded.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255
        alpha = np.where(region, alpha, 0.0)[..., None]
    else:
        alpha = region.astype(np.float32)[..., None]
    out = np.uint8(np.clip(src * (1.0 - alpha) + dst * alpha, 0, 255))
    src_u8 = np.asarray(original)
    out[~region] = src_u8[~region]
    result = Image.fromarray(out)
    if mode == "background":
        candidate = mask.convert("L").copy()
    else:
        hsv = np.asarray(result.convert("HSV"))
        rgb = np.asarray(result)
        warm = (
            (hsv[:, :, 0] < 50)
            & (hsv[:, :, 1] > 50)
            & (hsv[:, :, 2] > 60)
            & (rgb[:, :, 0] >= rgb[:, :, 1])
            & region
        )
        candidate = Image.fromarray(np.uint8(warm) * 255)
        old = np.asarray(mask.convert("L")) > 32
        overlap = int((warm & old).sum()) / max(1, int(old.sum()))
        if overlap < 0.1 or warm.sum() < 16:
            raise ValueError("火焰候选轮廓不足或漂移，已拒绝")
    return (
        result,
        candidate,
        {
            "outside_edit_region_unchanged": bool(np.array_equal(out[~region], src_u8[~region])),
            "edit_fraction": float(region.mean()),
            "feather_radius_px": radius,
            "label_policy": "inherited_candidate_requires_review"
            if mode == "background"
            else "warm_color_candidate_recomputed_requires_review",
            "physical_ground_truth": False,
            "temporal_consistency": "not_verified_still_image_only",
        },
    )


class InpaintingEnhancer:
    def __init__(
        self,
        model_dir,
        *,
        controlnet=False,
        controlnet_dir="/app/models/controlnet-depth",
        device="cuda",
    ):
        import torch
        from diffusers import (
            ControlNetModel,
            DPMSolverMultistepScheduler,
            StableDiffusionControlNetInpaintPipeline,
            StableDiffusionInpaintPipeline,
        )

        path = Path(model_dir)
        if not (path / "model_index.json").is_file():
            raise ValueError("本地SD模型不存在")
        options = {
            "local_files_only": True,
            "torch_dtype": torch.float16 if device == "cuda" else torch.float32,
        }
        if (path / "unet/diffusion_pytorch_model.fp16.safetensors").is_file():
            options["variant"] = "fp16"
        self.model_hashes = weight_fingerprint(path)
        self.control_hashes = None
        self.torch = torch
        self.device = device
        if controlnet:
            variant = depth_model_variant(Path(controlnet_dir))
            if variant is None:
                raise ValueError("ControlNet 深度权重未安装，请先完成 GPU 部署的模型准备")
            model = ControlNetModel.from_pretrained(
                controlnet_dir,
                local_files_only=True,
                use_safetensors=True,
                variant=None if variant == "default" else variant,
                torch_dtype=options["torch_dtype"],
            )
            self.control_hashes = weight_fingerprint(Path(controlnet_dir))
            self.pipeline = StableDiffusionControlNetInpaintPipeline.from_pretrained(
                str(path), controlnet=model, **options
            )
        else:
            self.pipeline = StableDiffusionInpaintPipeline.from_pretrained(str(path), **options)
        self.pipeline.scheduler = DPMSolverMultistepScheduler.from_config(
            self.pipeline.scheduler.config,
            use_karras_sigmas=True,
        )
        self.pipeline.enable_attention_slicing()
        if device == "cuda":
            self.pipeline.enable_model_cpu_offload()
        else:
            self.pipeline.to(device)

    def run(
        self,
        image,
        mask,
        depth,
        *,
        mode,
        seed,
        weather,
        strength,
        steps,
        scene_type=None,
        scenario=None,
        guidance_scale=7.0,
    ):
        prompt, negative_prompt = build_prompts(
            mode, weather, scene_type=scene_type, scenario=scenario, seed=seed
        )
        effective_steps = max(steps, min(45, math.ceil(10 / max(strength, 0.05))))
        kwargs = {
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "image": image.convert("RGB").resize((512, 512)),
            "mask_image": edit_region(mask, mode).resize((512, 512), Image.Resampling.NEAREST),
            "height": 512,
            "width": 512,
            "strength": strength,
            "num_inference_steps": effective_steps,
            "guidance_scale": guidance_scale,
            "generator": self.torch.Generator(device="cpu").manual_seed(seed),
        }
        if self.control_hashes:
            kwargs.update(
                control_image=depth.convert("RGB").resize((512, 512)),
                controlnet_conditioning_scale=0.8,
                control_guidance_start=0.0,
                control_guidance_end=0.85,
            )
        output = self.pipeline(**kwargs)
        if output.nsfw_content_detected and any(output.nsfw_content_detected):
            raise SafetyRejected("模型过滤器拒绝该候选")
        result, candidate, checks = constrain(image, output.images[0], mask, mode)
        return (
            result,
            candidate,
            {
                "method": "controlnet_depth_inpainting"
                if self.control_hashes
                else "masked_inpainting",
                "mode": mode,
                "seed": seed,
                "strength": strength,
                "steps": effective_steps,
                "guidance_scale": guidance_scale,
                "scheduler": "DPMSolverMultistepScheduler_karras",
                "model_hashes": self.model_hashes,
                "controlnet_hashes": self.control_hashes,
                "prompt": kwargs["prompt"],
                "checks": checks,
            },
        )

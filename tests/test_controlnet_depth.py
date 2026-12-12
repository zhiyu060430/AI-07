import pytest

from fire_modeling.controlled_augmentation import depth_model_variant
from platform_api.synthesis import enhancement_availability, require_depth_model


def test_depth_requires_model_files_and_gpu_deployment(tmp_path, monkeypatch):
    sd = tmp_path / "models/sd15"
    sd.mkdir(parents=True)
    (sd / "model_index.json").write_text("{}")
    depth = tmp_path / "models/controlnet-depth"
    depth.mkdir()
    (depth / "config.json").write_text("{}")
    plan = {"options": {"modes": ["background"], "controlnet": True}}

    monkeypatch.setenv("AI07_GPU_ENABLED", "1")
    assert enhancement_availability(tmp_path) == (True, False)
    with pytest.raises(ValueError, match="ControlNet"):
        require_depth_model(tmp_path, plan)

    (depth / "diffusion_pytorch_model.safetensors").write_bytes(b"test weight")
    assert depth_model_variant(depth) == "default"
    (depth / "diffusion_pytorch_model.fp16.safetensors").write_bytes(b"test weight")
    assert depth_model_variant(depth) == "fp16"
    assert enhancement_availability(tmp_path) == (True, True)
    require_depth_model(tmp_path, plan)

    monkeypatch.setenv("AI07_GPU_ENABLED", "0")
    assert enhancement_availability(tmp_path) == (False, False)


def test_build_prompts_scene_aware_and_no_indoor_clear_weather():
    from fire_modeling.controlled_augmentation import build_prompts

    indoor_prompt, indoor_neg = build_prompts("background", "clear", scene_type="indoor")
    assert "indoor" in indoor_prompt
    assert "clear weather" not in indoor_prompt
    assert "clouds on wall" in indoor_neg

    forest_prompt, _ = build_prompts("background", "fog", scene_type="outdoor", scenario="林区火灾")
    assert "forest" in forest_prompt
    assert "foggy" in forest_prompt

    flame_prompt, flame_neg = build_prompts("flame", "clear", scene_type="indoor")
    assert "turbulent" in flame_prompt
    assert "cartoon fire" in flame_neg

    # Different seeds produce diverse material styles while remaining deterministic
    p0, _ = build_prompts("background", "clear", scene_type="indoor", seed=0)
    p1, _ = build_prompts("background", "clear", scene_type="indoor", seed=1)
    assert p0 != p1
    assert p0 == build_prompts("background", "clear", scene_type="indoor", seed=0)[0]


def test_constrain_inward_feather_preserves_outside_and_smooths_edge():
    import numpy as np
    from PIL import Image
    from fire_modeling.controlled_augmentation import constrain, edit_region

    orig_arr = np.full((128, 128, 3), 40, dtype=np.uint8)
    orig_arr[50:78, 50:78] = [255, 160, 30]
    gen_arr = np.full((128, 128, 3), 200, dtype=np.uint8)
    mask_arr = np.zeros((128, 128), dtype=np.uint8)
    mask_arr[50:78, 50:78] = 255

    orig = Image.fromarray(orig_arr)
    gen = Image.fromarray(gen_arr)
    mask = Image.fromarray(mask_arr)

    out, _, checks = constrain(orig, gen, mask, "background")
    out_arr = np.asarray(out)
    region = np.asarray(edit_region(mask, "background")) > 0
    assert checks["outside_edit_region_unchanged"] is True
    assert checks["feather_radius_px"] >= 1
    assert np.array_equal(out_arr[~region], orig_arr[~region])
    # Feathered transition exists inside region (intermediate values between 40 and 200)
    inside_vals = out_arr[region][:, 0]
    assert np.any((inside_vals > 45) & (inside_vals < 195))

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

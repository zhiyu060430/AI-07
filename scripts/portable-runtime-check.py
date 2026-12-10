"""Check the worker's mounted assets without importing the Torch runtime."""

import importlib.util
import os
from pathlib import Path
import runpy


gpu = os.getenv("AI07_CHECK_GPU") == "1"
torch = importlib.util.find_spec("torch")
cuda = bool(runpy.run_path(str(Path(torch.origin).with_name("version.py")))["cuda"]) if torch else False
paths = ["/app/artifacts/scene-assets/library/wooden_crate_01.glb"]
if gpu:
    paths.extend(
        [
            "/app/models/sd15/model_index.json",
            "/app/models/sd15/unet/diffusion_pytorch_model.fp16.safetensors",
            "/app/models/controlnet-depth/config.json",
            "/app/models/controlnet-depth/diffusion_pytorch_model.fp16.safetensors",
            "/app/models/yolo11n.pt",
            "/app/artifacts/torch-cache/hub/checkpoints/pt_inception-2015-12-05-6726825d.pth",
        ]
    )
print("ready" if cuda == gpu and all(Path(path).is_file() for path in paths) else "missing")

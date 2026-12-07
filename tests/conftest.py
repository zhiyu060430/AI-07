"""Fixtures shared by platform API tests."""

from pathlib import Path
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from fire_modeling import video
from fire_modeling.config import SceneConfig
from fire_modeling.io import read_json
from fire_modeling.pipeline import run_pipeline
from platform_api import app as web, integrations, services


@pytest.fixture
def fake_blender_encoder(monkeypatch):
    """Simulate Blender discovery and encoding independently of host installations."""
    calls = []

    def encode(args, **kwargs):
        calls.append(args)
        spec = read_json(Path(args[-1]))
        Path(spec["output"]).write_bytes(b"fake-blender-mp4" * 20)

    monkeypatch.setattr(video, "_resolve_blender", lambda blender: "fake-blender")
    monkeypatch.setattr(video.subprocess, "run", encode)
    return calls


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Start an API client with isolated storage and a disposable SQLite database."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "configs").mkdir()
    state = root / ".cache/platform"
    state.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1]
    for name in ["room.json", "outdoor.json", "label_studio.xml"]:
        shutil.copy(source / "configs" / name, root / "configs" / name)
    (root / "SRS.md").write_text("Test requirement", encoding="utf-8")
    config = SceneConfig(width=64, height=64, plume_steps=2, particles_per_step=1)
    run_pipeline(config, root / "artifacts/demo/room_demo", count=2, enhancer="none")
    engine = create_engine(
        "sqlite:///" + str(root / "test.db"), connect_args={"check_same_thread": False}
    )
    factory = sessionmaker(engine, expire_on_commit=False)
    for module in [web, services, integrations]:
        monkeypatch.setattr(module, "ROOT", root)
        monkeypatch.setattr(module, "STATE", state)
    for module in [web, services]:
        monkeypatch.setattr(module, "Session", factory)
    for module in [web, services]:
        monkeypatch.setattr(module, "engine", engine)
    with TestClient(web.app) as c:
        c.test_root = root
        c.factory = factory
        yield c
    engine.dispose()

"""Tests for the photorealistic UAV experimental test-pad bonfire preset."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from fire_modeling.realistic_testpad import is_experimental_pad, uses_sunny_daylight
from fire_modeling.scene_templates import (
    TEMPLATES,
    UAV_TESTPAD_SCENE,
    build_template,
    template_catalog,
)
from fire_modeling.synthesis_contracts import RenderProfile
from test_platform import login


def test_uav_testpad_template_geometry_camera_and_polyhaven_only():
    assert "uav-testpad-fire" in TEMPLATES
    config, recommendation = build_template("uav-testpad-fire")
    assert config.scene_id == UAV_TESTPAD_SCENE
    assert config.scene_type == "outdoor"
    assert recommendation["recommended"]["within_budget"] is True
    assert recommendation["recommended"]["domain_exact"] is True

    editor = config.editor_scene
    assert "俯视" in editor["viewpoints"] and "侧视" in editor["viewpoints"]
    cam = editor["cameras"]["俯视"]
    lx, ly, lz = config.room_size_m
    cx, cy, cz = cam["location"]
    tx, ty, tz = cam["target"]
    assert 0.05 <= cx <= lx - 0.05
    assert 0.05 <= cy <= ly - 0.05
    assert 0.05 <= cz <= lz - 0.05

    # Verify oblique UAV pitch angle is within 40°–60°
    horiz = math.hypot(cx - tx, cy - ty)
    pitch_deg = math.degrees(math.atan2(cz - tz, horiz))
    assert 40.0 <= pitch_deg <= 60.0

    # Verify sunny daylight SUN lamp is explicitly configured
    assert editor["lights"]
    assert any(light["type"] == "SUN" and light["enabled"] for light in editor["lights"])

    # Verify all placements are photorealistic Poly Haven CC0 assets (zero low-poly Quaternius)
    polyhaven_sources = json.loads(
        (Path(__file__).resolve().parents[1] / "configs/scene-model-sources.json").read_text(
            encoding="utf-8"
        )
    )
    assert editor["placements"], "Expected perimeter Poly Haven props on test pad"
    for item in editor["placements"]:
        assert item["asset_id"] in polyhaven_sources

    # Verify catalog exposes the preset
    catalog_ids = {item["id"] for item in template_catalog()}
    assert "uav-testpad-fire" in catalog_ids


def test_render_profile_experimental_pad_and_backward_compatibility():
    # Default profile omits new optional keys to keep legacy cache hashes intact
    default_dict = RenderProfile().to_dict()
    assert "ground_surface" not in default_dict
    assert "lighting_preset" not in default_dict

    parsed = RenderProfile.parse(
        {"ground_surface": "experimental_pad", "lighting_preset": "sunny_daylight"}
    ).to_dict()
    assert parsed["ground_surface"] == "experimental_pad"
    assert parsed["lighting_preset"] == "sunny_daylight"

    with pytest.raises(ValueError, match="未知光照预设"):
        RenderProfile.parse({"lighting_preset": "invalid_lighting"})

    assert is_experimental_pad({"scene_id": UAV_TESTPAD_SCENE}, {}) is True
    assert uses_sunny_daylight({"scene_id": UAV_TESTPAD_SCENE}, {}) is True
    assert is_experimental_pad({"scene_id": "tpl_shrubland"}, {}) is False
    assert (
        is_experimental_pad({"scene_id": "tpl_shrubland"}, {"ground_surface": "experimental_pad"})
        is True
    )


def test_create_uav_testpad_preset_via_api(client):
    login(client)
    response = client.post("/api/projects/ai07/scene-editor/templates/uav-testpad-fire")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["name"] == TEMPLATES["uav-testpad-fire"]["name"]
    assert payload["config"]["scene_id"] == UAV_TESTPAD_SCENE

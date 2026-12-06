"""A named catalog entry must disclose whether it is a real model or a box."""

import json
from platform_api.scene_editor import catalog


def test_model_catalog_distinguishes_missing_simplified_and_downloaded(tmp_path):
    rows = {r["asset_id"]: r for r in catalog(tmp_path, "ai07")["assets"]}
    assert rows["BirchTree_1"]["url"] is None
    assert rows["BirchTree_1"]["representation"] == "燃料盒（原模型未安装）"
    library = tmp_path / "artifacts/scene-assets/library"
    library.mkdir(parents=True)
    (library / "painted_wooden_sofa.glb").write_bytes(b"local simplified model")
    (library / "BirchTree_1.glb").write_bytes(b"downloaded model")
    metadata = {
        "BirchTree_1": {
            "sha256": "abcdef1234567890",
            "source": "Quaternius Ultimate Nature",
            "license": "CC0",
            "source_url": "https://quaternius.com/packs/ultimatenature.html",
        }
    }
    (library.parent / "installed-models.json").write_text(json.dumps(metadata))
    rows = {r["asset_id"]: r for r in catalog(tmp_path, "ai07")["assets"]}
    assert rows["painted_wooden_sofa"]["representation"] == "内置简模"
    assert rows["painted_wooden_sofa"]["source"] == "AI-07程序生成"
    tree = rows["BirchTree_1"]
    assert tree["label"] == "桦树 1"
    assert tree["representation"] == "公开模型" and tree["license"] == "CC0"
    assert tree["source"] == "Quaternius Ultimate Nature"
    assert tree["url"].endswith("/BirchTree_1.glb?v=abcdef123456")
    assert rows["BirchTree_2"]["url"] is None

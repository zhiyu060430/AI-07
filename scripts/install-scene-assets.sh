#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=${1:-ai07-portable}
case "$project" in ''|*[!a-z0-9_-]*) echo 'Invalid Compose project name' >&2; exit 1;; esac
worker="${project}-worker-1"
docker cp configs/scene-model-sources.json "$worker:/app/configs/scene-model-sources.json"
docker exec -i "$worker" python -c "import sys,subprocess;from pathlib import Path;p=Path('/app/artifacts/scene-assets/install-models.py');p.parent.mkdir(parents=True,exist_ok=True);p.write_text(sys.stdin.read());subprocess.run([sys.executable,str(p)],check=True)" < tools/install-scene-assets.py
echo 'CC0 models installed in the Docker volume. Reload the scene editor.'

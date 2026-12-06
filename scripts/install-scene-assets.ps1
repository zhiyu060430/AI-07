param([string]$Project='ai07-portable')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
. "$root/start.ps1" -Action Status -Project $Project
$worker="${Project}-worker-1"
# All downloaded models and intermediate files stay in the Docker artifacts volume.
& docker cp "$root/configs/scene-model-sources.json" "${worker}:/app/configs/scene-model-sources.json"
if($LASTEXITCODE -ne 0){throw 'Cannot transfer source manifest. Start the platform first.'}
$bootstrap="import sys,subprocess;from pathlib import Path;p=Path('/app/artifacts/scene-assets/install-models.py');p.parent.mkdir(parents=True,exist_ok=True);p.write_text(sys.stdin.read());subprocess.run([sys.executable,str(p)],check=True)"
Get-Content -LiteralPath "$root/tools/install-scene-assets.py" -Raw | & docker exec -i $worker python -c $bootstrap
if($LASTEXITCODE -ne 0){throw 'Model installation failed. Verified files are cached; rerun to resume.'}
Write-Output 'CC0 models installed in the Docker data volume. Reload the scene editor to refresh previews.'

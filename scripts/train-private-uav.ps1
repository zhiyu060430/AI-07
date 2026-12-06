param(
    [Parameter(Mandatory=$true)][string]$DevelopmentRoot,
    [Parameter(Mandatory=$true)][string]$DiagnosticRoot
)
$ErrorActionPreference='Stop'
$projectRoot=Split-Path -Parent $PSScriptRoot
$python=Join-Path $projectRoot '.venv/Scripts/python.exe'
$entry=Join-Path $PSScriptRoot 'private_uav_development.py'
$development=(Resolve-Path -LiteralPath $DevelopmentRoot).Path
$diagnostic=(Resolve-Path -LiteralPath $DiagnosticRoot).Path
$prepareOutput=& $python -X utf8 $entry prepare --development $development --holdout $diagnostic
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}
if(($prepareOutput -join [Environment]::NewLine) -notmatch 'Prepared offline development dataset ([0-9a-f]{16})'){
    throw '未能确认冻结数据集版本'
}
$version=$Matches[1]
$dataset=(Resolve-Path -LiteralPath (Join-Path $development "训练集/$version")).Path
$results=Join-Path $development "微调结果/$version"
New-Item -ItemType Directory -Path $results -Force | Out-Null
$weight=(Resolve-Path -LiteralPath (Join-Path $projectRoot '.planning/detection-transfer/evidence/baseline/best.pt')).Path
$options=@('run','--rm','--network','none','--pull','never','--read-only',
    '--tmpfs','/tmp:rw,size=1g','--env','YOLO_CONFIG_DIR=/tmp/yolo','--env','HF_HUB_OFFLINE=1',
    '--env','PYTHONDONTWRITEBYTECODE=1',
    '--mount',"type=bind,source=$dataset,target=/development-dataset,readonly",
    '--mount',"type=bind,source=$results,target=/local-results",
    '--mount',"type=bind,source=$PSScriptRoot,target=/private-scripts,readonly",
    '--mount',"type=bind,source=$weight,target=/fire-checkpoint.pt,readonly",
    '--entrypoint','python','ai07-portable-worker:local',
    '/private-scripts/private_uav_development.py','train','--source','/development-dataset',
    '--output','/local-results','--weights','/fire-checkpoint.pt')
& docker @options
exit $LASTEXITCODE

param(
    [ValidateSet('Start','Status','Stop')][string]$Operation='Start',
    [ValidatePattern('^[a-z0-9][a-z0-9_-]*$')][string]$Project='ai07-portable',
    [switch]$Prepare
)
$ErrorActionPreference='Stop'
$shareRoot=Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $shareRoot

# Team share link. Tailscale Funnel on this host proxies / to the web container's
# published port, so unlike the Cloudflare quick tunnel this URL survives restarts.
# The platform's own origin check treats any ingress serving this same host as
# same-origin, so no allowlist entry is needed for it.
$ShareHost='laptop-mejnr9os.tail36729a.ts.net'
$ShareUrl="https://$ShareHost"

# Dot-sourcing hydrates $env from the credentials volume and defines the compose
# helpers, so the login guards below are applied afterwards and cannot be
# overwritten by it.
. "$shareRoot/start.ps1" -Action Status -Project $Project
# Keep authentication enabled after sharing ends. Never publish the anonymous research view.
if($Operation -eq 'Start'){
    $env:AI07_REQUIRE_LOGIN='1'
    $env:AI07_SECURE_COOKIE='1'
}

function Read-LocalJson([string]$Route) {
    $request=[Net.HttpWebRequest]::Create("http://127.0.0.1:$env:AI07_API_PORT$Route")
    $request.Proxy=$null;$request.Timeout=10000
    $response=$request.GetResponse()
    try{
        $reader=[IO.StreamReader]::new($response.GetResponseStream())
        try{return ($reader.ReadToEnd()|ConvertFrom-Json)}finally{$reader.Dispose()}
    }finally{$response.Dispose()}
}
function Test-FunnelConfigured {
    $ErrorActionPreference='Continue'
    $config=(& tailscale funnel status --json 2>$null|Out-String)
    return [bool]($config -and $config -like "*$ShareHost*")
}
function Test-FunnelLive {
    $ErrorActionPreference='Continue'
    try{
        return ((Invoke-WebRequest -Uri "$ShareUrl/api/health" -TimeoutSec 20 -UseBasicParsing).StatusCode -eq 200)
    }catch{return $false}
}

if($Operation -eq 'Stop'){
    if(Test-FunnelConfigured){
        # The funnel entry is scoped to this hostname, so resetting serve config
        # only closes this share. Refuse if anything else is published.
        $ErrorActionPreference='Continue'
        $others=(& tailscale funnel status --json 2>$null|Out-String) -split '\n' | Where-Object {$_ -match 'ts\.net' -and $_ -notmatch [regex]::Escape($ShareHost)}
        if($others){Write-Output 'Refusing to reset serve config: another host is published through this funnel.';return}
        & tailscale serve reset
        if($LASTEXITCODE -ne 0){throw 'tailscale serve reset failed. The share link may still be live.'}
        Write-Output "Sharing closed: $ShareUrl no longer accepts internet traffic."
    }else{
        Write-Output "No funnel entry for $ShareHost; nothing to close."
    }
    Write-Output 'Platform accounts and data are preserved; login remains required.'
    return
}

if($Operation -eq 'Status'){
    if((Test-FunnelConfigured) -and (Test-FunnelLive)){Write-Output $ShareUrl}
    else{Write-Output "No live share at $ShareUrl. Run: powershell -ExecutionPolicy Bypass -File scripts/share-platform.ps1 -Operation Start"}
    return
}

$initialAuth=Read-LocalJson '/api/auth'
if($initialAuth.setup_required){throw 'Create your administrator account locally before enabling remote sharing.'}
if($Prepare -or -not($initialAuth.PSObject.Properties.Name -contains 'require_login')){
    Build-Compose build platform-api platform-web
}
$active=Invoke-Compose exec -T platform-api python -c "from platform_api.db import Session,Job;from sqlalchemy import select,func;s=Session();print(s.scalar(select(func.count()).select_from(Job).where(Job.status.in_(['queued','running']))));s.close()"
if([int](($active|Out-String).Trim()) -gt 0){throw 'Finish or cancel active generation jobs, then rerun sharing. No change was made to the share link.'}
Invoke-Compose up -d --wait --no-build --pull never platform-api platform-web
$guarded=Read-LocalJson '/api/auth'
if(-not $guarded.require_login){throw 'Private login mode is not ready. Remote sharing refused.'}
if(-not(Test-FunnelConfigured)){
    $ErrorActionPreference='Continue'
    & tailscale funnel --bg $env:AI07_WEB_PORT
    $funnelExit=$LASTEXITCODE
    $ErrorActionPreference='Stop'
    if($funnelExit -ne 0){throw "tailscale funnel could not publish port $env:AI07_WEB_PORT. Check that this tailnet allows Funnel and that Tailscale is signed in on $env:COMPUTERNAME."}
}
if(-not(Test-FunnelLive)){
    throw "Funnel is configured but $ShareUrl/api/health did not answer. Check Tailscale connectivity and the web container, then rerun; no data was changed."
}
Invoke-Compose exec -T platform-web nginx -s reload
Write-Output "Remote platform: $ShareUrl"
Write-Output 'Share this HTTPS URL with team members. They sign in with platform accounts; no Docker installation or API URL is needed.'
Write-Output 'Keep this computer awake, Docker running, and Tailscale signed in. Unlike a quick tunnel this URL does not change.'
Write-Output 'Stop sharing: powershell -ExecutionPolicy Bypass -File scripts/share-platform.ps1 -Operation Stop'

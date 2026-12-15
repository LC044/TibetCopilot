# ==============================================================================
# TibetCopilot Agent 2.0 一键启动脚本 (车载零刻 SER6 Pro 开机自启 / 桌面一键体验)
# 启动后副驾 MatePad Pro 10.8" 全屏浏览器访问 http://copilot.local:8000 或 http://127.0.0.1:8000
# ==============================================================================

$ErrorActionPreference = "Stop"
$RootDir = $PSScriptRoot

if (-not (Test-Path (Join-Path $RootDir "data\g318_roadbook.db"))) {
    Write-Host "[初始化] 构建 G5 + G318 川藏南线离线路书数据库..." -ForegroundColor Cyan
    uv run --project (Join-Path $RootDir "backend") python (Join-Path $RootDir "scripts\build_g318_roadbook.py")
}

$DistIndex = Join-Path $RootDir "frontend\dist\index.html"
$NeedBuild = -not (Test-Path $DistIndex)
if (-not $NeedBuild) {
    $DistTime = (Get-Item $DistIndex).LastWriteTime
    $LatestSrc = Get-ChildItem -Recurse -File (Join-Path $RootDir "frontend\src") | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($LatestSrc -and ($LatestSrc.LastWriteTime -gt $DistTime)) {
        $NeedBuild = $true
    }
}

if ($NeedBuild) {
    Write-Host "[初始化] 编译零外部 CDN 离线副驾 OLED 大屏前端..." -ForegroundColor Cyan
    Push-Location (Join-Path $RootDir "frontend")
    if (-not (Test-Path "node_modules")) { npm install }
    npm run build
    Pop-Location
}

if (-not $env:OLLAMA_MODELS -and (Test-Path "D:\ProgramData\ollama\manifests")) {
    $env:OLLAMA_MODELS = "D:\ProgramData\ollama"
}
$ollamaListening = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue
if (-not $ollamaListening -and (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "[初始化] 后台启动 Ollama 本地统一多模态模型服务 (:11434)..." -ForegroundColor Cyan
    Start-Process -FilePath (Get-Command ollama).Source -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

$Port = if ($env:COPILOT_PORT) { [int]$env:COPILOT_PORT } else { 8000 }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "[提示] 端口 $Port 已被本机其他服务占用，自动切换至空闲端口 8090..." -ForegroundColor Yellow
    $Port = 8090
}

$HttpsPort = if ($env:COPILOT_HTTPS_PORT) { [int]$env:COPILOT_HTTPS_PORT } else { 8443 }
$CertPem = Join-Path $RootDir "data\certs\lan_cert.pem"
$KeyPem = Join-Path $RootDir "data\certs\lan_key.pem"

Push-Location (Join-Path $RootDir "backend")
if ((Test-Path $CertPem) -and (Test-Path $KeyPem) -and -not (Get-NetTCPConnection -LocalPort $HttpsPort -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "=== TibetCopilot 车载主控已启动 ===" -ForegroundColor Green
    Write-Host "  - 本机访问: http://127.0.0.1:$Port" -ForegroundColor Green
    Write-Host "  - 副驾平板无线直连 (支持平板内置北斗GPS + 免提麦克风): https://<主机局域网IP>:$HttpsPort/?autogps=1" -ForegroundColor Cyan
    uv run python -c "import asyncio, uvicorn; from app.main import app; c1=uvicorn.Config(app, host='0.0.0.0', port=$Port); c2=uvicorn.Config(app, host='0.0.0.0', port=$HttpsPort, ssl_certfile=r'$CertPem', ssl_keyfile=r'$KeyPem'); asyncio.run(asyncio.gather(uvicorn.Server(c1).serve(), uvicorn.Server(c2).serve()))"
} else {
    Write-Host "=== TibetCopilot Agent 2.0 车载主控已启动 -> http://127.0.0.1:$Port ===" -ForegroundColor Green
    uv run uvicorn app.main:app --host 0.0.0.0 --port $Port
}
Pop-Location

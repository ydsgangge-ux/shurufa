# AI IME - 下载本地模型（带镜像与重试）
# 用法：.\download_model.ps1 [-ModelsDir <目录>]
# 模型：Qwen3.5-0.8B-Instruct-GGUF (Q4_K_M, 2026 年新模型，约 500MB)

param(
    [string]$ModelsDir = "",
    [string]$ModelName = "Qwen3.5-0.8B-Q4_K_M.gguf"
)

$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
if (-not $ModelsDir) {
    $ModelsDir = Join-Path $ScriptDir "python\input_methods\ai_ime\models"
}

if (-not (Test-Path $ModelsDir)) {
    New-Item -ItemType Directory -Path $ModelsDir -Force | Out-Null
}

$ModelPath = Join-Path $ModelsDir $ModelName

if (Test-Path $ModelPath) {
    $size = [math]::Round((Get-Item $ModelPath).Length / 1MB, 1)
    Write-Host ("Model exists: " + $ModelPath + " (" + $size + " MB)") -ForegroundColor Green
    Write-Host "Delete the file first if you want to re-download." -ForegroundColor Yellow
    exit 0
}

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  AI IME - Download Local Model" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ("Model : " + $ModelName)
Write-Host ("Target: " + $ModelPath)
Write-Host ""

# 国内镜像优先（直连 huggingface 失败时 WebClient 默认超时较长，先走镜像可快速完成）
$urls = @(
    ("https://hf-mirror.com/unsloth/Qwen3.5-0.8B-GGUF/resolve/main/" + $ModelName),
    ("https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/resolve/main/" + $ModelName)
)

$tempPath = $ModelPath + ".download"
if (Test-Path $tempPath) {
    Remove-Item $tempPath -Force -ErrorAction SilentlyContinue
}

$ok = $false
foreach ($url in $urls) {
    if ($ok) { break }
    for ($i = 1; $i -le 3; $i++) {
        try {
            Write-Host ("Downloading ({0}/3): {1}" -f $i, $url) -ForegroundColor Yellow
            if (Test-Path $tempPath) { Remove-Item $tempPath -Force -ErrorAction SilentlyContinue }

            $webClient = New-Object System.Net.WebClient
            $webClient.Proxy = [System.Net.WebRequest]::GetSystemWebProxy()
            $webClient.Proxy.Credentials = [System.Net.CredentialCache]::DefaultCredentials
            $webClient.Headers.Add("User-Agent", "AI-IME-Installer")

            $webClient.DownloadFile($url, $tempPath)

            if (-not (Test-Path $tempPath)) { throw "Download file not created" }
            $downloadedSize = (Get-Item $tempPath).Length
            if ($downloadedSize -lt 100000) { throw "Downloaded file too small ($downloadedSize bytes)" }

            Move-Item -Force $tempPath $ModelPath
            $ok = $true
            break
        } catch {
            Write-Host ("  failed: " + $_.Exception.Message) -ForegroundColor Yellow
            Start-Sleep -Seconds 3
        }
    }
}

if ($ok) {
    $finalMB = [math]::Round((Get-Item $ModelPath).Length / 1MB, 1)
    Write-Host ""
    Write-Host ("Download complete: " + $ModelPath) -ForegroundColor Green
    Write-Host ("Size: " + $finalMB + " MB") -ForegroundColor Green
    Write-Host "Local AI prediction is now ready!" -ForegroundColor Cyan
    exit 0
} else {
    if (Test-Path $tempPath) {
        Start-Sleep -Milliseconds 500
        try { Remove-Item $tempPath -Force -ErrorAction Stop } catch {}
    }
    Write-Host ""
    Write-Host "Download failed after retries." -ForegroundColor Red
    Write-Host "Manual download:" -ForegroundColor Yellow
    Write-Host ("1. Open in browser: " + $urls[0])
    Write-Host ("2. Save as: " + $ModelPath)
    exit 1
}

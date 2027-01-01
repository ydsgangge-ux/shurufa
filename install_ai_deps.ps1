# AI IME - 安装本地 AI 依赖并下载模型
#
# 设计目标：
#   1. 不使用 PIME 自带的 Python 3.8 32 位（它无法运行 llama-cpp-python）
#   2. 自动查找系统 64 位 Python，安装固定稳定版本的 llama-cpp-python
#   3. 多种安装源重试（CPU 预编译 wheel -> 清华镜像 wheel -> 镜像/官方源码编译）
#   4. 下载模型带镜像与重试
#   5. 全过程写入日志，结果写入 ai_deps_status.txt，便于排查
#
# 用法（管理员 PowerShell）：
#   .\install_ai_deps.ps1 -AppDir "C:\Program Files (x86)\PIME\python\input_methods\ai_ime"

param(
    [string]$AppDir = $PSScriptRoot,
    [string]$ModelsDir = "",
    [string]$LogFile = "",
    [string]$LlamaCppVersion = "",
    [switch]$SkipModel,
    [switch]$Quiet
)

$ErrorActionPreference = "Continue"

if (-not $ModelsDir) {
    $ModelsDir = Join-Path $AppDir "models"
}
if (-not $LogFile) {
    $LogFile = Join-Path $AppDir "ai_deps_install.log"
}

function Write-Log {
    param([string]$Message, [string]$Color = "Gray")
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message
    Write-Host $line -ForegroundColor $Color
    try { Add-Content -Path $LogFile -Value $line -Encoding UTF8 } catch {}
}

function Find-Python64 {
    # 按 py -3 / python / python3 依次探测，返回绝对路径的 64 位解释器
    $candidates = @()
    $probes = @(
        @("py", "-3"),
        @("python", $null),
        @("python3", $null)
    )
    foreach ($p in $probes) {
        $exe = $p[0]
        $extra = $p[1]
        try {
            $cmdArgs = @()
            if ($extra) { $cmdArgs += $extra }
            $cmdArgs += @("-c", "import sys;print(sys.executable)")
            $out = & $exe @cmdArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $path = ($out | Select-Object -Last 1).ToString().Trim()
                if ($path -and $path -notmatch "PIME" -and ($candidates -notcontains $path)) {
                    $candidates += $path
                }
            }
        } catch {}
    }
    # 补充常见安装位置（管理员上下文 PATH 里可能没有用户自己的 Python）
    $common = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python"),
        "C:\Python313", "C:\Python312", "C:\Python311", "C:\Python310",
        (Join-Path $env:ProgramFiles "Python313"),
        (Join-Path $env:ProgramFiles "Python312"),
        (Join-Path $env:ProgramFiles "Python311"),
        (Join-Path $env:ProgramFiles "Python310")
    )
    foreach ($base in $common) {
        if (-not (Test-Path $base)) { continue }
        try {
            $exes = @()
            if ((Get-Item $base).PSIsContainer) {
                $exes = Get-ChildItem -Path $base -Filter "python.exe" -Recurse -ErrorAction SilentlyContinue |
                        Select-Object -ExpandProperty FullName
            }
            foreach ($exe in $exes) {
                if ($exe -notmatch "PIME" -and ($candidates -notcontains $exe)) {
                    $candidates += $exe
                }
            }
        } catch {}
    }
    # 优先 64 位
    foreach ($path in $candidates) {
        try {
            $bits = & $path -c "import sys;print(sys.maxsize>2**32)" 2>$null
            if ("$bits".Trim() -eq "True") { return $path }
        } catch {}
    }
    return ($candidates | Select-Object -First 1)
}

Write-Log "=== AI IME 本地依赖安装开始 ===" "Cyan"
Write-Log "AppDir   : $AppDir"
Write-Log "ModelsDir: $ModelsDir"

try { New-Item -ItemType Directory -Path $ModelsDir -Force | Out-Null } catch {}

$status = "UNKNOWN"
$python = Find-Python64

if (-not $python) {
    Write-Log "未找到 64 位 Python（PIME 自带的 3.8 32 位无法运行 llama-cpp-python）" "Yellow"
    Write-Log "请安装 Python 3.10+ 后重新运行：https://www.python.org/downloads/" "Yellow"
    $status = "NO_PYTHON"
} else {
    Write-Log "使用 Python: $python" "Green"

    # 已安装则直接跳过（不强制降级，避免破坏已能正常工作的环境）
    $hasLlama = & $python -c "import llama_cpp; print(getattr(llama_cpp,'__version__','ok'))" 2>$null
    if ($LASTEXITCODE -eq 0 -and $hasLlama) {
        Write-Log "llama-cpp-python 已安装：$hasLlama" "Green"
        $status = "DEPS_OK"
    } else {
        # PyPI 官方只有源码包（无 Windows wheel）；预编译 wheel 在 abetlen.github.io。
        # 先用 --only-binary 尝试预编译 wheel（避免无编译器的机器在 PyPI 上白等几分钟源码构建），
        # 都失败后再回退源码编译。默认用最新版以兼容新模型（旧 0.2.90 不支持 Qwen3.5 等新模型）。
        # 注意：abetlen.github.io 索引页响应较慢（实测约 70 秒），超时需给足 120 秒，否则会误放弃预编译包。
        $pkg = "llama-cpp-python" + $(if ($LlamaCppVersion) { "==$LlamaCppVersion" } else { "" })
        Write-Log "安装 $pkg（优先预编译 wheel，失败再尝试源码编译）..." "Yellow"
        & $python -m pip install --upgrade pip --quiet 2>$null | Out-Null

        $attempts = @(
            (@("--only-binary=:all:", "--timeout", "120", "--retries", "1", "--extra-index-url", "https://abetlen.github.io/llama-cpp-python/whl/cpu", $pkg)),
            (@("--only-binary=:all:", "--timeout", "15", "--retries", "1", "-i", "https://pypi.tuna.tsinghua.edu.cn/simple", $pkg)),
            @("--timeout", "60", $pkg, "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"),
            @("--timeout", "60", $pkg)
        )
        $installed = $false
        foreach ($a in $attempts) {
            Write-Log ("pip install " + ($a -join " "))
            & $python -m pip install @a 2>&1 | Out-File -FilePath $LogFile -Append -Encoding UTF8
            if ($LASTEXITCODE -eq 0) { $installed = $true; break }
            Write-Log "  本次安装失败，尝试下一个源..." "Yellow"
        }

        if ($installed) {
            $ver = & $python -c "import llama_cpp; print(getattr(llama_cpp,'__version__','ok'))" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                Write-Log "llama-cpp-python 安装成功：$ver" "Green"
                $status = "DEPS_OK"
            } else {
                Write-Log "安装后仍无法导入 llama_cpp" "Yellow"
                $status = "DEPS_FAIL"
            }
        } else {
            Write-Log "llama-cpp-python 安装失败，本地 AI 不可用（仍可使用云端 API）" "Red"
            Write-Log "常见原因：预编译 wheel 源（abetlen.github.io）响应超时或不可达，且本机未安装 C++ 编译环境" "Yellow"
            Write-Log "如需源码编译，请先安装 Visual Studio Build Tools（勾选 C++ 桌面开发）后重试；详细输出见日志" "Yellow"
            $status = "DEPS_FAIL"
        }
    }
}

# ===== 下载模型 =====
if (-not $SkipModel) {
    # 同时检查包内 models 目录，避免 download_model.ps1 已下载到默认目录时又重复下载 500MB
    $pkgModelsDir = Join-Path $AppDir "python\input_methods\ai_ime\models"
    $model = (@(Get-ChildItem "$ModelsDir\*.gguf" -ErrorAction SilentlyContinue) + @(Get-ChildItem "$pkgModelsDir\*.gguf" -ErrorAction SilentlyContinue)) | Select-Object -First 1
    if ($model) {
        $mb = [math]::Round($model.Length / 1MB, 1)
        Write-Log "模型已存在：$($model.Name) ($mb MB)" "Green"
        if ($status -eq "DEPS_OK") { $status = "DEPS_OK+MODEL_OK" }
    } else {
        $dl = Join-Path $PSScriptRoot "download_model.ps1"
        if (Test-Path $dl) {
            Write-Log "开始下载本地模型（约 500MB，带镜像重试）..." "Cyan"
            # 用独立子进程运行 download_model.ps1：它内部用 exit 返回退出码，
            # 若直接用 & 在当前进程调用会连本脚本一起退出，导致状态文件写不进去。
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $dl -ModelsDir $ModelsDir
            if ($LASTEXITCODE -eq 0) {
                $status = "$status+MODEL_OK"
            } else {
                $status = "$status+MODEL_FAIL"
                Write-Log "模型下载失败，可稍后手动运行 download_model.ps1" "Yellow"
            }
        } else {
            Write-Log "缺少 download_model.ps1，跳过模型下载" "Yellow"
            $status = "$status+MODEL_MISSING"
        }
    }
}

try {
    Set-Content -Path (Join-Path $AppDir "ai_deps_status.txt") -Value $status -Encoding UTF8
} catch {}

Write-Log "=== 结束，状态：$status ===" "Cyan"
$finalOk = ($status -like "DEPS_OK*") -and ($SkipModel -or $status -like "*MODEL_OK")
if ($finalOk) { exit 0 } else { exit 1 }

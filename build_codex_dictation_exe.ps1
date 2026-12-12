param(
    [string]$PythonPath = ""
)

$ErrorActionPreference = "Stop"

function Find-PythonInAncestorVenv {
    param(
        [Parameter(Mandatory = $true)]
        [string]$StartDirectory
    )

    $current = (Resolve-Path $StartDirectory).Path
    while ($true) {
        $candidate = Join-Path $current ".venv\Scripts\python.exe"
        if (Test-Path $candidate) {
            return $candidate
        }

        $parent = Split-Path $current -Parent
        if (-not $parent -or $parent -eq $current) {
            break
        }
        $current = $parent
    }

    return $null
}

function Find-PythonInGitCommonDirVenv {
    param(
        [Parameter(Mandatory = $true)]
        [string]$StartDirectory
    )

    $gitCommonDir = $null
    try {
        $gitCommonDir = (& git -C $StartDirectory rev-parse --path-format=absolute --git-common-dir 2>$null | Select-Object -First 1).Trim()
    } catch {
        return $null
    }

    if (-not $gitCommonDir) {
        return $null
    }

    $gitCommonDirPath = $gitCommonDir
    if (-not (Test-Path $gitCommonDirPath)) {
        return $null
    }

    $repoRoot = Split-Path $gitCommonDirPath -Parent
    if (-not $repoRoot) {
        return $null
    }

    $candidate = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (Test-Path $candidate) {
        return $candidate
    }

    return $null
}

function Set-VoicepadBuildEnvironment {
    param(
        [Parameter(Mandatory = $true)]
        [string]$RepoRoot
    )

    $buildEnvRoot = Join-Path $RepoRoot "outputs\build-env"
    $hfHome = Join-Path $buildEnvRoot "huggingface"
    $pyinstallerConfigDir = Join-Path $buildEnvRoot "pyinstaller"

    New-Item -ItemType Directory -Path $hfHome -Force | Out-Null
    New-Item -ItemType Directory -Path $pyinstallerConfigDir -Force | Out-Null

    $env:HF_HOME = $hfHome
    $env:HF_HUB_DISABLE_XET = "1"
    $env:HF_HUB_DISABLE_TELEMETRY = "1"
    $env:PYINSTALLER_CONFIG_DIR = $pyinstallerConfigDir
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = $PythonPath

if ($python) {
    $python = (Resolve-Path $python).Path
} else {
    $python = Find-PythonInAncestorVenv -StartDirectory $scriptDir
    if (-not $python) {
        $python = Find-PythonInGitCommonDirVenv -StartDirectory $scriptDir
    }
}

if (-not $python) {
    throw ".venv\\Scripts\\python.exe 를 찾지 못했습니다. 저장소 루트 또는 연결된 worktree의 원본 저장소에서 가상환경을 먼저 준비하거나 -PythonPath로 직접 지정해주세요."
}

$buildRequirements = Join-Path $scriptDir "requirements-dictation-build.txt"
$entryScript = Join-Path $scriptDir "codex_dictation.py"
$distDir = Join-Path $scriptDir "dist"
$workDir = Join-Path $scriptDir "build"
$customHooksDir = Join-Path $scriptDir "pyinstaller-hooks"
$exePath = Join-Path $distDir "Voicepad.exe"

Set-VoicepadBuildEnvironment -RepoRoot $scriptDir

if (Test-Path $exePath) {
    Remove-Item -LiteralPath $exePath -Force -ErrorAction SilentlyContinue
}

$pyver = & $python -c "import sys; print(sys.version_info[:2] == (3,12) and sys.maxsize > 2**32)"
if ($pyver -eq "True") {
    & $python -m pip install --only-binary=:all: --require-hashes -r (Join-Path $scriptDir "requirements-win312.lock")
} else {
    & $python -m pip install -r $buildRequirements
}
if ($LASTEXITCODE -ne 0) {
    throw "빌드 의존성 설치에 실패했습니다."
}

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name Voicepad `
    --distpath $distDir `
    --workpath $workDir `
    --specpath $workDir `
    --additional-hooks-dir $customHooksDir `
    --collect-data faster_whisper `
    --collect-binaries ctranslate2 `
    --collect-binaries onnxruntime `
    --hidden-import sounddevice `
    --hidden-import soundfile `
    --hidden-import keyboard `
    --hidden-import tkinter `
    --hidden-import tkinter.ttk `
    --hidden-import tkinter.messagebox `
    --exclude-module torch `
    --exclude-module torchaudio `
    --exclude-module torchvision `
    --exclude-module lightning `
    --exclude-module pytorch_lightning `
    --exclude-module tensorflow `
    --exclude-module jax `
    --exclude-module scipy `
    --exclude-module sklearn `
    --exclude-module matplotlib `
    --exclude-module numba `
    --exclude-module llvmlite `
    --exclude-module librosa `
    --exclude-module transformers `
    --exclude-module so_vits_svc_fork `
    $entryScript

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 빌드에 실패했습니다."
}

if (-not (Test-Path $exePath)) {
    throw "빌드는 끝났지만 실행 파일이 생성되지 않았습니다: $exePath"
}

Write-Host ""
$noticeScript = Join-Path $scriptDir "tools\release_notices.py"
$noticeFolder = Join-Path $distDir "notices"
& $python $noticeScript $noticeFolder
if ($LASTEXITCODE -ne 0) {
    throw "빌드 고지문을 만들 수 없습니다. 기존 dist\notices에 다른 버전이 있는지 확인하세요."
}
Write-Host "빌드 완료: $exePath"

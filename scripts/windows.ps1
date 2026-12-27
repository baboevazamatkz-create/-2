# BIS isolated Windows x64 synthetic pilot. No administrator, WSL, registry or machine PATH changes.
[CmdletBinding()]
param(
    [switch]$SetupOnly,
    [switch]$Lexical,
    [switch]$WithModel,
    [switch]$NoPrompt,
    [switch]$NoBrowser,
    [ValidateRange(1024,65535)][int]$Port = 3115
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
# The pinned native C++ model opens paths through narrow Windows argv.
# Fail before downloading if this installation path cannot be represented reliably.
if ($project -match '[^\x20-\x7E]') {
    throw 'Extract BIS into an ASCII-only folder, e.g. C:\BIS2-test or D:\BIS2-test, then retry.'
}
$tools = Join-Path $project '.data\windows-tools'
$downloads = Join-Path $tools 'downloads'
$python = Join-Path $project '.venv-win\Scripts\python.exe'
$nodeDir = Join-Path $tools 'node\node-v24.24.0-win-x64'
$uvDir = Join-Path $tools 'uv'
$ocrDir = Join-Path $tools 'tesseract'
$uv = Join-Path $uvDir 'uv.exe'
$npm = Join-Path $nodeDir 'npm.cmd'
$localModel = Join-Path $project '.data\local-intent'
$db = Join-Path $project '.data\account-pilot-win.sqlite3'
$account = 'operator-test'

function Invoke-BisCommand([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Executable" }
}

function Save-BisFile([string]$Uri, [string]$Destination, [string]$Digest) {
    if ((Test-Path -LiteralPath $Destination -PathType Leaf) -and
        ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -eq $Digest)) { return }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination) | Out-Null
    $stage = "$Destination.part"
    Write-Host "Downloading $(Split-Path -Leaf $Destination) ..."
    try {
        $curlExe = Join-Path $env:WINDIR 'System32\curl.exe'
        if (Test-Path -LiteralPath $curlExe) {
            Invoke-BisCommand $curlExe @('--fail','--location','--retry','3','--retry-delay','2','--connect-timeout','30','--max-time','1800','--proto','=https','--proto-redir','=https','--output',$stage,$Uri)
        } else {
            Invoke-WebRequest -Uri $Uri -OutFile $stage -UseBasicParsing -TimeoutSec 1800
        }
        if ((Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ne $Digest) {
            throw "Unexpected SHA256: $Destination"
        }
        Move-Item -LiteralPath $stage -Destination $Destination -Force
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Force }
    }
}
# Only extract release artifacts whose pinned digest was verified above. Never run
# self-extracting installers: 7-Zip opens them as archives into an isolated path.
function Expand-BisPackage([string]$Archive, [string]$Destination, [string]$Expected, [string]$Extractor = '') {
    if (Test-Path -LiteralPath (Join-Path $Destination $Expected) -PathType Leaf) { return }
    if (Test-Path -LiteralPath $Destination) {
        throw "Incomplete package folder: $Destination. Rename it and retry; no files were overwritten."
    }
    $parent = Split-Path -Parent $Destination
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $stage = Join-Path $parent ('.bis-extract-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $stage | Out-Null
    try {
        if ($Extractor) {
            Invoke-BisCommand $Extractor @('x','-y',("-o" + $stage),$Archive)
        } else {
            Expand-Archive -LiteralPath $Archive -DestinationPath $stage
        }
        if (!(Test-Path -LiteralPath (Join-Path $stage $Expected) -PathType Leaf)) {
            throw "Verified archive has unexpected structure: $Archive"
        }
        Move-Item -LiteralPath $stage -Destination $Destination
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
}

if ($env:OS -ne 'Windows_NT' -or
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne 'X64') {
    throw 'This pilot supports native Windows x64 only (not ARM64/32-bit).'
}
Push-Location -LiteralPath $project
$oldPath = $env:PATH
try {
    # Environment changes belong only to this launcher process and its children.
    $env:PYTHONUTF8 = '1'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $tools 'python'
    $env:UV_CACHE_DIR = Join-Path $tools 'uv-cache'
    $env:NPM_CONFIG_CACHE = Join-Path $tools 'npm-cache'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:BIS_LOCAL_LLM_DIR = ''
    $env:PATH = "$nodeDir;$uvDir;$ocrDir;$(Split-Path -Parent $python);$oldPath"
    New-Item -ItemType Directory -Force -Path $downloads | Out-Null
    $uvZip = Join-Path $downloads 'uv-0.14.0-win-x64.zip'
    Save-BisFile 'https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip' $uvZip '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'
    Expand-BisPackage $uvZip $uvDir 'uv.exe'
    $nodeZip = Join-Path $downloads 'node-v24.24.0-win-x64.zip'
    Save-BisFile 'https://nodejs.org/dist/v24.24.0/node-v24.24.0-win-x64.zip' $nodeZip '97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc'
    Expand-BisPackage $nodeZip (Join-Path $tools 'node') 'node-v24.24.0-win-x64\node.exe'
    $sevenReader = Join-Path $downloads '7zr.exe'
    Save-BisFile 'https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe' $sevenReader 'e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc'
    $sevenArchive = Join-Path $downloads '7z2606-x64.exe'
    Save-BisFile 'https://github.com/ip7z/7zip/releases/download/26.06/7z2606-x64.exe' $sevenArchive '9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec'
    $sevenDir = Join-Path $tools '7zip'
    Expand-BisPackage $sevenArchive $sevenDir '7z.exe' $sevenReader
    $ocrArchive = Join-Path $downloads 'tesseract-5.5.6-x64.exe'
    Save-BisFile 'https://github.com/tesseract-ocr/tesseract/releases/download/5.5.6/tesseract-ocr-w64-setup-5.5.6.20261219.exe' $ocrArchive '094084a2c183be3b2d834ae5e15a942ebb85695ea164b1364e50d650c931d7e8'
    Expand-BisPackage $ocrArchive $ocrDir 'tesseract.exe' (Join-Path $sevenDir '7z.exe')
    Invoke-BisCommand (Join-Path $ocrDir 'tesseract.exe') @('--version')

    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        Invoke-BisCommand $uv @('venv','--python','3.12.12','.venv-win')
    }
    Invoke-BisCommand $python @('-c','import sys; assert sys.version_info[:3] == (3,12,12)')
    $lock = Join-Path $project 'requirements-acceptance.lock'
    $pythonStamp = Join-Path $tools 'python-ready.txt'
    $pythonDigest = (Get-FileHash -LiteralPath $lock -Algorithm SHA256).Hash
    if (!(Test-Path -LiteralPath $pythonStamp) -or (Get-Content -LiteralPath $pythonStamp -Raw).Trim() -ne $pythonDigest) {
        Invoke-BisCommand $uv @('pip','install','--python',$python,'-r',$lock)
        Invoke-BisCommand $uv @('pip','check','--python',$python)
        Set-Content -LiteralPath $pythonStamp -Value $pythonDigest -Encoding ASCII
    }
    $npmStamp = Join-Path $tools 'node-ready.txt'
    $nodeDigest = (Get-FileHash -LiteralPath 'package-lock.json' -Algorithm SHA256).Hash
    if (!(Test-Path -LiteralPath 'node_modules\vite\package.json') -or !(Test-Path -LiteralPath $npmStamp) -or
        (Get-Content -LiteralPath $npmStamp -Raw).Trim() -ne $nodeDigest) {
        Invoke-BisCommand $npm @('ci','--no-audit','--no-fund')
        Set-Content -LiteralPath $npmStamp -Value $nodeDigest -Encoding ASCII
    }
    if (!(Test-Path -LiteralPath 'dist\index.html') -or $SetupOnly) {
        Invoke-BisCommand $npm @('run','build')
    }

    if (!$Lexical) {
        $model = 'https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78'
        Save-BisFile "$model/tokenizer.json" '.data\e5\tokenizer.json' '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
        Save-BisFile "$model/onnx/model_quantized.onnx" '.data\e5\model_quantized.onnx' 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193'
    }
    Save-BisFile 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/rus.traineddata' '.data\tessdata\rus.traineddata' 'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225'
    $voskZip = Join-Path $downloads 'vosk-model-small-ru-0.22.zip'
    Save-BisFile 'https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip' $voskZip '961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4'
    if (!(Test-Path -LiteralPath '.data\vosk-model-small-ru-0.22\am\final.mdl')) {
        if (Test-Path -LiteralPath '.data\vosk-model-small-ru-0.22') {
            throw 'Incomplete Vosk folder: rename .data\vosk-model-small-ru-0.22 and retry.'
        }
        $voskStage = Join-Path $tools ('vosk-' + [guid]::NewGuid().ToString('N'))
        try {
            Expand-Archive -LiteralPath $voskZip -DestinationPath $voskStage
            Move-Item -LiteralPath (Join-Path $voskStage 'vosk-model-small-ru-0.22') -Destination '.data\vosk-model-small-ru-0.22'
        } finally {
            if (Test-Path -LiteralPath $voskStage) { Remove-Item -LiteralPath $voskStage -Recurse -Force }
        }
    }

    if ($WithModel) {
        Write-Host 'Qwen3-4B CPU: optional model, approximately 2.5 GB.'
        $bundle = Join-Path $localModel 'llama-b13368-bin-win-cpu-x64.zip'
        Save-BisFile 'https://github.com/ggml-org/llama.cpp/releases/download/b13368/llama-b13368-bin-win-cpu-x64.zip' $bundle '6ddc1b22f4d41c191097cb1474e6ccc64d76f006c2b178cb04c61e64cddc103f'
        Expand-BisPackage $bundle (Join-Path $localModel 'llama-b13368-win') 'llama-completion.exe'
        Save-BisFile 'https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf' (Join-Path $localModel 'qwen3.gguf') '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5'
        $env:BIS_LOCAL_LLM_DIR = $localModel
        $env:BIS_WINDOWS_PILOT = '1'
        Invoke-BisCommand $python @('-c','from server import local_intent as l; assert l.available() and l.verify_installation()')
    } else {
        Write-Host 'Qwen is disabled. Use START-BIS-AI.cmd for local model acceptance.'
    }
    if ($SetupOnly) {
        Write-Host 'Setup complete. No database or account created.'
        return
    }

    # A read-only probe must not create or migrate any DB before operator consent.
    $ready = $false
    if (Test-Path -LiteralPath $db -PathType Leaf) {
        $probe = & $python -c "import sqlite3,sys,pathlib; c=sqlite3.connect(pathlib.Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True); print(int(bool(c.execute('SELECT 1 FROM accounts WHERE disabled=0 LIMIT 1').fetchone())))" $db
        if ($LASTEXITCODE -ne 0) { throw "Unable to read existing pilot DB; it was not changed: $db" }
        $ready = ("$probe".Trim() -eq '1')
    }
    if (!$ready) {
        if ($NoPrompt) { throw 'No active account. Run START-BIS.cmd interactively to create it.' }
        Write-Host 'Create local account operator-test. Enter a password of at least 12 characters twice.'
        Invoke-BisCommand $python @('scripts/pilot.py','account','create',$account,'--windows-pilot')
    }
    $url = "http://127.0.0.1:$Port/"
    Write-Host "Synthetic Windows pilot: $url (login: $account)"
    Write-Host 'Do not upload confidential or production documents. Press Ctrl+C to stop.'
    # The operator opens the printed address after the server confirms it bound.
    # Do not open an unrelated pre-existing service on this port.
    $serve = @('scripts/pilot.py','serve','--windows-pilot','--port',"$Port")
    if ($Lexical) { $serve += '--lexical' }
    Invoke-BisCommand $python $serve
} finally {
    $env:PATH = $oldPath
    Pop-Location
}

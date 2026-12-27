# Run from a separate checkout of the test branch. Never install over an existing BIS.
[CmdletBinding()]
param([switch]$Setup, [switch]$WithSearch, [int]$Port = 3115)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $project '.venv-win\Scripts\python.exe'
$previousLab = $env:BIS_LAB
$previousDb = $env:STROYSVOD_DB

function Invoke-BisCommand([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $Executable ($LASTEXITCODE)" }
}
function Save-BisModel([string]$Uri, [string]$Destination, [string]$Digest) {
    if ((Test-Path -LiteralPath $Destination) -and
        ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -eq $Digest)) { return }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination) | Out-Null
    $stage = "$Destination.part"
    Invoke-WebRequest -Uri $Uri -OutFile $stage -UseBasicParsing
    if ((Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ne $Digest) {
        throw "Unexpected checksum: $Destination"
    }
    Move-Item -LiteralPath $stage -Destination $Destination -Force
}

Push-Location $project
try {
    if ($Setup) {
        Get-Command tesseract.exe -ErrorAction Stop | Out-Null
        if (!(Test-Path $python)) {
            Invoke-BisCommand 'py.exe' @('-3.12', '-m', 'venv', '.venv-win')
        }
        Invoke-BisCommand $python @('-m', 'pip', 'install', '-r', 'requirements.txt')
        Invoke-BisCommand $python @('-m', 'pip', 'check')
        Invoke-BisCommand 'npm.cmd' @('ci')
        Invoke-BisCommand 'npm.cmd' @('run', 'build')
        Save-BisModel 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/rus.traineddata' '.data\tessdata\rus.traineddata' 'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225'
    }
    if ($WithSearch) {
        $model = 'https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78'
        Save-BisModel "$model/tokenizer.json" '.data\e5\tokenizer.json' '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
        Save-BisModel "$model/onnx/model_quantized.onnx" '.data\e5\model_quantized.onnx' 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193'
    }
    if (!(Test-Path $python) -or !(Test-Path 'dist\index.html')) {
        throw 'Start scripts\windows.ps1 with -Setup first.'
    }
    $env:BIS_LAB = '1'
    $env:STROYSVOD_DB = Join-Path $project '.data\desktop-test.sqlite3'
    Write-Host "BIS test workspace: http://127.0.0.1:$Port/"
    Invoke-BisCommand $python @('-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', "$Port", '--no-access-log', '--no-proxy-headers')
} finally {
    $env:BIS_LAB = $previousLab
    $env:STROYSVOD_DB = $previousDb
    Pop-Location
}

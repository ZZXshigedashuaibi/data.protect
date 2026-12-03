$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"
$dataPath = Join-Path $projectRoot "data"
$pidPath = Join-Path $dataPath "server.pid"
$stdoutPath = Join-Path $dataPath "server.log"
$stderrPath = Join-Path $dataPath "server-error.log"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Python virtual environment not found: $pythonPath"
}

try {
    $existing = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/capabilities" -TimeoutSec 5
    if ($null -ne $existing.fpe.available) {
        Write-Output "Server is already running: http://127.0.0.1:8000"
        exit 0
    }
} catch {
    # A stale PID may belong to another process; the endpoint is authoritative.
}

New-Item -ItemType Directory -Path $dataPath -Force | Out-Null
$process = Start-Process `
    -FilePath $pythonPath `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $projectRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $stdoutPath `
    -RedirectStandardError $stderrPath `
    -PassThru

Set-Content -LiteralPath $pidPath -Value $process.Id -Encoding ascii
Start-Sleep -Seconds 8

try {
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/capabilities" -TimeoutSec 10
    Write-Output "Server started (PID $($process.Id)): http://127.0.0.1:8000"
    Write-Output "Engines: OCR=$($response.ocr.available), NER=$($response.ner.available), Regex=$($response.regex.available), FPE=$($response.fpe.available)"
} catch {
    throw "Server failed to become ready. Check $stderrPath"
}

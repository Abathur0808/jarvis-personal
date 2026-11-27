# JARVIS MARK VIII — diagnóstico de la interfaz que REALMENTE está sirviendo Windows.
# Solo consulta archivos, HTTP y procesos. No cambia ni detiene nada.
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$index = Join-Path $root "frontend-next\dist\index.html"
$base = "http://127.0.0.1:47821"
Write-Host "=== JARVIS MARK VIII / DIAGNOSTICO ==="
Write-Host "Proyecto: $root"
if (-not (Test-Path $index)) {
    Write-Host "ERROR: falta frontend-next/dist/index.html. Compile React." -ForegroundColor Red
    exit 2
}
$localBuild = (Get-FileHash $index -Algorithm SHA256).Hash.Substring(0, 16).ToLowerInvariant()
$localText = [System.IO.File]::ReadAllText($index)
Write-Host "Build local HTML: $localBuild"
Write-Host "Marca React local: $($localText.Contains('MARK VIII / REACT'))"
try {
    $health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 4 -Headers @{"Cache-Control"="no-cache"}
    Write-Host "Servidor /health OK"
    Write-Host "Backend build: $($health.runtime_build)"
    Write-Host "UI build servidor: $($health.ui_build)"
    Write-Host "PID reportado: $($health.pid)"
    $backendOK = ($health.runtime_build -eq "mark-viii-identity-confirm-v1")
    $buildOK = ($health.ui_build -eq $localBuild)
    if ($backendOK -and $buildOK) {
        Write-Host "BACKEND y BUILD COINCIDEN" -ForegroundColor Green
    } else {
        Write-Host "ALERTA: backend antiguo, ajeno o dist distinto. No basta con compilar." -ForegroundColor Yellow
    }
} catch {
    Write-Host "ERROR: no hay backend accesible en $base : $($_.Exception.Message)" -ForegroundColor Red
}
try {
    $response = Invoke-WebRequest -UseBasicParsing -Uri "$base/?jarvis_probe=$localBuild" -TimeoutSec 4 -Headers @{"Cache-Control"="no-cache, no-store"}
    $html = [string]$response.Content
    $match = ($html -eq $localText)
    $mark = $html.Contains('MARK VIII / REACT')
    Write-Host "Pagina / coincide con React local: $match"
    Write-Host "Pagina / contiene MARK VIII: $mark"
    if (-not $match -or -not $mark) {
        Write-Host "ALERTA: la ventana apunta a una interfaz ANTIGUA o a otro servidor." -ForegroundColor Yellow
    }
} catch {
    Write-Host "ERROR: no se pudo leer / : $($_.Exception.Message)" -ForegroundColor Red
}
try {
    $connections = @(Get-NetTCPConnection -LocalPort 47821 -State Listen -ErrorAction Stop)
    foreach ($connection in $connections) {
        $serverPid = [int]$connection.OwningProcess
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $serverPid" -ErrorAction Stop
        Write-Host "Puerto 47821 PID: $serverPid"
        Write-Host "Proceso: $($process.Name)"
        Write-Host "Ejecutable: $($process.ExecutablePath)"
        Write-Host "Comando: $($process.CommandLine)"
    }
} catch {
    Write-Host "No se pudo consultar el proceso del puerto (o el puerto esta libre)."
}
try {
    $status = Invoke-RestMethod -Uri "$base/onboarding/status" -TimeoutSec 4
    Write-Host "Onboarding estado: $($status.status)"
    Write-Host "Onboarding disponible: $($status.available)"
    Write-Host "Nombre guardado en onboarding: $($status.user_name)"
    Write-Host "Progreso: $($status.progress_percent)"
} catch {
    Write-Host "Onboarding status no accesible: $($_.Exception.Message)" -ForegroundColor Yellow
}
Write-Host "=== FIN DIAGNOSTICO ==="

# Build only. No serial port is opened and no upload target is invoked.
param(
    [ValidateSet("esp32s3", "esp32s3_n16r8")]
    [string]$Environment = "esp32s3"
)
$ErrorActionPreference = "Stop"
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$venv = Join-Path $project ".local\pio-venv\Scripts\platformio.exe"
if (-not (Test-Path -LiteralPath $venv)) {
    throw "Install PlatformIO in .local\pio-venv first. See docs/entrypoints.md."
}
$drive = @("Q:", "R:", "S:", "T:", "U:", "V:", "W:") |
    Where-Object { -not (Test-Path -LiteralPath "$_\") } | Select-Object -First 1
if (-not $drive) { throw "No spare build drive" }
$oldCore = $env:PLATFORMIO_CORE_DIR
$oldBuild = $env:PLATFORMIO_BUILD_DIR
$oldTelemetry = $env:PLATFORMIO_SETTING_ENABLE_TELEMETRY
subst.exe $drive $project
if ($LASTEXITCODE -ne 0) { throw "Cannot map the temporary build path" }
try {
    Push-Location -LiteralPath "$drive\"
    try {
        $env:PLATFORMIO_CORE_DIR = "$drive\.local\pio-core"
        $env:PLATFORMIO_BUILD_DIR = "$drive\.local\pio-build-s3"
        $env:PLATFORMIO_SETTING_ENABLE_TELEMETRY = "no"
        & "$drive\.local\pio-venv\Scripts\platformio.exe" run --project-dir "$drive\firmware" --environment $Environment --jobs 3
        if ($LASTEXITCODE -ne 0) { throw "ESP32-S3 build failed" }
    } finally {
        Pop-Location
    }
} finally {
    $env:PLATFORMIO_CORE_DIR = $oldCore
    $env:PLATFORMIO_BUILD_DIR = $oldBuild
    $env:PLATFORMIO_SETTING_ENABLE_TELEMETRY = $oldTelemetry
    subst.exe $drive /D
}

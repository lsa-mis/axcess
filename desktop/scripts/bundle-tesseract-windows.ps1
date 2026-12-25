$ErrorActionPreference = "Stop"

$desktopDirectory = Split-Path -Parent $PSScriptRoot
$destination = Join-Path $desktopDirectory "ocr-runtime"
$candidateRoots = @(
    $env:TESSERACT_ROOT,
    (Join-Path $env:ProgramFiles "Tesseract-OCR"),
    (Join-Path ${env:ProgramFiles(x86)} "Tesseract-OCR")
) | Where-Object { $_ }

$command = Get-Command tesseract.exe -ErrorAction SilentlyContinue
if ($command) {
    $candidateRoots = @((Split-Path -Parent $command.Source)) + $candidateRoots
}

$source = $candidateRoots |
    Where-Object { Test-Path (Join-Path $_ "tesseract.exe") } |
    Select-Object -First 1

if (-not $source) {
    throw "Tesseract is required to build the Windows desktop app (choco install tesseract)."
}

if (Test-Path $destination) {
    Remove-Item $destination -Recurse -Force
}

$binaryDestination = Join-Path $destination "bin"
$shareDestination = Join-Path $destination "share"
New-Item $binaryDestination -ItemType Directory -Force | Out-Null
New-Item $shareDestination -ItemType Directory -Force | Out-Null

Copy-Item (Join-Path $source "tesseract.exe") $binaryDestination
Get-ChildItem $source -Filter "*.dll" -File | Copy-Item -Destination $binaryDestination
Copy-Item (Join-Path $source "tessdata") $shareDestination -Recurse

# The English language file. The installer does not contain it: it downloads it
# while it installs, and a silent install hides a failed download and reports
# success. That stopped the Windows build on 2026-12-25 (run 305 of "Desktop
# test build"). So it is downloaded here, with retries, and checked.
# - Always, not only when it is missing, so that every build tries this code.
# - Not by installing again: the installer's source shows that it then opens
#   the old uninstaller's window, and nobody is there to press its button.
# The checksum is the one Homebrew pins, so the macOS app has the same file.
# "curl.exe", because "curl" is another command in Windows PowerShell.
$languageFile = Join-Path $shareDestination "tessdata\eng.traineddata"
$languageUrl = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata"
$languageSha256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
& curl.exe --fail --location --no-progress-meter --max-time 120 `
    --retry 5 --retry-delay 30 --retry-all-errors `
    --output $languageFile $languageUrl
if ($LASTEXITCODE -ne 0) {
    throw "Tesseract's English language file could not be downloaded from $languageUrl."
}
if ((Get-FileHash $languageFile -Algorithm SHA256).Hash -ne $languageSha256) {
    throw "Tesseract's English language file from $languageUrl does not match its checksum."
}

$bundledTesseract = Join-Path $binaryDestination "tesseract.exe"
$env:TESSDATA_PREFIX = Join-Path $shareDestination "tessdata"
$env:PATH = "$binaryDestination;$env:PATH"
& $bundledTesseract --version
if ($LASTEXITCODE -ne 0) {
    throw "The bundled Tesseract executable failed its relocation check."
}

Write-Host "Bundled Windows Tesseract runtime at $destination"

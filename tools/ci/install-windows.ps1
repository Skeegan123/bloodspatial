# Unpack the pinned x64 tools into a new directory. No machine-wide changes.
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference = 'Stop'
$root = (New-Item -ItemType Directory -Path $Destination).FullName

function Install-CheckedArchive([string]$Name, [string]$Url, [string]$Digest) {
    $archive = Join-Path $root "$Name.zip"
    curl.exe --proto '=https' --proto-redir '=https' -fsSL --retry 3 $Url -o $archive
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Digest) {
        throw "Download or SHA-256 check failed for $Name"
    }
    $target = New-Item -ItemType Directory -Path (Join-Path $root $Name)
    tar.exe -xf $archive -C $target.FullName
    if ($LASTEXITCODE -ne 0) { throw "Cannot unpack $Name" }
}

Install-CheckedArchive blood `
    'https://github.com/anomalyco/blood/releases/download/v0.0.22/blood-0.0.22-windows-x86_64.zip' `
    '52292dd17861f8f33edab7b8f395e52487d184c5da01c6e2392d2cb2132cfbff'
Install-CheckedArchive openblas `
    'https://github.com/OpenMathLib/OpenBLAS/releases/download/v0.3.34/OpenBLAS-0.3.34-x64.zip' `
    'e9cb6134541f36c27346d5fc5995652f060fba227cebbbabcbda5a5a44d7c76b'

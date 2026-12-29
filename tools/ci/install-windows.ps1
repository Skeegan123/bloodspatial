# Unpack the pinned x64 Blood toolchain into a new directory. No machine-wide changes.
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
    'https://github.com/anomalyco/blood/releases/download/v0.0.26/blood-0.0.26-windows-x86_64.zip' `
    '99ce754484151e748bb0a02d67c5e2889c25ba56f1b1a805a28bc4d96d3f3cbb'

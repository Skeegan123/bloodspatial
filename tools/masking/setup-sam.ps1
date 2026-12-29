# Run in the x64 developer shell used for bsfm. Sets this shell's environment only.
[CmdletBinding()]
param(
    [string]$Bin,
    [string]$Models = "$HOME\BloodSpatial\Models",
    [switch]$BasePlus,
    [switch]$Cpu
)
$ErrorActionPreference = 'Stop'
if (!$Bin) { $Bin = "$PSScriptRoot\..\..\bin" }
$Bin = (Resolve-Path -LiteralPath $Bin).Path
$modelsRoot = [IO.Path]::GetFullPath($Models)
$catalog = & "$Bin\bsfm.exe" mask-all --models | ConvertFrom-Json
if ($LASTEXITCODE -or !$catalog.tiny -or !$catalog.base_plus) { throw 'Build the native SAM version of bsfm first.' }

function Save-VerifiedMaskFile([string]$Url, [string]$Path, [string]$Sha) {
    if ($Sha -notmatch '^[0-9a-f]{64}$') { throw "Missing digest for $Path" }
    if (Test-Path -LiteralPath $Path) {
        if ((Get-FileHash -LiteralPath $Path).Hash -ne $Sha) { throw "Unexpected existing file at $Path" }
        return
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Path) | Out-Null
    $part = "$Path.$([Guid]::NewGuid()).part"
    curl.exe --fail --location --silent --show-error --retry 2 --output $part $Url
    if ($LASTEXITCODE -or (Get-FileHash -LiteralPath $part).Hash -ne $Sha) {
        throw "Download or digest check failed at $part"
    }
    [IO.File]::Move($part, $Path)
}

function Expand-MaskSdk([string]$Name, [string]$Version, [string]$Sha) {
    $zip = "$Bin\sam-sdk\$Name-$Version.zip"
    $url = "https://api.nuget.org/v3-flatcontainer/$Name/$Version/$Name.$Version.nupkg"
    Save-VerifiedMaskFile $url $zip $Sha
    $folder = "$Bin\sam-sdk\$Name-$Version"
    Expand-Archive -LiteralPath $zip -DestinationPath $folder -Force
    return $folder
}

$ort = Expand-MaskSdk 'microsoft.ml.onnxruntime.directml' '1.22.1' '210823f9932f81f222e2d05d04531d948a4d75dbf527dfb94195ad61371ab728'
$dml = Expand-MaskSdk 'microsoft.ai.directml' '1.15.4' '4e7cb7ddce8cf837a7a75dc029209b520ca0101470fcdf275c1f49736a3615b9'
$lib = "$ort\runtimes\win-x64\native"
$target = "$Bin\sam"
New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item -LiteralPath "$lib\onnxruntime.dll", "$dml\bin\x64-win\DirectML.dll" -Destination $target
clang -std=c11 -O3 -shared -DBSFM_DIRECTML "-I$ort\build\native\include" `
    "$PSScriptRoot\..\..\apps\cli\native\onnx\sam.c" "$lib\onnxruntime.lib" `
    -ld3d12 -ldxguid "$dml\bin\x64-win\DirectML.lib" -o "$target\sam.dll"
if ($LASTEXITCODE) { throw 'SAM adapter build failed.' }

function Install-SamWeights($Files, [string]$Size, [string]$Revision) {
    foreach ($file in $Files) {
        $leaf = [IO.Path]::GetFileName($file.name)
        $url = if ($leaf -eq 'yolox_s.onnx') {
            "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/$leaf"
        } else {
            "https://huggingface.co/onnx-community/sam2.1-hiera-$Size-ONNX/resolve/$Revision/onnx/$leaf"
        }
        Save-VerifiedMaskFile $url "$modelsRoot\$($file.name)" $file.hash
    }
}

Install-SamWeights $catalog.tiny 'tiny' 'b9034919d2d898944252ac8984061e0efa48ed21'
if ($BasePlus) { Install-SamWeights $catalog.base_plus 'base-plus' 'd5b7de42af8e81934c516f391925cc7aad95f507' }
$env:BSFM_SAM_LIBRARY = "$target\sam.dll"
$env:BSFM_SAM2_MODELS = $modelsRoot
$env:BSFM_SAM_DEVICE = if ($Cpu) { 'cpu' } else { 'directml' }
$available = & "$Bin\bsfm.exe" mask-all --models | ConvertFrom-Json
if ($LASTEXITCODE -or $available.walk -notcontains 'sam-tiny' -or ($BasePlus -and $available.walk -notcontains 'sam')) {
    throw 'bsfm did not discover the installed models.'
}
Write-Output "Available masking modes in this shell include $($available.prepared -join ', ')."

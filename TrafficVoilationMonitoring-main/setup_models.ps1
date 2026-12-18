$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$weightsDir = Join-Path $PSScriptRoot 'weights'
New-Item -ItemType Directory -Force -Path $weightsDir | Out-Null

$models = @(
    @{
        Name = 'helmet.pt'
        Url = 'https://huggingface.co/iam-tsr/yolov8n-helmet-detection/resolve/04522104ab3f95c6bc09224c2fcf40e43b846eb2/best.pt'
        Repo = 'iam-tsr/yolov8n-helmet-detection (MIT)'
        Sha256 = 'C8EB324E365CF4FAEAB491D9CC301535EC745171B55E8B1ACADEA62BE5101A9D'
    },
    @{
        Name = 'license_plate.pt'
        Url = 'https://huggingface.co/Koushim/yolov8-license-plate-detection/resolve/9aaa5cd/best.pt'
        Repo = 'Koushim/yolov8-license-plate-detection (MIT)'
        Sha256 = '2D95861825BB4184404344C9CF809F40FD31DBA785FE54E8BA5B9A3583789822'
    }
)

foreach ($model in $models) {
    $target = Join-Path $weightsDir $model.Name
    $download = "$target.download"
    if ((Test-Path $target) -and (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -eq $model.Sha256) {
        Write-Host "$($model.Name) already exists; keeping it."
        continue
    }
    Write-Host "Downloading $($model.Name) from $($model.Repo)..."
    Invoke-WebRequest -Uri $model.Url -OutFile $download
    $actualHash = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash
    if ($actualHash -ne $model.Sha256) {
        Remove-Item -LiteralPath $download -Force
        throw "SHA256 verification failed for $($model.Name)."
    }
    Move-Item -LiteralPath $download -Destination $target -Force
}
Write-Host 'Model downloads complete. best.pt in the repository root still takes priority.'

<#
.SYNOPSIS
  Update the '剪影' photo gallery from images in source/images/silhouette/.

.DESCRIPTION
  1. Scans source/images/silhouette/ for photos
  2. Regenerates source/_data/masonry.yml (Redefine masonry gallery)
     and source/_posts/剪影.md (category '剪影')
  3. Optionally builds and publishes the site

.EXAMPLE
  .\bin\gallery.ps1               # update gallery data + build
  .\bin\gallery.ps1 -Publish       # update + build + publish online
#>
param([switch]$Publish)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "C:\Users\lux\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if (-not (Test-Path $py)) { $py = (Get-Command python).Source }

Write-Host "[1/3] Scanning photos ..." -ForegroundColor Cyan
& $py tools\build_gallery.py
if ($LASTEXITCODE -ne 0) { throw "Gallery build failed." }

if (-not $Publish) {
  Write-Host "[2/3] Building site ..." -ForegroundColor Cyan
  & npm run build
  if ($LASTEXITCODE -ne 0) { throw "Hexo build failed." }
  Write-Host "Done. Run .\bin\publish.ps1 when ready to go online." -ForegroundColor Green
  exit 0
}

Write-Host "[2/3] Publishing ..." -ForegroundColor Cyan
& "$PSScriptRoot\publish.ps1" -Message "update 剪影 gallery"
if ($LASTEXITCODE -ne 0) { throw "Publish failed." }
Write-Host "[3/3] Done." -ForegroundColor Green

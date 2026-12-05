$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Cannot create build environment' }
& .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Cannot install build dependencies' }
$version = (& .\.venv\Scripts\python.exe -c 'import core; print(core.VERSION)').Trim()
$dist = Join-Path "dist\$version" 'NFSExtractor'
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --console --name NFSExtractor --distpath "dist\$version" --workpath "build\$version" --paths vendor/tools app.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Copy-Item -LiteralPath LICENSE,THIRD_PARTY.md,README.md -Destination $dist
New-Item -ItemType Directory -Path "$dist\vendor","$dist\dictionaries\builtin" -Force | Out-Null
Copy-Item -LiteralPath vendor\LICENSE -Destination "$dist\vendor\LICENSE"
Copy-Item -Path dictionaries\builtin\*.txt.gz -Destination "$dist\dictionaries\builtin"
Write-Host "Built: $dist\NFSExtractor.exe"

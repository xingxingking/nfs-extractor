$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Cannot create build environment' }
& .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Cannot install build dependencies' }
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --console --name NFSExtractor --paths vendor/tools app.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Copy-Item -LiteralPath LICENSE,THIRD_PARTY.md,README.md -Destination dist\NFSExtractor
New-Item -ItemType Directory -Path dist\NFSExtractor\vendor -Force | Out-Null
Copy-Item -LiteralPath vendor\LICENSE -Destination dist\NFSExtractor\vendor\LICENSE
New-Item -ItemType Directory -Path dist\NFSExtractor\dictionaries\builtin -Force | Out-Null
Copy-Item -Path dictionaries\builtin\*.txt.gz -Destination dist\NFSExtractor\dictionaries\builtin
Write-Host 'Built: dist\NFSExtractor\NFSExtractor.exe'

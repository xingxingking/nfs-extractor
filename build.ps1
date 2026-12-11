$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$buildTemp = New-Item -ItemType Directory -Path '.local\build-temp' -Force
$env:TEMP = $buildTemp.FullName
$env:TMP = $buildTemp.FullName
$env:PYINSTALLER_CONFIG_DIR = Join-Path $buildTemp.FullName 'pyinstaller'
$env:PIP_NO_CACHE_DIR = '1'
if (!(Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create build environment' }
}
& .\.venv\Scripts\python.exe -B -c "import tkinter; tkinter.Tcl()"
if ($LASTEXITCODE -ne 0) { throw 'Python with Tcl/Tk is required to build the desktop executable' }
& .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Cannot install build dependencies' }
$version = (& .\.venv\Scripts\python.exe -c 'import core; print(core.VERSION)').Trim()
$dist = Join-Path "dist\$version" 'NFSExtractor'
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --console --name NFSExtractor --distpath "dist\$version" --workpath "build\$version" --paths vendor/tools app.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'Windows .NET Framework C# compiler is required' }
$matcher = Join-Path $buildTemp.FullName 'TailMatcher.exe'
& $compiler /nologo /optimize+ /target:exe "/out:$matcher" tail_matcher.cs
if ($LASTEXITCODE -ne 0) { throw 'Cannot build filename matcher' }
Copy-Item -LiteralPath $matcher -Destination $dist
Copy-Item -LiteralPath LICENSE,THIRD_PARTY.md,README.md -Destination $dist
New-Item -ItemType Directory -Path "$dist\vendor","$dist\dictionaries\builtin" -Force | Out-Null
Copy-Item -LiteralPath vendor\LICENSE -Destination "$dist\vendor\LICENSE"
Copy-Item -Path dictionaries\builtin\*.txt.gz -Destination "$dist\dictionaries\builtin"
Write-Host "Built: $dist\NFSExtractor.exe"

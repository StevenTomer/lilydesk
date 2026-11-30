# Builds lilydesk's Windows installer into packaging\windows\build\out:
# downloads Neovim and LilyPond (pinned, checked by SHA-256), freezes lilydesk
# with PyInstaller and packs it all with Inno Setup.
# Run from the repository root, with lilydesk and pyinstaller installed:
#   pwsh packaging/windows/build.ps1
$ErrorActionPreference = "Stop"
$here = "packaging\windows"
$build = "$here\build"
New-Item -ItemType Directory -Force $build | Out-Null

$pins = @(
  @{ name = "nvim"; url = "https://github.com/neovim/neovim/releases/download/v0.11.6/nvim-win64.zip";
     sha = "90fc6d7cdf3d3388737caab1e2c554aa24b468f3a5cc38ef63857ddf1103513c"; top = "nvim-win64" },
  @{ name = "lilypond"; url = "https://gitlab.com/lilypond/lilypond/-/releases/v2.26.0/downloads/lilypond-2.26.0-mingw-x86_64.zip";
     sha = "14ddddc233b469ef60d4ffc1c7f35520f15ac6b58e38cab458c60bdcc3af650c"; top = "lilypond-2.26.0" }
)
foreach ($p in $pins) {
  $zip = "$build\$($p.name).zip"
  if (-not (Test-Path $zip) -or (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $p.sha) {
    Write-Host "Downloading $($p.url)"
    Invoke-WebRequest $p.url -OutFile $zip
  }
  $got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $p.sha) { throw "$($p.url): SHA-256 $got, expected $($p.sha)" }
  $tmp = "$build\$($p.name)-unpacked"
  Remove-Item -Recurse -Force $tmp, "$build\$($p.name)" -ErrorAction SilentlyContinue
  Expand-Archive $zip -DestinationPath $tmp
  Move-Item "$tmp\$($p.top)" "$build\$($p.name)"
  Remove-Item -Recurse -Force $tmp
}

python $here\make_icon.py
Remove-Item -Recurse -Force "$build\lilydesk", "build\lilydesk" -ErrorAction SilentlyContinue
pyinstaller --noconfirm --distpath $build --workpath "$build\pyi" $here\lilydesk.spec
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed" }

$version = (Select-String -Path pyproject.toml -Pattern '^version = "(.*)"').Matches[0].Groups[1].Value
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc "/DAppVersion=$version" "/DLilyPondVersion=2.26.0" "$here\lilydesk.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-ChildItem "$build\out"

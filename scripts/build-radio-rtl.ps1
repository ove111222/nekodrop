# Builds the Realtek RTL8852CE user-mode radio daemon (winawdl_radio.exe,
# backed by raph559/devourer) into build\rtlradio and runs its offline unit
# tests. Links statically against MSVC runtime (/MT) and vcpkg x64-windows-static
# so the target PC needs neither vcruntime140.dll nor libusb-1.0.dll.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\toolchain.ps1"

$repo = Split-Path $PSScriptRoot -Parent
$tools = Initialize-Toolchain
$winawdl = Join-Path $repo 'third_party\winawdl'
$radioSrc = Join-Path $winawdl 'radio'
$devourerSrc = Join-Path $winawdl 'upstream\devourer'

if (-not (Test-Path (Join-Path $radioSrc 'CMakeLists.txt'))) {
  throw "winawdl radio sources missing at $radioSrc`: run scripts\fetch-deps.ps1 first."
}
if (-not (Test-Path (Join-Path $devourerSrc 'CMakeLists.txt'))) {
  throw "devourer sources missing at $devourerSrc`: run scripts\fetch-deps.ps1 first."
}
$fw8852a = Join-Path $repo 'third_party\linux-firmware-rtw8852a\rtw8852a_fw.bin'
if (-not (Test-Path $fw8852a)) {
  throw "RTL8852AE firmware missing at $fw8852a`: run scripts\fetch-deps.ps1 first."
}

# nekodrop's change to the radio: it reports the phone's 5 GHz AWDL channel (#32).
& python -I "$PSScriptRoot\patch-radio-rtl.py" $winawdl
if ($LASTEXITCODE -ne 0) { throw 'RTL radio patch failed' }

# Kestrel USB transport (--usb vid:pid) and the TP-Link RTL8832CU id.
& python -I "$PSScriptRoot\patch-radio-usb.py" $winawdl
if ($LASTEXITCODE -ne 0) { throw 'RTL USB radio patch failed' }

# RTL8822CE (10EC:C822): the die's own bring-up on the same 88xx ring plane (#437).
# Runs after the two patches above.
& python -I "$PSScriptRoot\patch-radio-c822.py" $winawdl
if ($LASTEXITCODE -ne 0) { throw 'RTL8822CE patch failed' }

# RTL8852AE (10EC:8852 / A85A): runs last so upstream patchers keep exact context anchors.
& python -I "$repo\rtl8852a\patch_8852a.py" $winawdl
if ($LASTEXITCODE -ne 0) { throw 'RTL8852AE patch failed' }

$vcpkgCandidates = New-Object System.Collections.Generic.List[string]
foreach ($c in $env:VCPKG_ROOT, $env:VCPKG_INSTALLATION_ROOT, 'C:\vcpkg') {
  if ($c) { $vcpkgCandidates.Add($c) }
}
if ($tools.VsRoot) {
  $vcpkgCandidates.Add((Join-Path $tools.VsRoot 'VC\vcpkg'))
}
foreach ($pf in $env:ProgramFiles, ${env:ProgramFiles(x86)}) {
  if (-not $pf) { continue }
  foreach ($edition in 'Enterprise', 'Professional', 'Community', 'BuildTools') {
    $vcpkgCandidates.Add((Join-Path $pf "Microsoft Visual Studio\2022\$edition\VC\vcpkg"))
  }
}

$vcpkgRoot = $null
foreach ($c in $vcpkgCandidates) {
  if ((Test-Path (Join-Path $c 'vcpkg.exe')) -and (Test-Path (Join-Path $c 'scripts\buildsystems\vcpkg.cmake'))) {
    $vcpkgRoot = $c
    break
  }
}
if (-not $vcpkgRoot) {
  throw "vcpkg not found (need vcpkg.exe and scripts\buildsystems\vcpkg.cmake). Checked: $($vcpkgCandidates -join ', ')"
}
$env:VCPKG_ROOT = $vcpkgRoot

# A stale VCPKG_DEFAULT_BINARY_CACHE (pointing at a directory that no longer
# exists) fails vcpkg install outright. Fall back to a build-local cache.
if ($env:VCPKG_DEFAULT_BINARY_CACHE -and
    -not (Test-Path $env:VCPKG_DEFAULT_BINARY_CACHE)) {
  Write-Warning "VCPKG_DEFAULT_BINARY_CACHE '$env:VCPKG_DEFAULT_BINARY_CACHE' does not exist; using a build-local cache."
  $env:VCPKG_DEFAULT_BINARY_CACHE = Join-Path $repo 'build\vcpkg-archives'
  New-Item -ItemType Directory -Force $env:VCPKG_DEFAULT_BINARY_CACHE | Out-Null
}

$build = Join-Path $repo 'build\rtlradio'
& $tools.CMake -S $radioSrc -B $build -G Ninja `
  "-DCMAKE_MAKE_PROGRAM=$($tools.Ninja)" `
  "-DCMAKE_C_COMPILER=$($tools.Cl)" `
  "-DCMAKE_CXX_COMPILER=$($tools.Cl)" `
  -DCMAKE_BUILD_TYPE=Release `
  "-DCMAKE_TOOLCHAIN_FILE=$vcpkgRoot\scripts\buildsystems\vcpkg.cmake" `
  "-DVCPKG_MANIFEST_DIR=$winawdl\deps" `
  -DVCPKG_TARGET_TRIPLET=x64-windows-static `
  -DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded
if ($LASTEXITCODE -ne 0) { throw "cmake configure failed ($LASTEXITCODE)" }

& $tools.CMake --build $build --target winawdl_radio pcieprobe block_ack_test reorder_buffer_test outgoing_session_test dma_address_test rtl8852a_test
if ($LASTEXITCODE -ne 0) { throw "build failed ($LASTEXITCODE)" }

foreach ($test in 'block_ack_test.exe', 'reorder_buffer_test.exe', 'outgoing_session_test.exe', 'dma_address_test.exe', 'rtl8852a_test.exe') {
  & (Join-Path $build $test)
  if ($LASTEXITCODE -ne 0) { throw "$test failed ($LASTEXITCODE)" }
}

$exe = Join-Path $build 'winawdl_radio.exe'
if (-not (Test-Path $exe)) { throw "expected binary missing: $exe" }
Get-ChildItem $build -Filter *.exe | Select-Object Name, Length

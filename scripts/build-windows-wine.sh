#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
    echo 'The Wine build requires a Linux x86-64 runner.' >&2
    exit 1
fi
for tool in wine winepath wineserver curl unzip sha256sum tar zstd; do
    if ! command -v "$tool" >/dev/null; then
        echo "Missing build tool $tool" >&2
        exit 1
    fi
done
wine --version

build_tools=$(mktemp -d "${RUNNER_TEMP:-/tmp}/mythlink-wine.XXXXXX")
export WINEPREFIX="$build_tools/prefix" WINEARCH=win64
export WINEDEBUG="${WINEDEBUG:--all}" WINEDLLOVERRIDES='mscoree,mshtml='
export PYTHONIOENCODING=utf-8 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1
# Wine's NUMA affinity API can abort the Intel OpenMP runtime in PyTorch.
export KMP_AFFINITY=disabled
cleanup() {
    wineserver -k >/dev/null 2>&1 || true
    rm -rf -- "$build_tools"
}
trap cleanup EXIT

tsf_compiler="${MYTHLINK_TSF_COMPILER:-$(command -v x86_64-w64-mingw32-g++ || true)}"
if [[ -z "$tsf_compiler" ]]; then
    llvm_mingw='llvm-mingw-20261117-ucrt-ubuntu-22.04-x86_64'
    curl -fsSL --connect-timeout 20 --max-time 180 --retry 2 -o "$build_tools/$llvm_mingw.tar.xz" \
        "https://github.com/mstorsjo/llvm-mingw/releases/download/20261117/$llvm_mingw.tar.xz"
    printf '%s  %s\n' e7a15a49a2ea95e9f3d8a9d0cfabe5052a4b10fb4777cc54de5a8c27b64bb701 \
        "$build_tools/$llvm_mingw.tar.xz" | sha256sum --check
    tar -xf "$build_tools/$llvm_mingw.tar.xz" -C "$build_tools"
    tsf_compiler="$build_tools/$llvm_mingw/bin/x86_64-w64-mingw32-clang++"
fi
tsf_source='native/ProxiMicInputWindows'
mkdir -p .build/windows-ime
tsf_windres="$(dirname "$(command -v "$tsf_compiler")")/x86_64-w64-mingw32-windres"
"$tsf_windres" -I "$tsf_source" -i "$tsf_source/MythlinkTsf.rc" -O coff -o .build/windows-ime/MythlinkTsf.res.o
"$tsf_compiler" -std=c++17 -O2 -static -shared "$tsf_source/TextService.cpp" "$tsf_source/MythlinkTsf.def" \
    .build/windows-ime/MythlinkTsf.res.o -o .build/windows-ime/MythlinkTsf.dll -lole32 -loleaut32 -ladvapi32 -luuid

curl -fsSL --connect-timeout 20 --max-time 180 --retry 2 -o "$build_tools/python.nupkg" \
    https://api.nuget.org/v3-flatcontainer/python/3.11.9/python.3.11.9.nupkg
printf '%s  %s\n' 9283876d58c017e0e846f95b490da3bca0fc0a6ee1134b2870677cfb7eec3c67 \
    "$build_tools/python.nupkg" | sha256sum --check
unzip -q "$build_tools/python.nupkg" 'tools/*' -d "$build_tools"
windows_python="$build_tools/tools/python.exe"
wine "$windows_python" -c 'import platform, sys; assert sys.platform == "win32" and platform.machine().lower() == "amd64"; print(sys.version)'
if [[ -n "${RUNNER_TOOL_CACHE:-}" && -w "$RUNNER_TOOL_CACHE" ]]; then
    pip_cache="$RUNNER_TOOL_CACHE/mythlink-wine-pip"
    mkdir -p "$pip_cache"
    PIP_CACHE_DIR=$(winepath -w "$pip_cache" | tr -d '\r')
    export PIP_CACHE_DIR
fi

inno_installer="${MYTHLINK_INNO_INSTALLER:-}"
if [[ -z "$inno_installer" ]]; then
    inno_installer="$build_tools/innosetup.exe"
    curl -fsSL --connect-timeout 20 --max-time 180 --retry 2 -o "$inno_installer" \
        https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe
fi
printf '%s  %s\n' a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c \
    "$inno_installer" | sha256sum --check
if ! timeout 180s wine "$inno_installer" /SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /PORTABLE=1 \
    '/DIR=C:\InnoSetup' '/LOG=C:\InnoSetupInstall.log'; then
    if [[ -f "$WINEPREFIX/drive_c/InnoSetupInstall.log" ]]; then
        tail -n 40 "$WINEPREFIX/drive_c/InnoSetupInstall.log" >&2
    fi
    exit 1
fi
iscc="$WINEPREFIX/drive_c/InnoSetup/ISCC.exe"
if [[ ! -f "$iscc" ]]; then
    echo 'Inno Setup did not install. Check that Wine can run 32-bit Windows programs.' >&2
    exit 1
fi

version="${MYTHLINK_BUILD_VERSION:-}"
if [[ -z "$version" ]]; then
    version=$(wine "$windows_python" -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])' | tr -d '\r')
fi
MYTHLINK_BUILD_VERSION=$(wine "$windows_python" tools/build_version.py --version "$version" | tr -d '\r')
export MYTHLINK_BUILD_VERSION

wine "$windows_python" -m pip install --upgrade 'pip==26.2.1' 'setuptools==81.0.0' 'wheel==0.48.0'
# Qt 6.10 and newer Windows wheels require the system ICU DLL missing in Wine 9.
wine_constraints="$build_tools/requirements-wine.txt"
sed -E 's/^(PySide6(-Addons|-Essentials)?|shiboken6)==.*/\1==6.9.3/' requirements-windows.lock > "$wine_constraints"
wine_constraints=$(winepath -w "$wine_constraints" | tr -d '\r')
wine "$windows_python" -m pip install -c "$wine_constraints" PySide6-Essentials
QT_QPA_PLATFORM=offscreen WINEDEBUG='-all,err+module,err+seh' wine "$windows_python" -c \
    'from PySide6.QtCore import qVersion; from PySide6.QtWidgets import QApplication; app = QApplication([]); print("Windows Qt ready", qVersion())'
# Resolve PyTorch dependencies from the workflow's PyPI source.
wine "$windows_python" -m pip install --no-deps --index-url https://download.pytorch.org/whl/cpu \
    'torch==2.11.0' 'torchaudio==2.11.0'
wine "$windows_python" -m pip install 'torch==2.11.0' 'torchaudio==2.11.0'
wine "$windows_python" -c 'import torch; assert torch.version.cuda is None; assert torch.ones(256).sum().item() == 256; print("Windows CPU PyTorch ready", torch.__version__)'
wine "$windows_python" -m pip install -c "$wine_constraints" \
    '.[ring,touchpad,asr-streaming-sensevoice,asr-funasr-nano,asr-volcengine,ui]' -r requirements-packaging.txt
wine "$windows_python" tools/install_r1_sdk.py
# Match the pinned native Windows runtime in install-opus-runtime.ps1.
opus_package='mingw-w64-x86_64-opus-1.6.1-1-any.pkg.tar.zst'
curl -fsSL --connect-timeout 20 --max-time 180 --retry 2 -o "$build_tools/$opus_package" \
    "https://mirror.msys2.org/mingw/mingw64/$opus_package"
printf '%s  %s\n' 8ff5a273c811e64c5af4c886b6f5d7a8aefca30ef2c7942a7e0a7e62c49e1c25 \
    "$build_tools/$opus_package" | sha256sum --check
tar -xf "$build_tools/$opus_package" -C "$build_tools" mingw64/bin/libopus-0.dll mingw64/share/licenses/opus/COPYING
install -D -m 644 "$build_tools/mingw64/bin/libopus-0.dll" .runtime/opus/opus.dll
install -D -m 644 "$build_tools/mingw64/share/licenses/opus/COPYING" .runtime/opus/COPYING.libopus
wine "$windows_python" -m PyInstaller --noconfirm --clean 'packaging\mythlink.spec'

if ! PROXIMIC_DATA_HOME='C:\Mythlink-build-check' wine dist/Mythlink/Mythlink.exe --self-check-package; then
    diagnostic_log="$WINEPREFIX/drive_c/Mythlink-build-check/logs/diagnostic.log"
    if [[ -f "$diagnostic_log" ]]; then
        tail -n 80 "$diagnostic_log" >&2
    fi
    exit 1
fi
echo 'Windows application self-check passed.'
wine "$iscc" "/DMyAppVersion=$MYTHLINK_BUILD_VERSION" 'packaging\windows\MythlinkInput.iss'
wine "$iscc" /DWineBuild=1 "/DMyAppVersion=$MYTHLINK_BUILD_VERSION" 'packaging\windows\Mythlink.iss'
installer="dist/installer/Mythlink-$MYTHLINK_BUILD_VERSION-windows-x64-setup.exe"
test -s "$installer"
sha256sum "$installer"

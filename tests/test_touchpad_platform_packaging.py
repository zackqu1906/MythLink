"""Exercise platform branches in the real packaging recipe without building ASR."""
from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import tomllib

import pytest
from packaging.requirements import Requirement


@pytest.mark.parametrize('system', ['Darwin', 'Windows'])
def test_touchpad_libraries_match_platform_and_ring_sdks(system, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    hooks = ModuleType('PyInstaller.utils.hooks')
    calls = []
    hooks.collect_data_files = lambda name, includes=(), **kwargs: [(item, name) for item in includes]
    hooks.collect_submodules = lambda name, **kwargs: []
    hooks.copy_metadata = lambda *args, **kwargs: []
    def dynamic(package):
        calls.append(package)
        return [(package + '-native', package)]
    hooks.collect_dynamic_libs = dynamic
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils.hooks', hooks)
    monkeypatch.setitem(sys.modules, 'platform', SimpleNamespace(system=lambda: system))
    r1 = ModuleType('ring_python_sdk_r1')
    r1.__spec__ = ModuleSpec(r1.__name__, loader=None)
    monkeypatch.setitem(sys.modules, r1.__name__, r1)
    funasr = ModuleType('funasr')
    funasr.__spec__ = ModuleSpec('funasr', loader=None, origin=str(root / 'third_party/Fun-ASR/funasr/__init__.py'))
    monkeypatch.setitem(sys.modules, funasr.__name__, funasr)
    tsf_dll = root / '.build/windows-ime/MythlinkTsf.dll'
    llama = 'llama-cpp-b10516-macos-arm64'
    llama_root = root / '.runtime' / llama
    build_inputs = {
        tsf_dll, root / '.runtime/node/bin/node', llama_root / 'llama-server',
        root / '.runtime/opus/lib/libopus.0.dylib', root / '.runtime/opus/opus.dll',
        root / '.runtime/opus/COPYING.libopus',
    }
    is_file = Path.is_file
    iterdir = Path.iterdir
    monkeypatch.setattr(Path, 'is_file', lambda path: path in build_inputs or is_file(path))
    monkeypatch.setattr(Path, 'iterdir', lambda path: iter([path / 'llama-server', path / 'libllama.0.dylib'])
                        if path == llama_root else iterdir(path))
    webengine = 'PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/Resources'
    binaries = {
        'onnxruntime/capi/libonnxruntime.1.21.0.dylib',
        f'{llama}/libllama.0.dylib',
    }
    datas = {
        '_sounddevice_data/portaudio-binaries/libportaudio64bit.dll',
        f'{webengine}/qtwebengine_devtools_resources.pak',
        f'{webengine}/v8_context_snapshot.x86_64.bin',
    }
    required_binaries = {
        'onnxruntime/capi/onnxruntime_pybind11_state.so',
        f'{llama}/llama-server',
        'libllama.0.dylib',
    }
    required_datas = {
        '_sounddevice_data/portaudio-binaries/libportaudio.dylib',
        f'{webengine}/v8_context_snapshot.arm64.bin',
        f'{webengine}/qtwebengine_locales/en-US.pak',
    }
    analysis = SimpleNamespace(
        pure=[],
        binaries=[(path, path, 'BINARY') for path in binaries | required_binaries],
        datas=[(path, path, 'DATA') for path in datas | required_datas],
    )
    # Run the recipe with representative hook outputs and skip constructing the executables.
    source = (root/'packaging/mythlink.spec').read_text(encoding='utf8').split('pyz = PYZ(', 1)[0]
    namespace = dict(SPECPATH=str(root/'packaging'), Analysis=lambda *args, **kwargs: analysis)
    exec(compile(source, 'mythlink.spec', 'exec'), namespace)
    assert namespace['hiddenimports'].count('MNN') == 1
    assert namespace['hiddenimports'].count('_mnncengine') == 1
    # Windows also bundles the delivered Raw2 SDK and its ONNX Runtime.
    expected = (['unicorn', 'MNN', 'onnxruntime', 'ring_windows_sdk'] if system == 'Windows'
                else ['ring_mac_sdk', 'unicorn'])
    provider = 'ring_windows_sdk' if system == 'Windows' else 'ring_mac_sdk'
    assert ('assets/*', provider) in namespace['datas']
    assert ('assets/*', 'ring_python_sdk_r1') in namespace['datas']
    assert calls == expected
    for name in expected:
        assert (name+'-native', name) in namespace['binaries']
    assert namespace['hiddenimports'].count('onnxruntime') == 1
    assert ('ring_windows_sdk.model' in namespace['hiddenimports']) is (system == 'Windows')
    assert ((str(tsf_dll), 'windows-ime') in namespace['binaries']) is (system == 'Windows')
    script = root / 'scripts/windows-ime-prototype.ps1'
    assert ((str(script), 'windows-ime') in namespace['datas']) is (system == 'Windows')
    assert {row[0] for row in analysis.binaries} == (
        required_binaries | binaries if system == 'Windows' else required_binaries
    )
    assert {row[0] for row in analysis.datas} == (
        required_datas | datas if system == 'Windows' else required_datas
    )
    upstream = root / 'third_party/streaming-sensevoice'
    dest = 'third_party/streaming-sensevoice'
    streaming_datas = [(Path(path), target) for path, target in namespace['datas'] if target.startswith(dest)]
    if system == 'Darwin':
        assert (upstream / 'LICENSE', dest) in streaming_datas
        assert {path.name for path, _ in streaming_datas} == {
            'LICENSE', '__init__.py', 'sensevoice.py', 'streaming_sensevoice.py',
        }
    else:
        assert streaming_datas == [(upstream, dest)]


def test_r1_wheel_is_selected_from_the_copied_project(monkeypatch, tmp_path):
    from tools import install_r1_sdk

    project = tmp_path / 'source copy'
    wheel_dir = project / 'third_party' / 'r1-sdk'
    wheel_dir.mkdir(parents=True)
    monkeypatch.setattr(install_r1_sdk, '__file__', str(project / 'tools' / 'install_r1_sdk.py'))
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match='Keep exactly one'):
        install_r1_sdk.bundled_wheel()

    original = wheel_dir / 'ring_python_sdk_r1-0.4.1-py3-none-any.whl'
    original.touch()
    assert install_r1_sdk.bundled_wheel() == original.resolve()

    replacement = original.rename(wheel_dir / 'ring_python_sdk_r1-0.5.0-py3-none-any.whl')
    assert install_r1_sdk.bundled_wheel() == replacement.resolve()

    original.touch()
    with pytest.raises(SystemExit, match='Keep exactly one'):
        install_r1_sdk.bundled_wheel()


def test_mac_touchpad_dependencies_keep_existing_versions():
    root = Path(__file__).resolve().parents[1]
    with (root/'pyproject.toml').open('rb') as stream:
        extras = tomllib.load(stream)['project']['optional-dependencies']
    requirements = [Requirement(value) for value in extras['touchpad']]
    active = {row.name: str(row.specifier) for row in requirements
              if row.marker is None or row.marker.evaluate(dict(platform_system='Darwin', platform_machine='arm64'))}
    assert active == {'MNN': '==3.6.1', 'pyobjc-framework-Quartz': '>=12.2.2',
                      'pyobjc-framework-ApplicationServices': '>=12.2.2', 'onnxruntime': '==1.21.0'}

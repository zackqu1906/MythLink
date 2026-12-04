# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
import importlib.util
import os
import platform
import runpy
import sys
import tomllib

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata, collect_dynamic_libs


project_root = Path(SPECPATH).parent
source_root = project_root / "src"
sys.path.insert(0, str(source_root))
from proximic_ring.firmware.bundle import load_bundle, prepare_bundle
firmware_override = os.environ.get('MYTHLINK_RING_FIRMWARE', '').strip()
firmware_source = Path(firmware_override).expanduser() if firmware_override else load_bundle().path
firmware_directory = project_root / '.build' / 'ring-firmware'
firmware = prepare_bundle(firmware_source, firmware_directory)
print(f'Bundling ring firmware: {firmware.version} SHA256={firmware.sha256}')
app_version = tomllib.loads((project_root / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
if os.environ.get('MYTHLINK_BUILD_VERSION', app_version) != app_version:
    raise ValueError('Build version differs from pyproject.toml; restart the build with the intended version.')
version_file = project_root / '.build/package-version.txt'
version_file.parent.mkdir(parents=True, exist_ok=True)
version_file.write_text(app_version, encoding='utf-8')
streaming_root = project_root / "third_party" / "streaming-sensevoice"
funasr_root = project_root / "third_party" / "Fun-ASR"
workflow_policy = runpy.run_path(str(project_root / 'packaging/legacy_workflows.py'))
legacy_excludes = workflow_policy['excluded_modules'](source_root)
if importlib.util.find_spec('ring_python_sdk_r1') is None:
    raise RuntimeError('Install the project R1 wheel with tools/install_r1_sdk.py before building.')

datas = [item for item in collect_data_files("proximic_ring", excludes=["assets/stroke-context-wanxiang.json.gz"])
         if workflow_policy['include_data'](item[0]) and '/assets/firmware/' not in Path(item[0]).as_posix()]
datas += [(str(path), 'proximic_ring/assets/firmware') for path in firmware_directory.iterdir() if path.is_file()]
datas.append((str(version_file), 'proximic_ring'))
# The local ASR tokenizer/model inspects dependency metadata lazily.
datas += copy_metadata("transformers", recursive=True)
datas += collect_data_files("ring_python_sdk", includes=["touchpad/assets/*"])
if platform.system() == 'Darwin':
    datas += collect_data_files("ring_mac_sdk", includes=["assets/*", "licenses/*", "py.typed"])
if platform.system() == 'Windows':
    datas += collect_data_files("ring_windows_sdk", includes=["assets/*", "licenses/*", "py.typed"])
# FunASR's package data includes assets for every model family.  The runtime
# only reads its version file; checkpoints live in the per-user model cache.
datas += collect_data_files("funasr", includes=["version.txt"])
# Fun-ASR-Nano uses SenseVoice's tokenizer. The upstream package initializer
# also imports Whisper transcription and JIT word alignment during discovery.
whisper_package = "funasr.models.sense_voice.whisper_lib"
whisper_dir = whisper_package.replace(".", "/")
funasr_dir = Path(importlib.util.find_spec("funasr").origin).parent
datas += [
    (str(project_root / "packaging/funasr_tokenizer/__init__.py"), whisper_dir),
    (str(funasr_dir / "models/sense_voice/whisper_lib/tokenizer.py"), whisper_dir),
]
streaming_destination = "third_party/streaming-sensevoice"
if platform.system() == 'Darwin':
    datas.append((str(streaming_root / "LICENSE"), streaming_destination))
    datas += [
        (str(path), f"{streaming_destination}/{path.relative_to(streaming_root).parent.as_posix()}")
        for path in sorted((streaming_root / "streaming_sensevoice").rglob("*.py"))
    ]
else:
    datas.append((str(streaming_root), streaming_destination))
datas += [
    (str(funasr_root / "model.py"), "third_party/Fun-ASR"),
    (str(funasr_root / "ctc.py"), "third_party/Fun-ASR"),
    (str(funasr_root / "tools" / "__init__.py"), "third_party/Fun-ASR/tools"),
    (str(funasr_root / "tools" / "utils.py"), "third_party/Fun-ASR/tools"),
]

binaries = []
if platform.system() in {"Darwin", "Windows"}:
    opus_root = project_root / ".runtime" / "opus"
    opus = opus_root / ("lib/libopus.0.dylib" if platform.system() == "Darwin" else "opus.dll")
    opus_license = opus_root / "COPYING.libopus"
    if not opus.is_file() or not opus_license.is_file():
        raise RuntimeError("Missing Opus runtime. Run the project's platform setup or build script.")
    binaries.append((str(opus), "opus"))
    datas.append((str(opus_license), "opus"))
    datas += copy_metadata("opuslib")
if platform.system() == "Darwin":
    binaries += collect_dynamic_libs('ring_mac_sdk')
    node_root = project_root / ".runtime/node"
    if not (node_root / "bin/node").is_file():
        raise RuntimeError("Run bash scripts/install-node-macos.sh before packaging.")
    binaries.append((str(node_root / "bin/node"), "node/bin"))
    datas.append((str(node_root / "LICENSE"), "node"))
    llama_name = "llama-cpp-b10516-macos-arm64"
    llama_root = project_root / ".runtime" / llama_name
    if not (llama_root / "llama-server").is_file():
        raise RuntimeError("Run bash scripts/build-llama-macos.sh before packaging.")
    binaries += [(str(path), llama_name) for path in llama_root.iterdir()
                 if path.name == 'llama-server' or path.suffix == '.dylib']
    datas.append((str(llama_root / "LICENSE"), llama_name))
notices = project_root / "THIRD_PARTY_NOTICES.md"
if notices.is_file():
    datas.append((str(notices), "."))

hiddenimports = collect_submodules("proximic_ring.asr.backends")
hiddenimports += collect_submodules("ring_python_sdk.process")
hiddenimports += collect_submodules('smpclient') + collect_submodules('smp')
datas += collect_data_files('ring_python_sdk_r1', includes=['assets/*'])
binaries += collect_dynamic_libs('unicorn')
hiddenimports += ['unicorn.unicorn_py3.arch.arm64']
if platform.system() == "Darwin":
    hiddenimports += ["Vision", "CoreML", "ring_mac_sdk.model", "onnxruntime"]
if platform.system() in {"Darwin", "Windows"}:
    hiddenimports += ["MNN", "_mnncengine"]
if platform.system() == "Windows":
    tsf_dll = project_root / ".build/windows-ime/MythlinkTsf.dll"
    if not tsf_dll.is_file():
        raise RuntimeError("Build MythlinkTsf.dll before packaging the Windows application.")
    binaries.append((str(tsf_dll), "windows-ime"))
    datas.append((str(project_root / "scripts/windows-ime-prototype.ps1"), "windows-ime"))
    binaries += collect_dynamic_libs("MNN")
    binaries += collect_dynamic_libs("onnxruntime")
    binaries += collect_dynamic_libs("ring_windows_sdk")
    hiddenimports += ["ring_windows_sdk.model", "ring_python_sdk.touchpad.raw2_model", "onnxruntime"]
hiddenimports += [
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "funasr",
    "funasr.auto.auto_model",
    "funasr.frontends.wav_frontend",
    "funasr.models.llm_asr.adaptor",
    "funasr.models.specaug.specaug",
    "funasr.models.sense_voice",
    "tiktoken",
    "funasr.tokenizer.hf_tokenizer",
    "funasr.tokenizer.sentencepiece_tokenizer",
    "funasr.tokenizer.whisper_tokenizer",
    "streaming_sensevoice",
    "transformers",
    "websocket",
    "sounddevice",
    "asr_decoder",
    "online_fbank",
    "modelscope_hub.compat.snapshot_download",
]
# Fun-ASR-Nano embeds Qwen3.  Transformers loads architecture modules lazily,
# so make this one supported architecture explicit instead of bundling every
# Transformers model family.
hiddenimports += collect_submodules("transformers.models.qwen3", on_error="raise")
# AutoTokenizer imports EncoderDecoderConfig even when the checkpoint is a
# single encoder. Keep this shared factory dependency after model pruning.
hiddenimports += collect_submodules("transformers.models.encoder_decoder", on_error="raise")

a = Analysis(
    [str(project_root / "packaging" / "launcher.py")],
    pathex=[str(source_root), str(streaming_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(project_root / "packaging" / "hooks")],
    hooksconfig={},
    runtime_hooks=[],
    excludes=legacy_excludes + [
        "tkinter",
        "matplotlib",
        "IPython",
        "jupyter",
        # Current inference uses torchaudio/kaldi-native-fbank.  librosa is an
        # unused top-level import in FunASR load_utils; the app supplies a
        # narrow compatibility placeholder before importing FunASR.
        "librosa",
        "numba",
        "llvmlite",
        whisper_package,
        "scipy",
        "sklearn",
        "soxr",
        # Training, clustering, plotting, and language-normalization packages
        # are unrelated to the three supported runtime ASR backends.
        "jamo",
        "jaconv",
        "umap",
        "pynndescent",
        "pandas",
        "tensorboardX",
        "pyopenjtalk",
        "sudachipy",
        "sudachidict_core",
        "whisper_normalizer",
        "zhconv",
        "modelscope",
    ],
    module_collection_mode={"funasr": "pyz+py"},
    noarchive=False,
)

# Both ModelScope and Transformers expose enormous TYPE_CHECKING import maps.
# The former is replaced by the focused download shim above.  For the latter,
# retain common runtime code, auto-factory dependencies, and the architectures
# used by Fun-ASR-Nano.
def _used_transformers_model(name):
    normalized = str(name).replace("\\", "/")
    marker = "transformers/models/"
    if marker not in normalized:
        return True
    relative = normalized.split(marker, 1)[1]
    return (
        relative == "__init__.py"
        or relative.startswith("auto/")
        or relative.startswith("qwen3/")
        or relative.startswith("encoder_decoder/")
    )


a.pure = [
    item
    for item in a.pure
    if not str(item[0]).startswith("transformers.models.")
    or str(item[0]).startswith("transformers.models.auto")
    or str(item[0]).startswith("transformers.models.qwen3")
    or str(item[0]).startswith("transformers.models.encoder_decoder")
]
a.datas = [item for item in a.datas if _used_transformers_model(item[0])]

# Binary dependency discovery is conservative for QML and retains frameworks
# belonging only to excluded modules.  None of these are imported by Python or
# QML in Mythlink; the packaged startup probe verifies the final closure.
_UNUSED_QT_FRAMEWORKS = {
    "QtMultimediaWidgets.framework",
    "QtPdf.framework",
    "QtQuick3DUtils.framework",
    "QtQmlXmlListModel.framework",
    "QtStateMachine.framework",
    "QtStateMachineQml.framework",
    "QtVirtualKeyboard.framework",
    "QtVirtualKeyboardQml.framework",
}


def _used_qt_entry(item):
    destination = str(item[0]).replace("\\", "/")
    if any(
        f"/{framework}/" in f"/{destination}/"
        or destination in {framework, framework.removesuffix(".framework")}
        for framework in _UNUSED_QT_FRAMEWORKS
    ):
        return False
    if destination.startswith("PySide6/Qt/plugins/qmltooling/"):
        return False
    if destination.startswith("PySide6/Qt/plugins/imageformats/"):
        return destination.endswith("/libqsvg.dylib")
    if destination.startswith("PySide6/Qt/translations/"):
        filename = destination.rsplit("/", 1)[-1]
        return filename.endswith(("_zh_CN.qm", "_zh_TW.qm"))
    if destination.startswith("PySide6/Qt") and destination.endswith(".abi3.so"):
        return not destination.rsplit("/", 1)[-1].startswith(
            ("QtConcurrent.", "QtDBus.", "QtMultimediaWidgets.")
        )
    if destination.startswith("torch/bin/"):
        return destination.endswith("/torch_shm_manager")
    return True


a.binaries = [item for item in a.binaries if _used_qt_entry(item)]
a.datas = [item for item in a.datas if _used_qt_entry(item)]
if platform.system() == "Darwin":
    def _used_macos_entry(item):
        destination = item[0]
        if destination == "onnxruntime/capi/libonnxruntime.1.21.0.dylib":
            return False
        # PyInstaller rewrites llama-server to resolve these libraries in the Frameworks root.
        if destination.startswith(f"{llama_name}/") and destination.endswith(".dylib"):
            return False
        if destination.startswith("_sounddevice_data/portaudio-binaries/") and destination.endswith(".dll"):
            return False
        if destination.startswith("PySide6/Qt/lib/QtWebEngineCore.framework/"):
            return destination.rsplit("/", 1)[-1] not in {
                "qtwebengine_devtools_resources.pak", "v8_context_snapshot.x86_64.bin",
            }
        return True

    a.binaries = [item for item in a.binaries if _used_macos_entry(item)]
    a.datas = [item for item in a.datas if _used_macos_entry(item)]

# Qt 6 on Windows links to the OS-provided, unsuffixed ICU API. A developer's
# PATH may contain Poppler/Conda ICU binaries with the same filename but
# version-suffixed exports; bundling those makes QtCore fail with WinError 127.
if os.name == "nt":
    foreign_icu = {"icuuc.dll", "icudt78.dll"}
    a.binaries = [
        item for item in a.binaries
        if Path(item[0]).name.lower() not in foreign_icu
    ]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mythlink",
    icon=str(project_root / "packaging/icons/mythlink.ico") if os.name == "nt" else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Mythlink",
)

if platform.system() == "Darwin":
    app = BUNDLE(
        coll,
        name="Mythlink.app",
        icon=str(project_root / "packaging/icons/mythlink.icns"),
        bundle_identifier="com.proximic.voice",
        info_plist={
            "CFBundleDisplayName": "Mythlink",
            "CFBundleURLTypes": [{
                "CFBundleTypeRole": "Editor",
                "CFBundleURLName": "com.proximic.voice.settings",
                "CFBundleURLSchemes": ["mythlink"],
            }],
            "CFBundleShortVersionString": app_version,
            "CFBundleVersion": app_version,
            "LSMinimumSystemVersion": os.environ.get(
                "MACOSX_DEPLOYMENT_TARGET", (project_root / "packaging/macos-target.txt").read_text().strip()),
            # The same executable also runs permission/gesture workers. Start
            # without a Dock icon; ui.main promotes only the normal Qt host.
            "LSUIElement": True,
            "NSBluetoothAlwaysUsageDescription": "Mythlink 使用蓝牙连接智能戒指，接收语音、触摸与手势数据，用于语音输入、鼠标控制和场景操作。",
            "NSBluetoothPeripheralUsageDescription": "Mythlink 使用蓝牙连接智能戒指，接收语音、触摸与手势数据，用于语音输入、鼠标控制和场景操作。",
            "NSMicrophoneUsageDescription": "Mythlink 使用你选定的电脑麦克风采集语音并转写。",
            "NSScreenCaptureUsageDescription": "用于 Ring 窗口选择层的实时预览和用户主动发起的预览验证，不录音、不保存或上传画面。",
        },
    )

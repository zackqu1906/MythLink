from __future__ import annotations

from ..audio.live_audio_settings import AudioConfiguration, LiveAudioSettings

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import traceback
import uuid

from PySide6.QtCore import (
    QAbstractListModel,
    QObject,
    Property,
    QCoreApplication,
    QModelIndex,
    QSettings,
    QTimer,
    QUrl,
    Signal,
    Slot,
    Qt,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from ..asr import ASRBackendCache
from ..asr.backends.bailian import STREAMING_MODEL as BAILIAN_STREAMING_MODEL
from ..asr.funasr_compat import cached_modelscope_snapshot
from ..audio.microphone import SYSTEM_DEFAULT_MICROPHONE, input_device_choices
from ..ring_devices import R1_TAP_ALIASES, matches_tap_gesture, ring_family
from ..voice.app_runtime import (
    ASR_GAIN_DB_DEFAULT,
    ASR_GAIN_DB_MAX,
    ASR_GAIN_DB_MIN,
    DESKTOP_TEXT_INJECTION_SUPPORTED,
    WINDOWS_DESKTOP_INPUT_SUPPORTED,
    RecognitionRuntime,
    RuntimeSettings,
    normalize_funasr_nano_hotwords,
)
from ..desktop.desktop_target import (
    DesktopTargetRef,
    DesktopTextSnapshot,
    macos_texts_equivalent,
)
from ..diagnostics.diagnostic_log import RotatingDiagnosticLog, diagnostic_log_path, diagnostic_run_id, format_record
from ..gestures.gesture_settings import (
    BoundGestureEvent, GestureBindings, GESTURE_LABELS,
    GlobalGestureBindings, GLOBAL_BINDINGS_KEY,
)
from ..gestures.app_gestures import migrate_voice_defaults
from .gestures.app_gesture_controller import AppGestureController, AppGestureEvent, InputSourceGestureEvent
from .voice.voice_history_filter import VoiceHistoryFilter
from .voice.home_statistics import HomeStatistics
from .shared.device_scan import DeviceScanWorker
from .gestures.ring_gesture_controller import ModeGestureEvent, RingGestureController
from ..text_processing.model_packages import install_default_local_model
from ..voice.interaction_associations import (
    ASSOCIATION_ASR,
    ASSOCIATION_LLM,
    ASR_DICTATION_RETRY,
    ASR_INSTRUCTION_RETRY,
    AssociationActionRouter,
    AssociationMember,
    AssociationRecommendation,
    RecentFailureCoordinator,
)
from ..voice.modification_dataset import ModificationDatasetCollector
from ..voice.hotwords import ASR_HOTWORD_BACKENDS
from ..runtime_paths import app_data_root, is_frozen, resource_root
from ..text_processing.service_profiles import (
    TextModelCatalog, editable_service_profiles, load_service, select_service, update_inactive_service,
)
from ..text_processing.model import (TEXT_MODE_POLISH, ROUTED_EDIT_HYBRID, ROUTED_EDIT_ORIGINAL,
    LLM_PROVIDER_BAILIAN,
    ROUTED_EDIT_VARIANT_LABELS, selectable_routed_edit_variant)
from ..text_processing import (
    DEFAULT_LOCAL_BASE_URL,
    DEFAULT_LOCAL_CONTEXT_SIZE,
    DEFAULT_LOCAL_MODEL,
    DEFAULT_LOCAL_MODEL_PATH,
    DEFAULT_LOCAL_REASONING,
    DEFAULT_LOCAL_SERVER_PATH,
    INPUT_MODE_DICTATION,
    INPUT_MODE_EDIT,
    INPUT_ROUTING_AUTO,
    INPUT_ROUTING_MANUAL,
    INPUT_ROUTING_ROUTED_EDIT,
    INPUT_ROUTING_LABELS,
    InputModeRoutingRequest,
    InputModeRoutingResult,
    LLM_PROVIDER_LOCAL,
    LLMSettings,
    LLMTraceCollection,
    TextProcessingRequest,
    TextProcessingResult,
    TextProcessingWorker,
    normalize_input_mode,
    normalize_input_routing_mode,
    normalize_llm_provider,
    validate_edit_target_text,
)
from ..voice.voice_actions import (
    ACTION_CANCEL,
    ACTION_EDIT,
    ACTION_INPUT,
    ACTION_SWITCH_MODE,
    ACTION_UNDO,
    ACTION_REDO,
    ACTION_RETRY_EDIT,
    voice_action_for_gesture,
)


BUNDLED_NEAR_MODEL_VERSION = 3
BUNDLED_NEAR_MODEL_FILENAME = f"ringo-near-v{BUNDLED_NEAR_MODEL_VERSION}.model"
_ASR_DEFAULT_MODELS = {
    "streaming_sensevoice": "iic/SenseVoiceSmall",
    "volcengine": "seedasr-streaming",
    "funasr_nano": "",  # Resolve the bundled checkpoint in the backend.
    "bailian": BAILIAN_STREAMING_MODEL,
}


def _migrated_bundled_near_model_path(
    saved_model_path: str,
    saved_bundled_version: int,
    default_model: Path,
) -> str:
    saved = str(saved_model_path).strip()
    if saved_bundled_version < BUNDLED_NEAR_MODEL_VERSION:
        previous_default_version = max(saved_bundled_version, 1)
        previous_default_name = f"ringo-near-v{previous_default_version}.model"
        if not saved or Path(saved).name == previous_default_name:
            return str(default_model) if default_model.exists() else ""
    return saved or (str(default_model) if default_model.exists() else "")


def _resolve_voice_history_path(audio_path: str, history_root: Path) -> Path:
    resolved = Path(str(audio_path)).expanduser().resolve(strict=True)
    resolved.relative_to(Path(history_root).resolve())
    if not resolved.is_file():
        raise ValueError("not a file")
    return resolved


def _open_voice_history_location(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    elif os.name == "nt":
        subprocess.Popen(["explorer.exe", "/select,", str(path)])
    elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
        raise RuntimeError("系统文件管理器未能打开录音目录")


def _open_data_directory(path: Path) -> None:
    directory = Path(path).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("not a directory")
    if sys.platform == "darwin":
        # Reveal the directory from its parent. Opening it directly creates a
        # fresh Finder window with no navigation history, leaving Back disabled.
        subprocess.Popen(["open", "-R", str(directory)])
    elif os.name == "nt":
        subprocess.Popen(["explorer.exe", "/select,", str(directory)])
    elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory.parent))):
        raise RuntimeError("系统文件管理器未能打开数据目录")


@dataclass
class _PendingInteraction:
    target: DesktopTargetRef | None = None
    snapshot: DesktopTextSnapshot | None = None
    auto_route_id: int = 0
    session_id: int = 0


@dataclass
class _PendingModeRoute:
    target: DesktopTargetRef | None = None
    session_id: int = 0




@dataclass
class _EditReview:
    request_id: int
    session_id: int
    instruction: str
    proposed_text: str
    snapshot: DesktopTextSnapshot
    routing_mode: str = INPUT_ROUTING_MANUAL


@dataclass
class _AppliedInteraction:
    mode: str
    target: DesktopTargetRef
    session_id: int
    request_id: int
    raw_text: str
    applied_text: str
    original_snapshot: DesktopTextSnapshot | None = None
    auto_context: _AutoInteraction | None = None
    summary: str = ""
    mode_switch_error: str = ""
    dataset_interaction_id: str = ""
    routing_mode: str = INPUT_ROUTING_MANUAL


@dataclass(frozen=True)
class _NativeUndoTarget:
    """An undo destination that survives exhaustion of voice-operation metadata."""

    target: DesktopTargetRef


@dataclass(frozen=True)
class _NativeUndoRequest:
    target_key: str
    destination: _NativeUndoTarget
    operation: _AppliedInteraction | None = None


@dataclass
class _ModeSwitchApplication:
    """One atomic replacement of an already-applied voice operation."""

    source_key: str
    source_operation: _AppliedInteraction
    expected_mode: str
    interaction: _AutoInteraction
    replacement: _AppliedInteraction | None = None
    error: str = ""






class _VoiceHistoryListModel(QAbstractListModel):
    """Stable QML model for in-place Interaction history updates."""

    ENTRY_ROLE = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, entries: list[dict], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._entries = [dict(entry) for entry in entries]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def data(
        self,
        index: QModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._entries):
            return None
        if role in {self.ENTRY_ROLE, int(Qt.ItemDataRole.DisplayRole)}:
            return dict(self._entries[index.row()])
        return None

    def roleNames(self) -> dict[int, bytes]:
        return {self.ENTRY_ROLE: b"entry"}

    @staticmethod
    def _entry_id(entry: dict) -> str:
        return str(entry.get("interactionId", "") or entry.get("id", ""))

    def replace_entries(
        self,
        entries: list[dict],
        *,
        force_reset: bool = False,
    ) -> None:
        updated = [dict(entry) for entry in entries]
        if force_reset:
            # QML delegates keep the whole row in one QVariantMap role. Some
            # Qt/macOS combinations retain that map across dataChanged even
            # though the Python model already contains the new mode. A reset is
            # reserved for explicit mode corrections so the visible row cannot
            # remain stuck on its pre-conversion label.
            self.beginResetModel()
            self._entries = updated
            self.endResetModel()
            return
        current_ids = [self._entry_id(entry) for entry in self._entries]
        updated_ids = [self._entry_id(entry) for entry in updated]
        if current_ids == updated_ids:
            for row, entry in enumerate(updated):
                if entry == self._entries[row]:
                    continue
                self._entries[row] = entry
                model_index = self.index(row, 0)
                self.dataChanged.emit(
                    model_index,
                    model_index,
                    [self.ENTRY_ROLE],
                )
            return
        self.beginResetModel()
        self._entries = updated
        self.endResetModel()


from .voice.automatic_voice import AutomaticVoiceMixin
from .voice.manual_voice import ManualVoiceMixin, _AutoInteraction, _DICTATION_CORRECTION_GRACE_MS
from .voice.voice_results import _is_explicit_emptying_edit_response
from .voice.voice_capture import VoiceCaptureMixin
from .voice.routed_edit_voice import RoutedEditVoiceMixin
from .voice.voice_modes import VoiceModesMixin


class AppController(VoiceModesMixin, VoiceCaptureMixin, AutomaticVoiceMixin, ManualVoiceMixin, RoutedEditVoiceMixin, QObject):
    runningChanged = Signal()
    connectedChanged = Signal()
    connectionChanged = Signal()
    ringDisconnectNoticeChanged = Signal()
    batteryChanged = Signal()
    recognitionEnabledChanged = Signal()
    busyChanged = Signal()
    statusChanged = Signal()
    transcriptChanged = Signal()
    sessionHistoryChanged = Signal()
    voiceHistoryChanged = Signal()
    historyActionMessageChanged = Signal()
    playingVoiceChanged = Signal()
    interactionChanged = Signal()
    desktopVoiceBegan = Signal(int)
    desktopVoiceWritten = Signal(int, str, bool)
    voiceGuideResetRequested = Signal()
    logChanged = Signal()
    settingsChanged = Signal()
    voiceHudAppearanceChanged = Signal()
    trayAvailableChanged = Signal()
    devicesChanged = Signal()
    scanBusyChanged = Signal()
    deviceSearchChanged = Signal()
    devicePickerRequested = Signal()
    reconnectAvailabilityChanged = Signal()
    inputModeChanged = Signal()
    inputRoutingModeChanged = Signal()
    automaticPolishChanged = Signal()
    textProcessingChanged = Signal()
    audioSettingsChanged = Signal()
    _audioConfiguring = Signal(object)
    _audioConfigured = Signal(object, object, str)
    llmTextProcessingChanged = Signal()
    localModelInstallationChanged = Signal()
    associationChanged = Signal()

    _runtimeStatus = Signal(str)
    _runtimeGestureHealth = Signal(object, bool)
    _runtimeConnected = Signal(object)
    _runtimeBatteryChanged = Signal(int, int, int)
    _runtimeDisconnected = Signal(object)
    _runtimeStopping = Signal(object)
    _runtimeStarted = Signal(object)
    _runtimeVoiceAvailability = Signal(object, str)
    _runtimeAsrDownload = Signal(object, object)
    asrDownloadChanged = Signal()
    _runtimeVoiceStartRequested = Signal(object)
    voiceAvailabilityChanged = Signal()
    voiceSetupRequested = Signal()
    _runtimeSessionStarted = Signal(int)
    _runtimeUpdate = Signal(str, bool, str, int)
    _runtimeFinished = Signal(str, object)
    _pushToTalkChanged = Signal(bool)
    _scanFinished = Signal(object, object, str)
    _textProcessed = Signal(object)
    _inputModeRouted = Signal(object)
    _llmTraceCollected = Signal(object)
    _llmWarmupFinished = Signal(str, float)
    _localModelInstallProgress = Signal(str, int, int)
    _localModelInstallFinished = Signal(object, str)
    _voiceActionRequested = Signal(str)
    _gestureRecognized = Signal(object, object)
    _prepareGestureStart = Signal(object, object)
    gestureSettingsChanged = Signal()
    microphoneDevicesChanged = Signal()
    _microphoneScanFinished = Signal(object, str)
    _associationActionRequested = Signal(str, str)
    _voiceHistorySaved = Signal(object)

    def __init__(self, *, inline_input_enabled: bool | None = None) -> None:
        super().__init__()
        self._settings = QSettings("ProxiMic", "ProxiMic Voice")
        from .shared.local_profile import LocalProfile
        self._local_profile = LocalProfile(self._settings, self)
        from .shared.startup import StartupController
        self._startup = StartupController(self)
        self._menu_bar_status_info = self._settings.value("ui/menuBarStatusInfo", True, type=bool)
        self._voice_input_nav_expanded = self._bool_setting("ui/voiceInputNavExpanded", True)
        self._voice_notes_nav_expanded = self._bool_setting("ui/voiceNotesNavExpanded", False)
        self._connected = False
        self._firmware_update_busy = False
        self._battery_percentage = -1
        self._battery_millivolts = -1
        self._battery_charge_status = -1
        self._battery_query_complete = False
        self._recognition_enabled = False
        self._ring_microphone_unavailable = ""
        self._voice_runtime_error = ""
        self._voice_runtime_ready = False
        self._voice_retry_pending = False
        self._retry_voice_event = threading.Event()
        self._input_restore_connection = None
        self._input_restore_pending: set[str] = set()
        self._input_paused_for_lock = False
        self._input_suspending_for_lock = False
        self._interaction_recognition_suspended = False
        self._busy = False
        self._scan_busy = False
        self._connection_outcome = "disconnected"
        self._connection_error = ""
        self._connection_cancel_requested = False
        self._quitting = False
        self._quit_wait_ticks = 0
        self._tray_available = False
        self._status_title = "准备就绪"
        self._status_detail = "配置设备后即可开始自动语音输入"
        self._status_kind = "idle"
        self._transcript_text = ""
        self._transcript_primary_text = ""
        self._transcript_mode = ""
        self._transcript_final = False
        self._transcript_active = False
        self._session_history_lines: list[str] = []
        self._voice_history_entries: list[dict[str, object]] = []
        self._history_action_message = ""
        self._playing_voice_path = ""
        self._voice_history_closed = False
        self._interaction_state = "idle"
        self._utterance_active = False
        self._latest_asr_session_id = 0
        self._cancelled_asr_session_ids: set[int] = set()
        self._ignore_asr_updates_until_next_start = False
        self._speech_start_target: DesktopTargetRef | None = None
        self._edit_review: _EditReview | None = None
        self._operation_stacks: dict[str, list[_AppliedInteraction]] = {}
        self._native_undo_targets: dict[str, _NativeUndoTarget] = {}
        self._active_operation_target_key = ""
        self._undo_queue: deque[_NativeUndoRequest] = deque()
        self._undo_active: _NativeUndoRequest | None = None
        self._undo_running = False
        self._undo_writer = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="native-undo-save"
        )
        self._applied_target_foreground = True
        self._pending_applied_mode_switches: dict[str, tuple[int, str]] = {}
        self._mode_switch_application: _ModeSwitchApplication | None = None
        self._active_auto_interaction: _AutoInteraction | None = None
        self._pending_dictation_result: tuple[
            TextProcessingResult, DesktopTargetRef | None
        ] | None = None
        self._smart_association_enabled = self._bool_setting(
            "dataCollection/smartAssociationEnabled", False
        )
        self._association_coordinator = RecentFailureCoordinator(
            limit=5, max_age_s=60.0
        )
        self._association_actions = AssociationActionRouter()
        self._association_queue: deque[AssociationRecommendation] = deque()
        self._association_recommendation: AssociationRecommendation | None = None
        self._provisional_association_recommendations: dict[
            str, list[AssociationRecommendation]
        ] = {}
        self._association_detail_visible = False
        self._association_center_visible = False
        self._association_center_stage = "home"
        self._association_center_last_created_id = ""
        self._association_center_kind = ""
        self._association_center_asr_subtype = ASR_DICTATION_RETRY
        self._association_center_entries: list[dict[str, object]] = []
        self._association_center_limit = 40
        self._association_center_chosen_id = ""
        self._association_center_rejected_ids: set[str] = set()
        self._manual_association_watch: tuple[
            DesktopTargetRef, str, AssociationMember
        ] | None = None
        self._manual_association_watch_deadline = 0.0
        self._manual_association_candidate_text = ""
        self._manual_association_candidate_since = 0.0
        self._log_lines: list[str] = []
        self._gesture_health_status = ""
        self._proximity_gesture_healthy_at = 0.0
        self._proximity_reconnect_after = 0.0
        self._proximity_reconnect_attempts = 0
        self._proximity_reconnect_cancelled = False
        self._diagnostic_run_id = diagnostic_run_id()
        self._diagnostic_view_marker = ''
        self._diagnostic_log = RotatingDiagnosticLog(
            diagnostic_log_path(app_data_root())
        )
        self._diagnostic_session_started_at: dict[int, float] = {}
        self._ptt_active = False
        self._input_mode = normalize_input_mode(
            str(self._settings.value("input/mode", INPUT_MODE_DICTATION))
        )
        self._input_routing_mode = normalize_input_routing_mode(
            str(
                self._settings.value(
                    "input/routingMode", INPUT_ROUTING_ROUTED_EDIT
                )
            )
        )
        self._automatic_dictation_cleanup_enabled = self._bool_setting("input/automaticDictationCleanupEnabled", True)
        text_catalog = TextModelCatalog(self._settings)
        text_service = text_catalog.resolve(text_catalog.default_model_id()) or load_service(self._settings)
        saved_variant = self._settings.value("input/routedEditVariant", ROUTED_EDIT_HYBRID)
        # The previous release also persisted its default during service migration.
        # Convert it once so a subsequent explicit selection of the old editor sticks.
        if not self._settings.contains("input/hybridEditDefaultV1"):
            if saved_variant == ROUTED_EDIT_ORIGINAL:
                saved_variant = ROUTED_EDIT_HYBRID
                self._settings.setValue("input/routedEditVariant", saved_variant)
            self._settings.setValue("input/hybridEditDefaultV1", True)
        self._routed_edit_variant = selectable_routed_edit_variant(saved_variant)
        if self._routed_edit_variant != saved_variant:
            self._settings.setValue("input/routedEditVariant", self._routed_edit_variant)
        self._ocr_context_enabled = self._bool_setting("input/ocrContextEnabled", True)
        self._settings.remove("input/modeCorrectionShortcut")
        self._gesture_settings_error = ""
        self._settings.remove("input/multiUndoEnabled")
        from .voice.inline_controller import DEFAULT_AUTOMATIC_POLISH, DEFAULT_HISTORY_ACTION_MODE, InlineInputController
        history_default = DEFAULT_HISTORY_ACTION_MODE
        has_legacy_redo = self._settings.contains("input/redoEnabled")
        if has_legacy_redo:
            history_default = "retry" if self._bool_setting("input/redoEnabled", True) else "undo"
        saved_mode = str(self._settings.value("input/historyActionMode", history_default))
        self._history_action_mode = saved_mode if saved_mode in {"undo", "next", "retry", "system_retry"} else history_default
        if has_legacy_redo or saved_mode != self._history_action_mode:
            self._settings.setValue("input/historyActionMode", self._history_action_mode)
        self._settings.remove("input/redoEnabled")
        self._auto_return_input_source = self._bool_setting("input/autoReturnInputSource", False)
        try:
            self._voice_hud_scale = max(80, min(140, int(self._settings.value("ui/voiceHudScale", 80))))
        except (TypeError, ValueError):
            self._voice_hud_scale = 80
        self._speech_control_mode = str(self._settings.value("input/speechControlMode", "gesture"))
        if self._speech_control_mode not in {"proximity", "gesture"}:
            self._speech_control_mode = "proximity"
        self._device_name = str(self._settings.value("ring/name", "Ringo"))
        self._selector = str(self._settings.value("ring/selector", ""))
        self._device_family = str(self._settings.value("ring/family", ring_family(self._device_name)))
        self._load_device_audio_preferences()
        self._microphone_devices: list[dict] = []
        self._microphone_scan_busy = False
        self._microphone_devices_error = ""
        self._gesture_bindings = self._load_gesture_bindings(restore_selected_ring=True)
        global_defaults = GlobalGestureBindings(screen_capture="middle-pinch" if sys.platform == "win32" else "")
        try:
            self._global_gesture_bindings = GlobalGestureBindings.from_json(
                self._settings.value(GLOBAL_BINDINGS_KEY, global_defaults.to_json()))
        except (ValueError, TypeError):
            self._global_gesture_bindings = global_defaults
        # This switch controls only optional post-processing for dictation.
        # Edit mode always needs the selected text model.
        self._llm_enabled = self._bool_setting("llm/enabled", True)
        self._qwen_thinking_enabled = self._bool_setting("llm/qwenThinkingEnabled", False)
        self._load_llm_profile(text_service)
        self._llm_local_server_path = str(
            self._settings.value(
                "llm/localServerPath",
                os.environ.get("LOCAL_LLM_SERVER_PATH", DEFAULT_LOCAL_SERVER_PATH),
            )
        )
        self._llm_local_model_path = str(
            self._settings.value(
                "llm/localModelPath",
                os.environ.get("LOCAL_LLM_MODEL_PATH", DEFAULT_LOCAL_MODEL_PATH),
            )
        )
        self._local_model_installing = False
        self._local_model_install_status = ""
        try:
            saved_llm_timeout = float(
                self._settings.value("llm/timeoutSeconds", 30.0)
            )
        except (TypeError, ValueError):
            saved_llm_timeout = 30.0
        self._llm_timeout_s = max(1.0, min(saved_llm_timeout, 300.0))
        self._text_request_id = 0
        self._llm_warmup_requested = False
        self._pending_text_requests: set[int] = set()
        self._pending_interactions: dict[int, _PendingInteraction] = {}
        self._pending_mode_routes: set[int] = set()
        self._pending_mode_route_contexts: dict[int, _PendingModeRoute] = {}
        self._session_input_modes: dict[int, str] = {}
        self._session_routing_modes: dict[int, str] = {}
        self._session_targets: dict[int, DesktopTargetRef | None] = {}
        self._desktop_target = None
        self._worker: threading.Thread | None = None
        self._runtime_active = False
        self._audio_settings_changes = None
        self._audio_settings_message = ""
        self._audio_settings_error = False
        self._runtime_had_connection = False
        self._disconnect_requested_by_user = False
        self._device_stop_handled = False
        self._ring_disconnect_notice_visible = False
        self._ring_disconnect_notice_title = "Ring 已断开连接"
        self._ring_disconnect_notice_device = "Ring"
        self._ring_disconnect_notice_message = ""
        self._r1_source = None
        self._r1_unbind_result = None
        self._audio_input_failed = False
        self._asr_backend_cache = ASRBackendCache()
        self._asr_download = {}
        self._scan_worker: DeviceScanWorker | None = None
        self._available_devices: list[dict[str, object]] = []
        self._device_handles: dict[str, object] = {}
        self._selected_device: object | None = None
        self._device_search = self._device_family or "Ringo"
        self._discovery_active = False
        self._pending_device_connection = False
        self._scan_message = "打开设备列表后会扫描附近的蓝牙设备"
        self._disconnect_event = threading.Event()
        self._recognition_event = threading.Event()
        self._cancel_utterance_event = threading.Event()
        self._finish_utterance_event = threading.Event()

        # Resolve bundled resources from the installed source tree instead of
        # depending on the terminal's current working directory.
        project_root = resource_root()
        self._project_root = project_root
        anonymous_user_id = str(
            self._settings.value("dataCollection/anonymousUserId", "")
        ).strip()
        if not anonymous_user_id:
            anonymous_user_id = f"user_{uuid.uuid4().hex}"
            self._settings.setValue(
                "dataCollection/anonymousUserId", anonymous_user_id
            )
        self._modification_dataset = ModificationDatasetCollector(
            app_data_root() / "dataset",
            anonymous_user_id,
            on_saved=self._voiceHistorySaved.emit,
        )
        from .voice.hotword_controller import HotwordController
        self._hotwords = HotwordController(app_data_root() / "data" / "hotwords.json", self)
        if self._settings.contains("asr/funasrNanoHotwords") and not self._bool_setting("asr/sharedHotwordsV1", False):
            legacy_words = normalize_funasr_nano_hotwords(self._settings.value("asr/funasrNanoHotwords", ""))
            if self._hotwords.import_legacy_words(legacy_words):
                self._settings.setValue("asr/sharedHotwordsV1", True)
        from .voice.practice_controller import VoicePracticeController
        self._voice_practice = VoicePracticeController(self._practice_configuration, self)
        self._hotword_legacy_epoch = uuid.uuid4().hex
        # Voice History is now a projection of the same InteractionRecords
        # used for ASR/LLM/feedback training data. Keep the old attribute so
        # the QML and playback code remain stable.
        self._voice_history = self._modification_dataset
        from ..gestures.history import GestureHistory
        self._gesture_history = GestureHistory(app_data_root() / "data" / "gesture-history.sqlite3")
        self._voice_history_entries = self._voice_history.load_entries(limit=None)
        self._voice_history_model = _VoiceHistoryListModel(
            self._voice_history_entries, self
        )
        self._filtered_voice_history = VoiceHistoryFilter(self._voice_history_model, self)
        self.voiceHistoryChanged.connect(self._sync_voice_history_model)
        self._home_statistics = HomeStatistics(lambda: self._voice_history_entries, self)
        self.voiceHistoryChanged.connect(self._home_statistics.historyChanged)
        self._register_association_actions()
        self._voice_audio_output: QAudioOutput | None = None
        self._voice_player: QMediaPlayer | None = None
        assets = Path(__file__).resolve().parents[1] / "assets"
        default_model = assets / BUNDLED_NEAR_MODEL_FILENAME
        default_repo = project_root / "third_party" / "streaming-sensevoice"
        default_funasr_repo = project_root / "third_party" / "Fun-ASR"
        # Restore the reconnect action without starting a connection automatically.
        self._can_reconnect = bool(self._selector.strip())
        # Public firmware 1.2.133 uses ADPCM. Migrate old saved Opus/PCM
        # choices instead of silently reconnecting with an unsupported codec.
        self._audio_encoding = "adpcm"
        self._settings.setValue("ring/audioEncoding", "adpcm")
        self._settings.setValue("ring/audioEncodingDefaultVersion", 3)
        saved_model_path = str(self._settings.value("detector/model", "")).strip()
        try:
            saved_bundled_version = int(
                self._settings.value("detector/bundledModelVersion", 0)
            )
        except (TypeError, ValueError):
            saved_bundled_version = 0
        if saved_bundled_version < BUNDLED_NEAR_MODEL_VERSION:
            # Migrate only the bundled default used by that app version.
            # Preserve a custom checkpoint or an explicit rollback, and mark
            # this migration so later launches keep the user's choice.
            migrated_model_path = _migrated_bundled_near_model_path(
                saved_model_path,
                saved_bundled_version,
                default_model,
            )
            if migrated_model_path != saved_model_path:
                saved_model_path = migrated_model_path
                self._settings.setValue("detector/model", saved_model_path)
            self._settings.setValue(
                "detector/bundledModelVersion", BUNDLED_NEAR_MODEL_VERSION
            )
        self._model_path = _migrated_bundled_near_model_path(
            saved_model_path,
            BUNDLED_NEAR_MODEL_VERSION,
            default_model,
        )
        self._stage1_threshold = float(
            self._settings.value("detector/stage1Threshold", 0.005)
        )
        self._asr_backend = str(
            self._settings.value("asr/backend", "streaming_sensevoice")
        )
        self._asr_api_key = str(
            self._settings.value("asr/volcengineApiKey", "")
        ).strip()
        self._bailian_api_key = str(self._settings.value("asr/bailianApiKey", "")).strip()
        self._bailian_api_host = str(self._settings.value("asr/bailianApiHost", "")).strip()
        try:
            saved_asr_gain_db = float(
                self._settings.value("asr/gainDb", ASR_GAIN_DB_DEFAULT)
            )
        except (TypeError, ValueError):
            saved_asr_gain_db = ASR_GAIN_DB_DEFAULT
        if not math.isfinite(saved_asr_gain_db):
            saved_asr_gain_db = ASR_GAIN_DB_DEFAULT
        self._asr_gain_db = max(
            ASR_GAIN_DB_MIN, min(saved_asr_gain_db, ASR_GAIN_DB_MAX)
        )
        self._asr_model = str(
            self._settings.value("asr/model", _ASR_DEFAULT_MODELS.get(self._asr_backend, ""))
        )
        self._nvidia_gpu_name = self._detect_nvidia_gpu_name()
        self._compute_devices, self._gpu_status_text = self._detect_compute_devices(
            self._nvidia_gpu_name
        )
        default_asr_device = next(
            (
                str(item["value"])
                for item in self._compute_devices
                if str(item["value"]).startswith("cuda:")
            ),
            "cpu",
        )
        self._asr_device = str(
            self._settings.value("asr/device", default_asr_device)
        )
        available_device_values = {
            str(item["value"]) for item in self._compute_devices
        }
        if self._asr_device not in available_device_values:
            self._asr_device = "cpu"
            self._settings.setValue("asr/device", self._asr_device)
        self._asr_language = str(self._settings.value("asr/language", "zh"))
        self._streaming_repo = str(
            self._settings.value(
                "asr/streamingRepo",
                str(default_repo) if default_repo.exists() else "",
            )
        )
        self._funasr_repo = str(
            self._settings.value(
                "asr/funasrRepo",
                str(default_funasr_repo) if default_funasr_repo.exists() else "",
            )
        )
        from .model_settings import ModelSettings
        self._model_settings = ModelSettings(self, text_catalog)
        try:
            speech_profile = self._model_settings.speech_profile("speech")
        except ValueError:
            speech_profile = None
        if speech_profile is not None:
            self._apply_speech_model(*speech_profile)
        macos_output_migrated = self._bool_setting(
            "input/macosDesktopOutputMigrated", False
        )
        if sys.platform == "darwin" and not macos_output_migrated:
            # Older macOS builds forced this setting off because no adapter
            # existed. Enable the new native injector once, while preserving
            # the user's choice after this migration marker is stored.
            self._desktop_output = True
            self._settings.setValue("input/desktopOutput", True)
            self._settings.setValue("input/macosDesktopOutputMigrated", True)
        else:
            self._desktop_output = (
                DESKTOP_TEXT_INJECTION_SUPPORTED
                and self._bool_setting("input/desktopOutput", True)
            )
        self._push_to_talk = (
            WINDOWS_DESKTOP_INPUT_SUPPORTED
            and self._bool_setting("input/pushToTalk", True)
        )

        self._dictation_commit_timer = QTimer(self)
        self._dictation_commit_timer.setSingleShot(True)
        self._dictation_commit_timer.timeout.connect(
            self._commit_pending_dictation
        )
        self._undo_queue_timer = QTimer(self)
        self._undo_queue_timer.setSingleShot(True)
        self._undo_queue_timer.setInterval(0)
        self._undo_queue_timer.timeout.connect(self._drain_undo_queue)
        self._manual_association_timer = QTimer(self)
        self._manual_association_timer.setInterval(750)
        self._manual_association_timer.timeout.connect(
            self._poll_manual_association_result
        )
        self._quit_timer = QTimer(self)
        self._quit_timer.setInterval(100)
        self._quit_timer.timeout.connect(self._finish_quit)
        self._audio_settings_timer = QTimer(self)
        self._audio_settings_timer.setInterval(50)
        self._audio_settings_timer.timeout.connect(self._update_audio_settings_readiness)
        self._audioConfiguring.connect(self._audio_configuration_started)
        self._audioConfigured.connect(self._audio_configuration_finished)
        self._runtimeStatus.connect(self._apply_runtime_status)
        self._runtimeGestureHealth.connect(self._apply_proximity_gesture_health)
        self._runtimeConnected.connect(self._apply_runtime_connected)
        self._runtimeBatteryChanged.connect(self._apply_runtime_battery)
        self._runtimeDisconnected.connect(self._apply_runtime_disconnected)
        self._runtimeStopping.connect(self._apply_runtime_stopping)
        self._runtimeStarted.connect(self._apply_runtime_started)
        self._runtimeVoiceAvailability.connect(self._apply_runtime_voice_availability)
        self._runtimeAsrDownload.connect(self._apply_asr_download)
        self._runtimeVoiceStartRequested.connect(self._request_voice_from_gesture)
        self._runtimeSessionStarted.connect(self._apply_runtime_session_started)
        self._runtimeUpdate.connect(self._apply_runtime_update)
        self._runtimeFinished.connect(self._apply_runtime_finished)
        self._pushToTalkChanged.connect(self._apply_push_to_talk)
        self._scanFinished.connect(self._device_scan_finished)
        self._microphoneScanFinished.connect(self._apply_microphone_scan_finished)
        self._textProcessed.connect(self._apply_text_processed)
        self.textProcessingChanged.connect(self.llmTextProcessingChanged.emit)
        self.transcriptChanged.connect(self.llmTextProcessingChanged.emit)
        self.interactionChanged.connect(self.llmTextProcessingChanged.emit)
        self._inputModeRouted.connect(self._apply_input_mode_routed)
        self._llmTraceCollected.connect(self._apply_llm_trace_collected)
        self._llmWarmupFinished.connect(self._apply_llm_warmup_finished)
        self._localModelInstallProgress.connect(
            self._apply_local_model_install_progress
        )
        self._localModelInstallFinished.connect(
            self._apply_local_model_install_finished
        )
        self._voiceActionRequested.connect(self._apply_voice_action)
        self._gestureRecognized.connect(self._apply_gesture)
        self._prepareGestureStart.connect(self._prepare_inline_gesture_start)
        self._pending_inline_audio_start = None
        self._inline_audio_prepared = ""
        self._gesture_input_preparation_enabled = False
        self._associationActionRequested.connect(self._apply_association_action)
        self._voiceHistorySaved.connect(self._apply_voice_history_saved)
        from .voice.clef_settings_controller import ClefSettingsController
        self._clef_connection = ClefSettingsController(self._settings, self)
        from ..text_processing.llm import OpenAICompatibleTextProcessor
        from .voice.voice_notes import VoiceNotesController
        text_processor = OpenAICompatibleTextProcessor()
        self._voice_notes = VoiceNotesController(
            app_data_root() / "data" / "voice-notes", self._voice_note_configuration,
            text_processor.format_voice_note, self, play_audio=self._play_voice_file,
            hotwords_provider=self._hotwords.store.snapshot,
        )
        self.playingVoiceChanged.connect(
            lambda: self._voice_notes.set_playing_path(self._playing_voice_path)
        )
        self._text_processing_worker = TextProcessingWorker(
            processor=text_processor,
            intent_router=self._clef_connection.router,
            on_result=self._textProcessed.emit,
            on_routing_result=self._inputModeRouted.emit,
            on_trace=self._llmTraceCollected.emit,
            on_warmup=lambda error, latency: self._llmWarmupFinished.emit(
                error or "", latency
            ),
        )
        self._inline_input = InlineInputController(self, enabled=inline_input_enabled)
        self._inline_input.set_auto_return_input_source(self._auto_return_input_source)
        self._init_automatic_voice()
        self._init_voice_capture()
        from .voice.dictation_preview import DictationPreviewController
        from .voice.keyboard_polish import KeyboardPolishController
        self._dictation_preview = DictationPreviewController(self)
        self._keyboard_polish = KeyboardPolishController(
            self, text_processor.suggest_keyboard_polish,
            prepare_screen_context=self._prepare_keyboard_polish_screen_context,
            settings_provider=lambda: self._feature_llm_settings("keyboard"),
        )
        self._inline_input.set_automatic_polish(self._bool_setting("input/automaticPolish", DEFAULT_AUTOMATIC_POLISH))
        self._inline_input.began.connect(self._begin_voice_capture)
        from .voice.tutorial_controller import VoiceTutorialController
        self._voice_tutorial = VoiceTutorialController(self._inline_input, self)
        from .permissions.permission_setup_controller import PermissionSetupController
        self._permission_setup = PermissionSetupController(
            self._inline_input.permissions, self._settings, self,
        )
        self._permission_setup.diagnostic.connect(lambda fields: self._event_log("PERMISSION_SETUP", **fields))
        self._inline_requests: dict[int, object] = {}
        self._inline_edit_requests = {}
        self._inline_unsettled_edits: set[int] = set()
        self._inline_interruption_logged = False
        self._inline_input.began.connect(self._inline_gesture_start_ready)
        self._inline_input.began.connect(self._capture_inline_history_target)
        self._inline_input.editIntentConfirmed.connect(self._record_inline_edit_intent)
        self._inline_input.editRequested.connect(self._submit_inline_edit)
        self._inline_input.polishRequested.connect(self._submit_inline_polish)
        self._inline_input.audioEndRequested.connect(self._finish_utterance_event.set)
        self._inline_input.interrupted.connect(self._interrupt_inline_audio)
        self._inline_input.settled.connect(self._settle_inline_input)
        self._inline_input.transactionSettled.connect(self._hotwords.settle)
        self._inline_input.changed.connect(self.interactionChanged)
        self._inline_input.changed.connect(self._refresh_inline_status)
        self._inline_input.diagnostic.connect(self._log_inline_diagnostic)
        self._inline_input.configure(history_action_mode=self._history_action_mode)
        self._inline_input.set_gesture_hints(self.gestureBindings)
        self._inline_input.set_hud_scale(self._voice_hud_scale)
        self.gestureSettingsChanged.connect(lambda: self._inline_input.set_gesture_hints(self.gestureBindings))
        from .desktop.browser_extension_controller import BrowserExtensionController
        self._browser_extensions = BrowserExtensionController(self)
        self._app_gestures = AppGestureController(self)
        self._browser_extensions.setupRequested.connect(self._app_gestures.catalog.setupBrowser)
        self._ring_gestures = RingGestureController(self)
        from .gestures.gesture_trigger_controller import GestureTriggerController
        self._gesture_trigger = GestureTriggerController(self)
        from .touchpad.touchpad_controller import TouchpadController
        self._touchpad = TouchpadController(self)
        self._touchpad.sourceReady.connect(self._remember_r1_source)
        from proximic_ring.agent_workflow.ui.agent_controller import AgentController
        self._agent = AgentController(self)
        from .proximity.proximity_controller import ProximityController
        self._proximity = ProximityController(self, settings=self._settings)
        from .firmware_update_controller import FirmwareUpdateController
        self._firmware_update = FirmwareUpdateController(self)
        self._touchpad.sourceReady.connect(self._firmware_update.attach)
        self._touchpad.sourceReady.connect(self._apply_ring_microphone_availability)
        self._proximity.diagnostic.connect(lambda info: self._event_log("PROXIMITY", **info))
        self._touchpad.sourceReady.connect(self._proximity.attach_walk_source, Qt.QueuedConnection)
        self._proximity.walkStreamStarted.connect(self._yield_touchpad_for_walking)
        self._proximity.lockTriggered.connect(self._pause_inputs_for_lock)
        self._proximity.locked.connect(self._pause_inputs_for_lock)
        self._proximity.changed.connect(self._restore_input_preferences)
        self._touchpad.changed.connect(self._restore_input_preferences)
        self._proximity.changed.connect(self._ring_gestures.lock_state_changed)
        self._proximity.reconnectRequested.connect(self._reconnect_for_proximity)
        self.connectedChanged.connect(self._proximity.syncConnectionState)
        for signal in (self.connectedChanged, self.busyChanged, self.scanBusyChanged,
                       self.statusChanged, self.reconnectAvailabilityChanged):
            signal.connect(self.connectionChanged.emit)
        self._inline_input.settled.connect(self._app_gestures.settled)
        self._inline_input.changed.connect(self._app_gestures.state_changed)
        self._inline_input.interrupted.connect(self._app_gestures.cancel_pending)
        self._inline_input.actionRequested.connect(lambda _: self._app_gestures.cancel_pending())
        self.connectedChanged.connect(lambda: self._app_gestures.cancel_pending(
            "设备已断开，未发送") if not self._connected else None)
        if self._inline_enabled():
            self._input_mode = INPUT_MODE_DICTATION
            self._llm_enabled = False
        self._event_log(
            "APP_READY",
            platform=sys.platform,
            packaged=is_frozen(),
            asr_backend=self._asr_backend,
            asr_device=self._asr_device,
            routing=self._input_routing_mode,
            ocr_context_enabled=self._ocr_context_enabled,
            default_mode=self._input_mode,
            llm_provider=self._llm_provider,
            llm_model=self._llm_model,
            desktop_output=self._desktop_output,
        )

    @staticmethod
    def _detect_compute_devices(
        nvidia_gpu_name: str = "",
    ) -> tuple[list[dict[str, str]], str]:
        devices = [{"label": "CPU（兼容性最佳）", "value": "cpu"}]
        try:
            import torch

            if torch.cuda.is_available():
                count = int(torch.cuda.device_count())
                for index in range(count):
                    try:
                        name = str(torch.cuda.get_device_name(index)).strip()
                    except BaseException:
                        name = "NVIDIA GPU"
                    devices.append(
                        {
                            "label": f"GPU {index + 1} · {name}",
                            "value": f"cuda:{index}",
                        }
                    )
                return devices, f"检测到 {count} 张可用的 NVIDIA GPU，切换后下次连接生效。"
        except BaseException:
            pass

        if sys.platform == "darwin":
            message = "macOS 当前使用 CPU；ASR 的 Apple GPU 加速尚未开放。"
        elif nvidia_gpu_name:
            message = (
                f"检测到 {nvidia_gpu_name}，但当前是 CPU 版 PyTorch。"
                "可以在下方安装 NVIDIA GPU 加速。"
            )
        else:
            message = (
                "未检测到可用的 NVIDIA GPU；如本机有独立显卡，请安装 CUDA 版 "
                "PyTorch 后重启应用。"
            )
        return devices, message

    @staticmethod
    def _detect_nvidia_gpu_name() -> str:
        if sys.platform != "win32":
            return ""
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(
                ["nvidia-smi.exe", "--query-gpu=name", "--format=csv,noheader"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=creation_flags,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if result.returncode != 0:
            return ""
        names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        return ", ".join(names)

    def _bool_setting(self, key: str, default: bool) -> bool:
        value = self._settings.value(key, default)
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    # Runtime state -------------------------------------------------------------
    @Property(str, constant=True)
    def appVersion(self):
        from ..version import app_version
        return app_version()

    @Property(bool, notify=runningChanged)
    def running(self) -> bool:
        """Backward-compatible alias for recognitionEnabled."""
        return self._recognition_enabled

    @Property(bool, notify=connectedChanged)
    def connected(self) -> bool:
        return self._connected

    @Property(QObject, constant=True)
    def firmwareUpdate(self):
        return self._firmware_update

    @Property(QObject, constant=True)
    def permissionSetup(self):
        return self._permission_setup

    @Property(bool, notify=ringDisconnectNoticeChanged)
    def ringDisconnectNoticeVisible(self) -> bool:
        return self._ring_disconnect_notice_visible

    @Property(str, notify=ringDisconnectNoticeChanged)
    def ringDisconnectNoticeTitle(self) -> str:
        return self._ring_disconnect_notice_title

    @Property(str, notify=ringDisconnectNoticeChanged)
    def ringDisconnectNoticeDevice(self) -> str:
        return self._ring_disconnect_notice_device

    @Property(str, notify=ringDisconnectNoticeChanged)
    def ringDisconnectNoticeMessage(self) -> str:
        return self._ring_disconnect_notice_message

    @Slot()
    def dismissRingDisconnectNotice(self) -> None:
        if self._ring_disconnect_notice_visible:
            self._ring_disconnect_notice_visible = False
            self.ringDisconnectNoticeChanged.emit()

    @Property(bool, notify=batteryChanged)
    def batteryAvailable(self) -> bool:
        return self._battery_percentage >= 0

    @Property(bool, notify=batteryChanged)
    def batteryQueryComplete(self) -> bool:
        return self._battery_query_complete

    @Property(int, notify=batteryChanged)
    def batteryPercentage(self) -> int:
        return self._battery_percentage

    @Property(bool, notify=batteryChanged)
    def batteryCharging(self) -> bool:
        return self._battery_charge_status == 1

    @Property(bool, notify=batteryChanged)
    def batteryFull(self) -> bool:
        return self._battery_charge_status == 2

    @Property(bool, notify=settingsChanged)
    def menuBarStatusInfo(self) -> bool:
        return self._menu_bar_status_info

    @menuBarStatusInfo.setter
    def menuBarStatusInfo(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._menu_bar_status_info == enabled:
            return
        self._menu_bar_status_info = enabled
        self._settings.setValue("ui/menuBarStatusInfo", enabled)
        self.settingsChanged.emit()

    @Property(bool, notify=settingsChanged)
    def hasSelectedDevice(self) -> bool:
        return bool(self._selector.strip())

    @Property(bool, notify=reconnectAvailabilityChanged)
    def canReconnect(self) -> bool:
        return self._can_reconnect and bool(self._selector.strip())

    @Property(bool, notify=connectionChanged)
    def canUnbindR1(self) -> bool:
        return bool(self._r1_source is not None and self._connected
                    and not self._disconnect_event.is_set() and not self._firmware_update_busy)

    @Property(bool, notify=recognitionEnabledChanged)
    def recognitionEnabled(self) -> bool:
        return self._recognition_enabled

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._busy

    @Property(str, notify=connectionChanged)
    def connectionState(self) -> str:
        if self._busy and self._disconnect_event.is_set() and (
                self._runtime_active or self._connection_cancel_requested):
            return "cancelling" if self._connection_cancel_requested else "disconnecting"
        if self._connected:
            return "connected"
        if self._busy:
            return "connecting"
        if self._scan_busy:
            return "scanning"
        return self._connection_outcome

    @Property("QVariantMap", notify=connectionChanged)
    def connectionInfo(self):
        from .shared.device_connection import connection_info
        if self._firmware_update_busy:
            return dict(state='updating', label='正在更新固件', shortLabel='固件更新中',
                        detail=self._firmware_update.message, actionText='固件更新中…',
                        action='', enabled=False, pending=True, destructive=False, primary=False)
        return connection_info(self.connectionState, can_reconnect=self.canReconnect,
                               preparing=self._busy, error=self._connection_error)

    @Slot()
    def activateConnectionAction(self):
        action = self.connectionInfo["action"]
        if action == "cancel":
            self.cancelConnection()
        elif action == "disconnect":
            self.disconnectDevice()
        elif action == "connect":
            self.reconnectDevice()

    @Slot()
    def cancelConnection(self):
        if self.connectionState == "connecting":
            self.disconnectDevice()

    @Property(bool, notify=scanBusyChanged)
    def scanBusy(self) -> bool:
        return self._scan_busy

    @Property("QVariantList", notify=devicesChanged)
    def availableDevices(self) -> list[dict[str, object]]:
        query = self._device_search.strip().casefold()
        rows = self._available_devices
        if query in {"r1", "ringo"}:
            rows = [item for item in rows if str(item.get("family", "")).casefold() == query]
        elif query:
            rows = [item for item in rows if query in str(item.get("name", "")).casefold()
                    or query in str(item.get("identifier", "")).casefold()]
        return [{key: value for key, value in item.items() if key != "family"} for item in rows]

    @Property(str, notify=deviceSearchChanged)
    def deviceSearch(self) -> str:
        return self._device_search

    @deviceSearch.setter
    def deviceSearch(self, value: str) -> None:
        value = str(value)
        if value == self._device_search:
            return
        self._device_search = value
        self.deviceSearchChanged.emit()
        self._refresh_scan_message()
        self.devicesChanged.emit()

    @Property(str, notify=devicesChanged)
    def scanMessage(self) -> str:
        return self._scan_message

    @Property(str, notify=statusChanged)
    def statusTitle(self) -> str:
        return self._status_title

    @Property(str, notify=statusChanged)
    def statusDetail(self) -> str:
        return self._status_detail

    @Property(str, notify=statusChanged)
    def statusKind(self) -> str:
        return self._status_kind

    @Property(str, notify=transcriptChanged)
    def transcriptText(self) -> str:
        return self._transcript_text

    @Property(str, notify=transcriptChanged)
    def transcriptPrimaryText(self) -> str:
        """Latest recognized text, separate from the interaction status."""

        return self._transcript_primary_text

    @Property(str, notify=transcriptChanged)
    def transcriptMode(self) -> str:
        """Resolved mode for the current utterance."""

        return self._transcript_mode

    @Property(bool, notify=transcriptChanged)
    def transcriptFinal(self) -> bool:
        return self._transcript_final


    @Property(QObject, constant=True)
    def inlineInput(self) -> QObject:
        return self._inline_input

    @Property(QObject, constant=True)
    def browserExtensions(self) -> QObject:
        return self._browser_extensions

    @Property(QObject, constant=True)
    def startup(self) -> QObject:
        return self._startup

    @Property(QObject, constant=True)
    def localProfile(self) -> QObject:
        return self._local_profile

    @Property(QObject, constant=True)
    def voicePractice(self) -> QObject:
        return self._voice_practice

    @Property(QObject, constant=True)
    def voiceNotes(self) -> QObject:
        return self._voice_notes

    @Property(QObject, constant=True)
    def voiceTutorial(self) -> QObject:
        return self._voice_tutorial

    @Property(QObject, constant=True)
    def appGestures(self) -> QObject:
        return self._app_gestures

    @Property(QObject, constant=True)
    def ringGestures(self) -> QObject:
        return self._ring_gestures

    @Property(QObject, constant=True)
    def agent(self) -> QObject:
        return self._agent

    @Property(QObject, constant=True)
    def modelSettings(self) -> QObject:
        return self._model_settings

    @Property(QObject, constant=True)
    def gestureTrigger(self) -> QObject:
        return self._gesture_trigger

    @Property(QObject, constant=True)
    def touchpad(self) -> QObject:
        return self._touchpad

    @Property(QObject, constant=True)
    def proximity(self) -> QObject:
        return self._proximity

    def _inline_enabled(self) -> bool:
        inline = getattr(self, "_inline_input", None)
        return bool(inline is not None and inline.enabled)

    @Slot(object)
    def _log_inline_diagnostic(self, fields) -> None:
        if isinstance(fields, dict):
            fields = dict(fields)
            # These values have already passed the IME metadata allowlist.
            # Keep context evidence outside the 240-character dict rendering;
            # otherwise the range that explains a failed edit is truncated.
            native = fields.get("client_read_diagnostics", {})
            if isinstance(native, dict):
                for key in ("context_queries", "context_characters", "context_readable_range",
                            "context_requested_range", "context_actual_range"):
                    if key in native:
                        fields[key] = native[key]
            # Flatten the already allowlisted scalar/range evidence as well.
            # Each field fits the event renderer's limit; the full failure
            # evidence survives even when the nested dictionary is truncated.
            for group, prefix in (("client_read_diagnostics", "read"),
                                  ("readback_diagnostics", "readback"),
                                  ("edit_diagnostics", "edit")):
                values = fields.get(group)
                if isinstance(values, dict):
                    for key, value in values.items():
                        fields[f"{prefix}_{key}"] = value
            # Per-partial geometry is useful on disk, but its large repeated
            # records must not grow/repaint the user-facing log for each mark.
            # Status and actionable errors are shown by the normal IME slots.
            self._event_log("INPUT_METHOD", _live_message="", **fields)

    @Slot()
    def _refresh_inline_status(self) -> None:
        if not self._inline_enabled() or not self._desktop_output:
            return
        inline = self._inline_input
        phase = inline._view.get("phase")
        if phase == "error":
            self._set_status("听写未完成", inline.error or inline.connectionStatus, "error")
        elif phase == "starting" and self._recognition_enabled:
            self._set_status("正在准备", f"正在连接输入法，就绪后开始收音；{self.endGestureHint}取消", "starting")
        elif phase == "listening" and self._recognition_enabled:
            if self._ring_mic_on_demand() and not self._utterance_active:
                self._set_status("正在开启戒指麦克风", "收到音频后即可说话", "starting")
            else:
                self._set_status("听写 · 可以说话", f"{self.endGestureHint} 结束本句，Esc 可取消", "listening")
        elif phase == "finishing" and self._recognition_enabled:
            self._set_status("正在定稿", "正在等待本句识别结果", "processing")
        elif phase == "polishing" and self._recognition_enabled:
            self._set_status("正在润色", "正在润色本句听写，可使用取消操作", "processing")
        elif phase in {"dictated", "edited"} and self._recognition_enabled:
            title = ("已听写" if inline._view.get("raw") else "未识别到语音") if phase == "dictated" else "已编辑"
            if phase == "dictated" and inline._view.get("polished"):
                title = "已润色"
            self._set_status(title,
                             inline.error or f"{self.confirmGestureHint} 开始下一句", "running")

    def _record_inline_edit_intent(self, session_id: int) -> None:
        self._inline_unsettled_edits.add(session_id)
        try:
            self._modification_dataset.record_inline_edit_intent(session_id)
        except BaseException as exc:
            self._append_log(f"编辑意图保存失败：{exc}")

    def _record_interrupted_inline_edits(self, reason: str, *, failed: bool = False) -> None:
        for session_id in tuple(self._inline_unsettled_edits):
            try:
                self._modification_dataset.record_application(
                    session_id=session_id, action="apply_failed" if failed else "cancelled",
                    mode=INPUT_MODE_EDIT, method="input_method", error=reason if failed else None)
                self._inline_unsettled_edits.discard(session_id)
            except BaseException as exc:
                self._append_log(f"编辑中断状态保存失败：{exc}")

    def _cancel_inline_requests(self, reason: str, *, failed: bool = False) -> None:
        self._cancel_automatic_voice()
        self._hotwords.discard_pending()
        for request_id in tuple(self._inline_requests):
            self._text_processing_worker.cancel_request(request_id)
            self._pending_text_requests.discard(request_id)
            self._pending_interactions.pop(request_id, None)
            try:
                self._modification_dataset.finish_pending_llm_request(
                    request_id, status="failed" if failed else "cancelled", reason=reason)
            except BaseException as exc:
                self._append_log(f"编辑请求结束状态保存失败：{exc}")
        self._inline_requests.clear()
        self._inline_edit_requests.clear()

    def _submit_inline_edit(self, key, instruction, original, target) -> None:
        self._suspend_recognition_for_interaction()
        inline = self._inline_input
        source, retry = inline._edit_request_sources.pop(key, (key[2], False))
        guide = getattr(self, "firstUseVoiceGuide", None)
        error = guide.edit_request_error(key, instruction) if guide else ""
        if error:
            inline.apply_edit(key, "", error)
            return
        session_id = inline._utterance_sessions.get(source, inline._session_id)
        if retry:
            from .voice.edit_replay import replay_context
            saved = inline._edit_replays.get(source)
            if saved is None or saved.raw_text != instruction or saved.target_text != original:
                inline.apply_edit(key, "", "原编辑输入已不可用，未重新请求模型")
                return
            session_id = saved.session_id
            self._record_inline_edit_intent(session_id)
            options = dict(settings=saved.settings, task_type=saved.task_type,
                           edit_plan=saved.edit_plan, screen_context=replay_context(saved),
                           saved_context=saved.saved_context,
                           routing_mode=saved.routing_mode, reexecuted=True,
                           routed_edit_variant=saved.routed_edit_variant, edit_hotwords=saved.edit_hotwords)
        else:
            options = self._inline_edit_options(key)
        request = self._submit_text_processing(
            instruction, session_id or self._latest_asr_session_id, INPUT_MODE_EDIT,
            target_text=original, target=target,
            snapshot=DesktopTextSnapshot(target, original), update_interaction=False,
            **options,
        )
        self._inline_requests[self._text_request_id] = key
        self._inline_edit_requests[self._text_request_id] = (request, source)
        if not retry:
            self._hotwords.prepare(key, instruction, original, request.settings)
        self._set_interaction_state("processing")

    def _submit_inline_polish(self, key, text, target, source_session_id=None) -> None:
        self._suspend_recognition_for_interaction()
        self._submit_text_processing(
            text, self._latest_asr_session_id if source_session_id is None else source_session_id, TEXT_MODE_POLISH,
            target=target, update_interaction=False,
        )
        self._inline_requests[self._text_request_id] = key
        self._set_interaction_state("processing")

    @Slot(object, object)
    def _prepare_inline_gesture_start(self, completion, connection) -> None:
        if connection is not self._disconnect_event:
            if completion is not None:
                completion(False)
            return
        if completion is None:
            pending, self._pending_inline_audio_start = self._pending_inline_audio_start, None
            if pending is not None:
                pending[0](False)
            self._inline_audio_prepared = ""
            if self._inline_input.active:
                self._inline_input.cancel()
            return
        if (not self._inline_enabled() or not self._desktop_output
                or not self._recognition_event.is_set() or self._disconnect_event.is_set()
                or self._touchpad.strokeSession.engaged):
            completion(False)
            return
        pending, self._pending_inline_audio_start = self._pending_inline_audio_start, (completion, connection)
        if pending is not None:
            pending[0](False)
        self._inline_interruption_logged = False
        self._inline_audio_prepared = ""
        if not self._inline_input.begin(auto_select=True):
            pending, self._pending_inline_audio_start = self._pending_inline_audio_start, None
            if pending is not None:
                pending[0](False)

    @Slot()
    def _inline_gesture_start_ready(self) -> None:
        pending, self._pending_inline_audio_start = self._pending_inline_audio_start, None
        if pending is None:
            return
        completion, connection = pending
        accepted = (connection is self._disconnect_event and not connection.is_set()
                    and self._recognition_event.is_set() and self._inline_input.ready
                    and self._inline_input._view.get("phase") == "listening")
        if accepted:
            self._inline_audio_prepared = self._inline_input._utterance_id
        completion(accepted)
        if not accepted:
            self._inline_input.reset()

    def _interrupt_inline_audio(self, reason: str = "") -> None:
        pending, self._pending_inline_audio_start = self._pending_inline_audio_start, None
        if pending is not None:
            pending[0](False)
        self._inline_audio_prepared = ""
        inline = self._inline_input
        reason = reason or inline.error or (inline.connectionStatus if not inline.ready else "本句已取消")
        if not self._inline_interruption_logged:
            self._inline_interruption_logged = True
            self._event_log("INPUT_METHOD_CANCEL", reason=reason,
                            phase=inline._view.get("phase"), ready=inline.ready,
                            application=inline._view.get("application", ""),
                            lifecycle_event=inline._view.get("lifecycle_event", ""))
            self._append_log(f"听写已停止：{reason}")
        self._set_status("听写已停止", reason,
                         "error" if inline._view.get("phase") == "error" or not inline.ready else "running")
        self._cancel_utterance_event.set()
        self._finish_utterance_event.clear()
        self._utterance_active = False
        self._ignore_asr_updates_until_next_start = True
        if self._latest_asr_session_id:
            self._cancelled_asr_session_ids.add(self._latest_asr_session_id)
        self._cancel_inline_requests(reason, failed=inline._view.get("phase") == "error")
        if inline._view.get("phase") != "undone":
            self._record_interrupted_inline_edits(reason, failed=inline._view.get("phase") == "error")
        self._set_interaction_state("applied")
        self.textProcessingChanged.emit()
        self.llmTextProcessingChanged.emit()
        self._resume_recognition_after_interaction()

    def _settle_inline_input(self, phase: str, text: str) -> None:
        source_session_id = self._inline_input.settled_session_id
        # A source-activation failure can happen before audio START. It has no
        # ASR session, and must never overwrite the preceding history record.
        source_session_id = int(source_session_id or 0)
        self._inline_unsettled_edits.discard(source_session_id)
        if phase == "undone":
            # Cancelling dictation discards the rest of the audio. Ending it
            # normally would let its late endpoint close the next-sentence gate.
            self._interrupt_inline_audio()
        if phase != "edited":
            self._cancel_inline_requests(self._inline_input.error or "编辑已取消／撤销",
                                         failed=phase == "error" or bool(self._inline_input.error))
        self.textProcessingChanged.emit()
        self.llmTextProcessingChanged.emit()
        self._utterance_active = False
        self._transcript_active = False
        self._set_interaction_state("error" if phase == "error" else "applied")
        self.transcriptChanged.emit()
        self._resume_recognition_after_interaction()
        if phase in {"dictated", "edited"}:
            label = ("润色 · 已应用" if self._inline_input._view.get("polished") else "听写 · 已定稿") if phase == "dictated" else "修改 · 已应用"
            self._record_history(label, raw=text)
        if phase == "error":
            self._cancel_utterance_event.set()
            self._ignore_asr_updates_until_next_start = True
            self._append_log(f"实时输入停止：{self._inline_input.error}")
        target = self._inline_input.target_reference()
        try:
            if source_session_id <= 0:
                return
            self._modification_dataset.record_application(
                action={"dictated": "applied", "edited": "applied", "undone": "undone", "error": "apply_failed"}.get(phase, phase),
                session_id=source_session_id,
                mode=INPUT_MODE_EDIT if phase == "edited" else INPUT_MODE_DICTATION,
                application=self._inline_input.history_application(),
                target_key=target.accessibility_id if target is not None else "",
                final_text=text, method="input_method",
                error=self._inline_input.error or None,
            )
            self._refresh_voice_history_entries()
        except BaseException as exc:
            self._append_log(f"输入法应用状态保存失败：{exc}")

    @Property(str, notify=sessionHistoryChanged)
    def sessionHistoryText(self) -> str:
        return "\n\n".join(self._session_history_lines)

    @Property("QVariantList", notify=voiceHistoryChanged)
    def voiceHistoryEntries(self) -> list[dict[str, object]]:
        return list(self._voice_history_entries)

    @Property("QVariantList", notify=voiceHistoryChanged)
    def recentVoiceHistoryEntries(self):
        return self._voice_history_entries[:10]

    @Property(int, notify=voiceHistoryChanged)
    def voiceHistoryCount(self):
        return len(self._voice_history_entries)

    @Property(QObject, constant=True)
    def exportSelection(self):
        if not hasattr(self, "_export_selection"):
            from .export_picker import ExportSelection
            self._export_selection = ExportSelection(self)
        return self._export_selection

    @Property(QObject, constant=True)
    def voiceHistoryExport(self):
        if not hasattr(self, "_voice_history_export"):
            from .voice.history_export_controller import HistoryExportController
            self._voice_history_export = HistoryExportController(self._voice_history, self)
        return self._voice_history_export

    @Property(QObject, constant=True)
    def gestureHistory(self):
        if not hasattr(self, "_gesture_history_controller"):
            from .gestures.history_controller import GestureHistoryController
            self._gesture_history_controller = GestureHistoryController(self._gesture_history, self)
        return self._gesture_history_controller

    @Slot(str, result="QVariantMap")
    def historyApplication(self, identity: str) -> dict:
        from .desktop.application_identity import application_presentation
        return application_presentation(identity)

    @Property(QObject, constant=True)
    def voiceHistoryModel(self) -> QObject:
        return self._voice_history_model

    @Property(QObject, constant=True)
    def filteredVoiceHistoryModel(self) -> QObject:
        return self._filtered_voice_history

    @Property(QObject, constant=True)
    def homeStatistics(self) -> QObject:
        return self._home_statistics

    @Property(str, notify=historyActionMessageChanged)
    def historyActionMessage(self) -> str:
        return self._history_action_message

    @Slot()
    def clearHistoryActionMessage(self) -> None:
        self._history_action_message = ""
        self.historyActionMessageChanged.emit()

    @Property(str, notify=playingVoiceChanged)
    def playingVoicePath(self) -> str:
        return self._playing_voice_path

    @Property(bool, notify=associationChanged)
    def smartAssociationEnabled(self) -> bool:
        return self._smart_association_enabled

    @smartAssociationEnabled.setter
    def smartAssociationEnabled(self, value: bool) -> None:
        enabled = bool(value)
        if enabled == self._smart_association_enabled:
            return
        self._smart_association_enabled = enabled
        self._settings.setValue(
            "dataCollection/smartAssociationEnabled", enabled
        )
        if not enabled:
            self._association_coordinator.clear()
            self._association_queue.clear()
            self._association_recommendation = None
            self._provisional_association_recommendations.clear()
            self._association_detail_visible = False
            self._stop_manual_association_watch()
        self.associationChanged.emit()

    @Property(bool, notify=associationChanged)
    def associationRecommendationVisible(self) -> bool:
        return self._association_recommendation is not None

    @Property(str, notify=associationChanged)
    def associationRecommendationTitle(self) -> str:
        recommendation = self._association_recommendation
        return recommendation.title if recommendation is not None else ""

    @Property(str, notify=associationChanged)
    def associationRecommendationPositiveLabel(self) -> str:
        recommendation = self._association_recommendation
        return recommendation.positive_label if recommendation is not None else ""

    @Property(str, notify=associationChanged)
    def associationRecommendationPositiveText(self) -> str:
        recommendation = self._association_recommendation
        return recommendation.positive_text if recommendation is not None else ""

    @Property(int, notify=associationChanged)
    def associationPopupTargetX(self) -> int:
        recommendation = self._association_recommendation
        return recommendation.chosen.target_x if recommendation is not None else 0

    @Property(int, notify=associationChanged)
    def associationPopupTargetY(self) -> int:
        recommendation = self._association_recommendation
        return recommendation.chosen.target_y if recommendation is not None else 0

    @Property(int, notify=associationChanged)
    def associationPopupTargetWidth(self) -> int:
        recommendation = self._association_recommendation
        return recommendation.chosen.target_width if recommendation is not None else 0

    @Property(int, notify=associationChanged)
    def associationPopupTargetHeight(self) -> int:
        recommendation = self._association_recommendation
        return recommendation.chosen.target_height if recommendation is not None else 0

    @Property(bool, notify=associationChanged)
    def associationDetailVisible(self) -> bool:
        return self._association_detail_visible

    @Property("QVariantList", notify=associationChanged)
    def associationDetailEntries(self) -> list[dict[str, object]]:
        recommendation = self._association_recommendation
        return recommendation.ui_entries() if recommendation is not None else []

    @Property(bool, notify=associationChanged)
    def associationCenterVisible(self) -> bool:
        return self._association_center_visible

    @Property(str, notify=associationChanged)
    def associationCenterStage(self) -> str:
        return self._association_center_stage

    @Property(str, notify=associationChanged)
    def associationCenterLastCreatedId(self) -> str:
        return self._association_center_last_created_id

    @Property(str, notify=associationChanged)
    def associationCenterKind(self) -> str:
        return self._association_center_kind

    @Property(str, notify=associationChanged)
    def associationCenterAsrSubtype(self) -> str:
        return self._association_center_asr_subtype

    @Property("QVariantList", notify=associationChanged)
    def associationCenterEntries(self) -> list[dict[str, object]]:
        return list(self._association_center_entries)

    @Property("QVariantList", notify=associationChanged)
    def associationCenterConfirmationEntries(self) -> list[dict[str, object]]:
        chosen, rejected = self._association_center_selected_entries()
        rows: list[dict[str, object]] = []
        if chosen is not None:
            rows.append({**chosen, "role": "chosen", "roleLabel": "正例"})
        rows.extend(
            {**item, "role": "rejected", "roleLabel": "反例"}
            for item in rejected
        )
        return rows

    @Property(str, notify=associationChanged)
    def associationCenterSelectionSummary(self) -> str:
        chosen = 1 if self._association_center_chosen_id else 0
        rejected = len(self._association_center_rejected_ids)
        return f"已选择：{chosen} 个正例 · {rejected} 个反例"

    @Property(bool, notify=associationChanged)
    def associationCenterCanSave(self) -> bool:
        return bool(
            self._association_center_kind
            and self._association_center_chosen_id
            and self._association_center_rejected_ids
        )

    @Slot(str, result=str)
    def associationCenterRole(self, interaction_id: str) -> str:
        value = str(interaction_id)
        if value == self._association_center_chosen_id:
            return "chosen"
        if value in self._association_center_rejected_ids:
            return "rejected"
        return ""

    @Slot(str, str)
    def performAssociationAction(self, action: str, payload: str = "") -> None:
        """Thread-safe command entry used by QML and future Ring gestures."""
        self._associationActionRequested.emit(str(action), str(payload))

    @Slot(str, str)
    def _apply_association_action(self, action: str, payload: str) -> None:
        if not self._association_actions.dispatch(action, payload):
            self._append_log(f"忽略未知关联动作：{action}")

    def _register_association_actions(self) -> None:
        handlers = {
            "recommendation.accept": lambda _payload: self._accept_recommendation(),
            "recommendation.reject": lambda _payload: self._reject_recommendation(),
            "recommendation.details.open": lambda _payload: self._set_association_details(True),
            "recommendation.details.close": lambda _payload: self._set_association_details(False),
            "center.open": lambda _payload: self._open_association_center(),
            "center.close": lambda _payload: self._close_association_center(),
            "center.create": lambda _payload: self._begin_association_center_draft(),
            "center.back": lambda _payload: self._back_association_center(),
            "center.kind": self._select_association_center_kind,
            "center.asrSubtype": self._select_association_center_asr_subtype,
            "center.chosen": lambda payload: self._set_association_center_role(payload, "chosen"),
            "center.rejected": lambda payload: self._set_association_center_role(payload, "rejected"),
            "center.clear": lambda _payload: self._clear_association_center_selection(),
            "center.confirm": lambda _payload: self._confirm_association_center_draft(),
            "center.commit": lambda _payload: self._save_association_center(),
            "center.loadMore": lambda _payload: self._load_more_association_candidates(),
        }
        for action, handler in handlers.items():
            self._association_actions.register(action, handler)

    def _set_association_details(self, visible: bool) -> None:
        self._association_detail_visible = bool(
            visible and self._association_recommendation is not None
        )
        if self._association_detail_visible:
            self._association_center_visible = False
        self.associationChanged.emit()

    def _accept_recommendation(self) -> None:
        recommendation = self._association_recommendation
        if recommendation is None:
            return
        try:
            association_id = self._modification_dataset.create_association(
                kind=recommendation.kind,
                subtype=recommendation.subtype,
                chosen=self._association_member_reference(recommendation.chosen),
                rejected=[
                    self._association_member_reference(item)
                    for item in recommendation.rejected
                ],
                source="auto_recommended",
                relation_type=recommendation.relation_type,
            )
        except BaseException as exc:
            self._append_log(f"关联推荐保存失败：{exc}")
            return
        self._append_log(
            f"已保存关联 {association_id}：1 个正例、"
            f"{len(recommendation.rejected)} 个反例"
        )
        applied_match = next(
            (
                (key, applied)
                for key, applied in self._all_operations()
                if applied.session_id == recommendation.chosen.session_id
                and applied.mode == recommendation.chosen.mode
            ),
            None,
        )
        if applied_match is not None:
            self._commit_associated_result(*applied_match)
        self._advance_association_recommendation()

    def _reject_recommendation(self) -> None:
        if self._association_recommendation is None:
            return
        self._append_log("已忽略本次关联推荐")
        self._advance_association_recommendation()

    def _advance_association_recommendation(self) -> None:
        self._association_detail_visible = False
        self._association_recommendation = (
            self._association_queue.popleft() if self._association_queue else None
        )
        self.associationChanged.emit()

    def _open_association_center(self) -> None:
        self._association_detail_visible = False
        self._association_center_visible = True
        self._association_center_stage = "home"
        self._association_center_last_created_id = ""
        self._association_center_kind = ""
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        self.associationChanged.emit()

    def _close_association_center(self) -> None:
        self._association_center_visible = False
        self._association_center_stage = "home"
        self._association_center_last_created_id = ""
        self._association_center_kind = ""
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        self.associationChanged.emit()

    def _begin_association_center_draft(self) -> None:
        self._association_center_stage = "type"
        self._association_center_last_created_id = ""
        self._association_center_kind = ""
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        self.associationChanged.emit()

    def _back_association_center(self) -> None:
        if self._association_center_stage == "confirm":
            self._association_center_stage = "select"
        elif self._association_center_stage == "select":
            self._association_center_stage = "type"
            self._association_center_kind = ""
            self._association_center_entries = []
            self._clear_association_center_selection(emit=False)
        elif self._association_center_stage == "type":
            self._association_center_stage = "home"
        self.associationChanged.emit()

    def _select_association_center_kind(self, kind: str) -> None:
        normalized = str(kind).strip().lower()
        if normalized not in {ASSOCIATION_ASR, ASSOCIATION_LLM}:
            return
        if self._association_center_stage != "type":
            return
        self._association_center_kind = normalized
        self._association_center_stage = "select"
        self._association_center_limit = 40
        self._clear_association_center_selection(emit=False)
        self._reload_association_center()

    def _select_association_center_asr_subtype(self, subtype: str) -> None:
        normalized = str(subtype).strip()
        if normalized not in {ASR_DICTATION_RETRY, ASR_INSTRUCTION_RETRY}:
            return
        self._association_center_asr_subtype = normalized
        self._clear_association_center_selection(emit=False)
        if self._association_center_kind == ASSOCIATION_ASR:
            self._reload_association_center()

    def _reload_association_center(self) -> None:
        try:
            self._association_center_entries = (
                self._modification_dataset.load_association_candidates(
                    self._association_center_kind,
                    asr_subtype=self._association_center_asr_subtype,
                    limit=self._association_center_limit,
                )
            )
        except BaseException as exc:
            self._association_center_entries = []
            self._append_log(f"读取关联候选失败：{exc}")
        self.associationChanged.emit()

    def _load_more_association_candidates(self) -> None:
        if (
            self._association_center_stage != "select"
            or not self._association_center_kind
        ):
            return
        self._association_center_limit += 40
        self._reload_association_center()

    def _set_association_center_role(self, interaction_id: str, role: str) -> None:
        if self._association_center_stage != "select":
            return
        value = str(interaction_id).strip()
        candidate = next(
            (
                item for item in self._association_center_entries
                if str(item.get("interactionId", "")) == value
            ),
            None,
        )
        if not value or candidate is None:
            return
        if role == "chosen":
            positive = (
                str(
                    candidate.get("asrText", "")
                    or candidate.get("resultText", "")
                ).strip()
                if self._association_center_kind == ASSOCIATION_ASR
                else str(candidate.get("resultText", "")).strip()
            )
            if not positive:
                self._append_log("空结果不能设为正例")
                return
            self._association_center_chosen_id = (
                "" if self._association_center_chosen_id == value else value
            )
            self._association_center_rejected_ids.discard(value)
        else:
            if value in self._association_center_rejected_ids:
                self._association_center_rejected_ids.remove(value)
            else:
                self._association_center_rejected_ids.add(value)
                if self._association_center_chosen_id == value:
                    self._association_center_chosen_id = ""
        self.associationChanged.emit()

    def _clear_association_center_selection(self, *, emit: bool = True) -> None:
        self._association_center_chosen_id = ""
        self._association_center_rejected_ids.clear()
        if emit:
            self.associationChanged.emit()

    def _association_center_selected_entries(
        self,
    ) -> tuple[dict[str, object] | None, list[dict[str, object]]]:
        chosen = next(
            (
                item
                for item in self._association_center_entries
                if str(item.get("interactionId", ""))
                == self._association_center_chosen_id
            ),
            None,
        )
        rejected = [
            item
            for item in self._association_center_entries
            if str(item.get("interactionId", ""))
            in self._association_center_rejected_ids
        ]
        return chosen, rejected

    def _confirm_association_center_draft(self) -> None:
        if self._association_center_stage != "select":
            return
        if not self.associationCenterCanSave:
            return
        self._association_center_stage = "confirm"
        self.associationChanged.emit()

    def _save_association_center(self) -> None:
        if (
            self._association_center_stage != "confirm"
            or not self.associationCenterCanSave
        ):
            return
        chosen, rejected = self._association_center_selected_entries()
        if chosen is None or not rejected:
            return
        subtype = (
            self._association_center_asr_subtype
            if self._association_center_kind == ASSOCIATION_ASR
            else "edit_preference"
        )
        try:
            association_id = self._modification_dataset.create_association(
                kind=self._association_center_kind,
                subtype=subtype,
                chosen=self._association_candidate_reference(chosen, chosen=True),
                rejected=[
                    self._association_candidate_reference(item, chosen=False)
                    for item in rejected
                ],
                source="manual_association_center",
                relation_type=(
                    "same_intent_retry"
                    if self._association_center_kind == ASSOCIATION_ASR
                    else ""
                ),
            )
        except BaseException as exc:
            self._append_log(f"手动关联保存失败：{exc}")
            return
        self._append_log(
            f"已保存关联 {association_id}：1 个正例、{len(rejected)} 个反例"
        )
        chosen_interaction_id = str(chosen.get("interactionId", ""))
        applied_match = next(
            (
                (key, applied)
                for key, applied in self._all_operations()
                if self._modification_dataset.interaction_id_for_session(
                    applied.session_id
                )
                == chosen_interaction_id
            ),
            None,
        )
        if applied_match is not None:
            self._commit_associated_result(*applied_match)
        self._association_center_last_created_id = association_id
        self._association_center_stage = "home"
        self._association_center_kind = ""
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        self.associationChanged.emit()

    @staticmethod
    def _association_candidate_reference(
        candidate: dict, *, chosen: bool
    ) -> dict:
        reference = {
            "interaction_id": str(candidate.get("interactionId", "")),
            "request_id": int(candidate.get("requestId", 0) or 0),
        }
        if chosen and candidate.get("resultId"):
            reference["result_id"] = str(candidate["resultId"])
        return reference

    @staticmethod
    def _association_member_reference(member: AssociationMember) -> dict:
        return {
            "interaction_id": member.interaction_id,
            "request_id": member.request_id,
            "result_id": member.result_id,
        }

    @staticmethod
    def _association_target_key(target: DesktopTargetRef | None) -> str:
        # Association recommendations must obey the same text-field boundary as
        # undo. Two editors inside one application are not interchangeable.
        return AppController._operation_target_key(target)

    @staticmethod
    def _operation_target_key(target: DesktopTargetRef | None) -> str:
        """Identify one runtime text field, not merely its owning application."""

        if target is None:
            return ""
        if target.accessibility_id:
            control_identity = target.accessibility_id
        elif target.uia_control is not None:
            control_identity = "uia:" + ".".join(
                str(value) for value in target.uia_control.runtime_id
            )
        elif target.control_handle:
            control_identity = f"control:{int(target.control_handle)}"
        elif target.screen_width > 0 and target.screen_height > 0:
            control_identity = ":".join(
                (
                    "bounds",
                    str(int(target.screen_x)),
                    str(int(target.screen_y)),
                    str(int(target.screen_width)),
                    str(int(target.screen_height)),
                )
            )
        else:
            # This identity is deliberately application-local and ambiguous.
            # The foreground poll will refuse to expose it unless the platform
            # adapter can later prove that this exact field is still focused.
            control_identity = "unresolved"
        return ":".join(
            (
                str(int(target.process_id)),
                str(int(target.window_handle)),
                control_identity,
            )
        )

    @staticmethod
    def _target_has_text_field_identity(target: DesktopTargetRef) -> bool:
        """Return whether one focused field can be distinguished from its app."""

        return bool(
            target.accessibility_id
            or target.uia_control is not None
            or target.control_handle
            or (target.screen_width > 0 and target.screen_height > 0)
        )

    @classmethod
    def _operation_can_switch_mode(cls, operation: _AppliedInteraction) -> bool:
        """Reject only an unverifiable conversion away from a full clear.

        A non-empty applied value can be compared with the focused field before
        it is replaced. An empty field carries no such evidence, so a process-
        only target cannot safely be distinguished from another empty field in
        the same application.
        """

        if operation.mode != INPUT_MODE_EDIT or operation.applied_text:
            return True
        target = (
            operation.original_snapshot.target
            if operation.original_snapshot is not None
            else operation.target
        )
        return cls._target_has_text_field_identity(target)

    @staticmethod
    def _operation_mode_correction_failure(
        operation: _AppliedInteraction,
    ) -> str:
        """Return a terminal error for the operation's alternate mode."""

        if operation.mode_switch_error:
            return str(operation.mode_switch_error)
        interaction = operation.auto_context
        if interaction is None:
            return ""
        alternate_mode = (
            INPUT_MODE_DICTATION
            if operation.mode == INPUT_MODE_EDIT
            else INPUT_MODE_EDIT
        )
        candidate_error = str(
            interaction.candidate_errors.get(alternate_mode, "") or ""
        ).strip()
        if candidate_error:
            return candidate_error
        result = interaction.results.get(alternate_mode)
        if result is None:
            return ""
        if result.error:
            return str(result.error).strip() or "另一种处理方式不可用"
        if alternate_mode == INPUT_MODE_EDIT and (
            result.final_text == result.target_text
            or not str(result.final_text or "").strip()
        ):
            return "没有可应用的编辑结果"
        if alternate_mode == INPUT_MODE_DICTATION and not str(
            result.final_text or result.raw_text or ""
        ).strip():
            return "没有可应用的听写结果"
        return ""

    def _failed_edit_fallback_interaction(self) -> _AutoInteraction | None:
        """Return the failed edit whose raw dictation can still be applied."""

        interaction = self._active_auto_interaction
        if (
            not self._transcript_active
            or self._interaction_state != "error"
            or interaction is None
            or not interaction.classified
            or interaction.selected_mode != INPUT_MODE_EDIT
        ):
            return None
        result = interaction.results.get(INPUT_MODE_DICTATION)
        if (
            result is None
            or result.error
            or not str(result.final_text or result.raw_text or "").strip()
        ):
            return None
        return interaction

    def _association_member(
        self,
        *,
        session_id: int,
        target: DesktopTargetRef | None,
        mode: str,
        status: str,
    ) -> AssociationMember | None:
        target_key = self._association_target_key(target)
        if not target_key:
            return None
        try:
            value = self._modification_dataset.association_member_for_session(
                int(session_id),
                target_key=target_key,
                mode=normalize_input_mode(mode),
                status=status,
            )
        except BaseException as exc:
            self._append_log(f"读取关联记录失败：{exc}")
            return None
        if not value:
            return None
        return AssociationMember(
            interaction_id=str(value.get("interaction_id", "")),
            session_id=int(value.get("session_id", 0) or 0),
            request_id=int(value.get("request_id", 0) or 0),
            mode=str(value.get("mode", "")),
            target_key=str(value.get("target_key", "")),
            asr_text=str(value.get("asr_text", "")),
            result_text=str(value.get("result_text", "")),
            status=str(value.get("status", "")),
            audio_path=str(value.get("audio_path", "")),
            created_at=str(value.get("created_at", "")),
            target_x=int(target.screen_x),
            target_y=int(target.screen_y),
            target_width=int(target.screen_width),
            target_height=int(target.screen_height),
        )

    def _record_association_failure(
        self,
        *,
        session_id: int,
        target: DesktopTargetRef | None,
        mode: str,
        status: str,
    ) -> AssociationMember | None:
        if not self._smart_association_enabled:
            return None
        member = self._association_member(
            session_id=session_id,
            target=target,
            mode=mode,
            status=status,
        )
        if member is not None:
            self._association_coordinator.record_failure(member)
        return member

    def _record_association_success(
        self, interaction: _AppliedInteraction
    ) -> list[AssociationRecommendation]:
        target_key = self._operation_target_key(interaction.target)
        self._provisional_association_recommendations.pop(target_key, None)
        if not self._smart_association_enabled:
            return []
        member = self._association_member(
            session_id=interaction.session_id,
            target=interaction.target,
            mode=interaction.mode,
            status="accepted",
        )
        if member is None:
            return []
        recommendations = self._association_coordinator.record_success(member)
        if not recommendations:
            return []
        self._provisional_association_recommendations[target_key] = list(
            recommendations
        )
        self._association_queue.extend(recommendations)
        if self._association_recommendation is None:
            self._association_recommendation = self._association_queue.popleft()
        self.associationChanged.emit()
        return recommendations

    def _start_manual_association_watch(
        self,
        target: DesktopTargetRef | None,
        member: AssociationMember | None,
        *,
        baseline: str | None = None,
    ) -> None:
        if (
            not self._smart_association_enabled
            or target is None
            or member is None
        ):
            return
        adapter = self._desktop_target_adapter()
        observer = getattr(adapter, "observe_text", None)
        if not callable(observer):
            self._append_log("当前文本框不支持无干扰观察，已跳过手写结果自动关联")
            return
        if baseline is None:
            try:
                snapshot = observer(target)
                baseline = snapshot.text
            except BaseException:
                return
        self._manual_association_watch = (target, str(baseline), member)
        self._manual_association_watch_deadline = time.monotonic() + 60.0
        self._manual_association_candidate_text = ""
        self._manual_association_candidate_since = 0.0
        self._manual_association_timer.start()

    def _stop_manual_association_watch(self) -> None:
        self._manual_association_watch = None
        self._manual_association_watch_deadline = 0.0
        self._manual_association_candidate_text = ""
        self._manual_association_candidate_since = 0.0
        self._manual_association_timer.stop()

    @Slot()
    def _poll_manual_association_result(self) -> None:
        watched = self._manual_association_watch
        if watched is None or not self._smart_association_enabled:
            self._stop_manual_association_watch()
            return
        if time.monotonic() >= self._manual_association_watch_deadline:
            self._stop_manual_association_watch()
            return
        target, baseline, failed_member = watched
        try:
            observer = getattr(
                self._desktop_target_adapter(), "observe_text", None
            )
            if not callable(observer):
                self._stop_manual_association_watch()
                return
            snapshot = observer(target)
            current = snapshot.text
        except BaseException:
            return
        if current == baseline:
            self._manual_association_candidate_text = ""
            self._manual_association_candidate_since = 0.0
            return
        positive_text = (
            self._inserted_text(baseline, current)
            if failed_member.mode == INPUT_MODE_DICTATION
            else current
        )
        if not positive_text:
            return
        now = time.monotonic()
        if positive_text != self._manual_association_candidate_text:
            self._manual_association_candidate_text = positive_text
            self._manual_association_candidate_since = now
            return
        if now - self._manual_association_candidate_since < 1.5:
            return
        try:
            result_id = self._modification_dataset.record_manual_result(
                failed_member.interaction_id,
                text=positive_text,
                mode=failed_member.mode,
            )
        except BaseException as exc:
            self._append_log(f"人工结果保存失败：{exc}")
            return
        chosen = replace(
            failed_member,
            request_id=0,
            result_id=result_id,
            asr_text=(
                positive_text
                if failed_member.mode == INPUT_MODE_DICTATION
                else failed_member.asr_text
            ),
            result_text=positive_text,
            status="手动修改正例",
            occurred_monotonic=time.monotonic(),
        )
        recommendations = self._association_coordinator.record_manual_success(chosen)
        self._stop_manual_association_watch()
        if not recommendations:
            return
        self._association_queue.extend(recommendations)
        if self._association_recommendation is None:
            self._association_recommendation = self._association_queue.popleft()
        self.associationChanged.emit()

    @staticmethod
    def _inserted_text(before: str, after: str) -> str:
        chunks: list[str] = []
        for tag, _i1, _i2, j1, j2 in SequenceMatcher(
            None, str(before), str(after)
        ).get_opcodes():
            if tag in {"insert", "replace"}:
                chunks.append(str(after)[j1:j2])
        return "".join(chunks).strip()

    def _active_operation_stack(self) -> list[_AppliedInteraction]:
        if not self._active_operation_target_key:
            return []
        return self._operation_stacks.get(self._active_operation_target_key, [])

    def _operation_stack_for_target(
        self,
        target: DesktopTargetRef,
        *,
        create: bool = False,
    ) -> tuple[str, list[_AppliedInteraction]]:
        key = self._operation_target_key(target)
        if not key:
            return "", []
        if create:
            return key, self._operation_stacks.setdefault(key, [])
        return key, self._operation_stacks.get(key, [])

    def _all_operations(self) -> list[tuple[str, _AppliedInteraction]]:
        return [
            (key, operation)
            for key, stack in self._operation_stacks.items()
            for operation in reversed(stack)
        ]

    def _find_operation_for_route(
        self, route_id: int
    ) -> tuple[str, _AppliedInteraction] | None:
        for key, operation in self._all_operations():
            if (
                operation.auto_context is not None
                and operation.auto_context.route_id == int(route_id)
            ):
                return key, operation
        return None

    def _latest_operation(self) -> _AppliedInteraction | None:
        stack = self._active_operation_stack()
        return stack[-1] if stack else None

    def _active_undo_target(self) -> DesktopTargetRef | None:
        destination = self._native_undo_targets.get(self._active_operation_target_key)
        return destination.target if destination is not None else None

    def _target_is_focused(self, target: DesktopTargetRef) -> bool:
        checker = getattr(self._desktop_target_adapter(), "is_foreground", None)
        if not callable(checker):
            return True
        try:
            return bool(checker(target))
        except BaseException:
            return False

    def _operation_target_is_focused(
        self, operation: _AppliedInteraction
    ) -> bool:
        """Validate a field even when its accessibility wrapper was rebuilt."""

        if self._target_is_focused(operation.target):
            return True
        adapter = self._desktop_target_adapter()
        application_checker = getattr(adapter, "is_application_foreground", None)
        if not callable(application_checker):
            return False
        try:
            if not application_checker(operation.target):
                return False
        except BaseException:
            return False
        original = operation.original_snapshot
        if original is None:
            return False
        # A changed AX/UIA wrapper is accepted only when the currently focused
        # field still contains the exact state created by this operation. This
        # keeps the retained operation actionable while refusing another field in the
        # same application when its contents differ.
        try:
            # macOS web editors can change both AX identity and geometry when
            # their content grows.  Read the *current* focused AXValue without
            # applying the stale identity/geometry filters; the exact saved-text
            # comparison below is what authorizes the conversion.
            observe_focused = getattr(adapter, "observe_focused_text", None)
            if callable(observe_focused):
                current_text = str(observe_focused(original.target).text)
            else:
                current_text = self._read_target_text_for_undo(
                    original.target,
                    allow_focused_fallback=True,
                    allow_empty=not bool(operation.applied_text),
                )
        except BaseException as exc:
            self._append_log(f"类型转换目标校验失败：{exc}")
            return False
        if current_text is None:
            return False
        if operation.mode == INPUT_MODE_EDIT:
            return macos_texts_equivalent(current_text, operation.applied_text)
        return self._dictation_state_matches_snapshot(
            current_text,
            original.text,
            operation.applied_text,
        )

    def _mark_undo_target_unfocused(self) -> None:
        if self._applied_target_foreground:
            self._applied_target_foreground = False
            self.interactionChanged.emit()


    @staticmethod
    def _short_text(value: str, limit: int = 28) -> str:
        text = " ".join(str(value or "").split())
        return text if len(text) <= limit else f"{text[:limit]}…"

    @classmethod
    def _processing_status_text(cls, mode: str, raw_text: str) -> str:
        """Show the recognized command only once an utterance is known as edit."""
        if normalize_input_mode(mode) != INPUT_MODE_EDIT:
            return "正在处理文本"
        instruction = cls._short_text(raw_text, limit=64)
        return (
            f"正在处理文本 · 指令：{instruction}"
            if instruction
            else "正在处理文本"
        )

    @classmethod
    def _edit_result_summary(cls, before: str, after: str) -> str:
        if not after:
            return "已清空当前文本"
        matcher = SequenceMatcher(None, str(before), str(after))
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            old = cls._short_text(str(before)[i1:i2])
            new = cls._short_text(str(after)[j1:j2])
            if tag == "insert":
                return f"已添加：“{new}”"
            if tag == "delete":
                return f"已删除：“{old}”"
            return f"已将“{old}”改为“{new}”"
        return "修改已应用"

    @Property(str, notify=interactionChanged)
    def interactionState(self) -> str:
        return self._interaction_state

    @Property(bool, notify=interactionChanged)
    def undoAvailable(self) -> bool:
        return self._active_undo_target() is not None

    @Property(bool, notify=interactionChanged)
    def nativeUndoAvailable(self) -> bool:
        """Keyboard/gestures remain available after the voice stack is exhausted."""
        if getattr(self, "_inline_input", None) is not None and self._inline_input.enabled:
            return self._inline_input.canUndo
        target = self._active_undo_target()
        return bool(
            target is not None
            and not self._quitting
            and not self._voice_history_closed
            and not self._utterance_active
            and self._interaction_state not in {"listening", "processing", "review"}
            and self._mode_switch_application is None
            and self._target_is_focused(target)
        )

    @Property(bool, notify=interactionChanged)
    def interactionCanCancel(self) -> bool:
        if getattr(self, "_inline_input", None) is not None and self._inline_input.enabled:
            return self._inline_input.active
        # Once text has been applied, any remaining request belongs only to the
        # optional alternate-mode cache. Escape must undo the applied operation
        # instead of cancelling that background work first.
        if self._interaction_state == "applied" and self.undoAvailable:
            return False
        return bool(
            self._utterance_active
            or self._active_auto_interaction is not None
            or self._pending_text_requests
            or self._pending_mode_routes
            or self._pending_dictation_result is not None
            or self._interaction_state
            in {"listening", "processing"}
        )


    @Property(bool, notify=interactionChanged)
    def modeConversionAvailable(self) -> bool:
        """Keep explicit gesture conversion available after timeout/failure.

        A failed alternate candidate was produced in the background before the
        user asked for a conversion. It must not prevent an explicit conversion
        correction from reaching ``switchCurrentInputMode``, which can retry
        that candidate with the user's now-unambiguous intent.
        """

        if self._current_voice_routing_mode() == INPUT_ROUTING_AUTO:
            return False
        if getattr(self, "_inline_input", None) is not None and self._inline_input.enabled:
            return self._inline_input.canRequestConversion
        if self._current_voice_routing_mode() == INPUT_ROUTING_ROUTED_EDIT:
            return bool(self._utterance_active)
        operation = self._latest_operation()
        return bool(
            self._applied_target_foreground
            and self._interaction_state not in {"listening", "processing", "review"}
            and operation is not None
            and operation.auto_context is not None
            and self._operation_can_switch_mode(operation)
        )


    @Property(bool, notify=interactionChanged)
    def processingModeCorrectionAvailable(self) -> bool:
        if self._current_voice_routing_mode() != INPUT_ROUTING_MANUAL:
            return False
        interaction = self._active_auto_interaction
        failed_edit_fallback = self._failed_edit_fallback_interaction()
        return bool(
            failed_edit_fallback is not None
            or (
                self._transcript_active
                and self._interaction_state == "processing"
                and interaction is not None
                and interaction.classified
                and interaction.selected_mode == INPUT_MODE_EDIT
                and INPUT_MODE_DICTATION in getattr(interaction, "results", {})
            )
        )


    @Property(int, notify=interactionChanged)
    def undoDepth(self) -> int:
        return len(self._active_operation_stack())


    @Property(str, notify=logChanged)
    def logText(self) -> str:
        return "\n".join(self._log_lines)

    @Property(str, constant=True)
    def diagnosticLogPath(self) -> str:
        return str(self._diagnostic_log.path)

    @Property(QObject, constant=True)
    def diagnosticExport(self):
        if not hasattr(self, "_diagnostic_export"):
            from .diagnostic_export_controller import DiagnosticExportController
            self._diagnostic_export = DiagnosticExportController(self)
        return self._diagnostic_export

    @Slot(result=str)
    def readDiagnosticLog(self) -> str:
        return self._diagnostic_log.tail(after_marker=self._diagnostic_view_marker)

    @Property(bool, notify=trayAvailableChanged)
    def trayAvailable(self) -> bool:
        return self._tray_available

    @Property(str, notify=inputModeChanged)
    def inputMode(self) -> str:
        return self._input_mode

    @inputMode.setter
    def inputMode(self, value: str) -> None:
        mode = normalize_input_mode(value)
        if mode == self._input_mode:
            return
        previous_mode = self._input_mode
        self._input_mode = mode
        self._settings.setValue("input/mode", mode)
        self.inputModeChanged.emit()
        self._event_log(
            "USER_SETTING",
            setting="input_mode",
            previous=previous_mode,
            value=mode,
        )
        label = "修改" if mode == INPUT_MODE_EDIT else "输入"
        self._append_log(f"输入模式已切换为：{label}")

    @Property(bool, notify=automaticPolishChanged)
    def automaticPolish(self):
        return self._inline_input.configured_automatic_polish

    @automaticPolish.setter
    def automaticPolish(self, enabled):
        if bool(enabled) != self.automaticPolish:
            self._dictation_preview.dismiss()
            self._inline_input.set_automatic_polish(enabled)
            self._settings.setValue("input/automaticPolish", bool(enabled))
            self.automaticPolishChanged.emit()

    @Property(str, notify=inputRoutingModeChanged)
    def inputRoutingMode(self) -> str:
        return self._input_routing_mode

    @Property(QObject, constant=True)
    def clefConnection(self):
        return self._clef_connection

    @inputRoutingMode.setter
    def inputRoutingMode(self, value: str) -> None:
        mode = normalize_input_routing_mode(value)
        if mode == self._input_routing_mode:
            return
        previous_mode = self._input_routing_mode
        self._input_routing_mode = mode
        self._configure_voice_mode()
        self._settings.setValue("input/routingMode", mode)
        self.inputRoutingModeChanged.emit()
        self._event_log(
            "USER_SETTING",
            setting="input_routing_mode",
            previous=previous_mode,
            value=mode,
        )
        label = INPUT_ROUTING_LABELS[mode]
        self._append_log(f"听写/指令路由已切换为：{label}")


    @Property(str, notify=settingsChanged)
    def routedEditVariant(self) -> str:
        return self._routed_edit_variant

    @routedEditVariant.setter
    def routedEditVariant(self, value: str) -> None:
        variant = selectable_routed_edit_variant(value)
        if variant == self._routed_edit_variant:
            return
        previous = self._routed_edit_variant
        self._routed_edit_variant = variant
        self._settings.setValue("input/routedEditVariant", variant)
        self.settingsChanged.emit()
        self._event_log("USER_SETTING", setting="routed_edit_variant", previous=previous, value=variant)
        self._append_log(f"手动编辑版本已切换为：{ROUTED_EDIT_VARIANT_LABELS[variant]}，下次录音生效")

    @Property(bool, notify=settingsChanged)
    def automaticDictationCleanupEnabled(self) -> bool:
        return self._automatic_dictation_cleanup_enabled

    @automaticDictationCleanupEnabled.setter
    def automaticDictationCleanupEnabled(self, value: bool) -> None:
        enabled = bool(value)
        if enabled == self._automatic_dictation_cleanup_enabled:
            return
        self._automatic_dictation_cleanup_enabled = enabled
        self._settings.setValue("input/automaticDictationCleanupEnabled", enabled)
        self.settingsChanged.emit()
        self._event_log("USER_SETTING", setting="automatic_dictation_cleanup", value=enabled)

    @Property(bool, notify=settingsChanged)
    def ocrContextEnabled(self) -> bool:
        return self._ocr_context_enabled

    @ocrContextEnabled.setter
    def ocrContextEnabled(self, value: bool) -> None:
        enabled = bool(value)
        if enabled == self._ocr_context_enabled:
            return
        self._ocr_context_enabled = enabled
        self._settings.setValue("input/ocrContextEnabled", enabled)
        self.settingsChanged.emit()
        self._event_log("USER_SETTING", setting="ocr_context_enabled", value=enabled)

    @Property(int, notify=voiceHudAppearanceChanged)
    def voiceHudScale(self) -> int:
        return self._voice_hud_scale

    @voiceHudScale.setter
    def voiceHudScale(self, value: int) -> None:
        value = max(80, min(140, int(value)))
        if value == self._voice_hud_scale:
            return
        self._voice_hud_scale = value
        self._settings.setValue("ui/voiceHudScale", value)
        self._inline_input.set_hud_scale(value)
        self.voiceHudAppearanceChanged.emit()

    @Property(str, notify=settingsChanged)
    def historyActionMode(self) -> str:
        return self._history_action_mode

    @historyActionMode.setter
    def historyActionMode(self, value: str) -> None:
        if value not in {"undo", "next", "retry", "system_retry"} or value == self._history_action_mode:
            return
        self._history_action_mode = value
        self._settings.setValue("input/historyActionMode", value)
        self._inline_input.configure(history_action_mode=value)
        self.settingsChanged.emit()

    @Property(bool, notify=settingsChanged)
    def autoReturnInputSource(self) -> bool:
        return self._auto_return_input_source

    @autoReturnInputSource.setter
    def autoReturnInputSource(self, value: bool) -> None:
        value = bool(value)
        if value == self._auto_return_input_source:
            return
        self._auto_return_input_source = value
        self._settings.setValue("input/autoReturnInputSource", value)
        self._inline_input.set_auto_return_input_source(value)
        self.settingsChanged.emit()

    @Property(str, notify=settingsChanged)
    def speechControlMode(self) -> str:
        return self._speech_control_mode

    @speechControlMode.setter
    def speechControlMode(self, value: str) -> None:
        if value in {"proximity", "gesture"}:
            self._select_audio_configuration(speech_control_mode=value)

    @Property(str, notify=settingsChanged)
    def audioSource(self) -> str:
        return self._audio_source

    @audioSource.setter
    def audioSource(self, value: str) -> None:
        if value in {"ring", "microphone"}:
            self._select_audio_configuration(audio_source=value)

    @Property(str, notify=settingsChanged)
    def microphoneDevice(self) -> str:
        return self._microphone_device

    @microphoneDevice.setter
    def microphoneDevice(self, value: str) -> None:
        if value and not self._is_selectable_microphone(value):
            return
        self._select_audio_configuration(microphone_device=value)
        self.microphoneDevicesChanged.emit()

    @property
    def _microphone_preference_key(self):
        return "audio/r1MicrophoneDevice" if self._device_family == "R1" else "audio/microphoneDevice"

    def _load_device_audio_preferences(self):
        if self._device_family == "R1":
            self._audio_source = "microphone"
            self._microphone_device = str(self._settings.value(self._microphone_preference_key, "")) or SYSTEM_DEFAULT_MICROPHONE
        else:
            saved = str(self._settings.value("audio/source", "ring"))
            self._audio_source = saved if saved in {"ring", "microphone"} else "ring"
            self._microphone_device = str(self._settings.value(self._microphone_preference_key, ""))

    def _is_selectable_microphone(self, value):
        return (value == SYSTEM_DEFAULT_MICROPHONE and self._device_family == "R1"
                or any(row["value"] == value for row in self._microphone_devices))

    def _active_audio_configuration(self):
        return AudioConfiguration(self._audio_source, self._microphone_device, self._speech_control_mode)

    @Property("QVariantList", notify=microphoneDevicesChanged)
    def audioInputs(self):
        rows = []
        if self._device_family == "R1":
            rows.append({"label": "系统默认麦克风", "value": SYSTEM_DEFAULT_MICROPHONE})
        elif not self._ring_microphone_unavailable:
            rows.append({"label": "Ring 麦克风", "value": "ring"})
        for device in self._microphone_devices:
            name = device["name"]
            matches = [item for item in self._microphone_devices if item["name"] == name]
            label = name
            if len(matches) > 1:
                label += " · " + device["api"]
                if sum(item["api"] == device["api"] for item in matches) > 1:
                    label += f" ({device['index'] + 1})"
            rows.append({"label": label, "value": device["value"]})
        return rows

    def _selected_microphone_choice(self, value):
        exact = next((row for row in self._microphone_devices if row["value"] == value), None)
        if exact is not None:
            return exact
        if value:
            try:
                saved = json.loads(value)
                matches = [row for row in self._microphone_devices
                           if row["name"] == saved["name"] and row["api"] == saved["api"]]
            except (ValueError, TypeError, KeyError):
                return None
        else:
            # Display the actual device for an older automatic-device setting;
            # the menu itself only offers explicit, currently detected inputs.
            matches = [row for row in self._microphone_devices if "dji" in row["name"].casefold()]
            preferred = [row for row in matches if row["api"] in {"Windows WASAPI", "Core Audio"}]
            matches = preferred or matches
        return matches[0] if len(matches) == 1 else None

    @Property(str, notify=audioSettingsChanged)
    def audioInputSelection(self):
        selection = self.audioSettings
        if selection["audio_source"] == "ring":
            return "ring"
        value = selection["microphone_device"]
        device = self._selected_microphone_choice(value)
        return device["value"] if device is not None else value

    @Property(str, notify=audioSettingsChanged)
    def audioInputLabel(self):
        selection = self.audioSettings
        if selection["audio_source"] == "ring":
            return "请选择电脑麦克风" if self._ring_microphone_unavailable else "Ring 麦克风"
        value = selection["microphone_device"]
        if value == SYSTEM_DEFAULT_MICROPHONE:
            return "系统默认麦克风"
        device = self._selected_microphone_choice(value)
        if device is not None:
            return device["name"]
        try:
            return str(json.loads(value)["name"]) + "（未检测到）"
        except (ValueError, TypeError, KeyError):
            return "请选择音频设备"

    @Slot(str)
    def selectAudioInput(self, value):
        if value == "ring":
            self._select_audio_configuration(audio_source="ring")
        elif self._is_selectable_microphone(value):
            # One request prevents a transient switch to the legacy automatic
            # microphone before the selected device has been applied.
            self._select_audio_configuration(audio_source="microphone", microphone_device=value)

    @Property("QVariantMap", notify=audioSettingsChanged)
    def audioSettings(self):
        changes = self._audio_settings_changes
        configuration = changes.desired if changes is not None else self._active_audio_configuration()
        return dict(audio_source=configuration.audio_source, microphone_device=configuration.microphone_device,
                    speech_control_mode=configuration.speech_control_mode)

    @Property(str, notify=audioSettingsChanged)
    def audioSettingsStatus(self):
        changes = self._audio_settings_changes
        if changes is not None and changes.applying:
            return "正在应用设置，Ring 保持连接…"
        if changes is not None and changes.pending:
            if self._audio_change_needs_microphone():
                return "请选择电脑麦克风，选择后自动切换；当前音频继续使用。"
            return "等待应用设置…" if changes.allowed.is_set() else "已暂存，本轮语音处理完成后生效。"
        return self._audio_settings_message

    @Property(bool, notify=audioSettingsChanged)
    def audioSettingsError(self):
        return self._audio_settings_error

    def _select_audio_configuration(self, **values):
        self._voice_practice.cancel()
        if self._busy or self._quitting:
            return
        if self._device_family == "R1":
            if values.get("audio_source") == "ring":
                return
            if values.get("microphone_device") == "":
                values["microphone_device"] = SYSTEM_DEFAULT_MICROPHONE
        if self._runtime_active or self._connected:
            changes = self._audio_settings_changes
            if changes is None or self._disconnect_event.is_set():
                return
            changes.select(**values)
            self._audio_settings_message = ""
            self._audio_settings_error = False
            self._update_audio_settings_readiness()
        else:
            keys = {"audio_source": "audio/source", "microphone_device": self._microphone_preference_key,
                    "speech_control_mode": "input/speechControlMode"}
            for name, value in values.items():
                if name == "audio_source" and self._device_family == "R1":
                    continue
                self._set_setting("_" + name, value, keys[name])
            self._audio_settings_message = ""
            self._audio_settings_error = False
        self.audioSettingsChanged.emit()

    def _update_audio_settings_readiness(self):
        changes = self._audio_settings_changes
        if changes is None:
            return
        allowed = bool(self._connected and not self._busy and not self._quitting
                       and not self._disconnect_event.is_set()
                       and not self._ring_gestures.speech_busy()
                       and not self._interaction_recognition_suspended
                       and not self._pending_text_requests and not self._pending_mode_routes
                       and self._mode_switch_application is None
                       and self._undo_active is None
                       and not self._audio_change_needs_microphone())
        previous = changes.allowed.is_set()
        if allowed:
            changes.allowed.set()
        else:
            changes.allowed.clear()
        if previous != allowed:
            self.audioSettingsChanged.emit()

    def _audio_change_needs_microphone(self):
        changes = self._audio_settings_changes
        if changes is None:
            return False
        desired = changes.desired
        if (desired.audio_source != "microphone" or desired.microphone_device
                or self._audio_source == "microphone"):
            return False
        # Preserve the existing automatic external-mic option when available.
        # Otherwise keep the chooser visible until the user selects a device;
        # attempting the empty selection immediately would fail and hide it.
        automatic = [row for row in self._microphone_devices if "dji" in row.get("name", "").casefold()]
        preferred = [row for row in automatic if row.get("api") in {"Windows WASAPI", "Core Audio"}]
        return len(preferred or automatic) != 1

    @Slot(object)
    def _audio_configuration_started(self, changes):
        if changes is self._audio_settings_changes and not self._disconnect_event.is_set():
            self.audioSettingsChanged.emit()

    @Slot(object, object, str)
    def _audio_configuration_finished(self, changes, request, error):
        if changes is not self._audio_settings_changes or self._disconnect_event.is_set() or self._quitting:
            return
        if not error:
            applied = changes.applied
            self._audio_source, self._microphone_device = applied.audio_source, applied.microphone_device
            self._speech_control_mode = applied.speech_control_mode
            if self._device_family != "R1":
                self._settings.setValue("audio/source", self._audio_source)
            self._settings.setValue(self._microphone_preference_key, self._microphone_device)
            self._settings.setValue("input/speechControlMode", self._speech_control_mode)
            try:
                self._modification_dataset.set_capture_configuration(
                    audio_source=self._audio_source, microphone_device=self._microphone_device,
                    speech_control_mode=self._speech_control_mode,
                )
            except Exception as exc:
                self._append_log(f"录音配置信息更新失败：{exc}")
            self._audio_settings_message = "设置已生效，Ring 保持连接。"
            self.settingsChanged.emit()
            self.microphoneDevicesChanged.emit()
            if self._recognition_enabled:
                detail = (f"{self.confirmGestureHint} 开始，{self.endGestureHint} 结束本句" if self._speech_control_mode == "gesture"
                          else f"靠近说话，{self.endGestureHint} 手势结束本句")
                self._set_status("自动监听中", detail, "running")
        else:
            self._audio_settings_message = "切换未完成，已恢复原配置：" + error
        self._audio_settings_error = bool(error)
        self._append_log(self._audio_settings_message)
        changes.acknowledge(request)
        self.audioSettingsChanged.emit()

    @Property("QVariantList", notify=microphoneDevicesChanged)
    def microphoneDevices(self) -> list[dict]:
        default = ({"label": "系统默认麦克风", "value": SYSTEM_DEFAULT_MICROPHONE}
                   if self._device_family == "R1" else {"label": "自动识别 DJI 麦克风", "value": ""})
        rows = [default, *self._microphone_devices]
        selected = [self._microphone_device]
        if self._audio_settings_changes is not None:
            selected.append(self._audio_settings_changes.desired.microphone_device)
        for value in selected:
            if not value or any(row["value"] == value for row in rows):
                continue
            try:
                name = str(json.loads(value)["name"])
            except (ValueError, TypeError, KeyError):
                name = "已保存的麦克风"
            rows.append({"label": f"{name}（未检测到，请刷新）", "value": value})
        return rows

    @Property(bool, notify=microphoneDevicesChanged)
    def microphoneScanBusy(self) -> bool:
        return self._microphone_scan_busy

    @Property(str, notify=microphoneDevicesChanged)
    def microphoneDevicesError(self) -> str:
        return self._microphone_devices_error

    @Slot()
    def refreshMicrophones(self) -> None:
        # Enumeration does not reopen the running stream or change its device.
        if self._microphone_scan_busy or self._quitting:
            return
        self._microphone_scan_busy = True
        self._microphone_devices_error = ""
        self.microphoneDevicesChanged.emit()

        def scan() -> None:
            try:
                rows = input_device_choices()
                error = "" if rows else "没有检测到电脑输入设备，请连接麦克风后刷新。"
            except Exception as exc:
                rows, error = [], str(exc)
            if not self._quitting:
                self._microphoneScanFinished.emit(rows, error)

        threading.Thread(target=scan, name="ProxiMicInputDevices", daemon=True).start()

    @Slot(object, str)
    def _apply_microphone_scan_finished(self, rows: object, error: str) -> None:
        self._microphone_scan_busy = False
        self._microphone_devices = list(rows)
        self._microphone_devices_error = error
        # Refresh an explicitly selected device's transient PortAudio index.
        if self._microphone_device and not (self._connected or self._busy or self._runtime_active):
            try:
                saved = json.loads(self._microphone_device)
                matches = [row for row in self._microphone_devices if row["name"] == saved["name"] and row["api"] == saved["api"]]
                if len(matches) == 1:
                    self._set_setting("_microphone_device", matches[0]["value"], self._microphone_preference_key)
            except (ValueError, TypeError, KeyError):
                pass
        self.microphoneDevicesChanged.emit()
        self.audioSettingsChanged.emit()

    @property
    def _gesture_bindings_key(self) -> str:
        return "input/r1GestureBindings" if self._device_family == "R1" else "input/gestureBindings"

    def _default_gesture_bindings(self) -> GestureBindings:
        from .gestures.voice_gesture_mapping import RINGO_START_END

        toggle = ("index-pinch", "") if self._device_family == "R1" else RINGO_START_END
        return GestureBindings(confirm=toggle, end=toggle)

    def _load_gesture_bindings(self, *, restore_selected_ring: bool = False) -> GestureBindings:
        from .gestures.voice_gesture_mapping import normalize_bindings

        key = self._gesture_bindings_key
        new_r1_profile = self._device_family == "R1" and not self._settings.contains(key)
        legacy_r1 = restore_selected_ring and new_r1_profile
        load_key = "input/gestureBindings" if legacy_r1 else key
        defaults = self._default_gesture_bindings()
        fallback = defaults if self._device_family == "R1" and not legacy_r1 else GestureBindings()
        saved = self._settings.value(load_key, fallback.to_json())
        migrate_aliases = (load_key == "input/gestureBindings"
                           and not self._bool_setting("gestures/appDefaultsMigrated", False))
        migrate_ringo = (key == "input/gestureBindings"
                         and not self._bool_setting("gestures/ringoPinchDefaultMigrated", False))
        self._gesture_settings_error = ""
        try:
            bindings = GestureBindings.from_json(saved)
        except (ValueError, TypeError):
            bindings = defaults
            self._gesture_settings_error = "原手势设置无效，已恢复默认分配"
        else:
            if migrate_aliases:
                bindings = migrate_voice_defaults(bindings)
                if not legacy_r1:
                    self._settings.setValue("gestures/appDefaultsMigrated", True)
            normalized = normalize_bindings(bindings)
            backup_key = key + "BeforeSingleGesture"
            if normalized != bindings and not legacy_r1 and not self._settings.contains(backup_key):
                self._settings.setValue(backup_key, bindings.to_json())
            bindings = normalized
            if legacy_r1 or migrate_ringo:
                reserved = {name for action, names in bindings.as_dict().items()
                            if action not in {"confirm", "end"} for name in names}
                reserved.add(self._settings.value("gestures/inputSourceGesture", ""))
                updates = {}
                for action in ("confirm", "end"):
                    primary = getattr(bindings, action)[0]
                    pinch = R1_TAP_ALIASES.get(primary)
                    if pinch and pinch not in reserved:
                        if legacy_r1:
                            updates[action] = (pinch, "")
                        elif primary == "tap":
                            updates[action] = getattr(defaults, action)
                bindings = replace(bindings, **updates)
        if migrate_ringo:
            self._settings.setValue("gestures/ringoPinchDefaultMigrated", True)
        if new_r1_profile or migrate_aliases or bindings.to_json() != saved:
            self._settings.setValue(key, bindings.to_json())

        if sys.platform == "win32" and os.environ.get("MYTHLINK_WINDOWS_TSF") == "1":
            gestures = {action: tuple("" if matches_tap_gesture(name, self._device_family, "double-tap")
                                      else name for name in names)
                        for action, names in bindings.as_dict().items()}
            if not any(gestures["confirm"]):
                for action in gestures:
                    if action not in {"confirm", "end"}:
                        gestures[action] = tuple("" if name == "swipe-up" else name for name in gestures[action])
                gestures["confirm"] = ("swipe-up", "")
            used = {name for action, names in gestures.items() if action not in {"confirm", "end"}
                    for name in names if name}
            if not any(gestures["end"]):
                start = next(name for name in gestures["confirm"] if name)
                preferred = defaults.end[0]
                gestures["end"] = (preferred if preferred not in used else start, "")
            bindings = GestureBindings(**gestures)
        return bindings

    @Property("QVariantMap", notify=gestureSettingsChanged)
    def gestureBindings(self) -> dict:
        return self._gesture_bindings.as_dict()

    @Property(str, notify=gestureSettingsChanged)
    def gestureSettingsError(self) -> str:
        return self._gesture_settings_error

    @Property(str, notify=gestureSettingsChanged)
    def confirmGestureHint(self) -> str:
        return self._gesture_bindings.confirm_hint

    @Property(str, notify=gestureSettingsChanged)
    def endGestureHint(self) -> str:
        return self._gesture_bindings.end_hint

    @Property("QVariantMap", notify=gestureSettingsChanged)
    def gestureButtonHints(self) -> dict[str, str]:
        labels = {**GESTURE_LABELS, "tap": "轻点", "double-tap": "双击 tap", "snap": "弹指"}
        return {
            action: "/".join(labels[name] for name in names if name)
            for action, names in self._gesture_bindings.as_dict().items()
        }

    @Slot(str, int, result="QVariantList")
    def gestureOptionsForSlot(self, action: str, slot: int) -> list[dict]:
        used = {
            name for key, values in self._gesture_bindings.as_dict().items()
            for index, name in enumerate(values)
            if name and (key != action or index != slot)
            and {key, action} != {"confirm", "end"}
        }
        used.add(self._app_gestures.inputSourceGesture)
        if self._touchpad.windowsInputPrototype:
            used.update(name for name in GESTURE_LABELS
                        if matches_tap_gesture(name, self._device_family, "double-tap"))
        return [{"value": "", "label": "未设置"}] + [
            {"value": name, "label": label}
            for name, label in GESTURE_LABELS.items() if name not in used
        ]

    def _set_active_gesture_bindings(self, bindings: GestureBindings) -> None:
        # Publish one immutable snapshot; the gesture worker never reads QSettings.
        self._gesture_bindings = bindings
        self._app_gestures.load_input_source_gesture()
        self._app_gestures._generation += 1
        self._app_gestures.cancel_pending("手势设置已变化，请重新触发手势")
        self.gestureSettingsChanged.emit()
        self._app_gestures.changed.emit()
        self._app_gestures.catalog.changed.emit()
        if self._interaction_state == "listening":
            self._transcript_text = f"正在收听语音 · {self.endGestureHint} 结束"
            self.transcriptChanged.emit()
            self._set_status("正在聆听", f"{self.endGestureHint} 结束本句，Esc 可取消", "listening")

    def _save_gesture_bindings(self, bindings: GestureBindings) -> None:
        self._settings.setValue(self._gesture_bindings_key, bindings.to_json())
        self._gesture_settings_error = ""
        self._set_active_gesture_bindings(bindings)
        self._event_log("USER_SETTING", setting="gesture_bindings", value=bindings.as_dict())

    @Slot(str, int, str, result=bool)
    def setGestureBinding(self, action: str, slot: int, name: str) -> bool:
        try:
            if self._touchpad.windowsInputPrototype and matches_tap_gesture(name, self._device_family, "double-tap"):
                raise ValueError(f"{GESTURE_LABELS[name]}用于切换语音和触摸板模式")
            if action not in self._gesture_bindings.as_dict() or slot not in (0, 1):
                raise ValueError("无效的手势设置位置")
            bindings = replace(self._gesture_bindings, **{action: (name, "")})
            self._app_gestures.validate_voice(bindings)
        except ValueError as exc:
            self._gesture_settings_error = str(exc)
            self.gestureSettingsChanged.emit()
            return False
        self._save_gesture_bindings(bindings)
        return True

    @Property("QVariantList", constant=True)
    def voiceGestureActions(self):
        from .gestures.voice_gesture_mapping import VOICE_ACTIONS
        return [dict(id="voice:" + key, label=label, voiceAction=key, shortcut="", path="语音输入")
                for key, label, _ in VOICE_ACTIONS]

    @Property("QVariantList", constant=True)
    def voiceGestureOptions(self):
        from .gestures.voice_gesture_mapping import VOICE_GESTURES
        return [dict(key=key, title=title) for key, title in VOICE_GESTURES]

    @Property("QVariantList", notify=gestureSettingsChanged)
    def voiceGestureConfiguration(self):
        from .gestures.voice_gesture_mapping import action_for, VOICE_GESTURES
        assigned = {}
        for gesture, title in VOICE_GESTURES:
            action = action_for(self._gesture_bindings, gesture)
            if action:
                assigned.setdefault(action["id"], []).append((gesture, title))
        rows = self.voiceGestureActions
        for row in rows:
            choices = assigned.get(row["id"], [])
            row["gesture"] = choices[0][0] if choices else ""
            row["gestureLabel"] = "、".join(title for _, title in choices) or "无"
        return rows

    @Property(QObject, constant=True)
    def gestureMappingHistory(self):
        if not hasattr(self, "_gesture_mapping_history"):
            from .gestures.gesture_mapping_history import GestureMappingHistory
            self._gesture_mapping_history = GestureMappingHistory(self)
        return self._gesture_mapping_history

    @Slot(str, result="QVariantMap")
    def voiceGestureAction(self, gesture):
        from .gestures.voice_gesture_mapping import action_for
        return action_for(self._gesture_bindings, gesture) or {}

    @Slot(str, str, result=bool)
    def setVoiceGestureAction(self, gesture, action):
        from .gestures.voice_gesture_mapping import with_action
        try:
            if action and self._touchpad.windowsInputPrototype and matches_tap_gesture(gesture, self._device_family, "double-tap"):
                raise ValueError(f"{GESTURE_LABELS[gesture]}用于切换语音和触摸板模式")
            bindings = with_action(self._gesture_bindings, gesture, action)
            self._app_gestures.validate_voice(bindings)
        except ValueError as exc:
            self._gesture_settings_error = str(exc)
            self.gestureSettingsChanged.emit()
            return False
        if bindings != self._gesture_bindings:
            self._save_gesture_bindings(bindings)
        return True

    @Slot()
    def resetGestureBindings(self) -> None:
        defaults = self._default_gesture_bindings()
        try:
            self._app_gestures.validate_voice(defaults)
        except ValueError as exc:
            self._gesture_settings_error = str(exc)
            self.gestureSettingsChanged.emit()
            return
        self._save_gesture_bindings(defaults)


    @Property(bool, notify=textProcessingChanged)
    def textProcessing(self) -> bool:
        return bool(self._pending_text_requests or self._pending_mode_routes)

    @Property(bool, notify=llmTextProcessingChanged)
    def llmTextProcessing(self) -> bool:
        """Whether the visible interaction is waiting for its chosen text LLM.

        Routing, speculative alternate candidates, completed-result grace time
        and desktop writes must not be presented as text-model processing.
        """
        if (
            not self._transcript_active
            or self._interaction_state != "processing"
            or self._disconnect_event.is_set()
            or self._quitting
        ):
            return False
        interaction = self._active_auto_interaction
        if interaction is not None:
            if (
                not interaction.classified
                or interaction.session_id != self._latest_asr_session_id
            ):
                return False
            if (
                interaction.selected_mode == INPUT_MODE_DICTATION
                and self._pending_dictation_result is None
            ):
                # Once the dictation grace window commits, a slower cleanup
                # candidate is background work and must not label the paste.
                return False
            request_id = interaction.request_ids.get(interaction.selected_mode)
            return request_id in self._pending_text_requests
        return any(
            request_id in self._pending_text_requests
            and not context.auto_route_id
            and context.session_id == self._latest_asr_session_id
            for request_id, context in self._pending_interactions.items()
        )

    # Editable settings ---------------------------------------------------------
    @Property(str, notify=settingsChanged)
    def deviceName(self) -> str:
        return self._device_name

    @deviceName.setter
    def deviceName(self, value: str) -> None:
        self._set_setting("_device_name", str(value), "ring/name")

    @Property(str, notify=settingsChanged)
    def selector(self) -> str:
        return self._selector

    @selector.setter
    def selector(self, value: str) -> None:
        self._set_setting("_selector", str(value), "ring/selector")

    @Property(str, notify=settingsChanged)
    def audioEncoding(self) -> str:
        return self._audio_encoding

    @audioEncoding.setter
    def audioEncoding(self, value: str) -> None:
        normalized = str(value).strip().lower()
        if normalized != "adpcm":
            return
        self._set_setting("_audio_encoding", normalized, "ring/audioEncoding")

    @Property(str, notify=settingsChanged)
    def modelPath(self) -> str:
        return self._model_path

    @modelPath.setter
    def modelPath(self, value: str) -> None:
        self._set_setting("_model_path", str(value), "detector/model")

    @Property(float, notify=settingsChanged)
    def stage1Threshold(self) -> float:
        return self._stage1_threshold

    @stage1Threshold.setter
    def stage1Threshold(self, value: float) -> None:
        try:
            threshold = float(value)
        except (TypeError, ValueError):
            return
        if not math.isfinite(threshold) or threshold <= 0:
            return
        previous = self._stage1_threshold
        self._set_setting(
            "_stage1_threshold", threshold, "detector/stage1Threshold"
        )
        if threshold != previous:
            suffix = "，已实时生效" if self._connected else ""
            self._append_log(f"Stage1 threshold 已设为 {threshold:g}{suffix}")

    @Property(str, notify=settingsChanged)
    def asrBackend(self) -> str:
        return self._asr_backend

    @asrBackend.setter
    def asrBackend(self, value: str) -> None:
        value = str(value)
        if value == self._asr_backend:
            return
        old_backend = self._asr_backend
        self._settings.setValue(f"asr/models/{old_backend}", self._asr_model)
        # Preserve legacy custom models across the old backends. Bailian has
        # its own protocol and must never inherit a local or Seed model ID.
        fallback = self._asr_model
        if ("bailian" in {value, old_backend} or fallback in _ASR_DEFAULT_MODELS.values()
                or fallback == "FunAudioLLM/Fun-ASR-Nano-2512"):
            fallback = _ASR_DEFAULT_MODELS.get(value, "" if old_backend == "bailian" else fallback)
        self._asr_model = str(self._settings.value(f"asr/models/{value}", fallback))
        self._asr_backend = value
        self._settings.setValue("asr/backend", value)
        self._settings.setValue("asr/model", self._asr_model)
        self.settingsChanged.emit()

    @Property(str, notify=settingsChanged)
    def asrModel(self) -> str:
        return self._asr_model

    @asrModel.setter
    def asrModel(self, value: str) -> None:
        self._set_setting("_asr_model", str(value), "asr/model")

    @Property(str, notify=settingsChanged)
    def asrApiKey(self) -> str:
        return self._asr_api_key

    @asrApiKey.setter
    def asrApiKey(self, value: str) -> None:
        self._set_setting(
            "_asr_api_key",
            str(value).strip(),
            "asr/volcengineApiKey",
        )

    @Property(str, notify=settingsChanged)
    def bailianApiKey(self) -> str:
        return self._bailian_api_key

    @bailianApiKey.setter
    def bailianApiKey(self, value: str) -> None:
        self._set_setting("_bailian_api_key", str(value).strip(), "asr/bailianApiKey")

    @Property(str, notify=settingsChanged)
    def bailianApiHost(self) -> str:
        return self._bailian_api_host

    @bailianApiHost.setter
    def bailianApiHost(self, value: str) -> None:
        self._set_setting("_bailian_api_host", str(value).strip(), "asr/bailianApiHost")

    @Property(float, notify=settingsChanged)
    def asrGainDb(self) -> float:
        return self._asr_gain_db

    @asrGainDb.setter
    def asrGainDb(self, value: float) -> None:
        try:
            gain_db = float(value)
        except (TypeError, ValueError):
            return
        if not math.isfinite(gain_db):
            return
        gain_db = round(
            max(ASR_GAIN_DB_MIN, min(gain_db, ASR_GAIN_DB_MAX)), 1
        )
        if gain_db == self._asr_gain_db:
            return
        self._set_setting("_asr_gain_db", gain_db, "asr/gainDb")
        suffix = "，已实时生效" if self._connected else ""
        self._append_log(f"ASR 输入增益已设为 {gain_db:+.1f} dB{suffix}")

    @Property(str, notify=settingsChanged)
    def asrDevice(self) -> str:
        return self._asr_device

    @asrDevice.setter
    def asrDevice(self, value: str) -> None:
        self._set_setting("_asr_device", str(value), "asr/device")

    @Property("QVariantList", constant=True)
    def computeDevices(self) -> list[dict[str, str]]:
        return list(self._compute_devices)

    @Property(str, constant=True)
    def gpuStatusText(self) -> str:
        return self._gpu_status_text

    @Property(bool, constant=True)
    def gpuInstallerAvailable(self) -> bool:
        if is_frozen() or sys.platform != "win32" or not self._nvidia_gpu_name:
            return False
        if any(
            str(item["value"]).startswith("cuda:")
            for item in self._compute_devices
        ):
            return False
        return (self._project_root / "scripts" / "install-gpu.ps1").is_file()

    @Property(str, notify=settingsChanged)
    def asrLanguage(self) -> str:
        return self._asr_language

    @asrLanguage.setter
    def asrLanguage(self, value: str) -> None:
        self._set_setting("_asr_language", str(value), "asr/language")

    @Property(str, notify=settingsChanged)
    def streamingRepo(self) -> str:
        return self._streaming_repo

    @streamingRepo.setter
    def streamingRepo(self, value: str) -> None:
        self._set_setting("_streaming_repo", str(value), "asr/streamingRepo")

    @Property(str, notify=settingsChanged)
    def funasrRepo(self) -> str:
        return self._funasr_repo

    @funasrRepo.setter
    def funasrRepo(self, value: str) -> None:
        self._set_setting("_funasr_repo", str(value), "asr/funasrRepo")

    @Property(bool, notify=settingsChanged)
    def voiceHotwordBiasAvailable(self) -> bool:
        return self._asr_backend in ASR_HOTWORD_BACKENDS

    @Property(QObject, constant=True)
    def hotwords(self):
        return self._hotwords

    @Property(bool, notify=settingsChanged)
    def voiceInputNavExpanded(self) -> bool:
        return self._voice_input_nav_expanded

    @voiceInputNavExpanded.setter
    def voiceInputNavExpanded(self, value: bool) -> None:
        self._set_setting("_voice_input_nav_expanded", value, "ui/voiceInputNavExpanded")

    @Property(bool, notify=settingsChanged)
    def voiceNotesNavExpanded(self) -> bool:
        return self._voice_notes_nav_expanded

    @voiceNotesNavExpanded.setter
    def voiceNotesNavExpanded(self, value: bool) -> None:
        self._set_setting("_voice_notes_nav_expanded", value, "ui/voiceNotesNavExpanded")

    @Property(bool, notify=settingsChanged)
    def desktopOutputEnabled(self) -> bool:
        return self._desktop_output

    @desktopOutputEnabled.setter
    def desktopOutputEnabled(self, value: bool) -> None:
        enabled = bool(value) and DESKTOP_TEXT_INJECTION_SUPPORTED
        if enabled == self._desktop_output:
            return
        self._desktop_output = enabled
        self._settings.setValue("input/desktopOutput", enabled)
        self.settingsChanged.emit()
    @Property(bool, notify=settingsChanged)
    def pushToTalkEnabled(self) -> bool:
        return self._push_to_talk

    @pushToTalkEnabled.setter
    def pushToTalkEnabled(self, value: bool) -> None:
        self._set_setting(
            "_push_to_talk",
            bool(value) and WINDOWS_DESKTOP_INPUT_SUPPORTED,
            "input/pushToTalk",
        )

    @Property(bool, notify=settingsChanged)
    def llmEnabled(self) -> bool:
        return self._llm_enabled

    @llmEnabled.setter
    def llmEnabled(self, value: bool) -> None:
        self._set_setting("_llm_enabled", bool(value), "llm/enabled")

    @Property(str, notify=settingsChanged)
    def llmProvider(self) -> str:
        return self._llm_provider

    @llmProvider.setter
    def llmProvider(self, value: str) -> None:
        provider = normalize_llm_provider(value)
        if provider == self._llm_provider:
            return
        self._load_llm_profile(select_service(self._settings, provider, self._llm_settings()))
        self.settingsChanged.emit()

    def _load_llm_profile(self, profile):
        self._llm_provider = profile.provider
        self._llm_base_url = profile.base_url
        self._llm_model = profile.model
        self._llm_api_key_env = profile.api_key_env
        self._llm_api_key = profile.api_key

    @Property("QVariantMap", notify=settingsChanged)
    def textServiceProfiles(self):
        return editable_service_profiles(self._settings, self._llm_settings())

    @Slot(str, str, str)
    def saveTextServiceField(self, provider, field, value):
        active_fields = {"model": "llmModel", "baseUrl": "llmBaseUrl", "apiKey": "llmApiKey"}
        if field not in active_fields or provider not in {"bailian", "volcengine", "openai"}:
            return
        if provider == self._llm_provider:
            setattr(self, active_fields[field], value.strip())
        else:
            update_inactive_service(self._settings, provider, field, value)
            self.settingsChanged.emit()

    @Property(str, notify=settingsChanged)
    def bailianSpeechModel(self):
        if self._asr_backend == "bailian":
            return self._asr_model
        return str(self._settings.value("asr/models/bailian", _ASR_DEFAULT_MODELS["bailian"]))

    @bailianSpeechModel.setter
    def bailianSpeechModel(self, value):
        if self._asr_backend == "bailian":
            self.asrModel = value
        else:
            self._settings.setValue("asr/models/bailian", value)
            self.settingsChanged.emit()

    @Property(str, notify=settingsChanged)
    def lastOnlineLlmProvider(self) -> str:
        return str(self._settings.value("llm/lastOnlineProvider", LLM_PROVIDER_BAILIAN))

    @Property(str, notify=settingsChanged)
    def llmBaseUrl(self) -> str:
        return self._llm_base_url

    @llmBaseUrl.setter
    def llmBaseUrl(self, value: str) -> None:
        self._set_setting("_llm_base_url", str(value), "llm/baseUrl")

    @Property(str, notify=settingsChanged)
    def llmModel(self) -> str:
        return self._llm_model

    @llmModel.setter
    def llmModel(self, value: str) -> None:
        self._set_setting("_llm_model", str(value), "llm/model")

    @Property(str, notify=settingsChanged)
    def activeTextModel(self) -> str:
        return self._llm_settings().model

    @Property(bool, notify=settingsChanged)
    def qwenThinkingAvailable(self) -> bool:
        return self._llm_settings().supports_qwen_thinking

    @Property(bool, notify=settingsChanged)
    def qwenThinkingEnabled(self) -> bool:
        return self._qwen_thinking_enabled

    @qwenThinkingEnabled.setter
    def qwenThinkingEnabled(self, value: bool) -> None:
        self._set_setting("_qwen_thinking_enabled", bool(value), "llm/qwenThinkingEnabled")

    @Property(str, notify=settingsChanged)
    def llmApiKeyEnv(self) -> str:
        return self._llm_api_key_env

    @llmApiKeyEnv.setter
    def llmApiKeyEnv(self, value: str) -> None:
        self._set_setting("_llm_api_key_env", str(value), "llm/apiKeyEnv")

    @Property(str, notify=settingsChanged)
    def llmApiKey(self) -> str:
        return self._llm_api_key

    @llmApiKey.setter
    def llmApiKey(self, value: str) -> None:
        self._set_setting("_llm_api_key", str(value).strip(), "llm/apiKey")

    @Property(str, notify=settingsChanged)
    def llmLocalServerPath(self) -> str:
        return self._llm_local_server_path

    @llmLocalServerPath.setter
    def llmLocalServerPath(self, value: str) -> None:
        self._set_setting(
            "_llm_local_server_path", str(value), "llm/localServerPath"
        )
        self.localModelInstallationChanged.emit()

    @Property(str, notify=settingsChanged)
    def llmLocalModelPath(self) -> str:
        return self._llm_local_model_path

    @llmLocalModelPath.setter
    def llmLocalModelPath(self, value: str) -> None:
        self._set_setting("_llm_local_model_path", str(value), "llm/localModelPath")
        self.localModelInstallationChanged.emit()

    @Property(bool, notify=localModelInstallationChanged)
    def localModelInstalled(self) -> bool:
        return Path(self._llm_local_server_path).expanduser().is_file() and Path(
            self._llm_local_model_path
        ).expanduser().is_file()

    @Property(bool, notify=localModelInstallationChanged)
    def localModelInstalling(self) -> bool:
        return self._local_model_installing

    @Property(str, notify=localModelInstallationChanged)
    def localModelInstallStatus(self) -> str:
        if self.localModelInstalled:
            return "本地模型已安装，可离线使用"
        return self._local_model_install_status or "需要下载约 2.5 GB（仅首次）"

    @Property(float, notify=settingsChanged)
    def llmTimeoutSeconds(self) -> float:
        return self._llm_timeout_s

    @llmTimeoutSeconds.setter
    def llmTimeoutSeconds(self, value: float) -> None:
        timeout = max(1.0, min(float(value), 300.0))
        self._set_setting("_llm_timeout_s", timeout, "llm/timeoutSeconds")

    def _set_setting(self, attr: str, value, key: str) -> None:
        if getattr(self, attr) == value:
            return
        setattr(self, attr, value)
        self._settings.setValue(key, value)
        self.settingsChanged.emit()

    # Commands ------------------------------------------------------------------
    @Slot()
    def installGpuSupport(self) -> None:
        if not self.gpuInstallerAvailable:
            self._set_status(
                "无法安装 GPU 加速",
                "未检测到可升级的 NVIDIA GPU 环境",
                "error",
            )
            return
        if self._connected or self._busy:
            self._set_status(
                "请先断开设备",
                "安装 GPU 运行库前需要停止当前识别和设备连接",
                "error",
            )
            return

        script = self._project_root / "scripts" / "install-gpu.ps1"
        command = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-WaitForProcessId",
            str(QCoreApplication.applicationPid()),
            "-Restart",
            "-Interactive",
        ]
        try:
            subprocess.Popen(
                command,
                cwd=str(self._project_root),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
        except OSError as exc:
            self._set_status("无法启动安装程序", str(exc), "error")
            self._append_log(f"GPU 安装程序启动失败：{exc}")
            return

        self._append_log("已启动 NVIDIA GPU 安装程序，应用即将退出")
        self._set_status(
            "正在切换到 GPU 版本",
            "请在安装窗口中查看进度，完成后应用会自动重启",
            "stopping",
        )
        QTimer.singleShot(250, self.requestQuit)

    @Slot()
    def connectDevice(self) -> None:
        """Open the device picker instead of connecting by a name heuristic."""
        self.requestDevicePicker()

    @Slot()
    def reconnectDevice(self) -> None:
        """Reconnect only after an explicit user action."""
        if self._firmware_update_busy:
            return
        self._event_log(
            "USER_ACTION",
            action="reconnect_device",
            accepted=bool(not self._connected and not self._busy),
            has_previous_device=self.canReconnect,
        )
        if self._connected or self._busy:
            return
        if not self.canReconnect:
            self.requestDevicePicker()
            return
        self._proximity_reconnect_cancelled = False
        self._connect_after_discovery()

    @property
    def proximity_lock_connected(self) -> bool:
        return bool(self._connected and not self._disconnect_event.is_set()
                    and not self._quitting and not self._proximity_reconnect_cancelled
                    and str(self._selector).lower() == self._proximity._target)

    @property
    def proximity_gesture_ready(self) -> bool:
        return bool(self._connected and self._runtime_active and not self._disconnect_event.is_set()
                    and str(self._selector).lower() == self._proximity._target
                    and self._proximity_gesture_healthy_at > 0
                    and time.monotonic() - self._proximity_gesture_healthy_at < 3)

    @Slot(object, bool)
    def _apply_proximity_gesture_health(self, connection, healthy):
        if connection is not self._disconnect_event or connection.is_set():
            return
        self._proximity_gesture_healthy_at = time.monotonic() if healthy else 0.0
        self._proximity.syncGestureReadiness()

    @Slot(str)
    def _reconnect_for_proximity(self, target):
        if self._firmware_update_busy:
            return
        # Any live lock with a prepared snap-unlock route may recover this ring.
        # The native monitor remains alive throughout, retaining its one-lock token.
        if (not target or target != self._proximity.reconnect_target
                or target != str(self._selector).lower() or self._quitting
                or self._disconnect_requested_by_user or self._proximity_reconnect_cancelled
                or self._audio_input_failed or self._connected or self._runtime_active
                or self._busy or self._scan_busy
                or (self._worker is not None and self._worker.is_alive())
                or time.monotonic() < self._proximity_reconnect_after):
            return
        self._proximity_reconnect_attempts += 1
        self._proximity_reconnect_after = time.monotonic() + min(30, 3 * 2 ** min(self._proximity_reconnect_attempts - 1, 4))
        self._event_log("PROXIMITY_RECONNECT", attempt=self._proximity_reconnect_attempts)
        self._start_selected_device()

    @Slot()
    def requestDevicePicker(self) -> None:
        if self._firmware_update_busy:
            return
        self._event_log(
            "USER_ACTION",
            action="open_device_picker",
            accepted=bool(not self._connected and not self._busy),
        )
        if self._connected or self._busy:
            return
        self.devicePickerRequested.emit()
        self.scanDevices()

    @Slot()
    def scanDevices(self) -> None:
        if self._firmware_update_busy:
            return
        if self._connected or self._busy or self._scan_busy:
            return
        self._discovery_active = True
        self._pending_device_connection = False
        self._available_devices = []
        self._device_handles = {}
        self._scan_message = "正在扫描附近的蓝牙设备…"
        self.devicesChanged.emit()
        self._set_status("正在扫描", "请选择列表中的设备进行连接", "starting")
        self._append_log("开始扫描附近的蓝牙设备（不按名称过滤）")
        self._scan_devices_once()

    @Slot()
    def stopDeviceDiscovery(self) -> None:
        was_active = self._discovery_active
        self._discovery_active = False
        if self._pending_device_connection:
            self._pending_device_connection = False
            self._busy = False
            self.busyChanged.emit()
        worker = self._scan_worker
        if worker is not None:
            worker.cancel()
        if self._scan_busy:
            self._scan_busy = False
            self.scanBusyChanged.emit()
        if was_active:
            self._scan_message = "搜索已停止"
            self.devicesChanged.emit()
            if not self._connected and not self._busy:
                self._set_status("未连接", "已停止搜索，可重新搜索或连接设备", "idle")

    @Slot()
    def _scan_devices_once(self) -> None:
        if (
            not self._discovery_active
            or self._connected
            or self._busy
            or self._scan_busy
        ):
            return
        self._scan_busy = True
        self.scanBusyChanged.emit()
        self._refresh_scan_message()
        # A new request can arrive while the cancelled scanner is releasing
        # CoreBluetooth. Keep the UI responsive and start after that cleanup.
        if self._scan_worker is not None:
            return
        self._scan_worker = DeviceScanWorker(self._scanFinished.emit)
        self._scan_worker.start()

    @Slot(object, object, str)
    def _device_scan_finished(self, worker, devices: object, error: str) -> None:
        if worker is not self._scan_worker:
            return
        self._scan_worker = None
        if self._connection_cancel_requested and self._busy and not self._runtime_active:
            self._busy = False
            self._connection_outcome = "cancelled"
            self.busyChanged.emit()
            self._set_status("已取消连接", "本次连接已取消，可重新连接或切换设备", "idle")
        elif self._pending_device_connection:
            self._pending_device_connection = False
            self._busy = False
            self.busyChanged.emit()
            self._start_selected_device()
        elif worker.cancelled:
            if self._discovery_active:
                self._scan_busy = False
                self._scan_devices_once()
        else:
            self._apply_scan_finished(devices, error)

    @Slot(str, str)
    def connectToDevice(self, identifier: str, name: str) -> None:
        if self._firmware_update_busy:
            return
        self._event_log(
            "USER_ACTION",
            action="connect_device",
            device_name=str(name).strip() or "未命名设备",
            accepted=not (self._connected or self._busy),
        )
        if self._connected or self._busy:
            return
        identifier = str(identifier).strip()
        if not identifier:
            self._set_status("无法连接", "设备标识为空，请重新扫描", "error")
            return
        display_name = str(name).strip() or "未命名设备"
        self._selected_device = self._device_handles.get(identifier.casefold())
        self._proximity_reconnect_cancelled = False
        self._proximity_reconnect_attempts = 0
        self._selector = identifier
        self._device_name = display_name
        previous_gesture_key = self._gesture_bindings_key
        self._device_family = next((row.get("family", "") for row in self._available_devices
                                    if row["identifier"].casefold() == identifier.casefold()), ring_family(display_name))
        self._settings.setValue("ring/selector", identifier)
        self._settings.setValue("ring/name", display_name)
        self._settings.setValue("ring/family", self._device_family)
        self._load_device_audio_preferences()
        if self._gesture_bindings_key != previous_gesture_key:
            self._set_active_gesture_bindings(self._load_gesture_bindings())
            self._app_gestures.catalog.discoveryChanged.emit()
        self.microphoneDevicesChanged.emit()
        self.audioSettingsChanged.emit()
        self.settingsChanged.emit()
        if not self._can_reconnect:
            self._can_reconnect = True
            self.reconnectAvailabilityChanged.emit()
        self._connect_after_discovery()

    def _connect_after_discovery(self) -> None:
        self.stopDeviceDiscovery()
        self._connection_cancel_requested = False
        self._connection_outcome = "disconnected"
        self._connection_error = ""
        if self._scan_worker is not None:
            self._pending_device_connection = True
            self._busy = True
            self.busyChanged.emit()
            self._set_status(
                "正在连接",
                f"正在结束扫描并连接 {self._device_name}",
                "starting",
            )
            return
        self._start_selected_device()

    def _start_selected_device(self, *, firmware_restore=False) -> None:
        if self._firmware_update_busy and not firmware_restore:
            return
        if self._worker is not None and self._worker.is_alive():
            return
        self._clear_undo_stack_for_device_boundary()
        self._reset_transcript_for_device_boundary()
        try:
            settings = self._runtime_settings()
        except BaseException as exc:
            self._connection_outcome = "failed"
            self._connection_error = str(exc)
            self._set_status("配置有误", str(exc), "error")
            self._append_log(f"配置错误：{exc}")
            return
        try:
            self._modification_dataset.reset_runtime()
            self._modification_dataset.set_capture_configuration(
                audio_source=settings.audio_source,
                speech_control_mode=settings.speech_control_mode,
                microphone_device=settings.microphone_device,
            )
        except BaseException as exc:
            self._append_log(f"修改数据采集初始化失败：{exc}")
        self._interaction_recognition_suspended = False
        self._cancelled_asr_session_ids.clear()
        self._ignore_asr_updates_until_next_start = False
        self._reset_battery_state()

        self._disconnect_event = threading.Event()
        self._voice_notes.set_sync_status("")
        self._connection_cancel_requested = False
        self._connection_outcome = "disconnected"
        self._connection_error = ""
        self._proximity_gesture_healthy_at = 0.0
        self._recognition_event = threading.Event()
        self._cancel_utterance_event = threading.Event()
        self._finish_utterance_event.clear()
        self._runtime_active = True
        audio_changes = LiveAudioSettings(AudioConfiguration(
            settings.audio_source, settings.microphone_device, settings.speech_control_mode,
        ))
        self._audio_settings_changes = audio_changes
        self._audio_settings_message = ""
        self._audio_settings_error = False
        self._audio_settings_timer.start()
        self.audioSettingsChanged.emit()
        self._runtime_had_connection = False
        self._disconnect_requested_by_user = False
        self._device_stop_handled = False
        self.dismissRingDisconnectNotice()
        self._busy = True
        self._audio_input_failed = False
        self.busyChanged.emit()
        self._voice_runtime_error = ""
        self._voice_runtime_ready = False
        self._voice_retry_pending = False
        self._retry_voice_event = threading.Event()
        self.voiceAvailabilityChanged.emit()
        self._set_status(
            "正在连接设备",
            f"正在连接 {self._device_name}",
            "starting",
        )
        self._append_log(f"开始连接设备：{self._device_name} ({self._selector})")
        self._event_log(
            "RUNTIME_START",
            device_name=self._device_name,
            audio_encoding=self._audio_encoding,
            audio_source=self._audio_source,
            speech_control_mode=self._speech_control_mode,
            asr_backend=self._asr_backend,
            asr_device=self._asr_device,
            recognition_enabled=self._recognition_enabled,
        )
        runtime = RecognitionRuntime(
            settings,
            asr_backend_cache=self._asr_backend_cache,
        )
        gesture_connection = self._disconnect_event
        from proximic_ring.voice.utterance_commands import UtteranceCommands
        self._utterance_commands = utterance_commands = UtteranceCommands(gesture_connection)
        self._gesture_input_preparation_enabled = self._inline_enabled() and self._desktop_output

        def worker_main() -> None:
            error = ""
            try:
                runtime.run(
                    self._disconnect_event,
                    self._recognition_event,
                    cancel_utterance_event=self._cancel_utterance_event,
                    finish_utterance_event=self._finish_utterance_event,
                    on_update=lambda update: self._publish_update(update, connection=gesture_connection),
                    on_state=self._runtimeStatus.emit,
                    on_connected=lambda: self._runtimeConnected.emit(gesture_connection),
                    on_disconnected=lambda: self._runtimeDisconnected.emit(gesture_connection),
                    on_stopping=lambda: self._runtimeStopping.emit(gesture_connection),
                    on_started=lambda: self._runtimeStarted.emit(gesture_connection),
                    defer_voice=True,
                    retry_voice_event=self._retry_voice_event,
                    voice_settings_provider=self._runtime_settings,
                    on_voice_availability=lambda error: self._runtimeVoiceAvailability.emit(gesture_connection, error),
                    on_asr_download=lambda progress: self._runtimeAsrDownload.emit(gesture_connection, progress),
                    on_voice_start_requested=lambda: self._runtimeVoiceStartRequested.emit(gesture_connection),
                    on_session_started=self._runtimeSessionStarted.emit,
                    on_session_ended=self._suspend_recognition_for_interaction,
                    on_push_to_talk=self._pushToTalkChanged.emit,
                    on_asr_context=self._record_asr_context,
                    on_raw_audio=self._record_raw_interaction_audio,
                    on_raw_imu=self._record_raw_imu_samples,
                    on_gesture=lambda event: self._gestureRecognized.emit(
                        self._ring_gestures.envelope(event), gesture_connection
                    ),
                    on_gesture_health=lambda healthy: self._runtimeGestureHealth.emit(gesture_connection, healthy),
                    firmware_gesture_epoch=self._touchpad.firmware_gesture_epoch,
                    on_gesture_detected=lambda event: (
                        None if self._voice_practice.active else self._gesture_trigger.submit(event.name, gesture_connection)
                    ),
                    utterance_commands=utterance_commands,
                    gesture_filter=lambda event, busy: (
                        False if self._voice_practice.consume_gesture(event)
                        else self._ring_gestures.filter(event, busy, gesture_connection)
                    ),
                    practice_active=lambda: self._voice_practice.active,
                    practice_audio_consumer=self._voice_practice.consume_audio,
                    on_practice_audio_error=self._voice_practice.report_audio_error,
                    on_battery=self._publish_battery_status,
                    ime_context_provider=(self._inline_input.context_provider if self._inline_enabled() else None),
                    asr_hotwords_provider=self._hotwords.store.snapshot,
                    prepare_gesture_start=(
                        lambda completion: self._prepareGestureStart.emit(completion, gesture_connection)
                    ) if self._gesture_input_preparation_enabled else None,
                    asr_gain_db_provider=lambda: self._asr_gain_db,
                    stage1_threshold_provider=lambda: self._stage1_threshold,
                    gesture_bindings_provider=lambda: self._gesture_bindings,
                    allow_immediate_end_tap=self._ring_gestures.allow_immediate_end_tap,
                    automatic_routing_provider=self._automatic_session_enabled,
                    audio_settings=audio_changes,
                    on_ring_source=lambda source: self._touchpad.sourceReady.emit(source, gesture_connection),
                    recording_observer=self._voice_notes.accept,
                    recording_known=self._voice_notes.knows,
                    recording_status=lambda message: (
                        self._voice_notes.syncStatusRequested.emit(message)
                        if self._disconnect_event is gesture_connection else None
                    ),
                    on_audio_configuring=lambda: self._audioConfiguring.emit(audio_changes),
                    on_audio_configured=lambda request, error: self._audioConfigured.emit(audio_changes, request, error),
                )
            except BaseException as exc:
                error = str(exc)
                self._append_background_diagnostic(
                    "[ERROR RUNTIME_THREAD] "
                    f"{type(exc).__name__}: {error}\n{traceback.format_exc()}"
                )
                print(f"[runtime] {error}")
                traceback.print_exc()
            self._runtimeFinished.emit(error, gesture_connection)

        self._worker = threading.Thread(
            target=worker_main,
            name="ProxiMicUiRuntime",
            daemon=True,
        )
        self._worker.start()

    def _record_raw_interaction_audio(self, session_id: int, audio_16k) -> None:
        try:
            self._modification_dataset.record_audio(session_id, audio_16k)
        except BaseException as exc:
            self._append_background_diagnostic(
                "[ERROR DATASET_AUDIO] "
                f"session={int(session_id)} {type(exc).__name__}: {exc}"
            )
            print(f"[dataset] raw interaction audio was not saved: {exc}")

    def _record_asr_context(
        self,
        session_id: int,
        context: dict[str, object],
    ) -> None:
        """Persist the exact Doubao context without touching Qt UI state."""

        try:
            self._modification_dataset.record_asr_context(session_id, context)
        except BaseException as exc:
            self._append_background_diagnostic(
                "[ERROR DATASET_ASR_CONTEXT] "
                f"session={int(session_id)} {type(exc).__name__}: {exc}"
            )
            print(f"[dataset] ASR context was not saved: {exc}")

    @Slot(int)
    def _apply_runtime_session_started(self, session_id: int) -> None:
        """Bind UI cancellation and detector evidence before ASR emits text."""
        if self._disconnect_event.is_set():
            return
        normalized = int(session_id)
        if normalized <= 0:
            return
        self._latest_asr_session_id = normalized
        routing = self._current_voice_routing_mode()
        guide = getattr(self, "firstUseVoiceGuide", None)
        if (guide and not self._inline_enabled() and self._utterance_active and self._speech_start_target is not None
                and guide.guiding_desktop()):
            routing = INPUT_ROUTING_ROUTED_EDIT
        self._session_routing_modes.setdefault(normalized, routing)
        self._session_input_modes.setdefault(normalized, INPUT_MODE_DICTATION
            if self._session_routing_modes[normalized] == INPUT_ROUTING_ROUTED_EDIT else self._input_mode)
        if self._inline_enabled() and self._desktop_output:
            if self._ignore_asr_updates_until_next_start:
                # A synchronous begin failure can precede this queued START ID.
                self._cancelled_asr_session_ids.add(normalized)
            else:
                self._inline_input.bind_session(normalized)
        elif self._desktop_output and self._utterance_active and self._speech_start_target is not None:
            self.desktopVoiceBegan.emit(normalized)
        self._diagnostic_session_started_at[normalized] = time.monotonic()
        while len(self._diagnostic_session_started_at) > 128:
            oldest_session = next(iter(self._diagnostic_session_started_at))
            self._diagnostic_session_started_at.pop(oldest_session, None)
        self._pipeline_log(
            ("会话已建立；确认手势开启本句" if self._speech_control_mode == "gesture"
             else "会话已建立；此前的 STAGE2 ACTIVATE 已绑定到本句"),
            session_id=normalized,
        )
        self._event_log(
            "SESSION_START",
            session=normalized,
            routing=self._input_routing_mode,
            requested_mode=self._input_mode,
            **self._diagnostic_target_fields(self._speech_start_target),
        )
        try:
            self._modification_dataset.begin_session(normalized)
            self._bind_voice_capture(normalized)
            if self._inline_enabled() and self._desktop_output:
                self._capture_inline_history_target()
            else:
                target = self._speech_start_target
                application = (target.process_name or target.window_title) if target else ""
                self._modification_dataset.record_target(
                    normalized, application=application,
                    target_key=self._association_target_key(target))
                self._bind_voice_capture(normalized)
        except BaseException as exc:
            self._append_log(f"语音会话记录初始化失败：{exc}")

    def _capture_inline_history_target(self) -> None:
        # Audio START and the native BEGIN acknowledgment can arrive in either
        # order. Capture only their bound session, never the latest foreground app.
        inline = self._inline_input
        if (not inline._session_id or self._ignore_asr_updates_until_next_start
                or inline._begin_origin is not None or inline._reply_stage in {"ready", "begin"}):
            return
        try:
            self._modification_dataset.record_target(
                inline._session_id, application=inline.history_application(),
                target_key=self._association_target_key(inline.target_reference()))
            self._bind_voice_capture(inline._session_id)
        except Exception as exc:
            self._append_log(f"语音应用归属记录失败：{exc}")

    def _record_raw_imu_samples(
        self,
        session_id: int,
        samples,
        metadata: dict,
    ) -> None:
        try:
            self._modification_dataset.record_imu_samples(
                session_id,
                samples,
                sample_rate_hz=metadata.get("sample_rate_hz"),
                dropped_samples=int(metadata.get("dropped_samples", 0)),
                alignment_method=metadata.get("alignment_method", ""),
            )
        except BaseException as exc:
            # IMU is evidence collection only; do not disturb recognition.
            self._append_background_diagnostic(
                "[ERROR DATASET_IMU] "
                f"session={int(session_id)} {type(exc).__name__}: {exc}"
            )
            print(f"[dataset] utterance IMU was not saved: {exc}")

    @Slot()
    def startRecognition(self, *, remember: bool = True, from_settings: bool = False) -> None:
        accepted = bool(
            self._connected and not self._busy and not self._recognition_enabled
            and not self._voice_retry_pending and not self._proximity.gestures_blocked
        )
        self._event_log(
            "USER_ACTION",
            action="start_recognition",
            source="user" if remember else "saved_configuration",
            accepted=accepted,
            connected=self._connected,
            busy=self._busy,
        )
        if not accepted:
            return
        if not self._voice_runtime_ready:
            if self._audio_source == "ring" and self._ring_microphone_unavailable:
                self._voice_runtime_error = self._ring_microphone_unavailable
                self.voiceAvailabilityChanged.emit()
                self._show_voice_unavailable()
                return
            configured = self._settings.value("asr/configuredBackend", "") == self._asr_backend
            if not configured and not from_settings:
                if remember:
                    self.voiceSetupRequested.emit()
                return
            if self._voice_runtime_error and not remember:
                self._show_voice_unavailable()
                return
            if not remember and not self._can_restore_voice_without_download():
                return
            if remember:
                self._remember_input_setting("input/voiceEnabled", True)
            if self._voice_practice.active:
                self._voice_practice.cancel()
            self._voice_retry_pending = True
            self._voice_runtime_error = ""
            self.voiceAvailabilityChanged.emit()
            self._set_status("正在准备语音", "正在准备识别服务，Ring 保持连接", "starting")
            self._retry_voice_event.set()
            return
        if remember:
            self._remember_input_setting("input/voiceEnabled", True)
        self._interaction_recognition_suspended = False
        if not self._touchpad.blocksVoice:
            self._recognition_event.set()
        self._recognition_enabled = True
        self.recognitionEnabledChanged.emit()
        self.runningChanged.emit()
        if self._touchpad.blocksVoice:
            self._set_status("笔画输入中", "语音已启用，结束书写后恢复待命", "paused")
            self._append_log("语音识别已启用，等待笔画输入结束")
            return
        if self._ring_mic_on_demand():
            self._set_ring_mic_idle_status()
            return
        detail = (
            f"{self.confirmGestureHint} 开始，{self.endGestureHint} 结束本句"
            if self._speech_control_mode == "gesture"
            else f"靠近说话，{self.endGestureHint} 手势结束本句"
        )
        if self._push_to_talk and self._speech_control_mode != "gesture":
            detail += "，或按住右 Alt"
        self._set_status("自动监听中", detail, "running")
        self._append_log("语音识别已开启（设备保持连接）")

    @Slot()
    def enableConfiguredVoice(self) -> None:
        self.startRecognition(from_settings=True)

    def _can_restore_voice_without_download(self) -> bool:
        if self._asr_backend in {"volcengine", "bailian"}:
            return True
        model = self._asr_model.strip()
        if self._asr_backend == "funasr_nano":
            from ..asr.backends.funasr_nano import resolve_model
            model = resolve_model(model or None, Path(self._funasr_repo).expanduser())
        elif self._asr_backend == "streaming_sensevoice":
            model = model or _ASR_DEFAULT_MODELS["streaming_sensevoice"]
        else:
            return False
        return Path(model).expanduser().is_dir() or cached_modelscope_snapshot(model) is not None

    @Slot(object)
    def _request_voice_from_gesture(self, connection) -> None:
        if (connection is self._disconnect_event and not connection.is_set()
                and not self._touchpad.blocksVoice and self._bool_setting("input/voiceEnabled", True)):
            self.startRecognition()

    def _suspend_recognition_for_interaction(self) -> None:
        """Close the runtime gate without changing the user's on/off choice."""
        if self._recognition_enabled and self._recognition_event.is_set():
            self._interaction_recognition_suspended = True
            self._recognition_event.clear()

    def _resume_recognition_after_interaction(self) -> None:
        if not self._interaction_recognition_suspended:
            return
        self._interaction_recognition_suspended = False
        if (
            self._connected
            and self._recognition_enabled
            and not self._quitting
            and not self._disconnect_event.is_set()
        ):
            if self._touchpad.blocksVoice:
                return
            self._recognition_event.set()
            self._append_log("当前语句处理完成，已恢复下一段语音识别")

    @Slot()
    def pauseRecognition(self, *, remember: bool = True) -> None:
        accepted = bool(self._connected and self._recognition_enabled)
        self._event_log(
            "USER_ACTION",
            action="pause_recognition",
            source="user" if remember else "proximity_lock",
            accepted=accepted,
            connected=self._connected,
        )
        if not self._connected or not self._recognition_enabled:
            return
        if remember:
            self._remember_input_setting("input/voiceEnabled", False)
        self._recognition_event.clear()
        self._interaction_recognition_suspended = False
        self._session_input_modes.clear()
        self._session_routing_modes.clear()
        self._recognition_enabled = False
        if self._inline_enabled():
            self._interrupt_inline_audio()
            self._inline_input.reset()
        self._ptt_active = False
        self.recognitionEnabledChanged.emit()
        self.runningChanged.emit()
        self._set_status("识别已暂停", "设备仍保持连接，不会处理语音", "paused")
        self._append_log("语音识别已暂停（设备保持连接）")

    @Slot()
    def toggleRecognition(self) -> None:
        if self._recognition_enabled:
            self.pauseRecognition()
        else:
            self.startRecognition()

    def _remember_input_setting(self, key: str, enabled: bool) -> None:
        """Persist user choices, never the temporary shutdown/lock state."""
        self._input_restore_pending.discard(key)
        self._settings.setValue(key, enabled)
        self._settings.sync()
        self._event_log("INPUT_PREFERENCE", setting=key, enabled=enabled)

    @Slot()
    def _yield_touchpad_for_walking(self):
        if self._touchpad.active:
            self._input_restore_pending.add("touchpad/enabled")
            self._touchpad.stop("已将 IMU 切换到步态检测")

    @Slot()
    def _pause_inputs_for_lock(self) -> None:
        if (self._input_suspending_for_lock
                or (self._input_paused_for_lock and not self._recognition_enabled and not self._touchpad.active)):
            return
        # Suspend first: stopping touchpad emits signals that may reenter restore.
        self._input_paused_for_lock = True
        if (self._connected and not self._disconnect_event.is_set()
                and self._input_restore_connection is self._disconnect_event):
            self._input_restore_pending.update({"input/voiceEnabled", "touchpad/enabled"})
        self._input_suspending_for_lock = True
        try:
            self.pauseRecognition(remember=False)
            self._touchpad.stop("屏幕已锁定")
        finally:
            self._input_suspending_for_lock = False
        self._event_log("INPUT_PREFERENCES_SUSPEND", reason="screen_lock")

    @Slot()
    def _restore_input_preferences(self) -> None:
        if self._firmware_update_busy:
            return
        if self._proximity.gestures_blocked:
            self._pause_inputs_for_lock()
            return
        if self._input_paused_for_lock:
            # A stopped/failed helper clears its gesture route, which by itself
            # is not evidence that the system has actually unlocked.
            if not self._proximity.input_resume_allowed:
                return
            self._input_paused_for_lock = False
            self._event_log("INPUT_PREFERENCES_RESUME", reason="screen_unlocked",
                            voice_enabled=self._bool_setting("input/voiceEnabled", False),
                            touchpad_enabled=self._bool_setting("touchpad/enabled", True))
        if (not self._input_restore_pending or self._input_restore_connection is not self._disconnect_event
                or not self._connected or self._busy or self._quitting
                or self._disconnect_event.is_set() or self._proximity.gestures_blocked):
            return
        if "input/voiceEnabled" in self._input_restore_pending:
            self._input_restore_pending.remove("input/voiceEnabled")
            if self._bool_setting("input/voiceEnabled", False):
                self.startRecognition(remember=False)
        if "touchpad/enabled" in self._input_restore_pending and not self._proximity.reserves_walk_imu:
            enabled = self._bool_setting("touchpad/enabled", True)
            if (not enabled or not self._touchpad.supported or not self._touchpad.automaticStartAllowed
                    or (self._touchpad.available and not self._touchpad.busy)):
                # Retire before starting: state signals may reenter this slot.
                self._input_restore_pending.remove("touchpad/enabled")
                if (enabled and self._touchpad.automaticStartAllowed
                        and self._touchpad.available and not self._touchpad.active):
                    self._touchpad.setInputMode("pointer")
                    self._touchpad.start()

    @Slot(object, object)
    def _remember_r1_source(self, source, connection) -> None:
        if (connection is self._disconnect_event and not connection.is_set()
                and getattr(source, "ring_family", "") == "R1"):
            self._r1_source = source
            self.connectionChanged.emit()

    @Slot()
    def unbindDevice(self) -> None:
        if (not self.canUnbindR1 or self._worker is None or not self._worker.is_alive()
                or self._r1_unbind_result is not None):
            return
        try:
            self._r1_unbind_result = self._r1_source.request_unbind()
        except ConnectionError as error:
            self._set_status("无法解绑", str(error), "error")
            return
        self._event_log("USER_ACTION", action="unbind_r1")
        self.disconnectDevice()
        self._set_status("正在解绑", "正在断开并清除戒指绑定", "stopping")

    def _finish_r1_unbind(self, result) -> None:
        device = self._device_name
        try:
            result.result(timeout=0)
        except Exception as error:
            title = "未能确认戒指已解绑"
            message = "请保持戒指在附近并检查连接状态。"
            self._set_status(title, message, "error")
            self._append_log(f"R1 解绑失败：{type(error).__name__}: {error}")
        else:
            self._selector = self._device_name = self._device_family = ""
            self._selected_device = None
            self._can_reconnect = False
            for key in ("ring/selector", "ring/name", "ring/family"):
                self._settings.remove(key)
            self._settings.sync()
            self._connection_outcome = "disconnected"
            self._connection_error = ""
            self.settingsChanged.emit()
            self.reconnectAvailabilityChanged.emit()
            title = "戒指已解绑并断开"
            message = "如需连接其他设备，请在系统蓝牙设置中确认已取消与此戒指的配对。"
            self._set_status(title, message, "idle")
            self._append_log(f"R1 已解绑：{device}")

        if not self._quitting:
            self._ring_disconnect_notice_title = title
            self._ring_disconnect_notice_device = device
            self._ring_disconnect_notice_message = message
            self._ring_disconnect_notice_visible = True
            self.ringDisconnectNoticeChanged.emit()

    @Slot()
    def disconnectDevice(self) -> None:
        if self._firmware_update_busy:
            return
        if self.connectionState in {"cancelling", "disconnecting"}:
            return
        cancelling = self.connectionState == "connecting"
        self._voice_practice.cancel()
        self._proximity_reconnect_cancelled = True
        self._input_restore_pending.clear()
        self._proximity.pauseForDisconnect()
        worker = self._worker
        self._event_log(
            "USER_ACTION",
            action="cancel_connection" if cancelling else "disconnect_device",
            source="quit_cleanup" if self._quitting else "user",
            accepted=bool(self._pending_device_connection or (worker is not None and worker.is_alive())),
            connected=self._connected,
        )
        if self._pending_device_connection:
            self._pending_device_connection = False
            self._connection_cancel_requested = True
            self._disconnect_requested_by_user = True
            self._disconnect_event.set()
            self._set_status("正在取消连接", "正在结束本次连接任务", "stopping")
            self.connectionChanged.emit()
            # The scanner is already cancelled. Wait for its cleanup callback
            # before offering a new attempt; no BLE connection may start later.
            return
        if worker is None or not worker.is_alive():
            return
        # The runtime also sets the stop event on failures. A click after that
        # point must not retroactively turn an unexpected drop into a user stop.
        if not self._disconnect_event.is_set():
            self._disconnect_requested_by_user = True
        self._connection_cancel_requested = cancelling and self._disconnect_requested_by_user
        self._busy = True
        self._stop_device_interaction()
        self.busyChanged.emit()
        self._set_status("正在取消连接" if cancelling else "正在断开",
                         "正在结束本次连接任务" if cancelling else "正在停止识别并释放设备", "stopping")
        self._append_log("已请求取消设备连接" if cancelling else "已停止接收新的识别任务，正在优先断开语音设备")

    # Compatibility for older callers.  New UI code uses the explicit methods.
    @Slot()
    def start(self) -> None:
        self.connectDevice()

    @Slot()
    def stop(self) -> None:
        self.disconnectDevice()

    @Slot()
    def clearSessionHistory(self) -> None:
        if not self._session_history_lines:
            return
        self._session_history_lines.clear()
        self.sessionHistoryChanged.emit()

    @Slot()
    def clearVoiceHistory(self) -> None:
        self._event_log(
            "USER_ACTION",
            action="clear_voice_history",
            existing_entries=len(self._voice_history_entries),
        )
        if not self._voice_notes.playingId:
            if self._voice_player is not None:
                self._voice_player.stop()
            self._apply_voice_playback_state(QMediaPlayer.PlaybackState.StoppedState)
        try:
            self._voice_history.clear()
        except BaseException as exc:
            self._append_log(f"逐句语音记录清空失败：{exc}")
            self._event_log(
                "VOICE_HISTORY_CLEAR_RESULT", status="failed", reason=exc
            )
            return
        self._voice_history_entries.clear()
        self._association_coordinator.clear()
        self._association_queue.clear()
        self._association_recommendation = None
        self._association_detail_visible = False
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        self.voiceHistoryChanged.emit()
        self.associationChanged.emit()
        self._append_log("逐句语音记录已清空")
        self._event_log("VOICE_HISTORY_CLEAR_RESULT", status="applied")

    @Slot(str, result="QVariantMap")
    def voiceHistoryDetails(self, interaction_id: str) -> dict:
        try:
            return self._voice_history.load_details(interaction_id)
        except (OSError, ValueError, TypeError) as exc:
            return {"error": f"读取记录失败：{exc}"}

    @Slot(str, result=bool)
    def deleteVoiceHistory(self, interaction_id: str) -> bool:
        entry = next((row for row in self._voice_history_entries
                      if str(row.get("interactionId", "")) == interaction_id), {})
        if self._playing_voice_path and self._playing_voice_path == entry.get("audioPath"):
            if self._voice_player is not None:
                self._voice_player.stop()
                self._voice_player.setSource(QUrl())
            self._playing_voice_path = ""
            self.playingVoiceChanged.emit()
        try:
            self._voice_history.delete_entry(interaction_id)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._history_action_message = "删除未完成，请重试。"
            self._append_log(f"删除语音记录失败：{exc}")
            if self._voice_history.is_deleted(interaction_id):
                self._forget_deleted_history_associations(interaction_id)
            self._refresh_voice_history_entries()
            self.historyActionMessageChanged.emit()
            return False
        self._forget_deleted_history_associations(interaction_id)
        self._refresh_voice_history_entries()
        self._history_action_message = "已删除这条记录。"
        self.historyActionMessageChanged.emit()
        return True

    def _forget_deleted_history_associations(self, interaction_id: str) -> None:
        def unrelated(recommendation):
            return all(item.interaction_id != interaction_id
                       for item in (recommendation.chosen, *recommendation.rejected))

        self._association_coordinator.forget_interaction(interaction_id)
        self._association_queue = deque(item for item in self._association_queue if unrelated(item))
        for key, items in list(self._provisional_association_recommendations.items()):
            self._provisional_association_recommendations[key] = [item for item in items if unrelated(item)]
        if self._association_recommendation is not None and not unrelated(self._association_recommendation):
            self._advance_association_recommendation()
        self._association_center_entries = [row for row in self._association_center_entries
                                            if row.get("interactionId") != interaction_id]
        if self._association_center_chosen_id == interaction_id:
            self._association_center_chosen_id = ""
        self._association_center_rejected_ids.discard(interaction_id)
        if self._manual_association_watch and self._manual_association_watch[2].interaction_id == interaction_id:
            self._stop_manual_association_watch()
        self.associationChanged.emit()

    @Slot()
    def openDataDirectory(self) -> None:
        directory = self._modification_dataset.user_root
        try:
            directory.mkdir(parents=True, exist_ok=True)
            _open_data_directory(directory)
        except (OSError, RuntimeError, ValueError) as exc:
            self._append_log(f"无法打开数据目录：{exc}")
            return
        self._append_log(
            "已在上级目录中显示数据文件夹；逐句主记录位于 interactions，"
            "关联索引为 associations.jsonl"
        )

    @Slot(str)
    def playVoiceHistory(self, audio_path: str) -> None:
        resolved = self._validated_voice_history_path(audio_path, "播放")
        if resolved is not None:
            self._play_voice_file(resolved)

    def _play_voice_file(self, resolved: Path) -> None:
        player = self._ensure_voice_player()
        if self._playing_voice_path == str(resolved):
            player.stop()
            self._apply_voice_playback_state(QMediaPlayer.PlaybackState.StoppedState)
            return
        source = QUrl.fromLocalFile(str(resolved))
        if player.source() == source and player.error() != QMediaPlayer.Error.NoError:
            player.setSource(QUrl())
        player.setSource(source)
        if player.error() != QMediaPlayer.Error.NoError:
            return
        self._playing_voice_path = str(resolved)
        self.playingVoiceChanged.emit()
        player.play()

    @Slot(str)
    def openVoiceHistoryLocation(self, record_path: str) -> None:
        resolved = self._validated_voice_history_path(record_path, "打开本条记录")
        if resolved is None:
            return
        try:
            _open_voice_history_location(resolved)
        except (OSError, RuntimeError) as exc:
            self._append_log(f"无法打开语音文件位置：{exc}")
            return
        self._append_log(f"已打开语音文件位置：{resolved.name}")

    def _validated_voice_history_path(
        self, audio_path: str, action: str
    ) -> Path | None:
        try:
            return _resolve_voice_history_path(
                audio_path, self._modification_dataset.user_root
            )
        except (OSError, ValueError):
            pass
        self._append_log(f"无法{action}：语音记录文件不存在或路径无效")
        return None

    def _ensure_voice_player(self) -> QMediaPlayer:
        if self._voice_player is not None:
            return self._voice_player
        self._voice_audio_output = QAudioOutput(self)
        self._voice_player = QMediaPlayer(self)
        self._voice_player.setAudioOutput(self._voice_audio_output)
        self._voice_player.playbackStateChanged.connect(
            self._apply_voice_playback_state
        )
        self._voice_player.errorOccurred.connect(self._apply_voice_playback_error)
        return self._voice_player

    @Slot(object)
    def _apply_voice_history_saved(self, entry: object) -> None:
        if not isinstance(entry, dict):
            return
        if self._mode_switch_application is not None:
            # record_application() publishes synchronously, before the same
            # conversion has atomically replaced its undo-stack slot. The
            # successful completion path reloads and resets the model once;
            # a failed path republishes the restored source outcome instead.
            return
        # This signal can cross from the runtime/ASR thread to Qt's UI thread.
        # Its payload is therefore only a notification: by the time it is
        # delivered, routing or application may already have updated the same
        # interaction. Read the current incremental projection instead of letting
        # a delayed pre-routing snapshot overwrite the final applied mode.
        self._refresh_voice_history_entries()

    @Slot()
    def _sync_voice_history_model(self) -> None:
        self._voice_history_model.replace_entries(self._voice_history_entries)

    def _refresh_voice_history_entries(
        self,
        *,
        force_model_reset: bool = False,
    ) -> None:
        try:
            entries = self._voice_history.load_entries(limit=None)
        except BaseException as exc:
            self._append_log(f"刷新逐句语音记录失败：{exc}")
            return
        changed = entries != self._voice_history_entries
        if changed:
            self._voice_history_entries = entries
        if force_model_reset:
            self._voice_history_model.replace_entries(
                self._voice_history_entries,
                force_reset=True,
            )
        if changed:
            self.voiceHistoryChanged.emit()

    def _finalize_mode_switch_history(
        self,
        *,
        session_id: int,
        previous_mode: str,
        corrected_mode: str,
        record_correction: bool,
    ) -> None:
        """Publish one successful conversion as a single visible outcome."""

        if record_correction:
            try:
                self._modification_dataset.record_mode_correction(
                    int(session_id),
                    previous_mode=previous_mode,
                    corrected_mode=corrected_mode,
                )
            except BaseException as exc:
                self._append_log(f"输入类型纠正数据保存失败：{exc}")

        # record_application() has already persisted the replacement that was
        # actually observed in the target field. Reload only after the optional
        # correction label is also committed, then force the QVariantMap-backed
        # QML delegate to rebuild. This is the sole conversion completion point.
        self._refresh_voice_history_entries(force_model_reset=True)
        interaction_id = self._modification_dataset.interaction_id_for_session(
            int(session_id)
        )
        entry = next(
            (
                item
                for item in self._voice_history_entries
                if str(item.get("interactionId", "")) == interaction_id
            ),
            None,
        )
        if entry is not None and str(entry.get("mode", "")) != corrected_mode:
            self._append_log(
                "语音记录同步异常：目标模式为"
                f" {corrected_mode}，实际投影为 {entry.get('mode', '') or '空'}"
            )

    def _apply_voice_playback_state(self, state) -> None:
        if state == QMediaPlayer.PlaybackState.StoppedState and self._playing_voice_path:
            self._playing_voice_path = ""
            self.playingVoiceChanged.emit()

    def _apply_voice_playback_error(self, error, error_string: str = "") -> None:
        if error == QMediaPlayer.Error.NoError:
            return
        if self._voice_player is not None:
            self._voice_notes.playback_failed(self._voice_player.source().toLocalFile())
            error_string = error_string or self._voice_player.errorString()
        self._apply_voice_playback_state(QMediaPlayer.PlaybackState.StoppedState)
        self._append_log(f"录音播放失败：{error_string or error}")

    @Slot()
    def clearLog(self) -> None:
        marker = uuid.uuid4().hex
        self._append_background_diagnostic(
            f"[EVENT USER_ACTION] run={self._diagnostic_run_id} "
            f'action="clear_live_log" view_marker={marker}'
        )
        self._diagnostic_view_marker = marker
        self._log_lines.clear()
        self.logChanged.emit()

    @Slot()
    @Slot(str)
    def exportDiagnosticLog(self, period="all") -> None:
        self.diagnosticExport.export(period)

    @Slot()
    def openDiagnosticLogDirectory(self) -> None:
        try:
            self._diagnostic_log.path.parent.mkdir(parents=True, exist_ok=True)
            _open_data_directory(self._diagnostic_log.path.parent)
            self._event_log("USER_ACTION", action="open_diagnostic_log_directory")
        except BaseException as exc:
            self._append_log(f"打开诊断日志目录失败：{exc}")

    @Slot()
    def warmLocalModel(self) -> None:
        settings = self._voice_llm_settings()
        if settings.provider != LLM_PROVIDER_LOCAL:
            self._append_log("已选择在线文本服务，收到语音结果后将按需调用模型")
            return
        if self._llm_warmup_requested or self._quitting:
            return
        if not all(path and Path(path).expanduser().is_file()
                   for path in (settings.local_server_path, settings.local_model_path)):
            self._append_log("本地文本模型尚未安装，可在设置中按需下载")
            return
        self._llm_warmup_requested = True
        self._append_log("正在后台加载并预热本地文本模型…")
        self._text_processing_worker.warmup(settings)

    @Slot(str, float)
    def _apply_llm_warmup_finished(self, error: str, latency_s: float) -> None:
        if error:
            self._llm_warmup_requested = False
            self._append_log(f"本地文本模型预热失败：{error}")
            return
        self._append_log(
            f"本地文本模型已加载，自动路由/输入/修改提示词预热完成（{latency_s:.2f}s）"
        )

    @Slot()
    def installLocalModel(self) -> None:
        if self._local_model_installing or self.localModelInstalled:
            return
        self._local_model_installing = True
        self._local_model_install_status = "正在准备下载…"
        self.localModelInstallationChanged.emit()
        self._append_log("开始下载本地文本模型；可以继续使用应用其他功能")

        def progress(label: str, current: int, total: int) -> None:
            self._localModelInstallProgress.emit(label, current, total)

        def worker() -> None:
            try:
                result = install_default_local_model(progress=progress)
                self._localModelInstallFinished.emit(result, "")
            except Exception as exc:
                self._localModelInstallFinished.emit({}, str(exc))

        threading.Thread(
            target=worker, name="local-model-installer", daemon=True
        ).start()

    @Slot(str, int, int)
    def _apply_local_model_install_progress(
        self, label: str, current: int, total: int
    ) -> None:
        if total > 0:
            percent = max(0, min(100, int(current * 100 / total)))
            self._local_model_install_status = f"{label}：{percent}%"
        else:
            self._local_model_install_status = (
                f"{label}：{current / (1024 * 1024):.0f} MB"
            )
        self.localModelInstallationChanged.emit()

    @Slot(object, str)
    def _apply_local_model_install_finished(self, result: object, error: str) -> None:
        self._local_model_installing = False
        if error:
            self._local_model_install_status = f"下载失败：{error}"
            self._append_log(self._local_model_install_status)
            self.localModelInstallationChanged.emit()
            return
        installed = dict(result) if isinstance(result, dict) else {}
        self._llm_local_server_path = str(installed.get("server_path", ""))
        self._llm_local_model_path = str(installed.get("model_path", ""))
        self._settings.setValue("llm/localServerPath", self._llm_local_server_path)
        self._settings.setValue("llm/localModelPath", self._llm_local_model_path)
        self._local_model_install_status = "本地模型已安装，可离线使用"
        self.settingsChanged.emit()
        self.localModelInstallationChanged.emit()
        self._append_log("本地文本模型下载并校验完成")
        self.warmLocalModel()

    @Slot()
    def requestQuit(self) -> None:
        if self._firmware_update_busy:
            self._set_status('固件更新进行中', '请等待固件更新和设备重连完成后退出。', 'starting')
            return
        self._voice_practice.cancel()
        self._input_restore_pending.clear()
        self._audio_settings_timer.stop()
        self._permission_setup.close()
        self._proximity.close()
        self._event_log(
            "USER_ACTION",
            action="quit_application",
            repeated=self._quitting,
            connected=self._connected,
            recognition_enabled=self._recognition_enabled,
        )
        self.stopDeviceDiscovery()
        if self._quitting:
            # A second close/Ctrl+C is an explicit request not to wait for
            # graceful device cleanup any longer.
            self._close_voice_history()
            QCoreApplication.quit()
            return
        self._quitting = True
        if self._inline_enabled():
            self._inline_input.close()
        self.dismissRingDisconnectNotice()
        self._cancel_pending_text_processing()
        self._dictation_preview.close()
        self._keyboard_polish.close()
        self._voice_notes.close()
        self._text_processing_worker.close(wait=False)
        self._hotwords.close()
        self._quit_wait_ticks = 0
        self.disconnectDevice()
        if self._worker is not None and self._worker.is_alive():
            self._quit_timer.start()
        else:
            self._close_voice_history()
            QCoreApplication.quit()

    @Slot(bool)
    def setTrayAvailable(self, available: bool) -> None:
        available = bool(available)
        if available == self._tray_available:
            return
        self._tray_available = available
        self.trayAvailableChanged.emit()

    def _finish_quit(self) -> None:
        self._quit_wait_ticks += 1
        if (
            self._worker is None
            or not self._worker.is_alive()
            or self._quit_wait_ticks >= 50
        ):
            self._quit_timer.stop()
            self._close_voice_history()
            QCoreApplication.quit()

    def _close_voice_history(self) -> None:
        self._clef_connection.connection.shutdown()
        if self._voice_history_closed:
            return
        self._voice_history_closed = True
        if hasattr(self, "_voice_history_export"):
            self._voice_history_export.close()
        if hasattr(self, "_diagnostic_export"):
            self._diagnostic_export.close()
        if hasattr(self, "_gesture_history_controller"):
            self._gesture_history_controller.close()
        self._gesture_history.close()
        self._hotwords.close()
        self._home_statistics.close()
        self._cancel_inline_requests("主程序已退出")
        self._record_interrupted_inline_edits("主程序已退出")
        self._app_gestures.close()
        if getattr(self, '_browser_extensions', None): self._browser_extensions.close()
        if getattr(self, '_agent', None): self._agent.close()
        self._touchpad.close()
        self._ring_gestures.close()
        self._gesture_trigger.close()
        self._undo_queue_timer.stop()
        self._undo_queue.clear()
        self._undo_writer.shutdown(wait=True)
        self._stop_manual_association_watch()
        if self._voice_player is not None:
            self._voice_player.stop()
        self._voice_history.close(wait=True)

    @Slot(object, str)
    def _apply_scan_finished(self, devices: object, error: str) -> None:
        if not self._discovery_active:
            return
        self._scan_busy = False
        self.scanBusyChanged.emit()

        rows = list(devices) if isinstance(devices, list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            identifier = str(row.get("identifier", "")).strip()
            device = row.get("_device")
            if identifier and device is not None:
                self._device_handles[identifier.casefold()] = device
        added = self._merge_discovered_devices(rows)

        if error:
            self._scan_message = f"扫描失败：{error}"
            self.devicesChanged.emit()
            self._set_status("扫描失败", error, "error")
            self._append_log(f"蓝牙扫描失败：{error}")
            return

        count = len(self._available_devices)
        if count:
            self._refresh_scan_message()
            self._set_status("请选择设备", self._scan_message, "idle")
            if added:
                self._append_log(f"发现 {added} 个新设备，当前共 {count} 个")
        else:
            self._scan_message = "没有发现蓝牙设备，请确认蓝牙权限后重新扫描"
            self._set_status("未发现设备", self._scan_message, "idle")
        if added or not count:
            self.devicesChanged.emit()

    def _merge_discovered_devices(self, rows: list[object]) -> int:
        """Merge scan results without moving rows already visible to the user."""
        existing = {
            str(item.get("identifier", "")).casefold(): item
            for item in self._available_devices
        }
        added = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            identifier = str(row.get("identifier", "")).strip()
            if not identifier:
                continue
            key = identifier.casefold()
            current = existing.get(key)
            name = str(row.get("name", "")).strip()
            if current is None:
                current = {
                    "name": name or "未命名设备",
                    "identifier": identifier,
                    "rssi": row.get("rssi", ""),
                    "family": row.get("family", ring_family(name)),
                }
                self._available_devices.append(current)
                existing[key] = current
                added += 1
            else:
                current["name"] = (
                    name
                    or str(current.get("name", ""))
                    or "未命名设备"
                )
                current["rssi"] = row.get("rssi", current.get("rssi", ""))
                current["family"] = row.get("family", ring_family(current["name"]))
            if row.get("pairedOnly"):
                current["pairedOnly"] = True
            else:
                current.pop("pairedOnly", None)
        return added

    def _refresh_scan_message(self) -> None:
        total = len(self._available_devices)
        visible = len(self.availableDevices)
        query = self._device_search.strip()
        if query:
            message = f"已发现 {total} 个设备，显示 {visible} 个匹配“{query}”的设备"
        else:
            message = f"已发现 {total} 个设备"
        if self._scan_busy:
            message += "；正在扫描"
        self._scan_message = message

    # Worker event application --------------------------------------------------
    def _publish_update(self, update, *, connection=None) -> None:
        connection = self._disconnect_event if connection is None else connection
        session_id = int(getattr(update, "session_id", 0))
        if (
            connection is not self._disconnect_event or connection.is_set()
            or self._ignore_asr_updates_until_next_start
            or session_id in self._cancelled_asr_session_ids
        ):
            return
        if not getattr(update, "error", None):
            self._proximity.record_voice_activity(getattr(update, "text", ""), session_id, connection)
        if bool(getattr(update, "is_final", False)) and not self._inline_enabled():
            # Native input confirms each final once on the Qt thread. A stale
            # duplicate must not close the next-sentence recognition gate.
            # The producer-side endpoint callback normally closed the gate
            # before final ASR was queued. Keep this worker-thread check as an
            # idempotent fallback for nonstandard sinks/callers.
            self._suspend_recognition_for_interaction()
        # Persist the final before a result handler can settle its history row,
        # but queue the editor update before refreshing the history UI.
        history_entry = None
        try:
            if update.is_final:
                history_entry = self._modification_dataset.record_asr_update(update, defer_history=True)
            else:
                self._modification_dataset.record_asr_update(update)
        except BaseException as exc:
            print(f"[dataset] ASR update was not saved: {exc}")
        self._runtimeUpdate.emit(
            str(update.text or ""),
            bool(update.is_final),
            str(update.error or ""),
            session_id,
        )
        if history_entry is not None:
            self._voiceHistorySaved.emit(history_entry)

    @Slot(str)
    def _apply_runtime_status(self, message: str) -> None:
        if str(message).startswith("[AUDIO_INPUT_ERROR]"):
            self._audio_input_failed = True
        text = str(message).strip()
        if not text:
            return
        gesture_attribution = None
        if text.startswith("[GESTURE_RECOGNIZED]"):
            try:
                from ..gestures.history import observe_gesture
                gesture = json.loads(text.split("]", 1)[1])
                reason = gesture.get("reason", "")
                actions = {"confirm_start_requested": "开始语音", "confirm_end_requested": "结束语音", "confirm_cancel_start_requested": "取消语音准备"}
                state = ("triggered" if reason in actions else "observed"
                         if reason in {"global_mode_route", "ui_dispatch"} else "not_triggered")
                observe_gesture(self, gesture.get("record_id"), gesture=gesture.get("name"),
                    action=actions.get(reason), status=state)
                gesture_attribution = self._gesture_history.attribution(gesture.get("record_id"))
            except (ValueError, TypeError, AttributeError):
                pass
        if self._disconnect_event.is_set():
            # Late START/END/model callbacks may still arrive during cleanup.
            # Retain diagnostics without reopening any interaction.
            self._append_background_diagnostic(text, attribution=gesture_attribution)
            return
        summary = text.splitlines()[0].strip()
        if summary.startswith(("[GESTURE_", "固件手势统计：")):
            # Keep detailed telemetry searchable on disk, outside the live log.
            self._append_background_diagnostic(text, attribution=gesture_attribution)
            if summary.startswith("[GESTURE_SOURCE]"):
                self._gesture_health_status = ""
            elif summary.startswith("[GESTURE_STATUS]"):
                try:
                    status = str(json.loads(text.split("]", 1)[1]).get("status", ""))
                except (ValueError, AttributeError):
                    return
                warnings = {
                    "starting": "正在开启固件手势",
                    "error": "固件手势通道异常，请重连",
                }
                previous = self._gesture_health_status
                self._gesture_health_status = status
                if status != previous:
                    if status in warnings:
                        self._append_log(f"[手势] {warnings[status]}")
                    elif status == "running" and previous in warnings:
                        self._append_log("[手势] 识别已恢复")
            return
        active_session_id = (
            self._latest_asr_session_id
            if self._utterance_active and self._latest_asr_session_id > 0
            else 0
        )
        # Idle Stage2 rejects are the detector's normal background result and
        # quickly drown the useful pipeline evidence. Keep rejects only after
        # an ACTIVATE has established a real utterance session.
        suppress_idle_stage2_reject = bool(
            summary.startswith("STAGE2 ")
            and summary.upper().endswith("REJECT")
            and active_session_id <= 0
        )
        log_session_id = 0
        if (
            summary.startswith(("STAGE1 ", "STAGE2 "))
            and active_session_id > 0
        ):
            log_session_id = active_session_id
        elif summary.startswith(("[ASR] END", "[ASR] ABORT", "[ASR] CANCEL")):
            log_session_id = self._latest_asr_session_id
        if suppress_idle_stage2_reject:
            pass
        elif log_session_id > 0:
            self._pipeline_log(text, session_id=log_session_id)
        else:
            self._append_log(text)
        if summary.startswith(("STAGE1 ", "STAGE2 ")):
            try:
                if self._utterance_active and self._latest_asr_session_id > 0:
                    # Repeated detector evidence belongs to the open audio
                    # session only. Never fall back to the previous session.
                    self._modification_dataset.record_runtime_event(
                        text, self._latest_asr_session_id
                    )
                elif summary.startswith("STAGE2 ") and summary.endswith(
                    "ACTIVATE"
                ):
                    # The activating Stage2 event is emitted immediately before
                    # the ASR sink allocates its session id. Keep this one event
                    # for that next session and discard any stale idle window.
                    self._modification_dataset.begin_runtime_evidence_window()
                    self._modification_dataset.record_runtime_event(text)
            except BaseException as exc:
                self._append_log(f"检测证据保存失败：{exc}")
        elif summary.startswith("[ASR] START"):
            try:
                if summary.startswith(("[ASR] START manual", "[ASR] START direct")):
                    self._modification_dataset.begin_runtime_evidence_window()
                # START is emitted before the raw-audio observer allocates the
                # session id, so keep it beside the activating Stage2 event and
                # bind both when _apply_runtime_session_started arrives.
                self._modification_dataset.record_runtime_event(text)
            except BaseException as exc:
                self._append_log(f"ASR 开始证据保存失败：{exc}")
        elif summary.startswith(("[ASR] END", "[ASR] ABORT", "[ASR] CANCEL")):
            if self._latest_asr_session_id > 0:
                try:
                    self._modification_dataset.record_runtime_event(
                        text, self._latest_asr_session_id
                    )
                except BaseException as exc:
                    self._append_log(f"ASR 端点证据保存失败：{exc}")
        elif summary.startswith("[ASR TIMING]"):
            # Timing messages carry their originating session explicitly and
            # may arrive after detector endpointing. Bind by that id instead of
            # whichever utterance happened to be latest in the UI.
            timing_session_id = 0
            for token in summary.split():
                if not token.startswith("session="):
                    continue
                try:
                    timing_session_id = int(token.partition("=")[2])
                except ValueError:
                    timing_session_id = 0
                break
            if timing_session_id > 0:
                try:
                    self._modification_dataset.record_runtime_event(
                        text, timing_session_id
                    )
                except BaseException as exc:
                    self._append_log(f"ASR 时序证据保存失败：{exc}")
        if summary.startswith("[ASR] START"):
            guide = getattr(self, "firstUseVoiceGuide", None)
            if self._touchpad.blocksVoice or (guide and guide.awaiting_polish_here()):
                # A start may already be queued when the stroke gate closes.
                self._cancel_utterance_event.set()
                self._ignore_asr_updates_until_next_start = True
                return
            # Stage2 activation is the authoritative start of a detected voice
            # session. Enter listening state before ASR has any text to emit.
            if self._failed_edit_fallback_interaction() is not None:
                # Error presentation no longer holds the recognition gate.
                # Retire its fallback and pending callbacks before a new
                # utterance can take ownership of the shared interaction UI.
                self._finish_auto_interaction(INPUT_MODE_EDIT, retain=False)
            self._stop_manual_association_watch()
            self._inline_interruption_logged = False
            self._ignore_asr_updates_until_next_start = False
            self._latest_asr_session_id = 0
            self._utterance_active = True
            self._speech_start_target = self._capture_desktop_reference()
            if not self._inline_enabled() or not self._desktop_output:
                self._begin_voice_capture()
            if self._inline_enabled() and self._desktop_output:
                prepared = (summary.startswith("[ASR] START gesture") and self._inline_audio_prepared
                            and self._inline_audio_prepared == self._inline_input._utterance_id
                            and self._inline_input.ready and self._inline_input._view.get("phase") == "listening")
                self._inline_audio_prepared = ""
                if (summary.startswith("[ASR] START gesture") and self._gesture_input_preparation_enabled
                        and not prepared):
                    self._interrupt_inline_audio(f"输入法连接已变化，本句已取消，请再次{self.confirmGestureHint}")
                    return
                if not prepared and not self._inline_input.begin(auto_select=summary.startswith("[ASR] START gesture")):
                    return
            speech_target_key = self._operation_target_key(
                self._speech_start_target
            )
            if speech_target_key in self._operation_stacks:
                self._active_operation_target_key = speech_target_key
            self._transcript_primary_text = ""
            self._transcript_text = f"正在收听语音 · {self.endGestureHint} 结束"
            self._transcript_mode = ""
            self._transcript_final = False
            self._transcript_active = True
            self._set_interaction_state("listening")
            self.transcriptChanged.emit()
            self.interactionChanged.emit()
            if self._recognition_enabled:
                if self._inline_enabled() and self._desktop_output:
                    self._refresh_inline_status()
                else:
                    self._set_status("正在聆听", f"{self.endGestureHint} 结束本句，Esc 可取消", "listening")
            return
        if summary.startswith("[ASR] CANCELLED"):
            if self._ignore_asr_updates_until_next_start:
                self._resume_recognition_after_interaction()
            return
        if summary.startswith("[RING_MIC] 启动失败"):
            if self._inline_audio_prepared:
                self._inline_input.cancel()
            self._set_status("戒指麦克风启动失败", "请松开按键或重新触发语音", "error")
            return
        if summary.startswith("[ASR] END"):
            if self._inline_enabled() and self._ignore_asr_updates_until_next_start:
                # END can already be in flight when the input method cancels.
                # The audio thread's cancellation acknowledgment restores the gate.
                return
            if self._inline_enabled() and self._desktop_output:
                self._inline_input.finish()
            self._utterance_active = False
            if self._interaction_state == "listening":
                self._transcript_text = "正在处理语音"
                self._set_interaction_state("processing")
                self.transcriptChanged.emit()
                self.interactionChanged.emit()
            return
        if summary.startswith("正在连接设备"):
            self._set_status("正在连接设备", summary, "starting")
        elif summary.startswith("正在验证 Ring"):
            self._set_status("正在验证设备音频", summary, "starting")
        elif summary.startswith("正在加载 ProxiMic"):
            self._set_status("正在加载检测模型", summary, "starting")
        elif summary.startswith("设备音频验证通过"):
            self._set_status("设备已连接", summary, "starting")
        elif summary.startswith("正在加载语音模型"):
            self._set_status("正在加载语音模型", summary, "starting")
        elif summary.startswith("正在检查并下载 ASR 模型参数"):
            self._set_status("正在下载模型参数", summary, "starting")
        elif summary.startswith("正在读取本地 ASR 模型参数"):
            self._set_status("正在读取模型参数", summary, "starting")
        elif summary.startswith("ASR 模型参数已载入"):
            self._set_status("模型参数已载入", summary, "starting")
        elif summary.startswith("正在复用已加载语音模型"):
            self._set_status("正在复用语音模型", summary, "starting")
        elif summary.startswith("正在准备实时识别"):
            self._set_status("正在准备识别", summary, "starting")
        elif summary.startswith("模型加载完成，正在确认实时音频"):
            self._set_status("正在确认实时音频", summary, "starting")
        elif summary.startswith(("STAGE2 ", "[ASR]", "[ASR TIMING]", "[GESTURE_")):
            # Keep detector/ASR telemetry in the log without replacing the
            # user-facing status text at every diagnostic milestone.
            return
        elif summary.startswith("设备连接已中断"):
            self._set_status("设备连接异常", summary, "error")
        elif self._status_kind in {"running", "listening"}:
            self._status_detail = summary
            self.statusChanged.emit()

    @Slot(object)
    def _apply_runtime_connected(self, connection=None) -> None:
        if ((connection is not None and connection is not self._disconnect_event)
                or self._disconnect_event.is_set() or self._proximity_reconnect_cancelled):
            return
        self._connected = True
        self._runtime_had_connection = True
        self._proximity.useDevice(self._selector, self._device_name)
        self.connectedChanged.emit()
        self._set_status(
            "设备已连接",
            "蓝牙与设备服务验证通过，正在启动戒指手势",
            "starting",
        )
        self._proximity_reconnect_attempts = 0
        self._append_log("设备连接验证通过；本功能锁屏期间可自动恢复戒指手势连接")
        self._event_log("RUNTIME_CONNECTED", device_name=self._device_name)

    def _publish_battery_status(
        self,
        percentage: int | None,
        millivolts: int | None,
        charge_status: int | None,
    ) -> None:
        self._runtimeBatteryChanged.emit(
            int(percentage) if percentage is not None else -1,
            int(millivolts) if millivolts is not None else -1,
            int(charge_status) if charge_status is not None else -1,
        )

    @Slot(int, int, int)
    def _apply_runtime_battery(
        self,
        percentage: int,
        millivolts: int,
        charge_status: int,
    ) -> None:
        # Do not turn firmware sentinel/corrupt values such as 255 into a
        # convincing 100% reading.
        normalized_percentage = percentage if 0 <= percentage <= 100 else -1
        normalized_millivolts = (
            max(0, millivolts) if millivolts >= 0 else -1
        )
        normalized_charge_status = (
            charge_status if charge_status in {0, 1, 2} else -1
        )
        updated = (
            normalized_percentage,
            normalized_millivolts,
            normalized_charge_status,
        )
        current = (
            self._battery_percentage,
            self._battery_millivolts,
            self._battery_charge_status,
        )
        if updated == current and self._battery_query_complete:
            return
        self._battery_percentage = normalized_percentage
        self._battery_millivolts = normalized_millivolts
        self._battery_charge_status = normalized_charge_status
        self._battery_query_complete = True
        self.batteryChanged.emit()
        if percentage > 100:
            self._append_log(
                f"设备返回了无效电量值：{percentage}%"
                + (
                    f"（{normalized_millivolts} mV）"
                    if normalized_millivolts >= 0
                    else ""
                )
            )
            return
        if normalized_percentage >= 0:
            suffix = (
                "，充电中"
                if normalized_charge_status == 1
                else ("，已充满" if normalized_charge_status == 2 else "")
            )
            self._append_log(f"设备电量：{normalized_percentage}%{suffix}")

    def _reset_battery_state(self) -> None:
        if (
            self._battery_percentage,
            self._battery_millivolts,
            self._battery_charge_status,
        ) == (-1, -1, -1) and not self._battery_query_complete:
            return
        self._battery_percentage = -1
        self._battery_millivolts = -1
        self._battery_charge_status = -1
        self._battery_query_complete = False
        self.batteryChanged.emit()

    def _clear_undo_stack_for_device_boundary(self) -> None:
        """Retire text-operation undo state when a device session ends."""
        self._undo_queue_timer.stop()
        self._undo_queue.clear()
        depth = sum(len(stack) for stack in self._operation_stacks.values())
        had_action_state = bool(
            depth
            or self._native_undo_targets
            or self._pending_applied_mode_switches
        )
        if not had_action_state:
            return
        self._operation_stacks.clear()
        self._native_undo_targets.clear()
        self._active_operation_target_key = ""
        self._applied_target_foreground = True
        self._pending_applied_mode_switches.clear()
        self._mode_switch_application = None
        self._provisional_association_recommendations.clear()
        if self._interaction_state == "applied":
            self._set_interaction_state("idle")
        self.interactionChanged.emit()
        if depth:
            self._append_log(
                f"设备会话结束，已清空 {depth} 条跨应用撤销记录"
            )

    def _reset_transcript_for_device_boundary(self) -> None:
        """Clear the current transcript when the Ring session ends."""
        if self._inline_enabled():
            self._inline_input.reset()
        transcript_changed = bool(
            self._transcript_active or self._transcript_mode
        )
        association_changed = bool(
            self._association_recommendation is not None
            or self._association_queue
            or self._association_detail_visible
            or self._association_center_visible
        )
        self._transcript_active = False
        self._transcript_mode = ""
        self._association_queue.clear()
        self._association_recommendation = None
        self._association_detail_visible = False
        self._association_center_visible = False
        self._association_center_stage = "home"
        self._association_center_entries = []
        self._clear_association_center_selection(emit=False)
        if transcript_changed:
            self.transcriptChanged.emit()
        if association_changed:
            self.associationChanged.emit()

    def _stop_device_interaction(self) -> None:
        self._voice_practice.cancel()
        self._input_restore_pending.clear()
        self._touchpad.stop("设备连接已停止")
        if self._device_stop_handled:
            return
        self._device_stop_handled = True
        self._apply_asr_download(self._disconnect_event, None)
        if self._audio_settings_changes is not None:
            self._audio_settings_changes.close()
        self._audio_settings_timer.stop()
        self._proximity_gesture_healthy_at = 0.0
        was_connected = self._connected
        was_recognizing = self._recognition_enabled
        had_attempt = self._runtime_active or was_connected or self._runtime_had_connection
        self._disconnect_event.set()
        self._recognition_event.clear()
        self._cancel_utterance_event.set()
        self._connected = False
        self._voice_runtime_ready = False
        self._voice_retry_pending = False
        self.voiceAvailabilityChanged.emit()
        if self._ring_microphone_unavailable:
            if self._voice_runtime_error == self._ring_microphone_unavailable:
                self._voice_runtime_error = ""
                self.voiceAvailabilityChanged.emit()
            self._ring_microphone_unavailable = ""
            self.microphoneDevicesChanged.emit()
            self.audioSettingsChanged.emit()
        self._recognition_enabled = False
        self._interaction_recognition_suspended = False
        self._ptt_active = False
        self._utterance_active = False
        self._ignore_asr_updates_until_next_start = True
        self._speech_start_target = None
        self._session_input_modes.clear()
        self._stop_manual_association_watch()
        self._reset_battery_state()
        self._clear_undo_stack_for_device_boundary()
        self._cancel_pending_text_processing()
        self._reset_transcript_for_device_boundary()
        self._set_interaction_state("idle")
        if was_connected:
            self.connectedChanged.emit()
        if was_recognizing:
            self.recognitionEnabledChanged.emit()
            self.runningChanged.emit()

        if had_attempt and not self._disconnect_requested_by_user and not self._quitting:
            self._ring_disconnect_notice_message = ""
            self._ring_disconnect_notice_title = (
                "麦克风连接中断" if self._audio_input_failed else
                "Ring 已断开连接" if was_connected or self._runtime_had_connection
                else "Ring 连接中断"
            )
            self._ring_disconnect_notice_device = (
                "电脑麦克风（DJI）" if self._audio_input_failed else self._device_name or "Ring"
            )
            self._ring_disconnect_notice_visible = True
            self.ringDisconnectNoticeChanged.emit()
            self._event_log("RING_DISCONNECT_NOTICE", device_name=self._device_name)

    @Slot(object)
    def _apply_runtime_stopping(self, connection: object) -> None:
        if connection is not self._disconnect_event or not self._runtime_active:
            return
        self._stop_device_interaction()
        self._busy = True
        self.busyChanged.emit()
        self._set_status("正在取消连接" if self._connection_cancel_requested else "正在断开",
                         "正在释放设备资源", "stopping")

    @Slot(object)
    def _apply_runtime_disconnected(self, connection=None) -> None:
        if (connection is not None and connection is not self._disconnect_event) or not self._runtime_active:
            return
        self._voice_notes.set_sync_status("")
        was_recognizing = self._recognition_enabled
        self._stop_device_interaction()
        if self._connection_cancel_requested:
            self._set_status("正在取消连接", "设备资源已释放，正在结束本次连接任务", "stopping")
        elif self._runtime_had_connection:
            self._set_status(
                "设备已断开",
                "蓝牙和麦克风已经释放，正在结束后台模型初始化或识别任务",
                "stopping",
            )
            self._append_log("物理设备已断开；后台任务正在安全结束")
        else:
            self._set_status(
                "连接未完成",
                "设备已自动断开，正在清理本次连接任务",
                "stopping",
            )
            self._append_log("设备连接未完成，已自动断开并开始清理")
        self._event_log(
            "RUNTIME_DISCONNECTED",
            had_connection=self._runtime_had_connection,
            was_recognizing=was_recognizing,
            quitting=self._quitting,
            user_requested=self._disconnect_requested_by_user,
        )

    @Slot(object, object)
    def _apply_ring_microphone_availability(self, source, connection) -> None:
        if connection is not self._disconnect_event or connection.is_set():
            return
        reason = getattr(source, "microphone_unavailable_reason", "")
        if reason != self._ring_microphone_unavailable:
            self._ring_microphone_unavailable = reason
            self.microphoneDevicesChanged.emit()
            self.audioSettingsChanged.emit()

    def _show_voice_unavailable(self) -> None:
        if self._voice_runtime_error == self._ring_microphone_unavailable:
            self._set_status("语音未启用", self._voice_runtime_error, "paused")
        else:
            detail = self._voice_runtime_error.rstrip("。")
            self._set_status("语音暂不可用", f"{detail}。调整语音设置后可再次开启。Ring 保持连接。", "error")

    @Slot(object, str)
    def _apply_runtime_voice_availability(self, connection, error: str) -> None:
        if (connection is not self._disconnect_event or connection.is_set()
                or not self._runtime_active or self._quitting):
            return
        retrying = self._voice_retry_pending
        self._voice_retry_pending = False
        self._voice_runtime_error = str(error).strip()
        self._voice_runtime_ready = not self._voice_runtime_error
        if retrying and self._voice_runtime_ready:
            self._settings.setValue("asr/configuredBackend", self._asr_backend)
            self._settings.sync()
        self.voiceAvailabilityChanged.emit()
        if self._voice_runtime_error:
            self.pauseRecognition(remember=False)
            self._recognition_event.clear()
            if not self._busy:
                self._show_voice_unavailable()
        elif retrying:
            self.startRecognition(remember=False)

    @Property(bool, notify=voiceAvailabilityChanged)
    def voiceRuntimeReady(self):
        return self._voice_runtime_ready

    @Slot(object, object)
    def _apply_asr_download(self, connection, progress):
        if connection is not self._disconnect_event or (progress is not None and connection.is_set()):
            return
        value = {} if progress is None else dict(received=progress[0], total=progress[1])
        if value != self._asr_download:
            self._asr_download = value
            self.asrDownloadChanged.emit()

    @Property("QVariantMap", notify=asrDownloadChanged)
    def asrDownload(self):
        return self._asr_download

    @Property(str, notify=voiceAvailabilityChanged)
    def voiceRuntimeError(self):
        return self._voice_runtime_error

    @Property(bool, notify=voiceAvailabilityChanged)
    def voiceRetryPending(self):
        return self._voice_retry_pending

    @Slot(object)
    def _apply_runtime_started(self, connection=None) -> None:
        if ((connection is not None and connection is not self._disconnect_event)
                or self._disconnect_event.is_set() or self._quitting
                or self._proximity_reconnect_cancelled
                or self._input_restore_connection is self._disconnect_event):
            return
        if not self._connected:
            self._connected = True
            self.connectedChanged.emit()
        self._busy = False
        self.busyChanged.emit()
        self._set_status("准备就绪", "设备已连接，点击“开启语音识别”开始", "paused")
        self._append_log("戒指手势已就绪")
        self._event_log("RUNTIME_READY", device_name=self._device_name)
        self._input_restore_connection = self._disconnect_event
        if sys.platform == "win32":
            # A temporary stop/mode switch belongs to the previous connection.
            # The independent startup choice controls the new Windows session.
            self._settings.setValue("touchpad/enabled", self._touchpad.autoStartOnConnect)
        self._input_restore_pending = {"input/voiceEnabled", "touchpad/enabled"}
        self._event_log("INPUT_PREFERENCES_RESTORE",
                        voice_enabled=self._bool_setting("input/voiceEnabled", False),
                        touchpad_enabled=self._bool_setting("touchpad/enabled", True))
        self._restore_input_preferences()
        if self._voice_runtime_error:
            self._show_voice_unavailable()

    @Slot(str, bool, str, int)
    def _apply_runtime_update(
        self,
        text: str,
        is_final: bool,
        error: str,
        session_id: int = 0,
    ) -> None:
        if self._disconnect_event.is_set() or self._status_kind == "stopping":
            return
        if int(session_id) in self._cancelled_asr_session_ids:
            return
        if self._ignore_asr_updates_until_next_start:
            if session_id:
                self._cancelled_asr_session_ids.add(int(session_id))
            return
        if self._inline_enabled() and self._desktop_output:
            if (session_id and self._latest_asr_session_id
                    and int(session_id) != self._latest_asr_session_id):
                return
            if session_id:
                self._latest_asr_session_id = int(session_id)
            self._transcript_primary_text = str(text)
            self._transcript_active = False
            if error:
                self._interrupt_inline_audio(str(error))
            if (is_final and not error and str(text).strip()
                    and self._inline_input.session_automatic):
                self._submit_automatic_voice(str(text), int(session_id), self._inline_input.target_reference(), inline=True)
                self._utterance_active = False
                self._suspend_recognition_for_interaction()
                return
            accepted = self._inline_input.update(str(text), is_final, int(session_id), str(error or ""))
            if accepted and is_final and not error:
                self._utterance_active = False
                self._suspend_recognition_for_interaction()
            if is_final or error:
                self._session_input_modes.pop(int(session_id), None)
                self._session_routing_modes.pop(int(session_id), None)
                self._session_targets.pop(int(session_id), None)
            self.transcriptChanged.emit()
            return
        if session_id:
            self._latest_asr_session_id = int(session_id)
        if is_final:
            self._utterance_active = False
            self._suspend_recognition_for_interaction()
        if error:
            if not is_final and self._utterance_active:
                # Without an automatic endpoint, a failed live ASR stream
                # would otherwise remain active forever and swallow new speech.
                # Retire it immediately; the audio thread resets on its next block.
                self._cancel_utterance_event.set()
                self._ignore_asr_updates_until_next_start = True
                self._utterance_active = False
                if session_id:
                    self._cancelled_asr_session_ids.add(int(session_id))
            if session_id:
                self._session_input_modes.pop(int(session_id), None)
                self._session_routing_modes.pop(int(session_id), None)
                self._session_targets.pop(int(session_id), None)
            self._transcript_text = "语音识别失败"
            self._transcript_mode = ""
            self._transcript_final = True
            self._transcript_active = True
            self._set_interaction_state("error")
            self.transcriptChanged.emit()
            elapsed_ms = self._session_elapsed_ms(int(session_id))
            elapsed_detail = (
                f"；会话耗时 {elapsed_ms / 1000:.3f}s"
                if elapsed_ms is not None
                else ""
            )
            self._pipeline_log(
                f"ASR 错误{elapsed_detail}：{error}",
                session_id=int(session_id),
            )
            if session_id:
                try:
                    self._modification_dataset.record_asr_label(
                        int(session_id), label="negative", source="asr_error"
                    )
                except BaseException as exc:
                    self._append_log(f"ASR 错误标签保存失败：{exc}")
            self._resume_recognition_after_interaction()
            return
        text = text.strip()
        if not text:
            if is_final:
                elapsed_ms = self._session_elapsed_ms(int(session_id))
                elapsed_detail = (
                    f"（会话耗时 {elapsed_ms / 1000:.3f}s）"
                    if elapsed_ms is not None
                    else ""
                )
                self._pipeline_log(
                    f"本段语音已结束，但没有识别出文字{elapsed_detail}",
                    session_id=int(session_id),
                )
                failed_mode = self._session_input_modes.get(
                    int(session_id), self._input_mode
                )
                failed_target = self._session_targets.get(
                    int(session_id), self._speech_start_target
                )
                try:
                    self._modification_dataset.record_asr_label(
                        int(session_id), label="negative", source="empty_final"
                    )
                except BaseException as exc:
                    self._append_log(f"ASR 空结果标签保存失败：{exc}")
                try:
                    self._modification_dataset.record_application(
                        action="no_result",
                        session_id=int(session_id),
                        mode=failed_mode,
                        application=(
                            failed_target.process_name or failed_target.window_title
                            if failed_target is not None
                            else ""
                        ),
                        target_key=self._association_target_key(failed_target),
                    )
                except BaseException as exc:
                    self._append_log(f"ASR 空结果状态保存失败：{exc}")
                failed_member = self._record_association_failure(
                    session_id=int(session_id),
                    target=failed_target,
                    mode=failed_mode,
                    status="未识别",
                )
                self._start_manual_association_watch(
                    failed_target, failed_member
                )
                if session_id:
                    self._session_input_modes.pop(int(session_id), None)
                    self._session_routing_modes.pop(int(session_id), None)
                    self._session_targets.pop(int(session_id), None)
                self._speech_start_target = None
                self._transcript_text = "未识别到语音"
                self._transcript_mode = ""
                self._transcript_final = True
                self._transcript_active = True
                # This utterance did not apply anything, so resurfacing an
                # older undo action would misleadingly associate it with the
                # empty result. Keep the operation available in its stack, but
                # leave its presentation hidden until a later real operation.
                self._set_interaction_state("no_result")
                self.transcriptChanged.emit()
                self.interactionChanged.emit()
                if self._recognition_enabled:
                    self._set_status(
                        "自动监听中", "未识别到文字，等待下一段语音", "running"
                    )
                self._resume_recognition_after_interaction()
            return
        self._transcript_primary_text = text
        if not is_final:
            self._transcript_mode = ""
            self._transcript_text = f"正在收听语音 · {self.endGestureHint} 结束"
            self._transcript_final = False
            self._transcript_active = True
            self._set_interaction_state("listening")
            self.transcriptChanged.emit()
            if self._recognition_enabled:
                self._set_status("正在识别", "正在接收语音", "listening")
            return
        normalized_session_id = int(session_id)
        if normalized_session_id:
            mode = self._session_input_modes.setdefault(
                normalized_session_id, self._input_mode
            )
            routing_mode = self._session_routing_modes.setdefault(
                normalized_session_id, self._input_routing_mode
            )
            if normalized_session_id not in self._session_targets:
                self._session_targets[normalized_session_id] = (
                    self._speech_start_target
                    if self._speech_start_target is not None
                    else self._capture_desktop_reference()
                )
        else:
            mode = self._input_mode
            routing_mode = self._input_routing_mode
        self._transcript_mode = (
            mode if routing_mode != INPUT_ROUTING_AUTO else ""
        )
        if routing_mode == INPUT_ROUTING_AUTO:
            self._transcript_text = "正在判断听写或指令"
        elif mode == INPUT_MODE_EDIT or self._llm_enabled:
            self._transcript_text = self._processing_status_text(mode, text)
        else:
            self._transcript_text = "正在输入文字"
        self._transcript_final = is_final
        self._transcript_active = True
        self._set_interaction_state("listening" if not is_final else "processing")
        self.transcriptChanged.emit()
        if is_final:
            if normalized_session_id:
                self._session_input_modes.pop(normalized_session_id, None)
                self._session_routing_modes.pop(normalized_session_id, None)
                target = self._session_targets.pop(normalized_session_id, None)
            else:
                target = self._capture_desktop_reference()
            elapsed_ms = self._session_elapsed_ms(normalized_session_id)
            elapsed_detail = (
                f"；会话耗时 {elapsed_ms / 1000:.3f}s"
                if elapsed_ms is not None
                else ""
            )
            self._pipeline_log(
                f"ASR 识别完成（{len(text)} 个字符{elapsed_detail}）：{text}",
                session_id=normalized_session_id,
            )
            self._submit_voice_text(routing_mode, text, normalized_session_id, mode, target)


    def _submit_input_mode_routing(
        self,
        text: str,
        session_id: int,
        *,
        fallback_mode: str,
        target: DesktopTargetRef | None,
    ) -> None:
        self._submit_automatic_voice(text, session_id, target)

    @Slot(object)
    def _apply_input_mode_routed(self, result: object) -> None:
        if not isinstance(result, InputModeRoutingResult):
            return
        if self._apply_automatic_voice_route(result):
            return
        if result.request_id not in self._pending_mode_routes:
            return
        self._pending_mode_routes.remove(result.request_id)
        context = self._pending_mode_route_contexts.pop(
            result.request_id, _PendingModeRoute()
        )
        if self._disconnect_event.is_set() or self._quitting or self._status_kind == "stopping":
            return
        try:
            self._modification_dataset.record_routing_result(result)
        except BaseException as exc:
            self._append_log(f"输入类型路由结果保存失败：{exc}")
        label = "编辑指令" if result.mode == INPUT_MODE_EDIT else "听写"
        self._transcript_mode = result.mode
        self.transcriptChanged.emit()
        if result.model_output:
            self._pipeline_log(
                f"自动路由模型原始返回：{result.model_output}",
                session_id=result.session_id,
                route_id=result.request_id,
            )
        if result.error:
            self._pipeline_log(
                f"自动路由判断失败（{result.latency_s:.3f}s）：{result.error}；"
                f"回退为当前手动模式“{label}”",
                session_id=result.session_id,
                route_id=result.request_id,
            )
        else:
            self._pipeline_log(
                f"自动路由判断完成：{label}（耗时 {result.latency_s:.3f}s）",
                session_id=result.session_id,
                route_id=result.request_id,
            )
        self._start_auto_candidates(result, context.target)



    def _reject_edit_request(self, message: str) -> None:
        self._transcript_text = message
        self._transcript_final = True
        self._transcript_active = True
        self._set_interaction_state("error")
        self.transcriptChanged.emit()
        self._append_log(f"修改未执行：{message}")
        self._record_history("修改 · 未执行", detail=message)
        if self._recognition_enabled:
            self._set_status("自动监听中", message, "running")
        self._resume_recognition_after_interaction()

    def _submit_text_processing(
        self,
        text: str,
        session_id: int,
        mode: str,
        *,
        target_text: str = "",
        target: DesktopTargetRef | None = None,
        snapshot: DesktopTextSnapshot | None = None,
        auto_route_id: int = 0,
        update_interaction: bool = True,
        task_type: str = "",
        screen_context=None,
        saved_context=None,
        edit_plan=None,
        force_llm: bool = False,
        routing_mode: str = INPUT_ROUTING_MANUAL,
        settings=None,
        reexecuted: bool = False,
        routed_edit_variant: str | None = None,
        edit_hotwords: tuple[str, ...] | None = None,
    ) -> TextProcessingRequest | None:
        normalized_mode = TEXT_MODE_POLISH if mode == TEXT_MODE_POLISH else normalize_input_mode(mode)
        if normalized_mode not in {INPUT_MODE_EDIT, TEXT_MODE_POLISH} and not self._llm_enabled and not force_llm:
            self._append_log("输入模式已跳过文本大模型，直接采用 ASR 最终结果")
            immediate_result = TextProcessingResult(
                    request_id=0,
                    session_id=int(session_id),
                    mode=normalized_mode,
                    raw_text=text,
                    final_text=text,
                    latency_s=0.0,
                    used_llm=False,
                    routing_mode=routing_mode,
                )
            if auto_route_id:
                self._accept_auto_candidate(auto_route_id, immediate_result, target)
            else:
                self._commit_input_text(immediate_result, target)
            return
        self._text_request_id += 1
        request_id = self._text_request_id
        variant = selectable_routed_edit_variant(routed_edit_variant or self._routed_edit_variant)
        if (edit_hotwords is None and normalized_mode == INPUT_MODE_EDIT
                and routing_mode == INPUT_ROUTING_ROUTED_EDIT and variant == ROUTED_EDIT_HYBRID):
            edit_hotwords = self._hotwords.store.enabled_words()
        polish_candidates, polish_glossary = (self._hotwords.store.manual_polish_hints(text)
                                             if normalized_mode == TEXT_MODE_POLISH else ((), ()))
        request = TextProcessingRequest(
            request_id=request_id,
            session_id=int(session_id),
            mode=normalized_mode,
            raw_text=text,
            settings=settings if settings is not None else (
                replace(self._voice_llm_settings(normalized_mode), enabled=True) if force_llm else self._voice_llm_settings(normalized_mode)),
            target_text=target_text,
            task_type=task_type,
            screen_context=screen_context,
            saved_context=saved_context,
            edit_plan=edit_plan,
            routing_mode=routing_mode,
            reexecuted=reexecuted,
            routed_edit_variant=variant,
            edit_hotwords=edit_hotwords or (),
            polish_candidates=polish_candidates,
            polish_glossary=polish_glossary,
        )
        was_processing = bool(self._pending_text_requests)
        self._pending_text_requests.add(request_id)
        self._pending_interactions[request_id] = _PendingInteraction(
            target=target,
            snapshot=snapshot,
            auto_route_id=int(auto_route_id),
            session_id=int(session_id),
        )
        try:
            self._modification_dataset.record_text_request(request)
        except BaseException as exc:
            self._append_log(f"统一交互 LLM 输入保存失败：{exc}")
        if auto_route_id and self._active_auto_interaction is not None:
            self._active_auto_interaction.request_ids[normalized_mode] = request_id
        if not was_processing:
            self.textProcessingChanged.emit()
        self.llmTextProcessingChanged.emit()
        label = "润色" if normalized_mode == TEXT_MODE_POLISH else "修改" if normalized_mode == INPUT_MODE_EDIT else "输入"
        if update_interaction:
            self._transcript_text = self._processing_status_text(
                normalized_mode, text
            )
            self._transcript_final = False
            self._transcript_active = True
            self._set_interaction_state("processing")
            self.transcriptChanged.emit()
        self._pipeline_log(
            f"LLM {label}处理已提交：{text}（模型："
            f"{request.settings.provider}/{request.settings.model}）",
            session_id=request.session_id,
            request_id=request.request_id,
            mode=normalized_mode,
        )
        if self._recognition_enabled and update_interaction:
            self._set_status("正在处理文本", f"大模型正在处理{label}内容", "starting")
        self._text_processing_worker.submit(request)
        return request

    @Slot(object)
    def _apply_text_processed(self, result: object) -> None:
        if not isinstance(result, TextProcessingResult):
            return
        if self._apply_automatic_dictation(result):
            return
        if result.request_id in self._inline_requests:
            if self._quitting or self._disconnect_event.is_set():
                self._cancel_inline_requests("主程序已退出或设备已断开")
                self._record_interrupted_inline_edits("主程序已退出或设备已断开")
                return
            key = self._inline_requests.pop(result.request_id)
            replay = self._inline_edit_requests.pop(result.request_id, None)
            self._pending_text_requests.discard(result.request_id)
            self._pending_interactions.pop(result.request_id, None)
            self.textProcessingChanged.emit()
            self.llmTextProcessingChanged.emit()
            if not self._quitting and not self._disconnect_event.is_set():
                try:
                    self._modification_dataset.record_llm_result(result.request_id, result)
                    self._refresh_voice_history_entries()
                except BaseException as exc:
                    self._append_log(f"输入法编辑结果保存失败：{exc}")
                if result.mode == TEXT_MODE_POLISH:
                    self._inline_input.apply_polish(key, result.final_text, result.error or "")
                else:
                    if (replay and replay[0] is not None and not result.error
                            and self._inline_input.accepts_edit_result(key)):
                        from .voice.edit_replay import frozen_edit_request
                        saved = frozen_edit_request(replay[0], result)
                        if saved is not None:
                            self._inline_input._edit_replays[replay[1]] = saved
                    self._hotwords.expect_result(key, result.final_text, result.error or "")
                    self._inline_input.apply_edit(key, result.final_text, result.error or "")
            return
        if result.request_id not in self._pending_text_requests:
            return
        self._pending_text_requests.remove(result.request_id)
        context = self._pending_interactions.pop(
            result.request_id, _PendingInteraction()
        )
        self.llmTextProcessingChanged.emit()
        if not self._pending_text_requests:
            self.textProcessingChanged.emit()
        if self._disconnect_event.is_set() or self._quitting or self._status_kind == "stopping":
            return
        try:
            self._modification_dataset.record_llm_result(
                result.request_id, result
            )
        except BaseException as exc:
            self._append_log(f"统一交互 LLM 结果保存失败：{exc}")
        else:
            self._refresh_voice_history_entries()
        label = "修改" if result.mode == INPUT_MODE_EDIT else "输入"
        parsed_edit_response: object = None
        if result.routing_mode == INPUT_ROUTING_ROUTED_EDIT and not result.error:
            parsed_edit_response = {"modified_text": result.final_text}
        if result.model_output:
            model_output = result.model_output.strip()
            if result.mode == INPUT_MODE_EDIT:
                try:
                    parsed_output = json.loads(model_output)
                    if isinstance(parsed_output, dict):
                        parsed_edit_response = parsed_output
                    model_output = json.dumps(
                        parsed_output,
                        ensure_ascii=False,
                        indent=2,
                    )
                except (TypeError, json.JSONDecodeError):
                    pass
            self._pipeline_log(
                f"LLM {label}原始返回：\n{model_output}",
                session_id=result.session_id,
                request_id=result.request_id,
                mode=result.mode,
            )
        if result.error:
            self._pipeline_log(
                f"LLM {label}处理失败：{result.error}",
                session_id=result.session_id,
                request_id=result.request_id,
                mode=result.mode,
            )
            # Auto routing deliberately computes both candidates before the
            # classifier finishes.  Cache failures just like successes; an
            # unselected edit failure must never open a review (or expose the
            # correction control) before classification has completed.
            if result.mode == INPUT_MODE_EDIT and not context.auto_route_id:
                if context.snapshot is None:
                    try:
                        self._modification_dataset.abandon_request(
                            result.request_id, "修改目标快照已经失效"
                        )
                    except BaseException:
                        pass
                    self._reject_edit_request("修改目标快照已经失效")
                    return
                self._begin_failed_edit_review(result, context.snapshot)
                return
        else:
            if result.mode == INPUT_MODE_EDIT:
                unchanged = result.final_text == result.target_text
                outcome = (
                    "目标保持不变"
                    if unchanged
                    else f"已生成候选（{len(result.final_text)} 个字符）"
                )
                self._pipeline_log(
                    f"LLM 修改处理完成（{result.latency_s:.2f}s）：{outcome}",
                    session_id=result.session_id,
                    request_id=result.request_id,
                    mode=result.mode,
                )
            else:
                self._pipeline_log(
                    f"LLM 输入处理完成（{result.latency_s:.2f}s）："
                    f"{result.final_text}",
                    session_id=result.session_id,
                    request_id=result.request_id,
                    mode=result.mode,
                )
        if context.auto_route_id:
            self._accept_auto_candidate(
                context.auto_route_id, result, context.target
            )
            return
        if result.mode == INPUT_MODE_EDIT:
            if context.snapshot is None:
                try:
                    self._modification_dataset.abandon_request(
                        result.request_id, "修改目标快照已经失效"
                    )
                except BaseException:
                    pass
                self._reject_edit_request("修改目标快照已经失效")
                return
            if result.final_text == result.target_text:
                self._begin_failed_edit_review(
                    replace(
                        result,
                        error="大模型未找到可可靠执行的修改",
                    ),
                    context.snapshot,
                )
                return
            self._begin_edit_review(
                result,
                context.snapshot,
                allow_empty=_is_explicit_emptying_edit_response(
                    parsed_edit_response,
                    result.target_text,
                ),
            )
            return
        self._commit_input_text(result, context.target)



    @Slot()
    def _commit_pending_dictation(self) -> None:
        pending = self._pending_dictation_result
        if pending is None:
            return
        self._pending_dictation_result = None
        self.llmTextProcessingChanged.emit()
        result, target = pending
        self._commit_input_text(result, target)

    @Slot()
    def switchCurrentInputMode(self) -> None:
        if self._current_voice_routing_mode() == INPUT_ROUTING_AUTO:
            return
        if self._inline_enabled():
            self._inline_input.convert()
            return
        if self._current_voice_routing_mode() == INPUT_ROUTING_ROUTED_EDIT:
            self._finish_routed_edit_utterance()
            return
        """Switch a processing or applied utterance to its other interpretation."""
        processing = self._active_auto_interaction
        operation_for_log = self._latest_operation()
        self._event_log(
            "MODE_SWITCH_REQUEST",
            session=(
                processing.session_id
                if processing is not None
                else (
                    operation_for_log.session_id
                    if operation_for_log is not None
                    else self._latest_asr_session_id
                )
            ),
            interaction_state=self._interaction_state,
            processing=processing is not None,
            applied_mode=(
                operation_for_log.mode if operation_for_log is not None else ""
            ),
            target_key=self._active_operation_target_key,
            target_undo_depth=len(self._active_operation_stack()),
            total_undo_depth=sum(
                len(stack) for stack in self._operation_stacks.values()
            ),
            pending=bool(
                self._pending_applied_mode_switches.get(
                    self._active_operation_target_key
                )
            ),
        )
        if (
            processing is not None
            and processing.classified
            and processing.selected_mode == INPUT_MODE_EDIT
        ):
            result = processing.results.get(INPUT_MODE_DICTATION)
            if result is None or result.error:
                self._event_log(
                    "MODE_SWITCH_RESULT",
                    status="unavailable",
                    session=processing.session_id,
                    from_mode=INPUT_MODE_EDIT,
                    to_mode=INPUT_MODE_DICTATION,
                    reason=(
                        result.error
                        if result is not None
                        else "candidate_pending"
                    ),
                )
                return
            was_model_routed = processing.routed_by_model
            # A failed edit has already reopened recognition. Choosing its
            # dictation fallback starts another write, which must finish
            # before normal recognition resumes again.
            self._suspend_recognition_for_interaction()
            processing.selected_mode = INPUT_MODE_DICTATION
            self._pending_dictation_result = None
            self._dictation_commit_timer.stop()
            self._stop_manual_association_watch()
            self.interactionChanged.emit()
            applied = self._commit_input_text(
                result,
                processing.target,
            )
            if not applied:
                self._event_log(
                    "MODE_SWITCH_RESULT",
                    status="failed",
                    session=processing.session_id,
                    from_mode=INPUT_MODE_EDIT,
                    to_mode=INPUT_MODE_DICTATION,
                    reason="dictation_not_applied",
                )
                return
            self._finalize_mode_switch_history(
                session_id=processing.session_id,
                previous_mode=INPUT_MODE_EDIT,
                corrected_mode=INPUT_MODE_DICTATION,
                record_correction=was_model_routed,
            )
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="applied",
                session=processing.session_id,
                from_mode=INPUT_MODE_EDIT,
                to_mode=INPUT_MODE_DICTATION,
            )
            self._append_log("用户已指明“刚刚是输入内容”，改为听写输入")
            return

        operation = self._latest_operation()
        if operation is None or operation.auto_context is None:
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="unavailable",
                reason="no_convertible_result",
            )
            self._append_log("收到类型转换操作，但当前没有可转换的语音结果")
            return
        if not self._operation_can_switch_mode(operation):
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="unavailable",
                session=operation.session_id,
                reason="unsafe_result",
            )
            self._append_log("收到类型转换操作，但当前结果无法安全转换")
            return
        self._append_log(
            "收到类型转换操作："
            + ("听写改为指令" if operation.mode == INPUT_MODE_DICTATION else "指令改为听写")
        )
        if not self._operation_target_is_focused(operation):
            operation.mode_switch_error = "无法确认仍是原文本框"
            operation.summary = "无法转换：请把光标放回原文本框后重试"
            self._append_log("类型转换未执行：无法确认当前焦点仍是原文本框")
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                reason="target_not_focused",
            )
            self._activate_operation_target(self._active_operation_target_key)
            return
        target_key = self._active_operation_target_key
        if target_key in self._pending_applied_mode_switches:
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="pending",
                session=operation.session_id,
                reason="already_processing",
            )
            self._activate_operation_target(target_key)
            return
        operation.mode_switch_error = ""
        interaction = operation.auto_context
        alternate_mode = (
            INPUT_MODE_DICTATION
            if operation.mode == INPUT_MODE_EDIT
            else INPUT_MODE_EDIT
        )
        if alternate_mode in interaction.candidate_errors:
            operation.mode_switch_error = str(
                interaction.candidate_errors[alternate_mode]
            )
            operation.summary = (
                "另一种处理方式不可用："
                + self._short_text(
                    interaction.candidate_errors[alternate_mode], limit=34
                )
            )
            self._activate_operation_target(target_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason=interaction.candidate_errors[alternate_mode],
            )
            return
        result = interaction.results.get(alternate_mode)
        if result is None:
            self._pending_applied_mode_switches[target_key] = (
                interaction.route_id,
                alternate_mode,
            )
            operation.summary = (
                "正在准备指令结果…"
                if alternate_mode == INPUT_MODE_EDIT
                else "正在准备输入结果…"
            )
            self._activate_operation_target(target_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="pending",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason="candidate_pending",
            )
            return
        if result.error:
            if alternate_mode == INPUT_MODE_EDIT:
                self._event_log(
                    "MODE_SWITCH_RESULT",
                    status="retrying",
                    session=operation.session_id,
                    from_mode=operation.mode,
                    to_mode=alternate_mode,
                    reason=result.error,
                )
                self._retry_explicit_edit_conversion(
                    operation,
                    target_key=target_key,
                )
                return
            reason = self._short_text(str(result.error), limit=34)
            operation.summary = f"另一种处理方式不可用：{reason}"
            self._activate_operation_target(target_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason=result.error,
            )
            return
        if alternate_mode == INPUT_MODE_EDIT and (
            interaction.snapshot is None
            or result.final_text == result.target_text
            or not str(result.final_text or "").strip()
        ):
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="retrying",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason="invalid_edit_candidate",
            )
            self._retry_explicit_edit_conversion(
                operation,
                target_key=target_key,
            )
            return
        if (
            alternate_mode == INPUT_MODE_DICTATION
            and not str(result.final_text or result.raw_text or "").strip()
        ):
            operation.summary = "没有可应用的输入结果"
            self._activate_operation_target(target_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason="empty_dictation_candidate",
            )
            return
        self._pending_applied_mode_switches[target_key] = (
            interaction.route_id,
            alternate_mode,
        )
        operation.summary = (
            "正在按指令重新处理…"
            if alternate_mode == INPUT_MODE_EDIT
            else "正在改为输入内容…"
        )
        self.interactionChanged.emit()
        self._event_log(
            "MODE_SWITCH_RESULT",
            status="applying",
            session=operation.session_id,
            from_mode=operation.mode,
            to_mode=alternate_mode,
        )
        self._schedule_alternate_result(
            alternate_mode,
            target_key=self._active_operation_target_key,
            route_id=interaction.route_id,
        )

    def _retry_explicit_edit_conversion(
        self,
        operation: _AppliedInteraction,
        *,
        target_key: str,
    ) -> None:
        """Retry a speculative edit failure after an explicit conversion."""

        interaction = operation.auto_context
        if interaction is None:
            return
        snapshot = interaction.snapshot or operation.original_snapshot
        if snapshot is None:
            operation.summary = "无法转换：缺少编辑前文本快照"
            self._activate_operation_target(target_key)
            return

        # The failed candidate was speculative.  Once the user explicitly says
        # the utterance was an instruction, submit a fresh edit request instead
        # of treating that cached failure as the final outcome.
        interaction.snapshot = snapshot
        interaction.results.pop(INPUT_MODE_EDIT, None)
        interaction.candidate_errors.pop(INPUT_MODE_EDIT, None)
        operation.mode_switch_error = ""
        self._pending_applied_mode_switches[target_key] = (
            interaction.route_id,
            INPUT_MODE_EDIT,
        )
        operation.summary = "正在重新处理指令…"
        self._activate_operation_target(target_key)
        self._append_log("用户已指明“刚刚是指令”，重新提交编辑处理")
        self._submit_text_processing(
            interaction.raw_text,
            interaction.session_id,
            INPUT_MODE_EDIT,
            target_text=snapshot.text,
            target=operation.target,
            snapshot=snapshot,
            auto_route_id=interaction.route_id,
            update_interaction=False,
        )

    def _activate_operation_target(self, target_key: str) -> None:
        """Select the operation's target without changing its undo stack."""

        stack = self._operation_stacks.get(target_key, [])
        if not stack:
            return
        self._active_operation_target_key = target_key
        self._applied_target_foreground = True
        self.interactionChanged.emit()

    def _schedule_alternate_result(
        self,
        alternate_mode: str,
        *,
        target_key: str,
        route_id: int | None = None,
    ) -> None:
        """Render pending feedback before a potentially blocking desktop edit."""

        stack = self._operation_stacks.get(target_key, [])
        operation = stack[-1] if stack else None
        if operation is None or operation.auto_context is None:
            self._pending_applied_mode_switches.pop(target_key, None)
            self.interactionChanged.emit()
            return
        expected_route_id = int(
            operation.auto_context.route_id
            if route_id is None
            else route_id
        )
        expected = (expected_route_id, alternate_mode)
        if operation.auto_context.route_id != expected_route_id:
            if self._pending_applied_mode_switches.get(target_key) == expected:
                self._pending_applied_mode_switches.pop(target_key, None)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="cancelled",
                session=operation.session_id,
                to_mode=alternate_mode,
                reason="superseded_by_newer_operation",
                expected_route=expected_route_id,
                current_route=operation.auto_context.route_id,
            )
            self.interactionChanged.emit()
            return
        self._pending_applied_mode_switches[target_key] = expected
        operation.summary = (
            "正在按指令重新处理…"
            if alternate_mode == INPUT_MODE_EDIT
            else "正在改为输入内容…"
        )
        operation.mode_switch_error = ""
        # A late alternate result stays bound to its original field. Do not
        # pull the visible action window away from a newer active field.
        if target_key == self._active_operation_target_key:
            self._activate_operation_target(target_key)
        else:
            self.interactionChanged.emit()

        def apply_after_feedback() -> None:
            if self._pending_applied_mode_switches.get(target_key) != expected:
                return
            try:
                self._apply_alternate_result(
                    alternate_mode,
                    target_key=target_key,
                    route_id=expected_route_id,
                )
            finally:
                for key, pending in tuple(
                    self._pending_applied_mode_switches.items()
                ):
                    if pending == expected:
                        self._pending_applied_mode_switches.pop(key, None)
                self.interactionChanged.emit()

        QTimer.singleShot(40, apply_after_feedback)

    def _apply_alternate_result(
        self,
        alternate_mode: str,
        *,
        target_key: str = "",
        route_id: int | None = None,
    ) -> None:
        selected_key = target_key or self._active_operation_target_key
        stack = self._operation_stacks.get(selected_key, [])
        operation = stack[-1] if stack else None
        if operation is None or operation.auto_context is None:
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                to_mode=alternate_mode,
                reason="operation_expired_before_apply",
            )
            return
        if (
            route_id is not None
            and operation.auto_context.route_id != int(route_id)
        ):
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="cancelled",
                session=operation.session_id,
                to_mode=alternate_mode,
                reason="superseded_before_apply",
                expected_route=int(route_id),
                current_route=operation.auto_context.route_id,
            )
            return
        if not self._operation_target_is_focused(operation):
            operation.mode_switch_error = "无法确认仍是原文本框"
            operation.summary = "无法转换：请把光标放回原文本框后重试"
            if selected_key == self._active_operation_target_key:
                self._activate_operation_target(selected_key)
            else:
                # A late result for an older field must not change the
                # currently active operation target.
                self.interactionChanged.emit()
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason="target_not_focused_before_apply",
            )
            return
        self._active_operation_target_key = selected_key
        interaction = operation.auto_context
        result = interaction.results.get(alternate_mode)
        if result is None or result.error:
            operation.mode_switch_error = (
                str(result.error).strip()
                if result is not None and result.error
                else "另一种处理方式不可用"
            )
            operation.summary = "另一种处理方式不可用"
            self._activate_operation_target(selected_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason=operation.mode_switch_error,
            )
            return
        if alternate_mode == INPUT_MODE_EDIT:
            if (
                interaction.snapshot is None
                or result.final_text == result.target_text
                or not str(result.final_text or "").strip()
            ):
                operation.mode_switch_error = "没有可应用的编辑结果"
                operation.summary = "没有可应用的编辑结果"
                self._activate_operation_target(selected_key)
                self._event_log(
                    "MODE_SWITCH_RESULT",
                    status="failed",
                    session=operation.session_id,
                    from_mode=operation.mode,
                    to_mode=alternate_mode,
                    reason="invalid_edit_candidate",
                )
                return
        elif not str(result.final_text or result.raw_text or "").strip():
            operation.mode_switch_error = "没有可应用的听写结果"
            operation.summary = "没有可应用的听写结果"
            self._activate_operation_target(selected_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=operation.mode,
                to_mode=alternate_mode,
                reason="empty_dictation_candidate",
            )
            return

        previous_mode = operation.mode
        if self._mode_switch_application is not None:
            operation.mode_switch_error = "另一项类型转换仍在应用"
            operation.summary = "正在完成上一次类型转换"
            self._activate_operation_target(selected_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="pending",
                session=operation.session_id,
                from_mode=previous_mode,
                to_mode=alternate_mode,
                reason="application_in_progress",
            )
            return
        previous_applied_state: str | None = None
        try:
            previous_applied_state = self._read_target_text_for_undo(
                (
                    operation.original_snapshot.target
                    if operation.original_snapshot is not None
                    else operation.target
                ),
                allow_focused_fallback=True,
                allow_empty=True,
            )
        except BaseException as exc:
            self._append_log(f"切换前完整文本回读不可用：{exc}")
        try:
            self._undo_applied_operation(operation)
        except BaseException as exc:
            operation.mode_switch_error = str(exc)
            operation.summary = f"无法切换：{exc}"
            self._append_log(f"类型转换未执行：{exc}")
            self._activate_operation_target(selected_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed",
                session=operation.session_id,
                from_mode=previous_mode,
                to_mode=alternate_mode,
                reason=exc,
            )
            return

        # The alternate result is a new representation of the same utterance,
        # not a new user operation. Bind the generic application path to this
        # exact stack slot so _register_applied_interaction() replaces it in place.
        # This remains stable even if the target app rebuilds its accessibility
        # object after a paste.
        mode_switch = _ModeSwitchApplication(
            source_key=selected_key,
            source_operation=operation,
            expected_mode=alternate_mode,
            interaction=interaction,
        )
        self._mode_switch_application = mode_switch
        try:
            self._active_auto_interaction = interaction
            interaction.selected_mode = alternate_mode
            if alternate_mode == INPUT_MODE_DICTATION:
                self._commit_input_text(result, operation.target)
            else:
                self._begin_edit_review(result, interaction.snapshot)
        except BaseException as exc:
            mode_switch.error = str(exc)
            self._append_log(f"替代结果应用过程异常：{exc}")
        finally:
            if self._mode_switch_application is mode_switch:
                self._mode_switch_application = None

        replacement = mode_switch.replacement
        succeeded = replacement is not None and not mode_switch.error
        if not succeeded:
            operation.mode_switch_error = (
                mode_switch.error or "替代结果没有成功应用"
            )
            operation.summary = "转换未完成，已恢复原结果"
            # If an exception happened after the atomic slot replacement, put
            # the source operation back before restoring the external text.
            if replacement is not None:
                source_stack = self._operation_stacks.get(selected_key, [])
                for index, candidate in enumerate(source_stack):
                    if candidate is replacement:
                        source_stack[index] = operation
                        break
            try:
                self._restore_applied_operation(
                    operation,
                    full_text=previous_applied_state,
                )
            except BaseException as exc:
                self._append_log(f"切换失败且原结果恢复失败：{exc}")
            else:
                self._active_operation_target_key = selected_key
                try:
                    self._modification_dataset.record_application(
                        action="applied",
                        session_id=operation.session_id,
                        request_id=operation.request_id,
                        mode=operation.mode,
                        application=(
                            operation.target.process_name
                            or operation.target.window_title
                        ),
                        target_key=self._association_target_key(operation.target),
                        before_text=(
                            operation.original_snapshot.text
                            if operation.original_snapshot is not None
                            else None
                        ),
                        candidate_text=operation.applied_text,
                        final_text=operation.applied_text,
                        method="alternate_failed_restore",
                    )
                    self._modification_dataset.record_acceptance(
                        accepted=True,
                        session_id=operation.session_id,
                        request_id=operation.request_id,
                        strength="implicit",
                        reason="alternate_failed_restored",
                    )
                except BaseException as exc:
                    self._append_log(f"切换恢复状态保存失败：{exc}")
            self._activate_operation_target(selected_key)
            self._event_log(
                "MODE_SWITCH_RESULT",
                status="failed_restored_original",
                session=operation.session_id,
                from_mode=previous_mode,
                to_mode=alternate_mode,
                reason=operation.mode_switch_error,
            )
            return
        self._active_operation_target_key = selected_key
        self._hotwords.settle(self._legacy_hotword_key(operation), "undone", "")
        self._learn_applied_hotwords(replacement)
        self._finalize_mode_switch_history(
            session_id=interaction.session_id,
            previous_mode=previous_mode,
            corrected_mode=alternate_mode,
            record_correction=interaction.routed_by_model,
        )
        self._event_log(
            "MODE_SWITCH_RESULT",
            status="applied",
            session=interaction.session_id,
            from_mode=previous_mode,
            to_mode=alternate_mode,
            target_key=selected_key,
            target_undo_depth=len(self._operation_stacks.get(selected_key, [])),
            total_undo_depth=sum(
                len(operation_stack)
                for operation_stack in self._operation_stacks.values()
            ),
        )
        self._append_log(
            "已按另一种方式重新处理："
            + ("听写内容" if alternate_mode == INPUT_MODE_DICTATION else "编辑指令")
        )

    def _undo_applied_operation(self, operation: _AppliedInteraction) -> None:
        if operation.original_snapshot is not None:
            self._restore_snapshot_for_undo(operation)
        else:
            self._undo_native_dictation(operation)

    def _restore_applied_operation(
        self,
        operation: _AppliedInteraction,
        *,
        full_text: str | None = None,
    ) -> None:
        adapter = self._desktop_target_adapter()
        if full_text is not None:
            target = (
                operation.original_snapshot.target
                if operation.original_snapshot is not None
                else operation.target
            )
            adapter.replace(DesktopTextSnapshot(target, ""), full_text)
            return
        if (
            operation.mode == INPUT_MODE_EDIT
            and operation.original_snapshot is not None
        ):
            adapter.replace(operation.original_snapshot, operation.applied_text)
        else:
            adapter.inject(operation.target, operation.applied_text)


    @Slot(object)
    def _apply_llm_trace_collected(self, trace: object) -> None:
        if not isinstance(trace, LLMTraceCollection):
            return
        try:
            self._modification_dataset.record_llm_branches(
                trace.request_id,
                trace.branches,
                trace.winner_branch,
            )
        except BaseException as exc:
            self._append_log(f"修改数据后台分支保存失败：{exc}")

    def _commit_input_text(
        self,
        result: TextProcessingResult,
        target: DesktopTargetRef | None,
    ) -> bool:
        auto_context = self._active_auto_interaction
        text = result.final_text
        final_text = str(text or "").strip()
        if not final_text:
            self._append_log("文本处理完成，但没有可注入的文字")
            self._finish_auto_interaction(INPUT_MODE_DICTATION, retain=False)
            self._resume_recognition_after_interaction()
            return False
        if normalize_input_mode(result.mode) == INPUT_MODE_DICTATION:
            self._copy_text_to_clipboard(final_text)
        # Stage2 normally locks the target at the start of speech. If that
        # first capture raced a focus transition, make one last attempt at the
        # actual commit point instead of silently discarding valid dictation.
        if self._desktop_output and target is None:
            target = self._capture_desktop_reference()
        if result.used_llm:
            self._transcript_text = "正在处理文本"
            self._transcript_final = False
            self._transcript_active = True
            self._set_interaction_state("processing")
            self.transcriptChanged.emit()
        applied = False
        detail = ""
        if not self._desktop_output:
            detail = "跨应用注入已关闭"
        elif target is None:
            detail = "未锁定外部文本框，结果仅保存在后台记录"
        else:
            try:
                self._desktop_target_adapter().inject(target, final_text)
                applied = True
                detail = f"已注入 {target.window_title or '外部文本框'}"
            except BaseException as exc:
                detail = f"注入失败：{exc}"
                self._append_log(detail)
        if result.error:
            fallback = f"大模型处理失败，已回退 ASR 原文：{result.error}"
            detail = f"{detail}；{fallback}" if detail else fallback
        status = "已注入" if applied else "未注入"
        try:
            self._modification_dataset.record_application(
                action="applied" if applied else "apply_failed",
                session_id=int(result.session_id),
                request_id=int(result.request_id),
                mode=INPUT_MODE_DICTATION,
                application=(
                    target.process_name or target.window_title
                    if target is not None
                    else ""
                ),
                target_key=self._association_target_key(target),
                before_text=(
                    auto_context.snapshot.text
                    if auto_context is not None
                    and auto_context.snapshot is not None
                    else None
                ),
                candidate_text=final_text,
                final_text=final_text if applied else None,
                method="automatic",
                error=None if applied else detail,
            )
        except BaseException as exc:
            self._append_log(f"听写应用事件保存失败：{exc}")
        elapsed_ms = self._session_elapsed_ms(int(result.session_id))
        elapsed_detail = (
            f"；会话总耗时 {elapsed_ms / 1000:.3f}s"
            if elapsed_ms is not None
            else ""
        )
        self._pipeline_log(
            f"应用结果：{'applied' if applied else 'apply_failed'}；"
            f"{detail}{elapsed_detail}",
            session_id=result.session_id,
            request_id=result.request_id,
            mode=INPUT_MODE_DICTATION,
        )
        if applied:
            try:
                self._modification_dataset.record_asr_label(
                    int(result.session_id),
                    label="positive",
                    source="successful_application",
                )
                self._modification_dataset.record_near_field_label(
                    int(result.session_id),
                    label="positive",
                    source="successful_application",
                )
                if auto_context is not None and auto_context.routed_by_model:
                    self._modification_dataset.record_mode_acceptance(
                        int(result.session_id), mode=INPUT_MODE_DICTATION
                    )
            except BaseException as exc:
                self._append_log(f"听写模型标签保存失败：{exc}")
        applied_interaction = None
        if applied and target is not None:
            applied_interaction = _AppliedInteraction(
                mode=INPUT_MODE_DICTATION,
                target=target,
                session_id=int(result.session_id),
                request_id=int(result.request_id),
                raw_text=str(result.raw_text or ""),
                applied_text=final_text,
                original_snapshot=(
                    auto_context.snapshot
                    if auto_context is not None
                    and auto_context.snapshot is not None
                    else None
                ),
                auto_context=auto_context,
                summary=f"已输入：“{self._short_text(final_text)}”",
            )
        if not applied:
            self._finish_auto_interaction(INPUT_MODE_DICTATION, retain=False)
            self._transcript_text = "未能输入文本"
            self._set_interaction_state("error")
            self.transcriptChanged.emit()
            self.interactionChanged.emit()
        self._record_history(
            f"输入 · {status}",
            raw=result.raw_text,
            result=final_text if result.used_llm else "",
            detail=detail,
        )
        if applied_interaction is not None:
            self._finish_auto_interaction(INPUT_MODE_DICTATION, retain=True)
            self._register_applied_interaction(
                applied_interaction,
                message="听写已应用到原文本框",
            )
            return True
        if self._recognition_enabled:
            self._set_status("自动监听中", "输入完成，等待下一段语音", "running")
        self._resume_recognition_after_interaction()
        return False

    def _copy_text_to_clipboard(self, text: str) -> None:
        """Keep every committed dictation available for manual paste."""
        value = str(text or "")
        try:
            from .shared.clipboard import QtClipboardBridge

            clipboard = QtClipboardBridge()
            last_error: BaseException | None = None
            for attempt in range(3):
                try:
                    clipboard.set_text(value)
                    deadline = time.monotonic() + 0.25
                    while time.monotonic() < deadline:
                        if clipboard.text() == value:
                            self._append_log("听写结果已复制到剪贴板")
                            return
                        time.sleep(0.01)
                except BaseException as exc:
                    last_error = exc
                if attempt < 2:
                    time.sleep(0.03)
            if last_error is not None:
                raise RuntimeError(str(last_error)) from last_error
            raise RuntimeError("剪贴板读回内容与本次听写不一致")
        except BaseException as exc:
            # Clipboard failure must not prevent the independent desktop
            # injection attempt.
            self._append_log(f"听写结果复制到剪贴板失败：{exc}")

    def _begin_edit_review(
        self,
        result: TextProcessingResult,
        snapshot: DesktopTextSnapshot,
        *,
        allow_empty: bool = False,
    ) -> None:
        proposed = str(result.final_text or "")
        if result.routing_mode != INPUT_ROUTING_ROUTED_EDIT:
            proposed = proposed.strip()
        if not proposed and not allow_empty:
            self._begin_failed_edit_review(
                replace(result, error="大模型返回了空修改结果"),
                snapshot,
            )
            return
        if proposed == (snapshot.text if result.routing_mode == INPUT_ROUTING_ROUTED_EDIT else snapshot.text.strip()):
            self._begin_failed_edit_review(
                replace(result, error="大模型未找到可可靠执行的修改"),
                snapshot,
            )
            return
        self._edit_review = _EditReview(
            request_id=result.request_id,
            session_id=result.session_id,
            instruction=result.raw_text,
            proposed_text=proposed,
            snapshot=snapshot,
            routing_mode=result.routing_mode,
        )
        self._transcript_text = self._processing_status_text(
            INPUT_MODE_EDIT, result.raw_text
        )
        self._transcript_final = False
        self._transcript_active = True
        self._set_interaction_state("processing")
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        self._apply_edit_result()

    def _begin_failed_edit_review(
        self,
        result: TextProcessingResult,
        snapshot: DesktopTextSnapshot,
    ) -> None:
        error = str(result.error or "大模型没有返回可用的修改结果").strip()
        failed_result = replace(result, error=error)
        interaction = self._active_auto_interaction
        if (
            interaction is not None
            and interaction.session_id == int(result.session_id)
            and interaction.selected_mode == INPUT_MODE_EDIT
        ):
            interaction.results[INPUT_MODE_EDIT] = failed_result
        try:
            self._modification_dataset.record_llm_failure(
                result.request_id,
                error,
            )
        except BaseException as exc:
            self._append_log(f"修改数据 LLM 失败状态保存失败：{exc}")
        self._edit_review = None
        try:
            self._modification_dataset.record_application(
                action="apply_failed",
                session_id=int(result.session_id),
                request_id=int(result.request_id),
                mode=INPUT_MODE_EDIT,
                application=(
                    snapshot.target.process_name or snapshot.target.window_title
                ),
                target_key=self._association_target_key(snapshot.target),
                before_text=snapshot.text,
                candidate_text=str(result.final_text or ""),
                final_text=snapshot.text,
                method="automatic",
                error=error,
            )
        except BaseException as exc:
            self._append_log(f"修改失败事件保存失败：{exc}")
        failed_member = self._record_association_failure(
            session_id=int(result.session_id),
            target=snapshot.target,
            mode=INPUT_MODE_EDIT,
            status="处理失败",
        )
        self._start_manual_association_watch(
            snapshot.target, failed_member, baseline=snapshot.text
        )
        self._transcript_text = f"修改失败：{self._short_text(error, limit=48)}"
        self._transcript_final = True
        self._transcript_active = True
        self._set_interaction_state("error")
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        self._record_history(
            "修改 · 大模型失败",
            raw=result.raw_text,
            detail=error,
        )
        self._pipeline_log(
            "应用结果：apply_failed；LLM 修改失败，原文本保持不变："
            f"{error}"
            + (
                f"；会话总耗时 {elapsed_ms / 1000:.3f}s"
                if (elapsed_ms := self._session_elapsed_ms(int(result.session_id)))
                is not None
                else ""
            ),
            session_id=result.session_id,
            request_id=result.request_id,
            mode=INPUT_MODE_EDIT,
        )
        has_dictation_fallback = (
            self._failed_edit_fallback_interaction() is not None
        )
        if not has_dictation_fallback:
            self._finish_auto_interaction(INPUT_MODE_EDIT, retain=False)
        if self._recognition_enabled:
            detail = "原文本保持不变"
            if has_dictation_fallback:
                detail += "；可使用转换手势改为听写输入"
            self._set_status("修改未完成", detail, "error")
        self._resume_recognition_after_interaction()

    def _apply_edit_result(self) -> None:
        review = self._edit_review
        if review is None:
            return
        auto_context = self._active_auto_interaction
        try:
            adapter = self._desktop_target_adapter()
            adapter.replace(review.snapshot, review.proposed_text)
            if sys.platform == "darwin":
                try:
                    final_text = self._verify_macos_edit_text(review)
                except BaseException as first_error:
                    self._append_log(
                        f"macOS 首次修改回读未通过，正在重新聚焦后重试：{first_error}"
                    )
                    adapter.replace(review.snapshot, review.proposed_text)
                    final_text = self._verify_macos_edit_text(review)
            else:
                final_text, _was_normalized = self._read_back_edit_text(
                    review, fallback=review.proposed_text
                )
        except BaseException as exc:
            self._finish_auto_interaction(INPUT_MODE_EDIT)
            self._record_history("修改 · 应用失败", detail=str(exc))
            try:
                self._modification_dataset.feedback(
                    review.request_id,
                    "apply_failed",
                    error=str(exc),
                    final_text=review.snapshot.text,
                )
            except BaseException as collection_exc:
                self._append_log(f"修改数据反馈保存失败：{collection_exc}")
            self._finish_edit_application(
                message=f"修改未应用：{exc}", state="error"
            )
            return
        try:
            self._modification_dataset.record_application(
                action="applied",
                session_id=int(review.session_id),
                request_id=int(review.request_id),
                mode=INPUT_MODE_EDIT,
                application=(
                    review.snapshot.target.process_name
                    or review.snapshot.target.window_title
                ),
                target_key=self._association_target_key(review.snapshot.target),
                before_text=review.snapshot.text,
                candidate_text=review.proposed_text,
                final_text=final_text,
                method="automatic",
            )
        except BaseException as exc:
            self._append_log(f"修改应用事件保存失败：{exc}")
        elapsed_ms = self._session_elapsed_ms(int(review.session_id))
        elapsed_detail = (
            f"；会话总耗时 {elapsed_ms / 1000:.3f}s"
            if elapsed_ms is not None
            else ""
        )
        self._pipeline_log(
            "应用结果：applied；修改已写入并完成回读校验"
            + elapsed_detail,
            session_id=review.session_id,
            request_id=review.request_id,
            mode=INPUT_MODE_EDIT,
        )
        try:
            self._modification_dataset.record_asr_label(
                int(review.session_id),
                label="positive",
                source="successful_application",
            )
            self._modification_dataset.record_near_field_label(
                int(review.session_id),
                label="positive",
                source="successful_application",
            )
            if auto_context is not None and auto_context.routed_by_model:
                self._modification_dataset.record_mode_acceptance(
                    int(review.session_id), mode=INPUT_MODE_EDIT
                )
        except BaseException as exc:
            self._append_log(f"修改模型标签保存失败：{exc}")
        self._record_history(
            "修改 · 已应用",
            raw=review.instruction,
            result=review.proposed_text,
            detail=f"已替换 {review.snapshot.target.window_title or '外部文本框'}",
        )
        applied_interaction = _AppliedInteraction(
            mode=INPUT_MODE_EDIT,
            target=review.snapshot.target,
            session_id=int(review.session_id),
            request_id=int(review.request_id),
            raw_text=str(review.instruction or ""),
            applied_text=str(final_text),
            original_snapshot=review.snapshot,
            auto_context=auto_context,
            summary=self._edit_result_summary(review.snapshot.text, final_text),
            routing_mode=review.routing_mode,
        )
        self._finish_auto_interaction(INPUT_MODE_EDIT, retain=True)
        self._register_applied_interaction(
            applied_interaction,
            message="修改已应用到原文本框",
        )

    def _verify_macos_edit_text(self, review: _EditReview) -> str:
        """Require actual external-control readback before reporting success."""
        adapter = self._desktop_target_adapter()
        capture = adapter.capture_text
        if not review.proposed_text:
            capture_empty = getattr(adapter, "capture_text_allowing_empty", None)
            if callable(capture_empty):
                capture = capture_empty
        snapshot = capture(review.snapshot.target)
        try:
            actual = snapshot.text
        finally:
            adapter.release_selection(review.snapshot.target)
        if not macos_texts_equivalent(actual, review.proposed_text):
            raise RuntimeError(
                "外部文本框回读结果与预期修改不一致，系统没有确认替换成功"
            )
        return actual

    def _read_back_edit_text(
        self, review: _EditReview, *, fallback: str
    ) -> tuple[str, bool]:
        """Read the actual control text after an action or use a safe fallback."""
        try:
            snapshot = self._desktop_target_adapter().capture_text(
                review.snapshot.target
            )
            text = snapshot.text
            self._desktop_target_adapter().release_selection(
                review.snapshot.target
            )
            return text, text != fallback
        except BaseException as exc:
            self._append_log(f"最终文本回读失败，采用已知文本：{exc}")
            return fallback, False

    @Slot(str)
    def dispatchVoiceAction(self, action: str) -> None:
        """Thread-safe entry used by keyboard hooks and QML buttons."""
        self._voiceActionRequested.emit(str(action))

    @Slot(object, object)
    def _apply_gesture(self, event: object, connection: object) -> None:
        app_event = event.source if isinstance(event, ModeGestureEvent) else event
        if isinstance(app_event, AppGestureEvent):
            def resume(validated):
                ready = replace(event, source=validated) if isinstance(event, ModeGestureEvent) else validated
                self._apply_gesture(ready, connection)
            if self._app_gestures.defer_input_gesture(app_event, connection, resume):
                return  # Keep a borrowed input source until validation and dispatch finish.
        try:
            self._apply_gesture_current(event, connection)
        finally:
            self._inline_input.finish_resumed_gesture()

    def _apply_gesture_current(self, event: object, connection: object) -> None:
        # Resolve state on the GUI thread, including target focus and visibility.
        # Pending notifications from a disconnected/replaced Ring are inert.
        if not self._ring_gestures.accepts(event):
            return
        if isinstance(event, ModeGestureEvent):
            event = event.source
        app_event = event if isinstance(event, AppGestureEvent) else None
        source_event = event if isinstance(event, InputSourceGestureEvent) else None
        if app_event is not None or source_event is not None:
            event = event.source
        stale_bindings = False
        if isinstance(event, BoundGestureEvent):
            stale_bindings = event.bindings is not self._gesture_bindings
            event = event.event
        name = str(getattr(event, "name", ""))
        boundary_reason = (
            "old_connection" if connection is not self._disconnect_event else
            "old_gesture_settings" if stale_bindings else
            "disconnecting" if self._disconnect_event.is_set() else
            "runtime_inactive" if not self._runtime_active else
            "disconnected" if not self._connected else ""
        )
        if boundary_reason:
            if app_event is not None:
                self._app_gestures._stop_trace(app_event, boundary_reason)
            self._event_log(
                "GESTURE_ACTION", gesture=name, action="ignored", reason=boundary_reason,
                confidence=getattr(event, "confidence", None),
                _live_message="",
            )
            return
        if source_event is not None:
            self._app_gestures.handle_input_source(source_event)
            return
        if app_event is None:
            app_event = self._app_gestures.envelope(event)
            if isinstance(app_event, InputSourceGestureEvent):
                self._app_gestures.handle_input_source(app_event)
                return
        if app_event.route == "keyboard_polish":
            reason = self._app_gestures._override_stop_reason(app_event)
            if reason or not self._keyboard_polish.cancel_for_gesture(app_event.created):
                self._app_gestures._stop_trace(app_event, reason or "keyboard_polish_target_changed")
                return
            record_id = getattr(event, "record_id", "")
            self._event_log("GESTURE_ACTION", gesture=name, record_id=record_id, action=ACTION_CANCEL,
                            reason="keyboard_polish_cancelled", _live_message="[手势] 取消键盘 AI")
            from ..gestures.history import observe_gesture
            observe_gesture(self, record_id, action="取消键盘 AI", status="triggered")
            return
        if app_event.route != "input":
            self._ring_gestures.handle_outside(app_event, connection)
            return
        if app_event.system_undo_tag:
            # The input route has already selected the process. Post before
            # updating history or notifying the IME, including for our own Qt editor.
            record_id = getattr(event, "record_id", "")
            posted = self._inline_input.post_system_undo(app_event.input_method_target, app_event.system_undo_tag,
                                                       record_id=record_id)
            inline = self._inline_input
            interaction = (self._voice_history.interaction_id_for_session(inline._session_id)
                           if inline._session_id > 0 and app_event.sentence == self._app_gestures.sentence() else "")
            self._event_log("GESTURE_ACTION", gesture=name, record_id=record_id, action=ACTION_UNDO,
                            reason="dispatched" if posted else "post_failed",
                            device_timestamp_ms=getattr(event, "timestamp_ms", None),
                            _live_message="[手势] 撤销" if posted else "[手势] 撤销投递失败")
            from ..gestures.history import observe_gesture
            observe_gesture(self, record_id, action="撤销", status="triggered" if posted else "not_triggered",
                            voice_interaction_id=interaction, voice_application=app_event.input_method_target[3])
            return
        if not self._app_gestures.input_event_valid(app_event):
            return
        # Only an exact live IMK utterance binding establishes a voice link.
        # Never attach the nearest/latest session to an unrelated gesture.
        inline = self._inline_input
        if (self._inline_enabled() and app_event.sentence == self._app_gestures.sentence()
                and inline._session_id > 0 and inline._view.get("application")):
            from ..gestures.history import observe_gesture
            interaction = self._voice_history.interaction_id_for_session(inline._session_id)
            if interaction:
                observe_gesture(self, getattr(event, "record_id", ""), voice_interaction_id=interaction,
                                voice_application=inline._view["application"])
        if name in self._gesture_bindings.send + self._gesture_bindings.polish:
            self._app_gestures.handle(app_event)
            return
        if name and name == self._app_gestures.inputSourceGesture:
            target = app_event.target
            if target is not None:
                self._app_gestures.handle_input_source(InputSourceGestureEvent(
                    event, app_event.generation, app_event.created, target.pid))
            return
        can_cancel = self.interactionCanCancel
        can_switch = self.modeConversionAvailable or self.processingModeCorrectionAvailable
        can_undo = self.nativeUndoAvailable
        action = voice_action_for_gesture(
            name,
            interaction_active=can_cancel,
            correction_active=can_switch,
            undo_active=can_undo,
            redo_active=self._inline_input.canRedo and not self._ring_gestures.speech_busy(),
            retry_active=self._inline_input.canRetryEdit and not self._ring_gestures.speech_busy(),
            bindings=self._gesture_bindings,
        )
        if action is not None and app_event is not None:
            # A user may reuse a voice gesture for an app shortcut. A delayed
            # app event must never cancel a different, newly started sentence.
            if (app_event.sentence != self._app_gestures.sentence()
                    or app_event.generation != self._app_gestures._generation
                    or time.monotonic() - app_event.created > 1.0):
                return
        # Text focus owns the whole input context. An unavailable input action
        # must never fall through to an application or global shortcut.
        reason = "dispatched"
        if action is None:
            if not name or name not in (*self._gesture_bindings.undo, *self._gesture_bindings.switch_mode):
                reason = "unmapped_gesture"
            elif not self._applied_target_foreground and self.undoAvailable:
                reason = "target_not_foreground"
            elif name in self._gesture_bindings.undo:
                reason = "no_cancel_or_visible_undo"
            else:
                reason = "no_convertible_result"
        gesture_label = GESTURE_LABELS.get(name) if reason != "unmapped_gesture" else None
        outcome = {
            ACTION_CANCEL: "取消", ACTION_UNDO: "撤销", ACTION_REDO: "下一步", ACTION_RETRY_EDIT: "重做", ACTION_SWITCH_MODE: "转换类型",
        }.get(action) or {
            "target_not_foreground": "目标窗口不在前台",
            "no_cancel_or_visible_undo": "当前无可取消或撤销的操作",
            "no_convertible_result": "当前无可转换结果",
        }.get(reason, "未分配操作")
        self._event_log(
            "GESTURE_ACTION",
            _live_message=f"[手势] {gesture_label} → {outcome}" if gesture_label else "",
            gesture=name,
            record_id=getattr(event, "record_id", ""),
            confidence=getattr(event, "confidence", None),
            action=action or "ignored",
            reason=reason,
            can_cancel=can_cancel,
            can_undo=can_undo,
            can_switch=can_switch,
            target_foreground=self._applied_target_foreground,
            device_timestamp_ms=getattr(event, "timestamp_ms", None),
            interaction_state=self._interaction_state,
            **self._gesture_history.attribution(getattr(event, "record_id", "")),
        )
        if action is not None:
            self._apply_voice_action(action, _from_gesture=True)
        from ..gestures.history import observe_gesture
        observe_gesture(self, getattr(event, "record_id", ""), action=outcome if action else "",
                        status="triggered" if action else "not_triggered")

    @Slot(str)
    def _apply_voice_action(self, action: str, *, _from_gesture: bool = False) -> None:
        if self._touchpad.blocksVoice:
            self._set_status("笔画输入中", "请先结束书写，再使用语音操作", "paused")
            return
        action = str(action).strip().lower()
        if action in {ACTION_CANCEL, ACTION_UNDO, ACTION_REDO, ACTION_RETRY_EDIT, ACTION_EDIT, ACTION_SWITCH_MODE}:
            self._app_gestures.cancel_pending()
        if self._inline_enabled():
            if action in {ACTION_SWITCH_MODE, ACTION_EDIT}:
                self._inline_input.convert()
            elif action in {ACTION_CANCEL, ACTION_UNDO}:
                self._inline_input.cancel()
            elif action == ACTION_REDO:
                self._inline_input.redo()
            elif action == ACTION_RETRY_EDIT:
                self._inline_input.retry_edit()
            return
        if self._automatic_session_enabled() and action in {ACTION_INPUT, ACTION_EDIT, ACTION_SWITCH_MODE}:
            if action != ACTION_INPUT:
                self._finish_utterance_event.set()
            return
        if self._current_voice_routing_mode() == INPUT_ROUTING_ROUTED_EDIT and action in {ACTION_EDIT, ACTION_SWITCH_MODE}:
            self._finish_routed_edit_utterance()
            return
        self._event_log(
            "GLOBAL_ACTION",
            _live_message="" if _from_gesture else None,
            action=action,
            session=self._latest_asr_session_id,
            interaction_state=self._interaction_state,
        )
        if action == ACTION_INPUT:
            self.inputMode = INPUT_MODE_DICTATION
        elif action == ACTION_EDIT:
            self.inputMode = INPUT_MODE_EDIT
        elif action == ACTION_CANCEL:
            self.cancelCurrentUtterance()
        elif action == ACTION_SWITCH_MODE:
            self.switchCurrentInputMode()
        elif action == ACTION_UNDO:
            self.undoLastApplied()

    def _finish_edit_application(
        self, *, message: str, state: str
    ) -> None:
        self._edit_review = None
        self._transcript_text = message
        self._transcript_final = True
        self._transcript_active = True
        self._set_interaction_state(state)
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        self._append_log(message)
        if self._recognition_enabled:
            self._set_status("自动监听中", message, "running")
        self._resume_recognition_after_interaction()

    def _legacy_hotword_key(self, interaction):
        return (self._hotword_legacy_epoch, "desktop", str(interaction.request_id), 0)

    def _learn_applied_hotwords(self, interaction):
        if interaction is None or interaction.mode != INPUT_MODE_EDIT or interaction.original_snapshot is None:
            return
        key = self._legacy_hotword_key(interaction)
        self._hotwords.prepare(key, interaction.raw_text, interaction.original_snapshot.text,
                               self._voice_llm_settings(INPUT_MODE_EDIT))
        self._hotwords.expect_result(key, interaction.applied_text)
        self._hotwords.settle(key, "edited", interaction.applied_text)

    def _register_applied_interaction(
        self,
        interaction: _AppliedInteraction,
        *,
        message: str,
    ) -> None:
        """Register one application, atomically replacing its source item."""
        self._edit_review = None
        interaction = replace(
            interaction,
            target=self._refresh_operation_target(interaction.target),
            dataset_interaction_id=(
                self._modification_dataset.interaction_id_for_session(
                    interaction.session_id
                )
            ),
        )
        mode_switch = self._mode_switch_application
        is_mode_switch = bool(
            mode_switch is not None
            and interaction.auto_context is mode_switch.interaction
            and interaction.session_id == mode_switch.source_operation.session_id
            and interaction.mode == mode_switch.expected_mode
        )
        if is_mode_switch:
            assert mode_switch is not None
            target_key = mode_switch.source_key
            stack = self._operation_stacks.get(target_key, [])
            try:
                source_index = next(
                    index
                    for index, candidate in enumerate(stack)
                    if candidate is mode_switch.source_operation
                )
            except StopIteration:
                mode_switch.error = "原撤销项在转换完成前已经失效"
                self._append_log(
                    "转换结果已写入，但原撤销项已经失效；正在恢复转换前文本"
                )
                self._resume_recognition_after_interaction()
                return
            # A mode correction is another representation of the same spoken
            # interaction. Replace that exact stack slot before notifying QML;
            # never expose a transient extra undo item or split the stack when
            # an Electron/WebKit accessibility identity refreshes after paste.
            stack[source_index] = interaction
            mode_switch.replacement = interaction
        else:
            target_key, stack = self._operation_stack_for_target(
                interaction.target,
                create=True,
            )
            if not target_key:
                self._append_log("无法识别目标文本框，未创建撤销记录")
                if self._recognition_enabled:
                    self._set_status(
                        "自动监听中", "结果已应用，但无法创建撤销记录", "running"
                    )
                self._resume_recognition_after_interaction()
                return
            stack.append(interaction)
        # A new application invalidates already queued undo requests, while
        # ordinary undo keeps this destination even after the final stack pop.
        self._native_undo_targets[target_key] = _NativeUndoTarget(interaction.target)
        self._active_operation_target_key = target_key
        self._applied_target_foreground = True
        if not is_mode_switch:
            self._pending_applied_mode_switches.pop(target_key, None)
        self._transcript_mode = ""
        self._transcript_text = ""
        self._transcript_final = True
        self._transcript_active = False
        self._set_interaction_state("applied")
        if not is_mode_switch:
            self._record_association_success(interaction)
            try:
                self._modification_dataset.record_acceptance(
                    accepted=True,
                    session_id=interaction.session_id,
                    request_id=interaction.request_id,
                    strength="implicit",
                    reason="successful_application",
                )
            except BaseException as exc:
                self._append_log(f"成功应用状态保存失败：{exc}")
        self.desktopVoiceWritten.emit(interaction.session_id, interaction.mode, bool(interaction.applied_text.strip()))
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        if not is_mode_switch:
            self._refresh_voice_history_entries()
            self._learn_applied_hotwords(interaction)
        self._event_log(
            "UNDO_STACK_CHANGE",
            action="replace" if is_mode_switch else "push",
            session=interaction.session_id,
            mode=interaction.mode,
            target_key=target_key,
            target_undo_depth=len(stack),
            total_undo_depth=sum(
                len(operation_stack)
                for operation_stack in self._operation_stacks.values()
            ),
        )
        self._append_log(
            message
            + (
                "；已替换当前撤销项"
                if is_mode_switch
                else "；已加入撤销栈"
            )
        )
        if self._recognition_enabled:
            self._set_status("自动监听中", "结果已应用，已保留撤销记录", "running")
        self._resume_recognition_after_interaction()

    def _refresh_operation_target(self, target: DesktopTargetRef) -> DesktopTargetRef:
        """Refresh the post-application field identity used by undo and records."""
        try:
            adapter = self._desktop_target_adapter()
        except RuntimeError:
            return target
        capture = getattr(adapter, "capture_reference", None)
        if callable(capture):
            try:
                live_target = capture()
            except BaseException as exc:
                self._append_log(f"应用后文本框定位刷新失败：{exc}")
            else:
                same_application = bool(
                    live_target is not None
                    and (
                        int(live_target.process_id or 0)
                        == int(target.process_id or 0)
                        or (
                            target.window_handle
                            and live_target.window_handle == target.window_handle
                        )
                    )
                )
                if same_application:
                    live_has_bounds = bool(
                        live_target.screen_width > 0
                        and live_target.screen_height > 0
                    )
                    live_has_caret = bool(live_target.caret_height > 0)
                    # Electron/WebKit can replace the focused AX object as a
                    # paste lands. Store the object and geometry *after* the
                    # application, otherwise every following poll compares
                    # against a reference that no longer exists.
                    target = replace(
                        target,
                        window_handle=(
                            live_target.window_handle or target.window_handle
                        ),
                        control_handle=(
                            live_target.control_handle or target.control_handle
                        ),
                        window_title=(
                            live_target.window_title or target.window_title
                        ),
                        process_id=live_target.process_id or target.process_id,
                        process_name=(
                            live_target.process_name or target.process_name
                        ),
                        uia_control=(live_target.uia_control or target.uia_control),
                        screen_x=(
                            live_target.screen_x
                            if live_has_bounds
                            else target.screen_x
                        ),
                        screen_y=(
                            live_target.screen_y
                            if live_has_bounds
                            else target.screen_y
                        ),
                        screen_width=(
                            live_target.screen_width
                            if live_has_bounds
                            else target.screen_width
                        ),
                        screen_height=(
                            live_target.screen_height
                            if live_has_bounds
                            else target.screen_height
                        ),
                        caret_x=(
                            live_target.caret_x
                            if live_has_caret
                            else target.caret_x
                        ),
                        caret_y=(
                            live_target.caret_y
                            if live_has_caret
                            else target.caret_y
                        ),
                        caret_width=(
                            live_target.caret_width
                            if live_has_caret
                            else target.caret_width
                        ),
                        caret_height=(
                            live_target.caret_height
                            if live_has_caret
                            else target.caret_height
                        ),
                        accessibility_id=live_target.accessibility_id,
                    )

        return target

    def _commit_associated_result(
        self,
        target_key: str,
        interaction: _AppliedInteraction,
    ) -> None:
        """Commit one target stack without touching other text fields."""

        stack = self._operation_stacks.get(target_key, [])
        if not stack or interaction not in stack:
            return
        try:
            self._modification_dataset.record_acceptance(
                accepted=True,
                session_id=interaction.session_id,
                request_id=interaction.request_id,
                strength="explicit",
                reason="association_accepted",
            )
        except BaseException as exc:
            self._append_log(f"成功确认状态保存失败：{exc}")
        # Older operations in this field cannot be popped safely underneath a
        # committed edit. Other applications and text fields stay independent.
        self._operation_stacks.pop(target_key, None)
        self._native_undo_targets.pop(target_key, None)
        self._pending_applied_mode_switches.pop(target_key, None)
        if self._active_operation_target_key == target_key:
            self._active_operation_target_key = ""
        self._provisional_association_recommendations.pop(target_key, None)
        self.interactionChanged.emit()
        if self._recognition_enabled:
            self._set_status("自动监听中", "结果已确认，等待下一段语音", "running")

    def _retract_applied_recommendations(
        self, interaction: _AppliedInteraction
    ) -> None:
        target_key = self._operation_target_key(interaction.target)
        recommendations = list(
            self._provisional_association_recommendations.pop(target_key, [])
        )
        if not recommendations:
            return
        recommendation_ids = {
            item.recommendation_id for item in recommendations
        }
        if (
            self._association_recommendation is not None
            and self._association_recommendation.recommendation_id
            in recommendation_ids
        ):
            self._association_recommendation = None
            self._association_detail_visible = False
        self._association_queue = deque(
            item
            for item in self._association_queue
            if item.recommendation_id not in recommendation_ids
        )
        if self._association_recommendation is None and self._association_queue:
            self._association_recommendation = self._association_queue.popleft()
        if self._smart_association_enabled:
            self._association_coordinator.restore_failures(recommendations)
        self.associationChanged.emit()

    def _read_target_text_for_undo(
        self,
        target: DesktopTargetRef,
        *,
        allow_focused_fallback: bool = False,
        allow_empty: bool = False,
    ) -> str | None:
        """Read the locked field, optionally falling back to an explicit copy.

        The normal path never disturbs selection. During an explicit undo we
        may use Select-All/Copy as a last-resort verifier; proving that this
        works also makes a later full-snapshot replacement safe.
        """
        adapter = self._desktop_target_adapter()
        observe = getattr(adapter, "observe_text", None)
        if callable(observe):
            try:
                return str(observe(target).text)
            except RuntimeError as exc:
                if allow_focused_fallback:
                    observe_focused = getattr(
                        adapter, "observe_focused_text", None
                    )
                    if callable(observe_focused):
                        try:
                            return str(observe_focused(target).text)
                        except RuntimeError as focused_exc:
                            if "不支持无干扰" not in str(focused_exc):
                                raise
                if "不支持无干扰" not in str(exc):
                    raise
        if not allow_focused_fallback:
            return None
        capture = (
            getattr(adapter, "capture_text_allowing_empty", None)
            if allow_empty
            else None
        )
        if not callable(capture):
            capture = getattr(adapter, "capture_text", None)
        if not callable(capture):
            return None
        try:
            return str(capture(target).text)
        except BaseException as exc:
            self._append_log(f"撤销文本回读不可用，将只执行一次原生撤销：{exc}")
            return None

    @staticmethod
    def _dictation_state_matches_snapshot(
        current_text: str,
        original_text: str,
        inserted_text: str,
    ) -> bool:
        """Return whether removing one dictated fragment restores the snapshot."""
        if not inserted_text:
            return False
        start = 0
        while True:
            index = current_text.find(inserted_text, start)
            if index < 0:
                return False
            without_insertion = (
                current_text[:index] + current_text[index + len(inserted_text) :]
            )
            if macos_texts_equivalent(without_insertion, original_text):
                return True
            start = index + 1

    def _restore_snapshot_for_undo(
        self,
        interaction: _AppliedInteraction,
    ) -> None:
        """Restore and verify a snapshot before allowing its stack item to pop."""
        original = interaction.original_snapshot
        if original is None:
            raise RuntimeError("本次操作没有可恢复的文本快照")
        expected_text = str(original.text)
        # The stack may contain refreshed post-application target metadata.
        # Text I/O must keep using the original captured control identity.
        target = original.target
        current_text = self._read_target_text_for_undo(
            target,
            allow_focused_fallback=True,
            allow_empty=not bool(interaction.applied_text),
        )
        if current_text is not None:
            if macos_texts_equivalent(current_text, expected_text):
                # The target was already restored outside this process.  The
                # stack item can be retired without writing the field again.
                return
            if interaction.mode == INPUT_MODE_EDIT:
                state_matches = macos_texts_equivalent(
                    current_text, interaction.applied_text
                )
            else:
                state_matches = self._dictation_state_matches_snapshot(
                    current_text,
                    expected_text,
                    interaction.applied_text,
                )
            if not state_matches:
                raise RuntimeError(
                    "当前文本已在语音结果之后发生变化；为避免覆盖新内容，"
                    "已保留撤销记录"
                )

        adapter = self._desktop_target_adapter()
        # The first dictated sentence commonly has an empty pre-snapshot. When
        # the field is readable, clear it from that snapshot instead of trusting
        # older host history. If the field is completely unobservable, one native
        # Undo is safer than an unverified Select-All/Delete fallback.
        native_undo = (
            getattr(adapter, "undo", None)
            if expected_text or current_text is None
            else None
        )
        if callable(native_undo):
            try:
                native_undo(target)
                actual = self._read_target_text_for_undo(
                    target,
                    allow_focused_fallback=True,
                    allow_empty=not bool(expected_text),
                )
                if actual is None:
                    # This control cannot prove whether Command/Ctrl+Z worked.
                    # Never follow that unverified mutation with a full-snapshot
                    # paste: editors that ignore Select-All append the snapshot
                    # and create exponentially duplicated text across undos.
                    self._append_log(
                        "目标文本框无法静默验证；已只执行一次原生撤销，"
                        "未追加整段快照"
                    )
                    return
                # When readback is available, require proof that native Undo
                # reached the saved snapshot; otherwise restore it precisely.
                if macos_texts_equivalent(actual, expected_text):
                    return
            except BaseException as exc:
                self._append_log(f"目标应用原生撤销未完成，改用精确恢复：{exc}")

        # Native Undo is the fast path.  A full snapshot write is reserved for
        # applications whose own undo stack did not reach the expected state.
        adapter.replace(
            DesktopTextSnapshot(target, interaction.applied_text),
            expected_text,
        )
        actual = self._read_target_text_for_undo(
            target,
            allow_focused_fallback=True,
            allow_empty=not bool(expected_text),
        )
        # When AXValue cannot be read, this is still a deterministic write from
        # the saved pre-application snapshot.  Unlike native Undo, it does not
        # depend on an external application's private history.
        if actual is None or macos_texts_equivalent(actual, expected_text):
            return
        preview = self._short_text(actual, limit=36)
        detail = f"，当前仍为“{preview}”" if preview else ""
        raise RuntimeError(f"目标文本没有恢复{detail}；已保留撤销记录")

    def _undo_native_dictation(self, interaction: _AppliedInteraction) -> None:
        """Safely remove a legacy dictation that lacks a pre-snapshot."""
        before = self._read_target_text_for_undo(
            interaction.target,
            allow_focused_fallback=True,
            allow_empty=not bool(interaction.applied_text),
        )
        if before is None:
            raise RuntimeError(
                "本次听写没有保存原文本且当前文本框无法安全回读；"
                "为避免调用错误的应用撤销记录，已保留撤销操作"
            )
        inserted = str(interaction.applied_text or "")
        positions: list[int] = []
        start = 0
        while inserted:
            index = before.find(inserted, start)
            if index < 0:
                break
            positions.append(index)
            start = index + 1
        if len(positions) != 1:
            raise RuntimeError(
                "本次听写缺少原文本快照，且无法唯一定位写入内容；"
                "为避免删除错误文字，已保留撤销操作"
            )
        index = positions[0]
        expected = before[:index] + before[index + len(inserted) :]
        adapter = self._desktop_target_adapter()
        adapter.replace(
            DesktopTextSnapshot(interaction.target, before),
            expected,
        )
        after = self._read_target_text_for_undo(
            interaction.target,
            allow_focused_fallback=True,
            allow_empty=not bool(expected),
        )
        if after is not None and not macos_texts_equivalent(after, expected):
            raise RuntimeError("目标文本没有恢复；已保留撤销记录")

    def _refresh_undo_target(self) -> None:
        """Resolve the active undo destination on demand, without a floating UI."""
        if self._inline_enabled() or not self._native_undo_targets:
            return
        try:
            adapter = self._desktop_target_adapter()
        except RuntimeError:
            return
        is_foreground = getattr(adapter, "is_foreground", None)
        matched_key = ""
        if callable(is_foreground):
            ordered_keys = list(self._native_undo_targets)
            active_key = self._active_operation_target_key
            if active_key in self._native_undo_targets:
                ordered_keys.remove(active_key)
                ordered_keys.insert(0, active_key)
            for key in ordered_keys:
                target = self._native_undo_targets[key].target
                try:
                    if is_foreground(target):
                        matched_key = key
                        break
                except BaseException:
                    continue
        if not matched_key:
            is_application_foreground = getattr(
                adapter, "is_application_foreground", None
            )
            if callable(is_application_foreground):
                active_target = self._active_undo_target()
                if active_target is not None:
                    try:
                        if is_application_foreground(active_target):
                            matched_key = self._active_operation_target_key
                    except BaseException:
                        pass
                if not matched_key:
                    application_keys: list[str] = []
                    for key, destination in self._native_undo_targets.items():
                        try:
                            if is_application_foreground(destination.target):
                                application_keys.append(key)
                        except BaseException:
                            continue
                    if len(application_keys) == 1:
                        matched_key = application_keys[0]
        changed = bool(matched_key) != self._applied_target_foreground
        self._applied_target_foreground = bool(matched_key)
        if matched_key and matched_key != self._active_operation_target_key:
            self._active_operation_target_key = matched_key
            changed = True
        if changed:
            self.interactionChanged.emit()

    @Slot()
    def undoLastApplied(self) -> None:
        """Queue one native shortcut; voice records are optional logging metadata."""
        if self._inline_enabled():
            self._inline_input.cancel()
            return
        if self._quitting or self._voice_history_closed:
            return
        # A conversion can pump Qt events while replacing external text. Its
        # rollback must finish before any user undo can act on that history.
        if (
            self._mode_switch_application is not None
            or self._utterance_active
            or self._interaction_state in {"listening", "processing", "review"}
        ):
            return
        self._refresh_undo_target()
        target_key = self._active_operation_target_key
        destination = self._native_undo_targets.get(target_key)
        if destination is None:
            return
        stack = self._operation_stacks.get(target_key, [])
        reserved = {
            id(request.operation) for request in self._undo_queue
            if request.operation is not None
        }
        if self._undo_active is not None and self._undo_active.operation is not None:
            reserved.add(id(self._undo_active.operation))
        interaction = next(
            (operation for operation in reversed(stack)
             if id(operation) not in reserved),
            None,
        )
        self._undo_queue.append(_NativeUndoRequest(target_key, destination, interaction))
        if not self._undo_running and not self._undo_queue_timer.isActive():
            self._drain_undo_queue()

    @Slot()
    def _drain_undo_queue(self) -> None:
        if self._undo_running or not self._undo_queue:
            return
        if self._quitting or self._voice_history_closed:
            self._undo_queue.clear()
            return
        self._undo_running = True
        request = self._undo_queue.popleft()
        self._undo_active = request
        try:
            self._send_user_undo(request)
        finally:
            self._undo_active = None
            self._undo_running = False
            if self._undo_queue:
                # Yield to Qt between requests without a fixed settling delay.
                self._undo_queue_timer.start()

    def _send_user_undo(self, request: _NativeUndoRequest) -> None:
        target_key, interaction = request.target_key, request.operation
        target = request.destination.target
        stack = self._operation_stacks.get(target_key, [])
        if (
            self._native_undo_targets.get(target_key) is not request.destination
            or (interaction is not None and (not stack or stack[-1] is not interaction))
            or self._mode_switch_application is not None
            or self._utterance_active
            or self._interaction_state in {"listening", "processing", "review"}
        ):
            self._undo_queue.clear()
            return
        started_at = time.perf_counter()
        # Unlike conversion's target check, this never reads/copies contents.
        if not self._target_is_focused(target):
            self._undo_queue.clear()
            self._event_log(
                "UNDO_RESULT", _deferred=True, status="failed",
                session=interaction.session_id if interaction is not None else 0,
                reason="target_not_focused",
            )
            self._mark_undo_target_unfocused()
            return
        # Focus adapters may themselves dispatch callbacks. A disconnect or
        # shutdown must invalidate the reserved operation before the shortcut.
        if (
            self._quitting or self._voice_history_closed
            or self._native_undo_targets.get(target_key) is not request.destination
            or self._mode_switch_application is not None
            or self._utterance_active
            or self._interaction_state in {"listening", "processing", "review"}
            or (interaction is not None and (
                self._operation_stacks.get(target_key) is not stack
                or not stack or stack[-1] is not interaction
            ))
        ):
            self._undo_queue.clear()
            return
        try:
            adapter = self._desktop_target_adapter()
            sender = getattr(adapter, "send_native_undo", None)
            if not callable(sender):
                sender = adapter.undo
            sender(target)
        except Exception as exc:
            self._undo_queue.clear()
            self._transcript_text = f"撤销发送失败：{exc}"
            self._transcript_final = True
            self._transcript_active = True
            self._set_interaction_state("error")
            self.transcriptChanged.emit()
            self.interactionChanged.emit()
            self._event_log(
                "UNDO_RESULT", _deferred=True, status="failed",
                session=interaction.session_id if interaction is not None else 0,
                mode=interaction.mode if interaction is not None else "native", reason=exc,
            )
            self._set_status(
                "撤销未完成", "原生撤销指令发送失败，撤销记录仍然保留", "error"
            )
            return

        elapsed_ms = round((time.perf_counter() - started_at) * 1000, 1)
        # No readback: success means the shortcut was posted, not that an old
        # voice snapshot was restored. Capture immutable metadata for the writer.
        occurred_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        if self._voice_history_closed:
            return
        if interaction is not None and interaction.dataset_interaction_id:
            self._undo_writer.submit(
                self._save_native_undo,
                interaction_id=interaction.dataset_interaction_id,
                session_id=interaction.session_id,
                request_id=interaction.request_id,
                mode=interaction.mode,
                application=interaction.target.process_name or interaction.target.window_title,
                target_key=self._association_target_key(interaction.target),
                candidate_text=interaction.applied_text,
                occurred_at=occurred_at,
            )
        self._event_log(
            "UNDO_RESULT", _deferred=True, status="shortcut_sent",
            session=interaction.session_id if interaction is not None else 0,
            mode=interaction.mode if interaction is not None else "native",
            target_key=target_key,
            method="native_shortcut", verified=False, dispatch_ms=elapsed_ms,
        )
        if self._native_undo_targets.get(target_key) is not request.destination:
            return
        if interaction is not None:
            if not stack or stack[-1] is not interaction:
                self._undo_queue.clear()
                return
            stack.pop()
            # This route only acknowledges posting the undo shortcut. Retract
            # its learning conservatively, without claiming the editor restored it.
            self._hotwords.settle(self._legacy_hotword_key(interaction), "undone", "")
            if not stack:
                self._operation_stacks.pop(target_key, None)
            self._retract_applied_recommendations(interaction)
        # No native success acknowledgement exists here. Keep the destination
        # and the retry entry even when there is no voice metadata left to pop.
        self._active_operation_target_key = target_key
        self._applied_target_foreground = True
        self._pending_applied_mode_switches.pop(target_key, None)
        # The external undo may remove a manual edit, or a differently grouped
        # edit. Do not invent a restored baseline or a negative model label.
        self._stop_manual_association_watch()
        self._transcript_mode = ""
        self._transcript_text = ""
        self._transcript_final = True
        self._transcript_active = False
        self._set_interaction_state("applied")
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        if interaction is not None:
            mode_label = "修改" if interaction.mode == INPUT_MODE_EDIT else "听写"
            self._record_history(
                f"{mode_label} · 已发送撤销", raw=interaction.raw_text,
            )
        if self._recognition_enabled:
            self._set_status(
                "自动监听中", "已发送原生撤销，等待下一段语音", "running"
            )

    def _save_native_undo(self, **fields: object) -> None:
        """Ordered background persistence, without Qt or desktop interaction."""
        try:
            self._modification_dataset.record_application(
                action="native_undo_sent", method="native_shortcut", **fields,
            )
        except Exception as exc:
            self._append_background_diagnostic(f"原生撤销事件保存失败：{exc}")

    @Slot()
    def cancelCurrentUtterance(self) -> None:
        """Cancel one utterance at any stage without stopping recognition."""
        if self._inline_enabled():
            self._inline_input.cancel()
            return
        self._event_log(
            "CANCEL_REQUEST",
            accepted=self.interactionCanCancel,
            session=self._latest_asr_session_id,
            interaction_state=self._interaction_state,
            utterance_active=self._utterance_active,
            text_processing=self.textProcessing,
        )
        if not self.interactionCanCancel:
            return
        cancelled_session_id = self._latest_asr_session_id
        had_active_audio = self._utterance_active
        cancelled_mode = self._transcript_mode or self._input_mode
        cancelled_target = self._session_targets.get(
            int(cancelled_session_id), self._speech_start_target
        )
        if cancelled_session_id > 0:
            try:
                self._modification_dataset.record_application(
                    action="cancelled",
                    session_id=int(cancelled_session_id),
                    mode=cancelled_mode,
                    application=(
                        cancelled_target.process_name or cancelled_target.window_title
                        if cancelled_target is not None
                        else ""
                    ),
                    target_key=self._association_target_key(cancelled_target),
                    method="explicit_user",
                )
            except BaseException as exc:
                self._append_log(f"本句取消事件保存失败：{exc}")
            failed_member = self._record_association_failure(
                session_id=int(cancelled_session_id),
                target=cancelled_target,
                mode=cancelled_mode,
                status="已取消",
            )
            self._start_manual_association_watch(
                cancelled_target, failed_member
            )
        self._cancel_utterance_event.set()
        self._ignore_asr_updates_until_next_start = True
        if self._latest_asr_session_id:
            self._cancelled_asr_session_ids.add(self._latest_asr_session_id)
        self._utterance_active = False
        self._dictation_commit_timer.stop()
        self._pending_dictation_result = None

        was_processing = self.textProcessing
        self._cancel_automatic_voice()
        cancelled_text_requests = {
            request_id
            for request_id, context in self._pending_interactions.items()
            if context.session_id == int(cancelled_session_id)
        }
        cancelled_mode_routes = {
            request_id
            for request_id, context in self._pending_mode_route_contexts.items()
            if context.session_id == int(cancelled_session_id)
        }
        interaction = self._active_auto_interaction
        interaction_is_current = bool(
            interaction is not None
            and (
                (
                    cancelled_session_id > 0
                    and interaction.session_id == int(cancelled_session_id)
                )
                or (
                    cancelled_session_id <= 0
                    and not had_active_audio
                    and interaction.session_id <= 0
                )
            )
        )
        for request_id in tuple(
            cancelled_text_requests | cancelled_mode_routes
        ):
            cancel_request = getattr(
                self._text_processing_worker, "cancel_request", None
            )
            if callable(cancel_request):
                cancel_request(request_id)
            try:
                self._modification_dataset.abandon_request(
                    request_id, "utterance cancelled by user"
                )
            except BaseException:
                pass
        if (
            interaction_is_current
            and interaction is not None
            and interaction.snapshot is not None
        ):
            try:
                self._desktop_target_adapter().release_selection(
                    interaction.snapshot.target
                )
            except BaseException:
                pass
        self._pending_text_requests.difference_update(cancelled_text_requests)
        for request_id in cancelled_text_requests:
            self._pending_interactions.pop(request_id, None)
        self._pending_mode_routes.difference_update(cancelled_mode_routes)
        for request_id in cancelled_mode_routes:
            self._pending_mode_route_contexts.pop(request_id, None)
        if interaction_is_current:
            self._active_auto_interaction = None
        if cancelled_session_id > 0:
            self._session_input_modes.pop(int(cancelled_session_id), None)
            self._session_routing_modes.pop(int(cancelled_session_id), None)
            self._session_targets.pop(int(cancelled_session_id), None)
        self._speech_start_target = None
        if was_processing != self.textProcessing:
            self.textProcessingChanged.emit()
        self._transcript_mode = ""
        self._transcript_text = "已取消，等待下一句话"
        self._transcript_final = True
        self._transcript_active = True
        self._set_interaction_state("cancelled")
        self.transcriptChanged.emit()
        self.interactionChanged.emit()
        self._record_history("本句 · 已取消")
        self._append_log("用户已取消当前语句；旧识别和文本处理结果将被忽略")
        self._event_log(
            "CANCEL_RESULT",
            status="applied",
            session=cancelled_session_id,
            mode=cancelled_mode,
            had_active_audio=had_active_audio,
            cancelled_llm_requests=len(cancelled_text_requests),
            cancelled_route_requests=len(cancelled_mode_routes),
        )
        if self._recognition_enabled:
            self._set_status("自动监听中", "已取消，等待下一段语音", "running")
        self._resume_recognition_after_interaction()

    def _desktop_target_adapter(self):
        if self._inline_enabled():
            raise RuntimeError("macOS 文字操作由输入法组件处理")
        if self._desktop_target is None:
            if sys.platform == "darwin":
                raise RuntimeError("macOS 文字输入仅支持已选中的 Mythlink 输入法组件")
            else:
                from ..desktop.desktop_target import WindowsDesktopTextTarget
                from .shared.clipboard import QtClipboardBridge

                self._desktop_target = WindowsDesktopTextTarget(QtClipboardBridge())
        return self._desktop_target


    def _capture_desktop_reference(self) -> DesktopTargetRef | None:
        if self._inline_enabled():
            return self._inline_input.target_reference() if self._desktop_output else None
        if not self._desktop_output or not DESKTOP_TEXT_INJECTION_SUPPORTED:
            return None
        try:
            return self._desktop_target_adapter().capture_reference()
        except BaseException as exc:
            self._append_log(f"锁定外部文本框失败：{exc}")
            return None

    def _set_interaction_state(self, state: str) -> None:
        state = str(state)
        if state == self._interaction_state:
            return
        self._interaction_state = state
        self.interactionChanged.emit()

    def _record_history(
        self,
        title: str,
        *,
        raw: str = "",
        result: str = "",
        detail: str = "",
    ) -> None:
        lines = [f"[{datetime.now().strftime('%H:%M:%S')}] {title}"]
        if raw:
            lines.append(f"识别/指令：{raw}")
        if result:
            lines.append(f"LLM：{result}")
        if detail:
            lines.append(detail)
        self._session_history_lines.append("\n".join(lines))
        if len(self._session_history_lines) > 80:
            del self._session_history_lines[:-80]
        self.sessionHistoryChanged.emit()

    def _log_edit_target_snapshot(self, snapshot: DesktopTextSnapshot) -> None:
        text = snapshot.text
        title = snapshot.target.window_title or "外部文本框"
        self._append_log(f"修改目标已读取：{title}（{len(text)} 个字符）")

    def _cancel_pending_text_processing(self) -> None:
        self._cancel_automatic_voice()
        self._dictation_commit_timer.stop()
        self._pending_dictation_result = None
        had_pending = bool(self._pending_text_requests or self._pending_mode_routes)
        for request_id in tuple(self._pending_text_requests | self._pending_mode_routes):
            cancel_request = getattr(self._text_processing_worker, "cancel_request", None)
            if callable(cancel_request):
                cancel_request(request_id)
            try:
                self._modification_dataset.abandon_request(
                    request_id,
                    "application stopped before text processing completed",
                )
            except BaseException:
                pass
        if self._edit_review is not None:
            try:
                self._modification_dataset.feedback(
                    self._edit_review.request_id,
                    "abandoned",
                    final_text=self._edit_review.snapshot.text,
                )
            except BaseException:
                pass
        self._pending_text_requests.clear()
        self._pending_interactions.clear()
        self._pending_mode_routes.clear()
        self._pending_mode_route_contexts.clear()
        self._active_auto_interaction = None
        self._session_routing_modes.clear()
        self._session_targets.clear()
        if had_pending:
            self.textProcessingChanged.emit()
        if self._edit_review is not None:
            try:
                self._desktop_target_adapter().release_selection(
                    self._edit_review.snapshot.target
                )
            except BaseException:
                pass
            self._edit_review = None
            self._set_interaction_state("idle")
            self.interactionChanged.emit()

    @Slot(str, object)
    def _apply_runtime_finished(self, error: str, connection=None) -> None:
        if connection is not None and connection is not self._disconnect_event:
            return
        had_connection = self._runtime_had_connection
        cancelled = self._connection_cancel_requested
        # Fallback for errors before source creation and failures during close.
        self._stop_device_interaction()
        self._runtime_active = False
        changes, self._audio_settings_changes = self._audio_settings_changes, None
        if changes is not None and changes.pending:
            self._audio_settings_message = "设备已断开，未完成的设置修改已取消。"
            self._audio_settings_error = True
        self.audioSettingsChanged.emit()
        self._connected = False
        self._recognition_enabled = False
        self._interaction_recognition_suspended = False
        self._busy = False
        self._ptt_active = False
        self._reset_battery_state()
        self._clear_undo_stack_for_device_boundary()
        self._reset_transcript_for_device_boundary()
        self._worker = None
        self._r1_source = None
        unbind_result, self._r1_unbind_result = self._r1_unbind_result, None
        self._connection_outcome = "cancelled" if cancelled else "failed" if error else "disconnected"
        from .shared.device_connection import connection_error_message
        self._connection_error = connection_error_message(error) if error and not cancelled else ""
        self.busyChanged.emit()
        if unbind_result is not None:
            self._finish_r1_unbind(unbind_result)
        elif cancelled:
            self._set_status("已取消连接", "本次连接已取消，可重新连接或切换设备", "idle")
            self._append_log("设备连接已取消" + (f"；清理信息：{error}" if error else ""))
        elif error:
            title = "设备已断开" if had_connection else "连接失败"
            retry = "请点击“重新连接设备”重试。" if self._selector else "请重新选择设备。"
            summary = str(error).splitlines()[0].strip()
            self._set_status(title, f"{summary} 设备已自动断开。{retry}", "error")
            self._append_log(f"{title}：{error}；设备已自动断开，等待用户手动重连")
        elif not self._quitting:
            self._set_status(
                "设备已断开",
                "设备资源已经释放；语音模型保留在内存中以便快速重连",
                "idle",
            )
            self._append_log("语音设备已断开；已加载模型保留到应用退出或配置切换")
        self._event_log(
            "RUNTIME_FINISHED",
            status="cancelled" if cancelled else "error" if error else "clean",
            error=error,
            had_connection=had_connection,
            quitting=self._quitting,
            user_requested=self._disconnect_requested_by_user,
        )

    @Slot(bool)
    def _apply_push_to_talk(self, active: bool) -> None:
        if not self._recognition_enabled:
            self._ptt_active = False
            return
        self._ptt_active = bool(active)
        if self._ring_mic_on_demand():
            if active:
                self._set_status("正在开启戒指麦克风", "收到音频后即可说话，松开按键结束", "starting")
            elif not self._utterance_active:
                self._set_ring_mic_idle_status()
            return
        if active:
            self._set_status("按键监听中", "松开后恢复自动控制", "manual")
        elif self._recognition_enabled:
            self._set_status("自动监听中", "已恢复靠近检测", "running")


    def _set_status(self, title: str, detail: str, kind: str) -> None:
        if title == "自动监听中" and self._speech_control_mode == "gesture":
            title = "等待开始手势"
            if self.confirmGestureHint not in detail:
                detail += f"；{self.confirmGestureHint} 开始下一句"
        self._status_title = title
        self._status_detail = detail
        self._status_kind = kind
        self.statusChanged.emit()

    def _append_log(self, message: str, *, deferred: bool = False, attribution=None) -> None:
        text = str(message).strip()
        if not text:
            return
        # Wall-clock time is useful for correlating device/model logs.  Actual
        # durations are measured separately with perf_counter in the ASR
        # worker so an OS clock adjustment cannot corrupt latency numbers.
        line = format_record(text, source='runtime', run=self._diagnostic_run_id, attribution=attribution)
        self._log_lines.append(line)
        # Retain a bounded summary for existing internal consumers. The live
        # viewer reads the unified disk log, including background producers.
        del self._log_lines[:-1000]
        if deferred:
            if not self._voice_history_closed:
                self._undo_writer.submit(self._write_log_line, line)
        else:
            self._write_log_line(line)
        self.logChanged.emit()

    def _write_log_line(self, line: str) -> None:
        """Persist once; stdout is captured separately and must not echo this."""
        try:
            self._diagnostic_log.append(line)
        except BaseException:
            # Diagnostics are strictly observational and may not interrupt UI,
            # ASR, desktop injection, undo, or mode conversion.
            pass

    def _append_background_diagnostic(self, message: str, *, attribution=None) -> None:
        """Persist worker-thread failures without mutating Qt-facing UI state."""

        text = str(message).strip()
        if not text:
            return
        try:
            self._diagnostic_log.record(text, source='runtime.background', run=self._diagnostic_run_id, attribution=attribution)
        except BaseException:
            pass

    @staticmethod
    def _diagnostic_field(value: object, *, limit: int = 240) -> str:
        normalized = " ".join(str(value).split())
        if len(normalized) > limit:
            normalized = normalized[: max(0, limit - 1)] + "…"
        return json.dumps(normalized, ensure_ascii=False)

    def _event_log(
        self, event: str, *, _live_message: str | None = None,
        _deferred: bool = False, **fields: object
    ) -> None:
        """Write one compact, searchable semantic event without changing state."""

        parts = [
            f"[EVENT {str(event).strip().upper() or 'UNKNOWN'}]",
            f"run={self._diagnostic_run_id}",
        ]
        for key, value in fields.items():
            if value is None or value == "":
                continue
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, (int, float)):
                rendered = str(value)
            else:
                rendered = self._diagnostic_field(value)
            parts.append(f"{key}={rendered}")
        if _live_message is None:
            if _deferred:
                self._append_log(" ".join(parts), deferred=True, attribution=fields)
            else:
                self._append_log(" ".join(parts), attribution=fields)
        else:
            self._append_background_diagnostic(" ".join(parts), attribution=fields)
            if _live_message:
                self._append_log(_live_message)

    def _session_elapsed_ms(self, session_id: int) -> int | None:
        started_at = self._diagnostic_session_started_at.get(int(session_id))
        if started_at is None:
            return None
        return max(0, int(round((time.monotonic() - started_at) * 1000)))

    @staticmethod
    def _diagnostic_target_fields(
        target: DesktopTargetRef | None,
    ) -> dict[str, object]:
        if target is None:
            return {"target": "unavailable"}
        return {
            "application": target.process_name or target.window_title or "unknown",
            "process_id": int(target.process_id or 0),
            "target_key": AppController._operation_target_key(target),
        }

    def _pipeline_log(
        self,
        message: str,
        *,
        session_id: int = 0,
        route_id: int = 0,
        request_id: int = 0,
        mode: str = "",
    ) -> None:
        """Write one searchable line with stable utterance/request identity."""
        context = []
        if int(session_id) > 0:
            context.append(f"session={int(session_id)}")
        if int(route_id) > 0:
            context.append(f"route={int(route_id)}")
        if int(request_id) > 0:
            context.append(f"request={int(request_id)}")
        normalized_mode = str(mode).strip()
        if normalized_mode:
            context.append(f"mode={normalized_mode}")
        prefix = f"[{' '.join(context)}] " if context else ""
        self._append_log(prefix + str(message))

    def _local_ring_mic_experiment(self) -> bool:
        return (sys.platform == "win32" and not is_frozen()
                and (resource_root() / ".runtime" / "ring-mic-on-demand").is_file())

    def _ring_mic_on_demand(self) -> bool:
        return self._audio_source == "ring" and self._local_ring_mic_experiment()

    def _set_ring_mic_idle_status(self) -> None:
        detail = f"{self.confirmGestureHint} 开始语音"
        if self._push_to_talk and self._speech_control_mode != "gesture":
            detail += "，或按住右 Alt"
        self._set_status("等待语音触发", detail, "running")

    def _runtime_settings(self) -> RuntimeSettings:
        model = self._path_or_none(self._model_path)
        # Model paths are checked by the optional voice pipeline after BLE
        # connects. An incomplete voice setup must not block Ring gestures.
        repo = self._path_or_none(self._streaming_repo)
        funasr_repo = self._path_or_none(self._funasr_repo)
        if not self._selector.strip():
            raise ValueError("请先扫描并选择要连接的设备")
        if self._stage1_threshold <= 0:
            raise ValueError("Stage1 threshold 必须大于 0")
        # BLEDevice instances belong to their discovery loop. Resolve the
        # persisted MAC/opaque CoreBluetooth identifier again in the runtime's
        # long-lived loop on every platform.
        connection_device = None
        return RuntimeSettings(
            ring_mic_on_demand=self._local_ring_mic_experiment(),
            asr_end_on_tap=True,
            speech_control_mode=self._speech_control_mode,
            audio_source=self._audio_source,
            microphone_device=self._microphone_device,
            gesture_bindings=self._gesture_bindings,
            ring_name=self._device_name.strip(),
            ring_selector=self._selector.strip() or None,
            ring_device=connection_device,
            ring_family=self._device_family,
            data_dir=app_data_root() / "data",
            encoding=self._audio_encoding,
            detector_model=model,
            stage1_threshold=self._stage1_threshold,
            asr_backend=self._asr_backend,
            asr_model=self._asr_model.strip(),
            asr_device=self._asr_device.strip(),
            asr_language=self._asr_language,
            streaming_sensevoice_repo=repo,
            funasr_nano_repo=funasr_repo,
            asr_gain_db=self._asr_gain_db,
            # Keep RuntimeSettings/CLI reusable default at 1.0 s; the desktop
            # product intentionally retains a little more leading context.
            asr_pre_roll_s=1.2,
            asr_api_key={"volcengine": self._asr_api_key, "bailian": self._bailian_api_key}.get(self._asr_backend, ""),
            bailian_api_host=self._bailian_api_host if self._asr_backend == "bailian" else "",
            # The UI commits either the LLM result or the raw fallback itself.
            # Feeding ASR finals into the legacy output here would inject the
            # unprocessed text once and then inject the processed text again.
            desktop_output=False,
            push_to_talk=self._push_to_talk,
        )

    def _practice_configuration(self):
        from .voice.practice_controller import PracticeConfiguration

        audio_change = self._audio_settings_changes
        if (self._busy or self._scan_busy or self._voice_retry_pending
                or (audio_change is not None and (audio_change.pending or audio_change.applying))):
            raise ValueError("请等待准备完成，再开始练习")
        if self._interaction_state in {"listening", "processing"} or self._inline_input.active:
            raise ValueError("请先结束当前输入，再开始练习")
        if self._audio_source == "ring" and not self._connected:
            raise ValueError("请先在首页连接 Ring，或选择电脑麦克风")
        if self._audio_source == "ring" and self._ring_microphone_unavailable:
            raise ValueError(self._ring_microphone_unavailable)
        if self._runtime_active and not self._connected:
            raise ValueError("设备正在连接，请稍后再试")
        return PracticeConfiguration(
            source=self._audio_source, microphone=self._microphone_device,
            shared=self._runtime_active and (self._voice_runtime_ready or self._audio_source == "ring"),
            backend=self._asr_backend, asr=self._asr_backend_settings(),
            llm=self._llm_settings(), bindings=self._gesture_bindings, gain_db=self._asr_gain_db,
            hotwords=tuple(self._hotwords.store.snapshot()),
            manual_polish_hints=self._hotwords.store.manual_polish_hints,
        )

    def _asr_backend_settings(self):
        from ..asr.factory import ASRBackendSettings

        options = {}
        if self._asr_backend == "volcengine":
            options["api_key"] = self._asr_api_key.strip()
        elif self._asr_backend == "bailian":
            options = {"api_key": self._bailian_api_key, "api_host": self._bailian_api_host}
        elif self._asr_backend == "streaming_sensevoice":
            options = {"repo": self._streaming_repo, "final_redecode": "false"}
        elif self._asr_backend == "funasr_nano":
            options = {"repo": self._funasr_repo, "final_redecode": "false"}
        return ASRBackendSettings(
            model=self._asr_model.strip() or None, device=self._asr_device,
            language=self._asr_language, options=options,
        )

    def _speech_model_locked(self) -> bool:
        return self._voice_runtime_ready or self._voice_retry_pending or self._busy or self._voice_practice.active

    def _apply_speech_model(self, backend, settings):
        self._asr_backend = backend
        self._asr_model = settings.model or ""
        self._settings.setValue("asr/backend", backend)
        self._settings.setValue("asr/model", self._asr_model)
        options = settings.options
        if backend == "volcengine":
            self._asr_api_key = options.get("api_key", "")
        elif backend == "bailian":
            self._bailian_api_key = options.get("api_key", "")
            self._bailian_api_host = options.get("api_host", "")
        elif backend == "funasr_nano":
            self._funasr_repo = options.get("repo", self._funasr_repo)
        elif backend == "streaming_sensevoice":
            self._streaming_repo = options.get("repo", self._streaming_repo)

    def _voice_note_configuration(self):
        try:
            profile = self._model_settings.speech_profile("notesAsr")
        except ValueError:
            profile = "", self._asr_backend_settings()
        backend, asr = profile or (self._asr_backend, self._asr_backend_settings())
        if backend == "funasr_nano":
            asr = replace(asr, options={**asr.options, "final_redecode": "true"})
        return backend, asr, self._feature_llm_settings("notesText")

    def _feature_llm_settings(self, usage: str) -> LLMSettings:
        return self._model_settings.text_settings(usage, self._llm_settings())

    def _llm_settings(self) -> LLMSettings:
        local_selected = self._llm_provider == LLM_PROVIDER_LOCAL
        legacy = LLMSettings(
            enabled=self._llm_enabled,
            base_url=(
                DEFAULT_LOCAL_BASE_URL
                if local_selected
                else self._llm_base_url.strip()
            ),
            model=DEFAULT_LOCAL_MODEL if local_selected else self._llm_model.strip(),
            api_key_env=(
                ""
                if local_selected
                else self._llm_api_key_env.strip()
            ),
            timeout_s=self._llm_timeout_s,
            provider=self._llm_provider,
            local_server_path=self._llm_local_server_path.strip(),
            local_model_path=self._llm_local_model_path.strip(),
            local_auto_start=local_selected,
            local_context_size=DEFAULT_LOCAL_CONTEXT_SIZE,
            local_reasoning=DEFAULT_LOCAL_REASONING,
            api_key="" if local_selected else self._llm_api_key.strip(),
            qwen_thinking_enabled=self._qwen_thinking_enabled,
        )
        model_settings = getattr(self, "_model_settings", None)
        return model_settings.text_settings("speechText", legacy) if model_settings is not None else legacy

    def _voice_llm_settings(
        self,
        mode: str = INPUT_MODE_EDIT,
    ) -> LLMSettings:
        """Use optional post-processing for input and mandatory LLM for edits."""

        enabled = (
            mode == TEXT_MODE_POLISH or normalize_input_mode(mode) == INPUT_MODE_EDIT
            or self._llm_enabled
        )
        return replace(self._llm_settings(), enabled=enabled)

    @staticmethod
    def _path_or_none(value: str) -> Path | None:
        text = str(value).strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return path if path.is_absolute() else Path.cwd() / path

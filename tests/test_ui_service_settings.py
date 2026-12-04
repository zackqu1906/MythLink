"""Service forms preserve saved profiles and the running voice interaction."""
from pathlib import Path
import os

import pytest

from test_inline_ui import inline_ui
from test_ui_shell import visual_child


def item(root, name):
    from PySide6.QtCore import QObject
    result = root.findChild(QObject, name) or visual_child(root.contentItem(), name)
    assert result is not None, name
    return result


def click(root, name):
    from PySide6.QtCore import QMetaObject
    assert QMetaObject.invokeMethod(item(root, name), "click")


def open_category(root, category):
    from PySide6.QtTest import QTest

    root.show()
    root.openCategory(category, "")
    QTest.qWait(50)
    assert item(root, "runtimeSettingsDialog").property("visible")


def open_models(root):
    open_category(root, "models")
    assert item(root, "modelCatalog").property("visible")


def choose_model(root, picker, model_id):
    from PySide6.QtCore import Q_ARG, QMetaObject
    from PySide6.QtTest import QTest

    control = item(root, picker)
    assert control.property("visible") and control.property("enabled")
    rows = control.property("model")
    if hasattr(rows, "toVariant"):
        rows = rows.toVariant()
    index = next((i for i, row in enumerate(rows) if row["id"] == model_id), None)
    assert index is not None, f"{model_id} is unavailable in {picker}"
    assert QMetaObject.invokeMethod(control, "activated", Q_ARG(int, index))
    QTest.qWait(30)


def edit_provider(root, kind, provider):
    from PySide6.QtTest import QTest

    click(root, f"modelProviderCard_{kind}_{provider}")
    QTest.qWait(30)
    assert item(root, "modelProviderDetail").property("visible")


def set_provider_field(root, field, value):
    control = item(root, "modelProviderField_" + field)
    assert control.property("visible")
    control.setProperty("text", value)
    return control


def save_provider(root):
    from PySide6.QtTest import QTest

    click(root, "modelProviderSaveButton")
    QTest.qWait(40)
    assert not item(root, "modelProviderDetail").property("visible"), item(root, "modelProviderSaveError").property("text")


def settings(controller):
    return {key: controller._settings.value(key) for key in controller._settings.allKeys()}


def scroll_bottom(root):
    from PySide6.QtTest import QTest
    QTest.qWait(40)  # Allow conditional groups to update the scroll extent.
    flick = item(root, "runtimeSettingsScroll").property("contentItem")
    flick.setProperty("contentY", max(0, flick.property("contentHeight") - flick.height()))
    QTest.qWait(40)


def test_sensevoice_download_progress_tracks_current_connection(inline_ui):
    import threading
    c, _, _, root, _ = inline_ui
    c.asrBackend = "streaming_sensevoice"
    open_models(root)
    click(root, "modelToolsButton")
    bar = item(root, "senseVoiceDownloadProgress")
    connection = c._disconnect_event
    assert not bar.isVisible()
    c._runtimeAsrDownload.emit(connection, (0, 0))
    assert bar.isVisible() and bar.property("indeterminate")
    c._runtimeAsrDownload.emit(connection, (25_000_000, 100_000_000))
    assert not bar.property("indeterminate") and bar.property("value") == pytest.approx(.25)
    c._runtimeAsrDownload.emit(threading.Event(), None)
    assert bar.isVisible()
    c._runtimeAsrDownload.emit(connection, None)
    assert not bar.isVisible()


def screenshot(root, tmp_path, name):
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots / name))


@pytest.mark.parametrize("inline_ui", [{}, {"llm/provider": "volcengine"}], indirect=True)
def test_ark_defaults_to_pro_and_can_select_flash(inline_ui):
    controller, _, _, root, _ = inline_ui
    pro = "deepseek-v4-pro-ga-260813"
    flash = "deepseek-v4-1-flash-260910"
    open_models(root)
    edit_provider(root, "llm", "volcengine")
    assert item(root, "modelProviderModelName_0").property("text") == pro
    set_provider_field(root, "apiKey", "ark-test-key")
    save_provider(root)
    open_category(root, "audio")
    choose_model(root, "speechTextModelPicker", f"volcengine:{pro}")
    assert controller._llm_settings().model == pro
    choose_model(root, "speechTextModelPicker", f"volcengine:{flash}")
    assert controller._llm_settings().model == "deepseek-v4-1-flash-260910"
    assert controller._settings.value("modelSelection/speechText") == f"volcengine:{flash}"


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
@pytest.mark.parametrize("inline_ui", [{"llm/provider": "volcengine", "llm/model": "ep-existing-custom-model",
                                        "llm/baseUrl": "https://example.invalid/api/v3",
                                        "llm/apiKey": "test-only-text-key"}], indirect=True)
def test_service_navigation_preserves_custom_profiles_and_live_voice(inline_ui, tmp_path, size):
    from PySide6.QtCore import QMetaObject, QPointF
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    controller.asrBackend = "funasr_nano"
    controller.asrApiKey = "test-only-asr-key"
    root.resize(*size)
    before, messages, bindings = settings(controller), list(bridge.messages), controller.gestureBindings
    phase = controller.inlineInput.status
    open_models(root)
    click(root, "modelToolsButton")
    assert item(root, "asrAdvancedGroup").property("visible")
    screenshot(root, tmp_path, f"speech-service-{size[0]}.png")
    scroll_bottom(root)
    screenshot(root, tmp_path, f"speech-service-advanced-{size[0]}.png")
    assert item(root, "asrPerformanceRow").property("visible")
    click(root, "modelToolsButton")
    edit_provider(root, "llm", "volcengine")
    assert item(root, "modelProviderModelName_0").property("text") == "ep-existing-custom-model"
    key = item(root, "modelProviderField_apiKey")
    assert key.property("text") == "test-only-text-key" and key.property("displayText") != key.property("text")
    for control in (key, item(root, "settingsApplyButton")):
        point = control.mapToScene(QPointF())
        assert 0 <= point.x() <= root.width() - control.width()
        assert 0 <= point.y() <= root.height() - control.height()
    screenshot(root, tmp_path, f"text-service-{size[0]}.png")
    reveal = next(child for child in key.parentItem().childItems() if child.property("text") == "显示")
    assert QMetaObject.invokeMethod(reveal, "click")
    assert key.property("displayText") == "test-only-text-key"
    click(root, "settingsApplyButton")
    QTest.qWait(140)
    open_models(root)
    edit_provider(root, "llm", "volcengine")
    assert item(root, "modelProviderField_apiKey").property("displayText") != "test-only-text-key"
    open_category(root, "audio")
    assert "ep-existing-custom-model" in item(root, "speechTextModelPicker").property("displayText")
    click(root, "settingsApplyButton")
    QTest.qWait(120)
    assert not item(root, "runtimeSettingsDialog").property("visible")
    assert settings(controller) == before
    assert bridge.messages == messages
    assert controller.gestureBindings == bindings
    assert controller.inlineInput.status == phase


@pytest.mark.parametrize("state", ["connected", "busy"])
def test_online_speech_form_retains_connection_locks_and_live_gain(inline_ui, state):
    controller, bridge, _, root, _ = inline_ui
    controller.asrBackend = "volcengine"
    setattr(controller, "_" + state, True)
    controller._voice_runtime_ready = state == "connected"
    getattr(controller, state + "Changed").emit()
    before, messages = settings(controller), list(bridge.messages)
    open_category(root, "audio")
    assert item(root, "speechModelPicker").property("visible")
    assert not item(root, "speechModelPicker").property("enabled")
    assert item(root, "asrGainSlider").property("enabled")
    assert settings(controller) == before and bridge.messages == messages


@pytest.mark.parametrize("inline_ui", [{"asr/funasrNanoHotwords": "星河计划, 小魏\n星河计划",
                                        "asr/backend": "funasr_nano"}], indirect=True)
def test_legacy_asr_hotwords_migrate_to_the_library_opened_from_audio_settings(inline_ui):
    from PySide6.QtTest import QTest

    controller, _, _, root, _ = inline_ui
    assert controller._settings.value("asr/sharedHotwordsV1", type=bool)
    assert controller.hotwords.store.enabled_words() == ("星河计划", "小魏")
    assert "hotwords" not in controller._asr_backend_settings().options
    open_category(root, "audio")
    click(root, "audioVocabularyButton")
    QTest.qWait(150)
    library = item(root, "personalHotwordSettings")
    assert library.property("visible") and library.property("voiceBiasAvailable")
    assert item(root, "hotwordList").property("count") == 2


def test_catalog_saves_explicitly_without_touching_other_preferences(inline_ui):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    controller.asrBackend = "volcengine"
    messages, bindings, phase = list(bridge.messages), controller.gestureBindings, controller.inlineInput.status
    open_models(root)
    edit_provider(root, "asr", "volcengine")
    before = settings(controller)
    set_provider_field(root, "apiKey", "not saved")
    click(root, "settingsNav_general")
    QTest.qWait(120)
    assert item(root, "runtimeSettingsDialog").property("visible")
    assert root.property("settingsCategory") == "general"
    assert not item(root, "modelCatalog").property("visible")
    assert settings(controller) == before

    open_models(root)
    edit_provider(root, "asr", "volcengine")
    set_provider_field(root, "apiKey", " test-only-new-key ")
    save_provider(root)
    assert controller.asrApiKey == "test-only-new-key"
    after = settings(controller)
    assert {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)} == {
        "asr/volcengineApiKey", "asr/catalog/volcengine/models",
    }

    edit_provider(root, "llm", "volcengine")
    before = settings(controller)
    field = set_provider_field(root, "apiKey", "discarded-llm-key")
    field.forceActiveFocus(Qt.OtherFocusReason)
    assert field.property("activeFocus")
    QTest.keyClick(root, Qt.Key_Escape)
    QTest.qWait(140)
    assert not item(root, "runtimeSettingsDialog").property("visible")
    assert settings(controller) == before
    assert controller.gestureBindings == bindings and controller.inlineInput.status == phase
    assert bridge.messages == messages


@pytest.mark.parametrize("inline_ui", [{"llm/provider": "openai", "llm/model": "existing-compatible-model",
                                        "llm/baseUrl": "https://example.invalid/v1"}], indirect=True)
def test_local_and_existing_online_profiles_display_real_status_without_requests(inline_ui, tmp_path, monkeypatch):
    controller, bridge, _, root, _ = inline_ui
    monkeypatch.setattr(controller, "installLocalModel", lambda: pytest.fail("opening settings must not download"))
    monkeypatch.setattr(controller, "warmLocalModel", lambda: pytest.fail("opening settings must not load a model"))
    controller.llmLocalServerPath = str(tmp_path / "missing-server")
    controller.llmLocalModelPath = str(tmp_path / "missing-model")
    open_models(root)
    before, messages = settings(controller), list(bridge.messages)
    edit_provider(root, "llm", "local")
    assert item(root, "modelProviderModelPath_0").property("text") == str(tmp_path / "missing-model")
    click(root, "modelProviderToolsButton")
    assert item(root, "localTextModelGroup").property("visible")
    assert item(root, "installLocalModelButton").property("enabled")
    controller._local_model_installing = True
    controller._local_model_install_status = "测试下载：42%"
    controller.localModelInstallationChanged.emit()
    assert not item(root, "installLocalModelButton").property("enabled")
    screenshot(root, tmp_path, "text-service-local-download.png")
    controller._local_model_installing = False
    controller._local_model_install_status = "下载失败：测试错误"
    controller.localModelInstallationChanged.emit()
    assert item(root, "installLocalModelButton").property("enabled")
    assert settings(controller) == before and bridge.messages == messages

    click(root, "modelToolsButton")
    edit_provider(root, "llm", "openai")
    assert controller.llmProvider == "openai"
    assert item(root, "modelProviderModelName_0").property("text") == "existing-compatible-model"
    assert item(root, "modelProviderField_baseUrl").property("text") == "https://example.invalid/v1"
    assert settings(controller) == before and bridge.messages == messages


def test_bailian_catalog_selection_uses_separate_credentials_and_models(inline_ui):
    from proximic_ring.asr.backends.bailian import MESSAGE_MODEL

    controller, _, _, root, _ = inline_ui
    controller.inlineInput.reset()
    controller._set_interaction_state("idle")
    controller._selector = "test-ring"
    controller._audio_source = "microphone"
    controller.asrBackend = "volcengine"
    controller.asrApiKey = "seed-test-only"
    controller.asrModel = "existing-seed-profile"
    open_models(root)
    edit_provider(root, "asr", "bailian")
    assert item(root, "modelProviderField_apiKey").property("text") == ""
    key = set_provider_field(root, "apiKey", "bailian-test-only")
    set_provider_field(root, "apiHost", "example.cn-beijing.maas.aliyuncs.com")
    assert key.property("displayText") != "bailian-test-only"
    save_provider(root)
    assert controller.asrBackend == "volcengine"
    open_category(root, "audio")
    choose_model(root, "speechModelPicker", f"bailian:{MESSAGE_MODEL}")
    runtime = controller._runtime_settings()
    args = runtime.to_namespace()
    assert args.asr_model == [f"bailian={MESSAGE_MODEL}"]
    assert args.asr_option == ["bailian.api_key=bailian-test-only",
                               "bailian.api_host=example.cn-beijing.maas.aliyuncs.com"]
    assert "bailian-test-only" not in repr(runtime)
    practice = controller._practice_configuration()
    assert practice.asr.options == {"api_key": controller.bailianApiKey, "api_host": controller.bailianApiHost}
    choose_model(root, "speechModelPicker", "volcengine:existing-seed-profile")
    assert controller.asrModel == "existing-seed-profile"
    assert controller._runtime_settings().to_namespace().asr_option == ["volcengine.api_key=seed-test-only"]
    choose_model(root, "speechModelPicker", f"bailian:{MESSAGE_MODEL}")
    assert controller.asrModel == MESSAGE_MODEL
    assert controller._settings.value("asr/bailianApiKey") == "bailian-test-only"
    assert controller._settings.value("asr/volcengineApiKey") == "seed-test-only"


@pytest.mark.parametrize("inline_ui,initial", [({}, False), ({"llm/qwenThinkingEnabled": True}, True)],
                         indirect=["inline_ui"])
def test_dictation_preferences_follow_selected_text_model(inline_ui, initial):
    from PySide6.QtCore import QSettings

    controller, _, _, root, _ = inline_ui
    open_models(root)
    for provider in ("bailian", "volcengine"):
        edit_provider(root, "llm", provider)
        set_provider_field(root, "apiKey", f"{provider}-test-key")
        save_provider(root)
    open_category(root, "audio")
    choose_model(root, "speechTextModelPicker", "bailian:qwen3.8-max")
    picker = item(root, "speechTextModelPicker")
    switch = item(root, "qwenThinkingSwitch")
    assert picker.property("visible") and "qwen3.8-max" in picker.property("displayText")
    assert switch.property("visible") and switch.property("checked") is initial
    previous_request = controller._voice_llm_settings()
    click(root, "qwenThinkingSwitch")
    assert previous_request.qwen_thinking_enabled is initial
    assert controller._voice_llm_settings().qwen_thinking_enabled is not initial
    controller._settings.sync()
    saved = QSettings(controller._settings.fileName(), QSettings.IniFormat)
    assert saved.value("llm/qwenThinkingEnabled", type=bool) is not initial
    choose_model(root, "speechTextModelPicker", "volcengine:deepseek-v4-pro-ga-260813")
    assert controller.activeTextModel == "deepseek-v4-pro-ga-260813"
    assert not switch.property("visible") and controller.activeTextModel in picker.property("displayText")
    choose_model(root, "speechTextModelPicker", "bailian:qwen3.8-max")
    assert switch.property("visible") and switch.property("checked") is not initial
    assert controller.routedEditVariant == "hybrid_edit_v1"
    assert item(root, "routedEditVariantCombo").property("currentText") == "规则＋模型编辑（默认）"


def test_switch_online_model_services_restores_independent_credentials(inline_ui, tmp_path, monkeypatch):
    from PySide6.QtCore import QPointF, QSettings, Qt
    from PySide6.QtTest import QTest
    from proximic_ring.text_processing.service_profiles import TextModelCatalog

    controller, _, _, root, _ = inline_ui
    for key in ("DASHSCOPE_API_KEY", "ARK_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    controller.llmLocalServerPath = str(tmp_path / "missing-server")
    controller.llmLocalModelPath = str(tmp_path / "missing-model")
    assert controller._llm_settings().provider == "bailian" and controller.activeTextModel == "qwen3.8-max"
    assert controller.routedEditVariant == "hybrid_edit_v1"
    open_category(root, "audio")
    setup = item(root, "speechTextModelPickerSetup")
    assert setup.property("visible") and not item(root, "speechTextModelPicker").property("visible")
    point = setup.mapToScene(QPointF(setup.width() / 2, setup.height() / 2)).toPoint()
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(35)
    assert item(root, "modelCatalog").property("visible") and item(root, "modelCatalog").property("focusKind") == "llm"
    edit_provider(root, "llm", "bailian")
    set_provider_field(root, "apiKey", "qwen-test-key")
    set_provider_field(root, "baseUrl", "https://qwen.example.test/v1")
    save_provider(root)
    edit_provider(root, "llm", "volcengine")
    assert item(root, "modelProviderField_apiKey").property("text") == ""
    set_provider_field(root, "apiKey", "ark-test-key")
    save_provider(root)
    open_category(root, "audio")
    choose_model(root, "speechTextModelPicker", "volcengine:deepseek-v4-1-flash-260910")
    published = controller._llm_settings()
    assert published.provider == "volcengine" and published.api_key == "ark-test-key"
    assert published.api_key_env == "ARK_API_KEY"
    controller._settings.sync()
    saved = QSettings(controller._settings.fileName(), QSettings.IniFormat)
    reloaded = TextModelCatalog(saved)
    assert saved.value("llm/model") == published.model
    assert reloaded.resolve(reloaded.default_model_id()).api_key == published.api_key
    assert reloaded.default_model_id() == "volcengine:deepseek-v4-1-flash-260910"
    choose_model(root, "speechTextModelPicker", "bailian:qwen3.8-max")
    selected = controller._llm_settings()
    assert selected.model == "qwen3.8-max" and selected.api_key == "qwen-test-key"
    assert selected.base_url == "https://qwen.example.test/v1" and selected.api_key_env == "DASHSCOPE_API_KEY"
    choose_model(root, "speechTextModelPicker", "volcengine:deepseek-v4-1-flash-260910")
    selected = controller._llm_settings()
    assert selected.model == "deepseek-v4-1-flash-260910" and selected.api_key == "ark-test-key"

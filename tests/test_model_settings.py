from test_inline_ui import inline_ui


def _add_text_model(settings, name):
    provider = settings.save("llm", "", {"name": name, "adapter": "openai", "baseUrl": "https://example.test/v1",
                                         "apiKey": "synthetic-key"}, [{"name": name}])
    assert provider, settings.error
    return settings.details("llm", provider)["models"][0]["id"]


def test_settings_route_independent_models_and_share_the_screen_context_selection(inline_ui, monkeypatch, tmp_path):
    controller, *_ = inline_ui
    settings = controller.modelSettings
    speech = _add_text_model(settings, "speech-model")
    keyboard = _add_text_model(settings, "keyboard-model")
    notes = _add_text_model(settings, "notes-model")
    server = tmp_path / "llama-server"
    gguf = tmp_path / "test.gguf"
    server.touch()
    gguf.touch()
    local = settings.save("llm", "", {"name": "Local OCR", "adapter": "local", "localServerPath": str(server)},
                          [{"name": "ocr-model", "path": str(gguf)}])
    ocr = settings.details("llm", local)["models"][0]["id"]

    assert settings.select("speechText", speech)
    assert controller._voice_llm_settings().model == "speech-model"
    assert controller._keyboard_polish._settings().model == "speech-model"
    assert settings.select("keyboard", keyboard)
    assert settings.select("notesText", notes)
    assert settings.select("ocr", ocr)
    assert controller._keyboard_polish._settings().model == "keyboard-model"
    assert controller._voice_note_configuration()[2].model == "notes-model"

    worker = controller._text_processing_worker
    monkeypatch.setattr(worker, "capture_context", lambda *args, **kwargs: object())
    monkeypatch.setattr(worker, "prepare_context", lambda capture, profile, **options: profile)
    controller.ocrContextEnabled = True
    controller._prefetch_voice_capture(None, inline=True, verified=True)
    selected = controller._prepare_keyboard_polish_screen_context(None, cancelled=lambda: False)
    assert selected == controller._voice_capture["model_context"]
    assert (selected.model, selected.local_model_path, selected.local_auto_start) == ("ocr-model", str(gguf), True)


def test_asr_model_choices_keep_recorded_notes_independent_of_live_speech(inline_ui):
    controller, *_ = inline_ui
    settings = controller.modelSettings
    providers = {row["id"]: row for row in settings.asr.entries()}
    sensevoice = next(model_id for model_id, row in providers.items() if row["provider"] == "streaming_sensevoice")
    nano = next(model_id for model_id, row in providers.items() if row["provider"] == "funasr_nano")
    assert settings.select("speech", sensevoice)
    assert settings.select("notesAsr", nano)
    assert controller.asrBackend == "streaming_sensevoice"
    backend, asr, _ = controller._voice_note_configuration()
    assert backend == "funasr_nano" and asr.options["final_redecode"] == "true"

    controller._voice_runtime_ready = True
    assert settings.selections["speech"]["locked"]
    assert not settings.select("speech", nano)
    assert settings.select("notesAsr", "")
    assert controller._voice_note_configuration()[0] == "streaming_sensevoice"

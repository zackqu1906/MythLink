from pathlib import Path

import pytest

from proximic_ring.asr.backends.bailian import MESSAGE_MODEL, STREAMING_MODEL
from proximic_ring.asr.backends.funasr_nano import DEFAULT_MODEL as NANO_MODEL
from proximic_ring.asr.model_catalog import AsrModelCatalog


class Store(dict):
    value = dict.get
    setValue = dict.__setitem__


def test_local_models_can_be_selected_before_the_checkpoint_download(monkeypatch):
    from proximic_ring.asr import model_catalog

    monkeypatch.delenv("VOLC_ASR_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(model_catalog, "cached_modelscope_snapshot", lambda _: None)
    catalog = AsrModelCatalog(Store())
    providers = {provider["id"]: provider for provider in catalog.providers()}
    assert providers["streaming_sensevoice"]["configured"] is True
    assert providers["bailian"]["configured"] is False
    assert catalog.legacy_id() == "streaming_sensevoice:iic/SenseVoiceSmall"
    assert [entry["local"] for entry in catalog.entries()] == [True, True]
    assert catalog.details("streaming_sensevoice")["models"][0]["installed"] is False
    backend, settings = catalog.resolve(catalog.legacy_id())
    assert backend == "streaming_sensevoice" and settings.model == "iic/SenseVoiceSmall"


def test_cloud_profiles_preserve_adapter_model_and_credentials():
    store = Store({"asr/backend": "volcengine", "asr/model": "saved-seed-alias",
                   "asr/volcengineApiKey": "volcano-fixture", "asr/language": "yue"})
    catalog = AsrModelCatalog(store)
    old = catalog.legacy_id()
    assert old == "volcengine:saved-seed-alias"
    assert catalog.save("bailian", {"apiKey": "bailian-fixture", "apiHost": "dashscope.aliyuncs.com"},
                        [{"name": STREAMING_MODEL}, {"name": MESSAGE_MODEL}]) == "bailian"
    entries = catalog.entries()
    assert {row["model"] for row in entries if row["provider"] == "bailian"} == {STREAMING_MODEL, MESSAGE_MODEL}
    assert "fixture" not in repr(entries)
    selected = f"bailian:{MESSAGE_MODEL}"
    backend, settings = catalog.apply_legacy(selected)
    assert backend == "bailian" and settings.model == MESSAGE_MODEL and settings.language == "yue"
    assert settings.options == {"api_key": "bailian-fixture", "api_host": "dashscope.aliyuncs.com"}
    assert catalog.legacy_id() == selected and store["asr/model"] == MESSAGE_MODEL
    assert store["asr/models/volcengine"] == "saved-seed-alias"
    assert catalog.resolve(old)[1].options == {"api_key": "volcano-fixture"}


def test_used_models_are_protected_and_invalid_cloud_fields_do_not_save():
    store = Store({"asr/bailianApiKey": "original", "asr/bailianApiHost": "dashscope.aliyuncs.com"})
    catalog = AsrModelCatalog(store)
    active = f"bailian:{MESSAGE_MODEL}"
    with pytest.raises(ValueError, match="正在使用"):
        catalog.save("bailian", {"apiKey": "changed"}, [{"name": STREAMING_MODEL}], used_model_ids={active})
    with pytest.raises(ValueError, match="API Host"):
        catalog.save("bailian", {"apiKey": "changed", "apiHost": "https://other.example"}, [{"name": MESSAGE_MODEL}])
    with pytest.raises(ValueError, match="支持"):
        catalog.save("bailian", {}, [{"name": "invented-asr-model"}])
    assert store["asr/bailianApiKey"] == "original"
    assert catalog.resolve(active)[1].model == MESSAGE_MODEL
    catalog.save("bailian", {"apiKey": "changed"}, [{"name": MESSAGE_MODEL}], used_model_ids={active})
    assert catalog.resolve(active)[1].options["api_key"] == "changed"


def test_local_custom_checkpoint_round_trip_preserves_global_runtime_settings(tmp_path):
    qt = pytest.importorskip("PySide6.QtCore")
    filename = str(tmp_path / "settings.ini")
    store = qt.QSettings(filename, qt.QSettings.Format.IniFormat)
    checkpoint = tmp_path / "custom-weights"
    checkpoint.mkdir()
    runtime = tmp_path / "runtime-source"
    runtime.mkdir()
    store.setValue("asr/device", "cuda:0")
    store.setValue("asr/funasrNanoHotwords", "甲，乙;甲")
    provider = "funasr_nano"
    catalog = AsrModelCatalog(store)
    catalog.save(provider, {"repo": str(runtime)}, [
        {"name": NANO_MODEL}, {"name": "local-checkpoint", "label": "自定义权重", "path": str(checkpoint)},
    ])
    model_id = f"{provider}:local-checkpoint"
    catalog.apply_legacy(model_id)
    store.sync()
    restored = AsrModelCatalog(qt.QSettings(filename, qt.QSettings.Format.IniFormat))
    assert restored.legacy_id() == model_id
    backend, settings = restored.resolve(model_id)
    assert backend == provider and Path(settings.model) == checkpoint
    assert settings.device == "cuda:0" and settings.options == {
        "repo": str(runtime), "final_redecode": "false",
    }
    assert restored.resolve(f"{provider}:{NANO_MODEL}")[1].model is None
    assert restored.details(provider)["models"][1]["installed"] is True

import json

import pytest
from PySide6.QtCore import QSettings

from proximic_ring.text_processing.llm import OpenAICompatibleTextProcessor
from proximic_ring.text_processing.local_server import DEFAULT_LOCAL_BASE_URL, DEFAULT_LOCAL_MODEL
from proximic_ring.text_processing.model import ARK_DEEPSEEK_FLASH_MODEL
from proximic_ring.text_processing.service_profiles import TextModelCatalog, load_service


class Store(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value

    def contains(self, key):
        return key in self


def test_legacy_active_provider_and_ark_ocr_keep_independent_credentials_after_restart(tmp_path):
    file = str(tmp_path / "settings.ini")
    store = QSettings(file, QSettings.Format.IniFormat)
    for key, value in {
        "llm/provider": "bailian", "llm/model": "qwen-custom", "llm/baseUrl": "https://qwen.test/v1",
        "llm/apiKeyEnv": "QWEN_TEST_ENV", "llm/apiKey": "active-qwen-secret",
        "llm/profiles/volcengine/baseUrl": "https://ark.test/api/v3",
        "llm/profiles/volcengine/apiKey": "archived-ark-secret",
        "llm/profiles/volcengine/model": "ark-custom",
    }.items():
        store.setValue(key, value)
    first = TextModelCatalog(store)
    store.sync()
    restored = TextModelCatalog(QSettings(file, QSettings.Format.IniFormat))

    assert first.default_model_id() == restored.default_model_id()
    assert first.ocr_model_id() == restored.ocr_model_id()
    default = restored.resolve(restored.default_model_id(), enabled=False, timeout_s=9, qwen_thinking_enabled=True)
    assert (default.provider, default.model, default.base_url, default.api_key, default.api_key_env) == (
        "bailian", "qwen-custom", "https://qwen.test/v1", "active-qwen-secret", "QWEN_TEST_ENV")
    assert not default.enabled and default.timeout_s == 9 and default.qwen_thinking_enabled
    ocr = restored.resolve(restored.ocr_model_id())
    assert (ocr.provider, ocr.model, ocr.base_url, ocr.api_key) == (
        "volcengine", ARK_DEEPSEEK_FLASH_MODEL, "https://ark.test/api/v3", "archived-ark-secret")
    assert "ark-custom" in {row["model"] for row in restored.details("volcengine")["models"]}
    public = json.dumps({"providers": restored.providers(), "entries": restored.entries(configured_only=False)})
    assert "active-qwen-secret" not in public and "archived-ark-secret" not in public
    assert restored.details("volcengine")["apiKey"] == "archived-ark-secret"


def test_legacy_local_selection_recovers_prior_cloud_profile_without_turning_it_into_default():
    store = Store({"llm/provider": "local", "llm/lastOnlineProvider": "bailian",
                   "llm/baseUrl": "https://cloud-gateway.test/v1", "llm/model": "qwen-older",
                   "llm/apiKey": "prior-cloud-secret", "llm/localModelPath": "/test/model.gguf"})
    catalog = TextModelCatalog(store)
    local = catalog.resolve(catalog.default_model_id())
    assert (local.provider, local.model, local.base_url, local.api_key, local.local_model_path) == (
        "local", DEFAULT_LOCAL_MODEL, DEFAULT_LOCAL_BASE_URL, "", "/test/model.gguf")
    prior_online = catalog.resolve(catalog.last_online_model_id())
    assert (prior_online.provider, prior_online.base_url, prior_online.model, prior_online.api_key) == (
        "bailian", "https://cloud-gateway.test/v1", "qwen-older", "prior-cloud-secret")
    assert "prior-cloud-secret" not in json.dumps(catalog.details("openai"))


def test_custom_compatible_provider_can_add_and_edit_multiple_models_without_changing_their_ids(monkeypatch):
    store = Store()
    catalog = TextModelCatalog(store)
    assert {item["id"] for item in catalog.details("")["adapters"]} == {"local", "openai", "bailian", "volcengine"}
    provider = catalog.save("", {"name": "自建网关", "baseUrl": "https://models.test/v1", "adapter": "openai",
        "apiKeyEnv": "MYTHLINK_CATALOG_TEST_KEY", "models": [{"model": "family/v1", "name": "工作"}, "family/v2"]})
    model, second = catalog.details(provider)["models"]
    assert model["id"] != second["id"] and model["name"] == "工作"
    assert not any(row["providerId"] == provider for row in catalog.entries())
    monkeypatch.setenv("MYTHLINK_CATALOG_TEST_KEY", "fixture-key")
    assert [row["id"] for row in catalog.entries() if row["providerId"] == provider] == [model["id"], second["id"]]

    catalog.set_default_model(model["id"])
    catalog.save(provider, {"name": "新网关", "apiKey": "new-provider-secret", "models": [
        {**model, "model": "family/v3"}, second]})
    restored = TextModelCatalog(store)
    assert restored.default_model_id() == model["id"] and restored.last_online_model_id() == model["id"]
    assert restored.resolve(model["id"]).model == "family/v3"
    assert restored.resolve(second["id"]).api_key == "new-provider-secret"
    assert restored.details("openai")["apiKey"] == ""
    assert load_service(store).model == "family/v3"  # Existing active-field callers still see the selection.
    restored.save(provider, {"name": "仅更名"})
    assert restored.resolve(model["id"]).api_key == "new-provider-secret"
    restored.save(provider, {"apiKey": ""})
    assert restored.resolve(model["id"]).api_key == ""
    assert restored.details("openai")["branded"]
    restored.save("openai", {"baseUrl": "https://relay.example.test/v1"})
    assert not restored.details("openai")["branded"]


def test_edit_and_removal_reject_model_references_without_partially_persisting():
    store = Store()
    catalog = TextModelCatalog(store)
    provider = catalog.save("", {"name": "测试服务", "baseUrl": "http://localhost:12345/v1", "models": ["one", "two"]})
    first, second = catalog.details(provider)["models"]
    before = dict(store)

    with pytest.raises(ValueError, match="正在使用"):
        catalog.save(provider, {"models": [second]}, used_model_ids=[first["id"]])
    with pytest.raises(ValueError, match="正在使用"):
        catalog.remove(provider, used_model_ids=[second["id"]])
    with pytest.raises(ValueError, match="不相同"):
        catalog.save(provider, {"name": "未保存的改动", "models": ["duplicate", "duplicate"]})
    with pytest.raises(ValueError, match="有效"):
        catalog.save(provider, {"baseUrl": "https://user:secret@bad.test/v1"})
    with pytest.raises(ValueError, match="预设"):
        catalog.remove("volcengine")
    assert dict(store) == before
    assert catalog.details(provider)["name"] == "测试服务"

    catalog.set_default_model(first["id"])
    with pytest.raises(ValueError, match="正在使用"):
        catalog.remove(provider)
    catalog.set_default_model(catalog.ocr_model_id())
    assert catalog.remove(provider) and not catalog.remove(provider)
    assert catalog.resolve(first["id"]) is None
    assert catalog.resolve(catalog.default_model_id()).model == ARK_DEEPSEEK_FLASH_MODEL


def test_local_installer_path_updates_resolve_lazily_and_gguf_models_are_isolated(tmp_path):
    server, first, second = (tmp_path / name for name in ("llama-server", "first.gguf", "second.gguf"))
    for file in (server, first, second):
        file.touch()
    store = Store({"llm/localServerPath": str(server), "llm/localModelPath": str(first)})
    catalog = TextModelCatalog(store)
    built_in = catalog.details("local")
    bundled_id = built_in["models"][0]["id"]
    catalog.save("local", built_in)
    assert catalog.resolve(bundled_id).base_url == DEFAULT_LOCAL_BASE_URL
    store.setValue("llm/localModelPath", str(second))
    assert catalog.resolve(bundled_id).local_model_path == str(second)

    provider = catalog.save("", {"name": "两套本地模型", "adapter": "local", "models": [
        {"model": "first", "localModelPath": str(first)}, {"model": "second", "localModelPath": str(second)}]})
    a, b = catalog.details(provider)["models"]
    original, other = catalog.resolve(a["id"]), catalog.resolve(b["id"])
    assert {original.local_model_path, other.local_model_path} == {str(first), str(second)}
    assert len({original.base_url, other.base_url, DEFAULT_LOCAL_BASE_URL}) == 3
    assert all(item["configured"] for item in catalog.entries() if item["providerId"] == provider)
    assert {row["id"] for row in catalog.entries() if row["providerId"] == provider} == {a["id"], b["id"]}
    assert TextModelCatalog(store).resolve(a["id"]).base_url == original.base_url

    live_ports, stopped = [], []

    class Server:
        def __init__(self, *, base_url, **_):
            live_ports.append(base_url)
            self.base_url = base_url

        def ensure_running(self):
            pass

        def stop_started_process(self):
            stopped.append(self.base_url)

    processor = OpenAICompatibleTextProcessor(local_server_factory=Server)
    processor._ensure_local_server(original)
    catalog.set_default_model(b["id"])
    processor._ensure_local_server(catalog.resolve(catalog.default_model_id()))
    catalog.save(provider, {"models": [{**a, "localModelPath": str(second)}, b]})
    changed = catalog.resolve(a["id"])
    processor._ensure_local_server(changed)
    assert original.local_model_path == str(first) and changed.local_model_path == str(second)
    assert len(set(live_ports)) == 3 and stopped == []
    processor.close()
    assert stopped == live_ports

"""Persist text model providers, model choices, and legacy settings."""
from dataclasses import replace
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .local_server import (
    DEFAULT_LOCAL_BASE_URL, DEFAULT_LOCAL_CONTEXT_SIZE, DEFAULT_LOCAL_MODEL, DEFAULT_LOCAL_MODEL_PATH,
    DEFAULT_LOCAL_REASONING, DEFAULT_LOCAL_SERVER_PATH,
)
from .model import (
    ARK_DEEPSEEK_FLASH_MODEL, DEFAULT_ARK_API_KEY_ENV, DEFAULT_ARK_BASE_URL, DEFAULT_ARK_DOUBAO_MODEL, DEFAULT_ARK_MODEL,
    DEFAULT_BAILIAN_API_KEY_ENV, DEFAULT_BAILIAN_BASE_URL, DEFAULT_QWEN_MODEL,
    LLM_PROVIDER_BAILIAN, LLM_PROVIDER_LOCAL, LLM_PROVIDER_OPENAI,
    LLM_PROVIDER_VOLCENGINE, LLMSettings, normalize_llm_provider,
)


_DEFAULTS = {
    LLM_PROVIDER_BAILIAN: (DEFAULT_BAILIAN_BASE_URL, DEFAULT_QWEN_MODEL, DEFAULT_BAILIAN_API_KEY_ENV),
    LLM_PROVIDER_VOLCENGINE: (DEFAULT_ARK_BASE_URL, DEFAULT_ARK_MODEL, DEFAULT_ARK_API_KEY_ENV),
    LLM_PROVIDER_LOCAL: (DEFAULT_LOCAL_BASE_URL, DEFAULT_LOCAL_MODEL, ""),
    LLM_PROVIDER_OPENAI: ("https://api.openai.com/v1", "gpt-5.6-luna", "OPENAI_API_KEY"),
}
_FIELDS = {"baseUrl": "base_url", "model": "model", "apiKeyEnv": "api_key_env", "apiKey": "api_key"}


def _read(store, provider, prefix):
    url, model, key_env = _DEFAULTS[provider]
    default = LLMSettings(provider=provider, enabled=True, base_url=url, model=model, api_key_env=key_env)
    values = {attr: str(store.value(f"{prefix}/{key}", getattr(default, attr)) or "").strip()
              for key, attr in _FIELDS.items()}
    if provider == LLM_PROVIDER_VOLCENGINE and values["model"] == "deepseek-v4-flash-260425":
        values["model"] = DEFAULT_ARK_MODEL
    return replace(default, **values)


def _write(store, prefix, profile):
    for key, attr in _FIELDS.items():
        store.setValue(f"{prefix}/{key}", getattr(profile, attr))


def editable_service_profiles(store, active):
    """Read the editable fields without activating a different inference service."""
    return {provider: {key: getattr(profile, attr) for key, attr in _FIELDS.items()}
            for provider in _DEFAULTS
            for profile in [active if active.provider == provider
                            else _read(store, provider, f"llm/profiles/{provider}")]}


def update_inactive_service(store, provider, field, value):
    if provider not in _DEFAULTS or field not in _FIELDS or provider == LLM_PROVIDER_LOCAL:
        raise ValueError("Unknown editable service field")
    store.setValue(f"llm/profiles/{provider}/{field}", value.strip())


def screen_context_service(store, *, timeout_s: float) -> LLMSettings:
    """Use the current Ark credentials for screen OCR, without switching the editor."""
    prefix = ("llm" if store.value("llm/provider") == LLM_PROVIDER_VOLCENGINE
              else f"llm/profiles/{LLM_PROVIDER_VOLCENGINE}")
    ark = _read(store, LLM_PROVIDER_VOLCENGINE, prefix)
    return replace(ark, model=ARK_DEEPSEEK_FLASH_MODEL, timeout_s=timeout_s)


def select_service(store, provider, previous):
    """Archive the outgoing profile before exposing the new active fields."""
    if previous.provider != LLM_PROVIDER_LOCAL:
        _write(store, f"llm/profiles/{previous.provider}", previous)
        store.setValue("llm/lastOnlineProvider", previous.provider)
    active = _read(store, provider, f"llm/profiles/{provider}")
    _write(store, "llm", active)
    store.setValue("llm/provider", provider)
    if provider != LLM_PROVIDER_LOCAL:
        store.setValue("llm/lastOnlineProvider", provider)
    return active


def load_service(store):
    provider = str(store.value("llm/provider", "") or "").strip()
    url = str(store.value("llm/baseUrl", "") or "").strip()
    # Older builds sometimes kept the previous online profile in the active
    # fields while local was selected. Recover it before replacing those fields.
    try:
        host = urlsplit(url).hostname
    except ValueError:
        # Keep malformed custom addresses editable in Settings.
        host = None
    inferred = (LLM_PROVIDER_LOCAL if host in {"127.0.0.1", "::1", "localhost"} else
                LLM_PROVIDER_VOLCENGINE if host == "ark.cn-beijing.volces.com" else
                LLM_PROVIDER_OPENAI if url else LLM_PROVIDER_BAILIAN)
    active_provider = normalize_llm_provider(provider or inferred)
    prefix = "llm" if provider or url else f"llm/profiles/{active_provider}"
    active = _read(store, active_provider, prefix)
    if not store.contains("llm/separateProfilesV1"):
        if active.provider == LLM_PROVIDER_LOCAL and url and inferred != LLM_PROVIDER_LOCAL:
            active = select_service(store, LLM_PROVIDER_LOCAL, _read(store, inferred, "llm"))
        elif active.provider == LLM_PROVIDER_VOLCENGINE and active.model.lower().startswith("deepseek"):
            active = select_service(store, LLM_PROVIDER_BAILIAN, active)
        else:
            _write(store, "llm", active)
            store.setValue("llm/provider", active.provider)
        store.setValue("llm/separateProfilesV1", True)
    return active


_CATALOG_KEY = "llm/textModelCatalogV1"
_PROVIDER_NAMES = {
    LLM_PROVIDER_BAILIAN: "阿里云百炼",
    LLM_PROVIDER_VOLCENGINE: "火山方舟",
    LLM_PROVIDER_OPENAI: "OpenAI 兼容服务",
    LLM_PROVIDER_LOCAL: "本地 GGUF",
}
_ARK_OCR_ID = f"{LLM_PROVIDER_VOLCENGINE}:{ARK_DEEPSEEK_FLASH_MODEL}"
_BUNDLED_LOCAL_ID = f"{LLM_PROVIDER_LOCAL}:{DEFAULT_LOCAL_MODEL}"
_LEGACY_LOCAL_PORT = urlsplit(DEFAULT_LOCAL_BASE_URL).port


def _http_endpoint(value):
    try:
        url = urlsplit(value)
        port = url.port
        return (url.scheme in {"https", "http"} and bool(url.hostname) and (port is None or port > 0)
                and not (url.username or url.password or url.query or url.fragment)
                and not any(character.isspace() for character in value))
    except ValueError:
        return False


class TextModelCatalog:
    """Keep provider credentials separate from model choices exposed to UI."""

    def __init__(self, store):
        self._store = store
        encoded = store.value(_CATALOG_KEY, "")
        try:
            saved = json.loads(encoded)
        except (TypeError, ValueError):
            saved = None
        if (isinstance(saved, dict) and isinstance(saved.get("defaultModelId"), str)
                and isinstance(saved.get("lastOnlineModelId"), str) and isinstance(saved.get("nextLocalPort"), int)
                and isinstance(saved.get("providers"), list) and saved["providers"]):
            self._data = saved
        else:
            self._data = self._migrate()
            if not encoded:
                self._persist()

    def _migrate(self):
        store = self._store
        legacy_provider = str(store.value("llm/provider", "") or "").strip().lower()
        legacy_url = str(store.value("llm/baseUrl", "") or "").strip()
        last_online = str(store.value("llm/lastOnlineProvider", "") or "").strip().lower()
        host = urlsplit(legacy_url).hostname if _http_endpoint(legacy_url) else None
        if host in {"127.0.0.1", "::1", "localhost"}:
            inferred = LLM_PROVIDER_LOCAL
        elif host == urlsplit(DEFAULT_ARK_BASE_URL).hostname:
            inferred = LLM_PROVIDER_VOLCENGINE
        elif host == urlsplit(DEFAULT_BAILIAN_BASE_URL).hostname or not legacy_url:
            inferred = LLM_PROVIDER_BAILIAN
        elif last_online in _PROVIDER_NAMES and last_online != LLM_PROVIDER_LOCAL:
            inferred = last_online
        else:
            inferred = LLM_PROVIDER_OPENAI
        active_adapter = legacy_provider if legacy_provider in _PROVIDER_NAMES else inferred
        stale_online = active_adapter == LLM_PROVIDER_LOCAL and bool(legacy_url) and inferred != LLM_PROVIDER_LOCAL
        active_prefix = ("llm" if (legacy_provider or legacy_url) and not stale_online
                         else f"llm/profiles/{active_adapter}")
        active = _read(store, active_adapter, active_prefix)
        recovered = _read(store, inferred, "llm") if stale_online else None
        presets = {
            LLM_PROVIDER_VOLCENGINE: (DEFAULT_ARK_MODEL, ARK_DEEPSEEK_FLASH_MODEL, DEFAULT_ARK_DOUBAO_MODEL),
            LLM_PROVIDER_BAILIAN: (DEFAULT_QWEN_MODEL,),
        }
        providers, primary = [], {}
        for adapter, name in _PROVIDER_NAMES.items():
            if active.provider == adapter:
                profile = active
            elif recovered is not None and recovered.provider == adapter:
                profile = recovered
            else:
                profile = _read(store, adapter, f"llm/profiles/{adapter}")
            local = adapter == LLM_PROVIDER_LOCAL
            selected = DEFAULT_LOCAL_MODEL if local else profile.model or _DEFAULTS[adapter][1]
            models = [dict(id=f"{adapter}:{model}", model=model, name=model, localModelPath="",
                           **({"localPort": _LEGACY_LOCAL_PORT} if local else {}))
                      for model in dict.fromkeys((selected, *presets.get(adapter, ())))]
            primary[adapter] = models[0]["id"]
            providers.append(dict(id=adapter, name=name, adapter=adapter, builtin=True, models=models,
                                  baseUrl=DEFAULT_LOCAL_BASE_URL if local else profile.base_url,
                                  apiKeyEnv="" if local else profile.api_key_env,
                                  apiKey="" if local else profile.api_key, localServerPath=""))
        last = recovered.provider if recovered is not None else last_online
        if active.provider != LLM_PROVIDER_LOCAL:
            last = active.provider
        elif last not in _PROVIDER_NAMES or last == LLM_PROVIDER_LOCAL:
            last = LLM_PROVIDER_BAILIAN
        return {"providers": providers, "defaultModelId": primary[active.provider],
                "lastOnlineModelId": primary[last], "nextLocalPort": _LEGACY_LOCAL_PORT + 1}

    def _persist(self):
        self._store.setValue(_CATALOG_KEY, json.dumps(self._data, ensure_ascii=False, separators=(",", ":")))

    def _provider(self, provider_id):
        return next((provider for provider in self._data["providers"] if provider["id"] == provider_id), None)

    def _model(self, model_id):
        for provider in self._data["providers"]:
            for model in provider["models"]:
                if model["id"] == model_id:
                    return provider, model
        return None

    def default_model_id(self):
        return self._data["defaultModelId"]

    def last_online_model_id(self):
        return self._data["lastOnlineModelId"]

    def ocr_model_id(self):
        return _ARK_OCR_ID

    def _settings(self, provider, model):
        adapter = provider["adapter"]
        if adapter != LLM_PROVIDER_LOCAL:
            return LLMSettings(enabled=True, provider=adapter, model=model["model"], base_url=provider["baseUrl"],
                               api_key_env=provider["apiKeyEnv"], api_key=provider["apiKey"])
        server = provider["localServerPath"] or self._store.value("llm/localServerPath", DEFAULT_LOCAL_SERVER_PATH)
        path = model["localModelPath"]
        if not path and model["id"] == _BUNDLED_LOCAL_ID:
            path = self._store.value("llm/localModelPath", DEFAULT_LOCAL_MODEL_PATH)
        return LLMSettings(enabled=True, provider=adapter, model=model["model"], api_key_env="",
                           base_url=f"http://127.0.0.1:{model['localPort']}/v1", local_auto_start=True,
                           local_server_path=str(server or ""), local_model_path=str(path or ""),
                           local_context_size=DEFAULT_LOCAL_CONTEXT_SIZE, local_reasoning=DEFAULT_LOCAL_REASONING)

    def resolve(self, model_id, **runtime_options):
        entry = self._model(model_id)
        return replace(self._settings(*entry), **runtime_options) if entry is not None else None

    @staticmethod
    def _configured(settings):
        if not settings.model or not _http_endpoint(settings.base_url):
            return False
        if settings.provider == LLM_PROVIDER_LOCAL:
            try:
                return all(path and Path(path).expanduser().is_file()
                           for path in (settings.local_server_path, settings.local_model_path))
            except (OSError, RuntimeError, ValueError):
                return False
        if settings.api_key or settings.api_key_env and os.environ.get(settings.api_key_env, "").strip():
            return True
        return settings.provider == LLM_PROVIDER_OPENAI and not settings.api_key_env

    def _card(self, provider):
        models = [{"id": m["id"], "name": m["name"], "model": m["model"],
                   "configured": self._configured(self._settings(provider, m))} for m in provider["models"]]
        address = provider["baseUrl"]
        branded = provider["id"] != LLM_PROVIDER_OPENAI or (
            _http_endpoint(address) and urlsplit(address).hostname == "api.openai.com")
        return {"id": provider["id"], "name": provider["name"], "adapter": provider["adapter"],
                "local": provider["adapter"] == LLM_PROVIDER_LOCAL, "builtin": provider["builtin"],
                "configured": any(model["configured"] for model in models), "models": models, "branded": branded}

    def providers(self):
        return [self._card(provider) for provider in self._data["providers"]]

    def details(self, provider_id):
        adapters = [{"id": adapter, "label": name, "local": adapter == LLM_PROVIDER_LOCAL}
                    for adapter, name in _PROVIDER_NAMES.items()]
        if not provider_id:
            return dict(id="", name="", adapter=LLM_PROVIDER_OPENAI, local=False, builtin=False, configured=False,
                        models=[], baseUrl="", apiKeyEnv="", apiKey="", localServerPath="", adapters=adapters)
        provider = self._provider(provider_id)
        if provider is None:
            return {}
        card = self._card(provider)
        details = {**card, **{key: provider[key] for key in ("baseUrl", "apiKeyEnv", "apiKey", "localServerPath")},
                   "adapters": adapters}
        if card["local"] and provider["models"]:
            details["localServerPath"] = self._settings(provider, provider["models"][0]).local_server_path
            for raw, model in zip(provider["models"], details["models"]):
                model["localModelPath"] = self._settings(provider, raw).local_model_path
        return details

    def entries(self, *, configured_only=True):
        return [dict(**model, label=f"{provider['name']} · {model['name']}", providerId=provider["id"],
                     adapter=provider["adapter"], local=provider["local"], ocrCapable=model["configured"])
                for provider in self.providers() for model in provider["models"]
                if model["configured"] or not configured_only]

    def _check_removed_models(self, removed, used_model_ids):
        used = {self.default_model_id(), self.ocr_model_id(), *used_model_ids}
        if removed & used:
            raise ValueError("请先更换正在使用的模型")

    def _sync_legacy_default(self):
        profile = self.resolve(self.default_model_id())
        if profile is None:
            return
        _write(self._store, "llm", profile)
        self._store.setValue("llm/provider", profile.provider)
        if profile.provider != LLM_PROVIDER_LOCAL:
            self._store.setValue("llm/lastOnlineProvider", profile.provider)

    def set_default_model(self, model_id):
        entry = self._model(model_id)
        if entry is None:
            raise ValueError("找不到该模型")
        self._data["defaultModelId"] = model_id
        if entry[0]["adapter"] != LLM_PROVIDER_LOCAL:
            self._data["lastOnlineModelId"] = model_id
        self._persist()
        self._sync_legacy_default()

    def save(self, provider_id, data, *, used_model_ids=()):
        previous = self._provider(provider_id) if provider_id else None
        if provider_id and previous is None:
            raise ValueError("找不到该服务商")
        if previous is None:
            provider_id = uuid4().hex
        original = previous or self.details("")
        provider = {field: str(data.get(field, original[field]) or "").strip()
                    for field in ("name", "adapter", "baseUrl", "apiKeyEnv", "apiKey", "localServerPath")}
        adapter = provider["adapter"]
        if adapter not in _PROVIDER_NAMES or previous and adapter != previous["adapter"]:
            raise ValueError("请选择受支持的服务类型")
        if not provider["name"]:
            raise ValueError("请填写服务商名称")
        local = adapter == LLM_PROVIDER_LOCAL
        if local:
            provider.update(baseUrl=DEFAULT_LOCAL_BASE_URL, apiKeyEnv="", apiKey="")
            if (previous and not previous["localServerPath"]
                    and provider["localServerPath"] == self._settings(previous, previous["models"][0]).local_server_path):
                provider["localServerPath"] = ""
        elif not _http_endpoint(provider["baseUrl"]):
            raise ValueError("请填写有效的 HTTP 或 HTTPS 服务地址")
        provider.update(id=provider_id, builtin=original["builtin"])

        previous_models = {model["id"]: model for model in original["models"]}
        same_code = {model["model"]: model["id"] for model in original["models"]}
        next_local_port = self._data["nextLocalPort"]
        models, used_ids, codes = [], set(), set()
        configured_models = data.get("models", original["models"])
        if not isinstance(configured_models, (list, tuple)):
            raise ValueError("请提供模型列表")
        for item in configured_models:
            if isinstance(item, str):
                item = {"model": item}
            if not isinstance(item, dict):
                raise ValueError("模型配置无效")
            code = str(item.get("model", "") or "").strip()
            if not code or code in codes:
                raise ValueError("请填写各不相同的模型标识")
            model_id = str(item.get("id", "") or same_code.get(code, ""))
            if model_id and (model_id not in previous_models or model_id in used_ids):
                raise ValueError("模型配置已变化，请重新打开服务商设置")
            old_model = previous_models.get(model_id, {})
            model_id = model_id or uuid4().hex
            model = dict(id=model_id, model=code, name=str(item.get("name", old_model.get("name", "")) or "").strip() or code,
                         localModelPath="")
            if local:
                path = str(item.get("localModelPath", old_model.get("localModelPath", "")) or "").strip()
                if (old_model and not old_model["localModelPath"]
                        and path == self._settings(original, old_model).local_model_path):
                    path = ""
                model["localModelPath"] = path
                model["localPort"] = old_model.get("localPort", next_local_port)
                if not old_model or not self._same_local_runtime(original, old_model, provider, model):
                    if next_local_port >= 65536:
                        raise ValueError("本地模型端口已用完")
                    model["localPort"] = next_local_port
                    next_local_port += 1
            models.append(model)
            used_ids.add(model_id)
            codes.add(code)
        self._check_removed_models(previous_models.keys() - used_ids, used_model_ids)
        if not models:
            raise ValueError("请至少添加一个模型")
        provider["models"] = models
        if previous is None:
            self._data["providers"].append(provider)
        else:
            self._data["providers"][self._data["providers"].index(previous)] = provider
        self._data["nextLocalPort"] = next_local_port
        if self.last_online_model_id() not in used_ids and self.last_online_model_id() in previous_models:
            self._data["lastOnlineModelId"] = ""
        self._persist()
        if self.default_model_id() in used_ids:
            self._sync_legacy_default()
        return provider_id

    def _same_local_runtime(self, previous, old_model, provider, model):
        old, new = self._settings(previous, old_model), self._settings(provider, model)
        return (old.model, old.local_server_path, old.local_model_path) == (new.model, new.local_server_path, new.local_model_path)

    def remove(self, provider_id, *, used_model_ids=()):
        provider = self._provider(provider_id)
        if provider is None:
            return False
        if provider["builtin"]:
            raise ValueError("预设服务商可以编辑，不能删除")
        removed = {model["id"] for model in provider["models"]}
        self._check_removed_models(removed, used_model_ids)
        self._data["providers"].remove(provider)
        if self.last_online_model_id() in removed:
            self._data["lastOnlineModelId"] = ""
        self._persist()
        return True

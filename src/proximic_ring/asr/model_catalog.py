"""The configurable speech models supported by the desktop ASR adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path

from ..runtime_paths import resource_root
from .backends.bailian import MESSAGE_MODEL, STREAMING_MODEL, _inference_url
from .backends.funasr_nano import DEFAULT_MODEL as NANO_MODEL, resolve_model as resolve_nano_model
from .factory import ASRBackendSettings
from .funasr_compat import cached_modelscope_snapshot


@dataclass(frozen=True)
class _Provider:
    name: str
    presets: tuple[tuple[str, str], ...]
    repo: tuple[str, str] | None = None
    key: tuple[str, str] | None = None
    host_key: str = ""

    @property
    def local(self) -> bool:
        return bool(self.repo)


_DEFAULT_PROVIDER = "streaming_sensevoice"
_PROVIDERS = {
    _DEFAULT_PROVIDER: _Provider("SenseVoice", (("iic/SenseVoiceSmall", "SenseVoice Small"),),
                                repo=("asr/streamingRepo", "streaming-sensevoice")),
    "funasr_nano": _Provider("Fun-ASR", ((NANO_MODEL, "Fun-ASR-Nano 2512"),),
                             repo=("asr/funasrRepo", "Fun-ASR")),
    "volcengine": _Provider("火山引擎", (("seedasr-streaming", "豆包流式语音识别"),),
                            key=("asr/volcengineApiKey", "VOLC_ASR_API_KEY")),
    "bailian": _Provider("阿里云百炼", ((STREAMING_MODEL, "Qwen-Audio 3.1 · 连续转写"),
                                      (MESSAGE_MODEL, "Qwen-Audio 3.1 · 短句输入")),
                         key=("asr/bailianApiKey", "DASHSCOPE_API_KEY"), host_key="asr/bailianApiHost"),
}


class AsrModelCatalog:
    """Group model choices by adapter while reusing existing desktop settings."""

    def __init__(self, store):
        self._store = store

    def _read(self, key, default="") -> str:
        return str(self._store.value(key, default) or "").strip()

    @staticmethod
    def _id(provider: str, model: str) -> str:
        return f"{provider}:{model}"

    @staticmethod
    def _models_key(provider: str) -> str:
        return f"asr/catalog/{provider}/models"

    def _repo(self, provider: _Provider) -> str:
        if provider.repo is None:
            return ""
        key, directory = provider.repo
        path = resource_root() / "third_party" / directory
        return self._read(key, str(path) if path.is_dir() else "")

    def _legacy_model(self, provider: str) -> str:
        active = self._read("asr/backend", _DEFAULT_PROVIDER)
        return self._read("asr/model" if active == provider else f"asr/models/{provider}")

    def _models(self, provider_id: str) -> list[dict]:
        provider = _PROVIDERS[provider_id]
        stored = self._store.value(self._models_key(provider_id))
        if isinstance(stored, list):
            models = []
            for model in stored:
                if not isinstance(model, dict) or not isinstance(model.get("name"), str) or not model["name"].strip():
                    continue
                name = model["name"].strip()
                normalized = {"name": name, "label": str(model.get("label") or name).strip() or name}
                if provider.local and isinstance(model.get("path"), str) and model["path"].strip():
                    normalized["path"] = model["path"].strip()
                models.append(normalized)
            return models
        models = [{"name": name, "label": label} for name, label in provider.presets]
        legacy = self._legacy_model(provider_id)
        # Preserve the models already in use, including legacy custom local
        # checkpoints and the metadata alias accepted by the Volcano adapter.
        if legacy and legacy not in dict(provider.presets) and provider_id != "bailian":
            model = {"name": legacy, "label": legacy}
            if provider.local and Path(legacy).expanduser().is_dir():
                model["path"] = legacy
            models.append(model)
        return models

    def _configured(self, provider_id: str) -> bool:
        provider = _PROVIDERS[provider_id]
        if provider.key is None:
            return True  # Existing model startup handles missing checkpoints and downloads.
        setting, environment = provider.key
        return bool(self._read(setting) or os.getenv(environment, "").strip())

    def providers(self) -> list[dict]:
        entries = []
        for provider_id, provider in _PROVIDERS.items():
            count = len(self._models(provider_id))
            entries.append({"id": provider_id, "name": provider.name, "local": provider.local,
                            "configured": count > 0 and self._configured(provider_id), "count": count})
        return entries

    def _installed(self, provider_id: str, model: dict) -> bool:
        provider = _PROVIDERS[provider_id]
        if path := model.get("path"):
            return Path(path).expanduser().is_dir()
        spec = model["name"]
        if provider_id == "funasr_nano" and spec == NANO_MODEL:
            spec = resolve_nano_model(None, Path(self._repo(provider)).expanduser())
        return Path(spec).expanduser().is_dir() or cached_modelscope_snapshot(spec) is not None

    def details(self, provider_id: str) -> dict:
        provider = _PROVIDERS.get(provider_id)
        if provider is None:
            return {}
        fields = []
        if provider.key:
            key, _ = provider.key
            fields.append({"key": "apiKey", "label": "API Key", "value": self._read(key), "type": "secret"})
        if provider.host_key:
            fields.append({"key": "apiHost", "label": "API Host", "value": self._read(provider.host_key)})
        if provider.repo:
            fields.append({"key": "repo", "label": "运行库目录", "value": self._repo(provider), "type": "path"})
        models = self._models(provider_id)
        if provider.local:
            for model in models:
                model["installed"] = self._installed(provider_id, model)
        return {"id": provider_id, "name": provider.name, "local": provider.local, "fields": fields,
                "models": models, "canAddModels": True,
                "modelOptions": [{"value": name, "label": label} for name, label in provider.presets]}

    def save(self, provider_id: str, fields: Mapping, models: list[dict], *, used_model_ids=()) -> str:
        provider = _PROVIDERS.get(provider_id)
        if provider is None:
            raise ValueError("没有这个语音识别服务")
        presets = dict(provider.presets)
        previous = {model["name"]: model for model in self._models(provider_id)}
        saved = {}
        for model in models:
            name = str(model.get("name") or "").strip()
            path = str(model.get("path") or "").strip()
            if not name or name in saved:
                raise ValueError("请填写不同的模型名称")
            if name not in presets and name not in previous and not (provider.local and path):
                raise ValueError("请选择该服务支持的识别模型，或为本地模型指定目录")
            if path:
                same_path = previous.get(name, {}).get("path") == path
                if not provider.local or not (same_path or Path(path).expanduser().is_dir()):
                    raise ValueError("请选择存在的本地识别模型目录")
            label = str(model.get("label") or presets.get(name) or name).strip()
            saved[name] = {"name": name, "label": label or name}
            if path:
                saved[name]["path"] = path
        if any(self._id(provider_id, name) in used_model_ids for name in previous.keys() - saved.keys()):
            raise ValueError("请先切换正在使用该模型的语音识别设置")

        settings = {"apiKey": provider.key[0] if provider.key else "", "apiHost": provider.host_key,
                    "repo": provider.repo[0] if provider.repo else ""}
        changes = {key: str(fields[name] or "").strip() for name, key in settings.items() if key and name in fields}
        if provider.key and any(ch in changes.get(provider.key[0], "") for ch in "\r\n"):
            raise ValueError("API Key 请填写为单行文本")
        if provider.host_key in changes:
            _inference_url(changes[provider.host_key])
        for key, value in changes.items():
            self._store.setValue(key, value)
        self._store.setValue(self._models_key(provider_id), list(saved.values()))
        return provider_id

    def entries(self) -> list[dict]:
        return [{"id": self._id(provider_id, model["name"]), "label": model["label"], "provider": provider_id,
                 "model": model["name"], "local": provider.local}
                for provider_id, provider in _PROVIDERS.items() if self._configured(provider_id)
                for model in self._models(provider_id)]

    def legacy_id(self) -> str:
        provider_id = self._read("asr/backend", _DEFAULT_PROVIDER)
        provider = _PROVIDERS.get(provider_id)
        if provider is None:
            return ""
        legacy = self._legacy_model(provider_id) or provider.presets[0][0]
        for model in self._models(provider_id):
            if legacy in {model["name"], model.get("path")}:
                return self._id(provider_id, model["name"])
        return ""

    def resolve(self, model_id: str, *, device_default="cpu") -> tuple[str, ASRBackendSettings] | None:
        provider_id, _, name = model_id.partition(":")
        provider = _PROVIDERS.get(provider_id)
        if not name or provider is None:
            return None
        model = next((item for item in self._models(provider_id) if item["name"] == name), None)
        if model is None:
            return None
        spec = model.get("path") or name
        options = {}
        if provider.local:
            options = {"repo": self._repo(provider), "final_redecode": "false"}
            if provider_id == "funasr_nano":
                if not model.get("path") and name == NANO_MODEL:
                    spec = None  # Prefer the checkpoint bundled with the existing adapter.
        elif provider.key:
            options["api_key"] = self._read(provider.key[0])
            if provider.host_key:
                options["api_host"] = self._read(provider.host_key)
        return provider_id, ASRBackendSettings(model=spec, device=self._read("asr/device", device_default),
                                              language=self._read("asr/language", "zh"), options=options)

    def apply_legacy(self, model_id: str, *, device_default="cpu") -> tuple[str, ASRBackendSettings] | None:
        result = self.resolve(model_id, device_default=device_default)
        if result is not None:
            backend, settings = result
            previous = self._read("asr/backend", _DEFAULT_PROVIDER)
            self._store.setValue(f"asr/models/{previous}", self._legacy_model(previous))
            self._store.setValue(f"asr/models/{backend}", settings.model or "")
            self._store.setValue("asr/backend", backend)
            self._store.setValue("asr/model", settings.model or "")
        return result

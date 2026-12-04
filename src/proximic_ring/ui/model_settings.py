"""Shared model choices for settings pages and their runtime callers."""

from dataclasses import replace

from PySide6.QtCore import QObject, Property, Signal, Slot

from ..asr.model_catalog import AsrModelCatalog


_USAGES = {
    "speech": "asr", "notesAsr": "asr",
    "speechText": "llm", "keyboard": "llm", "ocr": "llm",
    "notesText": "llm", "agent": "llm",
}
_INHERITED = {"notesAsr": "speech", "keyboard": "speechText", "notesText": "speechText", "agent": "speechText"}
_FOLLOW_SPEECH = "跟随语音输入"


class ModelSettings(QObject):
    changed = Signal()

    def __init__(self, owner, text_catalog):
        super().__init__(owner)
        self._owner = owner
        self._store = owner._settings
        self.asr = AsrModelCatalog(self._store)
        self.text = text_catalog
        self._error = ""
        owner.settingsChanged.connect(self.changed)
        owner.voiceAvailabilityChanged.connect(self.changed)
        owner.busyChanged.connect(self.changed)
        owner.voicePractice.changed.connect(self.changed)
        owner.asrDownloadChanged.connect(self.changed)
        owner.localModelInstallationChanged.connect(self.changed)

    def _registry(self, kind):
        return {"asr": self.asr, "llm": self.text}[kind]

    def _saved(self, usage):
        return str(self._store.value(f"modelSelection/{usage}", "") or "")

    def _selected(self, usage):
        saved = self._saved(usage)
        if saved:
            return saved
        if usage == "speech":
            return self.asr.legacy_id()
        if usage == "speechText":
            return self.text.default_model_id()
        if usage == "ocr":
            return self.text.ocr_model_id()
        return ""

    @Property("QVariantList", notify=changed)
    def providers(self):
        cards = []
        for kind in ("asr", "llm"):
            for row in self._registry(kind).providers():
                cards.append({"id": row["id"], "kind": kind, "name": row["name"], "local": row["local"],
                              "branded": row.get("branded", True),
                              "configured": row["configured"], "count": row.get("count", len(row.get("models", [])))})
        return cards

    @Property("QVariantMap", notify=changed)
    def selections(self):
        entries = {"asr": self.asr.entries(), "llm": self.text.entries()}
        result = {}
        for usage, kind in _USAGES.items():
            rows = [{"id": row["id"], "label": row["label"]} for row in entries[kind]
                    if usage != "agent" or row.get("adapter") == "volcengine"]
            selected = self._selected(usage)
            default_usage = _INHERITED.get(usage)
            if default_usage and self._selected(default_usage) in {row["id"] for row in rows}:
                rows.insert(0, {"id": "", "label": _FOLLOW_SPEECH})
            locked = usage == "speech" and self._owner._speech_model_locked()
            result[usage] = {"kind": kind, "rows": rows, "selected": selected or "", "locked": locked}
        return result

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Slot(str, str, result="QVariantMap")
    def details(self, kind, provider_id):
        if self._error:
            self._error = ""
            self.changed.emit()
        if kind == "asr":
            return self.asr.details(provider_id)
        data = self.text.details(provider_id)
        fields = [{"key": "name", "label": "服务商名称", "value": data.get("name", "")}]
        if not provider_id:
            fields.append({"key": "adapter", "label": "接口类型", "type": "choice", "value": data.get("adapter", "openai"),
                           "options": [{"value": item["id"], "label": item["label"]} for item in data.get("adapters", [])]})
        fields.extend([
            {"key": "baseUrl", "label": "API 地址", "value": data.get("baseUrl", ""), "onlineOnly": True},
            {"key": "apiKey", "label": "API Key", "type": "secret", "value": data.get("apiKey", ""), "onlineOnly": True},
            {"key": "apiKeyEnv", "label": "密钥环境变量", "value": data.get("apiKeyEnv", ""), "onlineOnly": True},
            {"key": "localServerPath", "label": "llama-server 路径", "type": "path", "value": data.get("localServerPath", ""), "localOnly": True},
        ])
        return {"name": data.get("name", ""), "local": data.get("local", False), "fields": fields,
                "branded": data.get("branded", True),
                "models": [{"id": row["id"], "name": row["model"], "label": row["name"], "path": row.get("localModelPath", "")}
                           for row in data.get("models", [])]}

    @Slot(str, str, "QVariantMap", "QVariantList", result=str)
    def save(self, kind, provider_id, fields, models):
        try:
            used = {self._selected(usage) for usage, family in _USAGES.items() if kind == family}
            if kind == "asr":
                provider = self.asr.save(provider_id, fields, models, used_model_ids=used - {"", None})
                selected = self.asr.resolve(self._selected("speech"), device_default=self._owner.asrDevice)
                if selected is not None:
                    self._owner._apply_speech_model(*selected)
            else:
                data = {**fields, "models": [{"id": row.get("id", ""), "model": row["name"],
                                              "name": row.get("label", ""), "localModelPath": row.get("path", "")}
                                             for row in models]}
                provider = self.text.save(provider_id, data, used_model_ids=used - {"", None})
                updated = {row["id"] for row in self.text.details(provider)["models"]}
                default_model = self.text.default_model_id()
                if default_model in updated:
                    self._store.setValue("modelSelection/speechText", default_model)
                    self._owner._load_llm_profile(self.text.resolve(default_model))
                ocr_model = self.text.ocr_model_id()
                if ocr_model in updated and not self._saved("ocr"):
                    self._store.setValue("modelSelection/ocr", ocr_model)
            self._error = ""
        except (ValueError, KeyError, OSError) as exc:
            self._error = str(exc)
            provider = ""
        self.changed.emit()
        return provider

    @Slot(str, str, result=bool)
    def select(self, usage, model_id):
        selection = self.selections.get(usage)
        if not selection or selection["locked"] or not any(row["id"] == model_id for row in selection["rows"]):
            return False
        if usage == "speech":
            profile = self.asr.apply_legacy(model_id, device_default=self._owner.asrDevice)
            if profile is None:
                return False
            self._owner._apply_speech_model(*profile)
        elif usage == "speechText":
            self.text.set_default_model(model_id)
            self._owner._load_llm_profile(self.text.resolve(model_id))
        self._store.setValue(f"modelSelection/{usage}", model_id)
        self._owner.settingsChanged.emit()
        return True

    def text_settings(self, usage, legacy):
        model_id = self._saved(usage)
        if not model_id and usage in _INHERITED:
            model_id = self._saved(_INHERITED[usage])
        if not model_id:
            return legacy
        settings = self.text.resolve(model_id, timeout_s=legacy.timeout_s, enabled=legacy.enabled,
                                     qwen_thinking_enabled=legacy.qwen_thinking_enabled)
        # A broken explicit selection must not reroute a request to another service.
        return settings if settings is not None else replace(legacy, model="", api_key="", api_key_env="")

    def speech_profile(self, usage):
        model_id = self._saved(usage)
        if not model_id:
            return None
        profile = self.asr.resolve(model_id, device_default=self._owner.asrDevice)
        if profile is None:
            raise ValueError("请在「模型」中重新配置语音识别模型")
        return profile

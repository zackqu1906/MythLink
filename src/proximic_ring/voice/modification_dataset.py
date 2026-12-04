"""Unified per-utterance interaction and association collection."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import shutil
import threading
import wave

import numpy as np


SCHEMA_VERSION = 5
PROMPT_VERSION = "edit-race-v2-clarification-anchor"
_MAX_PENDING_SESSIONS = 8
_FEEDBACK_ACTIONS = {"cancel", "apply_failed", "abandoned"}
_CURRENT_INTERACTION_ID = re.compile(
    r"^interaction_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-\d{3}(?:_\d{2})?$"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _local_interaction_stamp(occurred_at: str) -> str:
    """Format an ISO timestamp as a readable local wall-clock folder suffix."""
    try:
        instant = datetime.fromisoformat(str(occurred_at)).astimezone()
    except (TypeError, ValueError):
        instant = datetime.now().astimezone()
    return instant.strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3]


def _json_value(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


def _short_history_text(value: str, limit: int = 20) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _edit_change_summary(before: str, after: str, *, result_known: bool) -> str:
    """Create a compact UI-only description of one applied edit."""

    if not result_known:
        return ""
    original = str(before or "")
    modified = str(after or "")
    if not modified:
        return "已清空当前文本"
    if not original:
        return f"已生成修改结果（{len(modified)} 个字符）"
    for tag, i1, i2, j1, j2 in SequenceMatcher(
        None, original, modified
    ).get_opcodes():
        if tag == "equal":
            continue
        old = _short_history_text(original[i1:i2])
        new = _short_history_text(modified[j1:j2])
        if tag == "insert":
            return f"已添加：“{new}”"
        if tag == "delete":
            return f"已删除：“{old}”"
        return f"已将“{old}”改为“{new}”"
    return "修改已应用"


class ModificationDatasetCollector:
    """Thread-safe persistence for one InteractionRecord per ASR session."""

    def __init__(
        self,
        root: str | Path,
        user_id: str,
        *,
        on_saved=None,
    ) -> None:
        self.root = Path(root)
        self.user_id = str(user_id).strip()
        if not self.user_id:
            raise ValueError("anonymous user_id cannot be empty")
        self.user_root = self.root / self.user_id
        self.interactions_root = self.user_root / "interactions"
        self.association_index_path = self.user_root / "associations.jsonl"
        self._on_saved = on_saved
        self._lock = threading.RLock()
        self._pending_audio: dict[int, np.ndarray] = {}
        self._pending_asr: dict[int, list[dict]] = {}
        # Detector evidence immediately preceding activation has no session id
        # yet. Keep only the current activation window here and bind it when
        # the raw-audio sink announces the new session.
        self._pending_runtime_events: list[dict] = []
        # ASR timing messages already carry a session id, but their UI signal
        # can race interaction creation. Preserve that identity while pending
        # instead of attaching them to whichever interaction is created next.
        self._pending_runtime_events_by_session: dict[int, list[dict]] = {}
        self._session_interactions: dict[int, str] = {}
        self._request_interactions: dict[int, str] = {}
        self._active_edit_pipelines = {}
        self._routing_interactions: dict[int, str] = {}
        self._published_interactions: set[str] = set()
        self._deleted_interactions: set[str] = set()
        self._screen_generation = 0
        self._history_entries: dict[str, dict] | None = None
        self._history_rows: list[dict] = []
        self._history_dirty_ids: set[str] = set()
        self._capture_configuration = {"audio_source": "ring", "speech_control_mode": "proximity"}

    def set_capture_configuration(self, *, audio_source: str, speech_control_mode: str, microphone_device: str = "") -> None:
        with self._lock:
            self._capture_configuration = {
                "audio_source": audio_source,
                "speech_control_mode": speech_control_mode,
                "microphone_device": microphone_device,
            }

    def reset_runtime(self) -> None:
        """Drop in-memory request/session bindings from an interrupted run."""
        with self._lock:
            self._screen_generation += 1
            self._pending_audio.clear()
            self._pending_asr.clear()
            self._pending_runtime_events.clear()
            self._pending_runtime_events_by_session.clear()
            self._session_interactions.clear()
            self._request_interactions.clear()
            self._active_edit_pipelines.clear()
            self._routing_interactions.clear()

    def begin_session(self, session_id: int) -> str:
        """Create the interaction as soon as ProxiMic activates.

        This gives an early user cancellation a stable interaction to label,
        even when the ASR backend has not emitted its first partial yet.
        """
        session_id = int(session_id)
        if session_id <= 0:
            return ""
        with self._lock:
            return self._ensure_interaction_locked(session_id)

    def begin_runtime_evidence_window(self) -> None:
        """Start the detector evidence window for the next ASR session."""
        with self._lock:
            self._pending_runtime_events.clear()

    def record_near_field_label(
        self,
        session_id: int,
        *,
        label: str,
        source: str,
    ) -> None:
        normalized = str(label).strip().lower()
        if normalized not in {"positive", "negative"}:
            raise ValueError("near-field label must be positive or negative")
        session_id = int(session_id)
        if session_id <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            record = self._interaction_data(interaction_id)
            if not record.get("near_field", {}).get("enabled", True):
                return
            occurred_at = _utc_now()
            record.setdefault("near_field", {}).update(
                {
                    "training_label": normalized,
                    "label_source": str(source),
                    "label_recorded_at": occurred_at,
                }
            )
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "model_label",
                    "model": "near_field",
                    "label": normalized,
                    "source": str(source),
                    "occurred_at": occurred_at,
                },
            )

    def record_asr_label(
        self,
        session_id: int,
        *,
        label: str,
        source: str,
    ) -> None:
        normalized = str(label).strip().lower()
        if normalized not in {"positive", "negative"}:
            raise ValueError("ASR label must be positive or negative")
        session_id = int(session_id)
        if session_id <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            record = self._interaction_data(interaction_id)
            occurred_at = _utc_now()
            record.setdefault("asr", {}).update(
                {
                    "training_label": normalized,
                    "label_source": str(source),
                    "label_recorded_at": occurred_at,
                }
            )
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "model_label",
                    "model": "asr",
                    "label": normalized,
                    "source": str(source),
                    "occurred_at": occurred_at,
                },
            )

    def record_target(self, session_id: int, *, application: str, target_key: str = "") -> None:
        """Pin a verified input owner before focus or client readiness changes."""
        if int(session_id) <= 0 or not application:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(int(session_id))
            record = self._interaction_data(interaction_id)
            target = record.setdefault("target", {})
            if target.get("application"):
                return
            target["application"] = str(application)
            if target_key:
                target["key"] = str(target_key)
            self._write_json(self._interaction_path(interaction_id), record)

    def record_asr_context(self, session_id: int, context: dict) -> None:
        """Record the semantic context actually prepared for one ASR request.

        The interaction record retains the sent text for reproducibility and
        training analysis.  The event stream stores only a compact summary so
        diagnostic logs do not duplicate potentially long editor contents.
        """

        session_id = int(session_id)
        if session_id <= 0:
            return
        supplied = dict(context) if isinstance(context, dict) else {}
        raw_context_data = supplied.get("context_data", [])
        context_data: list[dict[str, str]] = []
        if isinstance(raw_context_data, list):
            for item in raw_context_data:
                if not isinstance(item, dict):
                    continue
                normalized_item = {
                    key: str(item.get(key, "") or "")
                    for key in ("text", "image_url")
                    if str(item.get(key, "") or "")
                }
                if normalized_item:
                    context_data.append(normalized_item)
        normalized = {
            "status": str(supplied.get("status", "unknown") or "unknown"),
            "source": str(supplied.get("source", "unknown") or "unknown"),
            "context_type": str(
                supplied.get("context_type", "dialog_ctx") or "dialog_ctx"
            ),
            "context_data": context_data,
            "item_count": len(context_data),
            "source_char_count": max(
                0, int(supplied.get("source_char_count", 0) or 0)
            ),
            "sent_char_count": sum(
                len(str(item.get("text", "") or "")) for item in context_data
            ),
            "truncated": bool(supplied.get("truncated", False)),
            "reason": str(supplied.get("reason", "") or ""),
        }
        for key in ("target_key", "application", "read_method"):
            value = str(supplied.get(key, "") or "")
            if value:
                normalized[key] = value

        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            record = self._interaction_data(interaction_id)
            occurred_at = _utc_now()
            record.setdefault("asr", {})["context"] = normalized
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            event = {
                "type": "asr_context",
                "occurred_at": occurred_at,
                "session_id": session_id,
                "status": normalized["status"],
                "source": normalized["source"],
                "context_type": normalized["context_type"],
                "item_count": normalized["item_count"],
                "source_char_count": normalized["source_char_count"],
                "sent_char_count": normalized["sent_char_count"],
                "truncated": normalized["truncated"],
            }
            if normalized["reason"]:
                event["reason"] = normalized["reason"]
            self._append_event_locked(interaction_id, event)

    def record_screen_capture(self, session_id: int, capture, *, routing: str,
                              requested_mode: str = "", input_context: dict | None = None) -> str:
        """Bind shared OCR to an immutable record, including cancelled utterances.

        Recording finishes independently of classification/ASR. A delayed frame
        cannot recreate deleted records or attach to a reused ASR session ID.
        """
        with self._lock:
            interaction_id = self._ensure_interaction_locked(int(session_id))
            if interaction_id in self._deleted_interactions:
                return ""
            generation = self._screen_generation
            record = self._interaction_data(interaction_id)
            record["mode"].update(routing=routing, requested_mode=requested_mode)
            record["screen_capture"] = {"status": "pending", "requested_at": _utc_now()}
            if input_context is not None:
                record["input_context"] = input_context
            self._write_json(self._interaction_path(interaction_id), record)

        def completed(future):
            from ..text_processing.screen_context import unavailable
            try:
                context = future.result() if hasattr(future, "result") else future
                if not isinstance(context, dict):
                    context = unavailable("截图未返回有效数据")
            except Exception as exc:
                context = unavailable(str(exc))
            with self._lock:
                if (generation != self._screen_generation or interaction_id in self._deleted_interactions
                        or not self._interaction_path(interaction_id).is_file()):
                    return
                record = self._interaction_data(interaction_id)
                record["screen_capture"] = {**record.get("screen_capture", {}), **dict(context),
                                            "completed_at": _utc_now()}
                self._save_screen_evidence_locked(interaction_id, record, context)
                record["updated_at"] = _utc_now()
                self._write_json(self._interaction_path(interaction_id), record)
                self._append_event_locked(interaction_id, {
                    "type": "screen_captured", "occurred_at": _utc_now(),
                    "status": context.get("status"), "capture_id": context.get("capture_id"),
                    "ocr_line_count": len(record.get("screen_evidence", {}).get("ocr_lines", [])),
                    "reason": context.get("reason", ""),
                })
                self._publish_history_locked(interaction_id, force=True)

        if hasattr(capture, "add_done_callback"):
            capture.add_done_callback(completed)
        else:
            completed(capture)
        return interaction_id

    def record_context_preparation(self, interaction_id: str, context, *, enabled: bool) -> None:
        """Save OCR-input policy and its independent LLM result to this record only."""
        with self._lock:
            if (not interaction_id or interaction_id in self._deleted_interactions
                    or not self._interaction_path(interaction_id).is_file()):
                return
            generation = self._screen_generation
            record = self._interaction_data(interaction_id)
            record["context_preparation"] = {"enabled": bool(enabled),
                "status": "pending" if enabled else "disabled", "requested_at": _utc_now()}
            self._write_json(self._interaction_path(interaction_id), record)
        if not enabled:
            return

        def completed(future):
            from ..text_processing.screen_context import unavailable
            try:
                value = future.result() if hasattr(future, "result") else future
            except Exception as exc:
                value = unavailable(str(exc))
            with self._lock:
                if (generation != self._screen_generation or interaction_id in self._deleted_interactions
                        or not self._interaction_path(interaction_id).is_file()):
                    return
                record = self._interaction_data(interaction_id)
                trace = getattr(value, "evidence", {}).get("context_preparation", {})
                record["context_preparation"].update(trace, context=dict(value),
                    status=value.get("status", "unavailable"), completed_at=_utc_now())
                record["updated_at"] = _utc_now()
                self._write_json(self._interaction_path(interaction_id), record)
                self._append_event_locked(interaction_id, {
                    "type": "context_prepared", "occurred_at": _utc_now(),
                    "status": value.get("status"), "latency_ms": trace.get("latency_ms"),
                    "capture_id": value.get("capture_id"), "reason": value.get("reason", "")})
                self._publish_history_locked(interaction_id, force=True)

        if hasattr(context, "add_done_callback"):
            context.add_done_callback(completed)
        else:
            completed(context)

    def record_dictation_preview(self, interaction_id: str, token: str, fields: dict) -> None:
        """Merge receipt and generation events into their original utterance only."""
        with self._lock:
            if not interaction_id or interaction_id in self._deleted_interactions:
                return
            path = self._interaction_path(interaction_id)
            if not path.is_file():
                return
            record = self._interaction_data(interaction_id)
            preview = record.setdefault("dictation_preview", {"token": token, "started_at": _utc_now()})
            if preview["token"] != token:
                return
            now = _utc_now()
            preview.update(fields, updated_at=now)
            record["updated_at"] = now
            self._write_json(path, record)
            self._publish_history_locked(interaction_id, force=True)

    def record_input_context(self, interaction_id: str, context: dict) -> None:
        """Attach a late verified BEGIN snapshot to its already bound record."""
        with self._lock:
            if (interaction_id in self._deleted_interactions
                    or not self._interaction_path(interaction_id).is_file()):
                return
            record = self._interaction_data(interaction_id)
            record["input_context"] = context
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._publish_history_locked(interaction_id, force=True)

    def record_mode_acceptance(self, session_id: int, *, mode: str) -> None:
        """Record the routed mode as an implicit positive after application."""
        session_id = int(session_id)
        if session_id <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            record = self._interaction_data(interaction_id)
            normalized_mode = str(mode)
            # The application event is the sole authority for the training
            # target.  Refuse a late/mismatched acceptance callback instead of
            # allowing it to relabel an interaction whose other mode was the
            # one that actually changed the text field.
            if (
                str(record.get("mode", {}).get("final_applied", ""))
                != normalized_mode
            ):
                return
            occurred_at = _utc_now()
            record.setdefault("mode", {}).update(
                {
                    "selected": normalized_mode,
                    "training_label": "positive",
                    "negative_mode": "",
                    "label_source": "implicit_application",
                    "label_recorded_at": occurred_at,
                }
            )
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "model_label",
                    "model": "input_mode",
                    "label": "positive",
                    "mode": normalized_mode,
                    "source": "implicit_application",
                    "occurred_at": occurred_at,
                },
            )

    def record_audio(self, session_id: int, audio_16k: np.ndarray) -> None:
        session_id = int(session_id)
        if session_id <= 0:
            return
        audio = np.asarray(audio_16k, dtype=np.float32).reshape(-1).copy()
        with self._lock:
            interaction_id = self._session_interactions.get(session_id)
            if interaction_id in self._deleted_interactions:
                return
            if interaction_id is None:
                self._pending_audio[session_id] = audio
            else:
                self._write_interaction_audio_locked(interaction_id, audio)
                self._publish_history_locked(interaction_id)
            self._prune_pending_locked()

    def record_asr_update(self, update, *, defer_history=False) -> dict | None:
        """Commit the update; a deferred history entry is published by the caller."""
        session_id = int(getattr(update, "session_id", 0))
        if session_id <= 0:
            return
        row = {
            "recorded_at": _utc_now(),
            "kind": "final" if bool(getattr(update, "is_final", False)) else "partial",
            "backend": str(getattr(update, "backend", "") or ""),
            "model": str(getattr(update, "model", "") or ""),
            "text": str(getattr(update, "text", "") or ""),
            "latency_ms": round(float(getattr(update, "latency_s", 0.0)) * 1000, 3),
            "audio_duration_ms": round(
                float(getattr(update, "audio_duration_s", 0.0)) * 1000, 3
            ),
            "error": getattr(update, "error", None),
        }
        with self._lock:
            if self._session_interactions.get(session_id) in self._deleted_interactions:
                return
            self._pending_asr.setdefault(session_id, []).append(row)
            interaction_id = self._session_interactions.get(session_id)
            if interaction_id is not None:
                self._write_asr_updates_locked(interaction_id, session_id)
                self._update_final_asr_locked(interaction_id, row)
            elif row["kind"] == "final":
                interaction_id = self._ensure_interaction_locked(session_id)
            self._prune_pending_locked()
            if interaction_id is not None and row["kind"] == "final":
                return self._publish_history_locked(interaction_id, defer=defer_history)

    def record_final(self, update) -> None:
        """VoiceHistory-compatible entry point for a final ASR update."""
        if bool(getattr(update, "is_final", False)):
            self.record_asr_update(update)

    def record_runtime_event(self, message: str, session_id: int = 0) -> None:
        """Persist detector/timing evidence without parsing it into hard gates."""
        normalized_session_id = int(session_id)
        event = {
            "type": "runtime_evidence",
            "occurred_at": _utc_now(),
            "message": str(message),
        }
        if normalized_session_id > 0:
            event["session_id"] = normalized_session_id
        event.update(self._runtime_evidence_fields(str(message)))
        with self._lock:
            interaction_id = self._session_interactions.get(normalized_session_id)
            if interaction_id is None:
                if normalized_session_id > 0:
                    pending = self._pending_runtime_events_by_session.setdefault(
                        normalized_session_id, []
                    )
                    pending.append(event)
                    del pending[:-64]
                    for stale_session_id in sorted(
                        self._pending_runtime_events_by_session
                    )[:-_MAX_PENDING_SESSIONS]:
                        self._pending_runtime_events_by_session.pop(
                            stale_session_id, None
                        )
                else:
                    self._pending_runtime_events.append(event)
                    del self._pending_runtime_events[:-64]
                return
            self._append_event_locked(interaction_id, event)
            self._apply_runtime_evidence_locked(interaction_id, event)

    def record_imu_samples(
        self,
        session_id: int,
        samples,
        *,
        sample_rate_hz: float | None = None,
        dropped_samples: int = 0,
        alignment_method: str = "",
    ) -> None:
        """Append audio-aligned IMU samples for future weighted fusion."""
        session_id = int(session_id)
        if session_id <= 0:
            return
        sample_values = tuple(samples) if samples is not None else ()
        rows = [_json_value(item) for item in sample_values]
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            path = self._interaction_dir(interaction_id) / "imu.jsonl"
            existing = self._read_jsonl(path)
            self._write_jsonl(path, existing + rows)
            record = self._interaction_data(interaction_id)
            record["imu"] = {
                "samples_file": path.name,
                "sample_count": len(existing) + len(rows),
                "sample_rate_hz": sample_rate_hz,
                "dropped_samples": max(0, int(dropped_samples)),
                "alignment_method": str(alignment_method),
            }
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._publish_history_locked(
                interaction_id,
                force=(
                    str(record.get("outcome", {}).get("status", ""))
                    == "cancelled"
                ),
            )

    def record_routing_request(self, request) -> None:
        from ..text_processing.task_routing import DEFAULT_ROUTER_MODEL
        from ..text_processing.router_prompts import routing_schema, joint_router_input, ROUTER_PROMPT_VERSION
        clef = getattr(request, "router_backend", "clef") == "clef"

        with self._lock:
            session_id = int(getattr(request, "session_id", 0))
            interaction_id = self._ensure_interaction_locked(session_id)
            request_id = int(getattr(request, "request_id", 0))
            self._routing_interactions[request_id] = interaction_id
            record = self._interaction_data(interaction_id)
            record["mode"].update(
                {
                    "routing": "auto",
                    "fallback": str(getattr(request, "fallback_mode", "")),
                    "router_request_id": request_id,
                    "router_input": str(getattr(request, "raw_text", "")),
                    "router_system_prompt": "",
                    "router_schema": routing_schema(target=getattr(request, "target_text", "")) if clef else {},
                    "router_classification_type": "joint" if clef else "unsupported",
                    "router_rules": joint_router_input("") if clef else "",
                    "router_prompt_version": ROUTER_PROMPT_VERSION if clef else "",
                    "router_provider": "clef_server" if clef else "unsupported",
                    "router_model": os.environ.get("PROXIMIC_CLEF_MODEL", DEFAULT_ROUTER_MODEL) if clef else "",
                }
            )
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "routing_started",
                    "occurred_at": _utc_now(),
                    "session_id": session_id,
                    "request_id": request_id,
                },
            )

    def record_routing_result(self, result) -> None:
        request_id = int(getattr(result, "request_id", 0))
        with self._lock:
            interaction_id = self._routing_interactions.get(request_id)
            if interaction_id is None:
                interaction_id = self._ensure_interaction_locked(
                    int(getattr(result, "session_id", 0))
                )
            record = self._interaction_data(interaction_id)
            context = getattr(result, "screen_context", None)
            self._save_screen_evidence_locked(interaction_id, record, context)
            raw_output = str(getattr(result, "model_output", "") or "")
            try:
                trace = json.loads(raw_output)
            except (ValueError, TypeError):
                trace = {}
            record["mode"].update(
                {
                    "predicted": str(getattr(result, "mode", "")),
                    "task_type": str(getattr(result, "task_type", "")),
                    "edit_plan": result.edit_plan.as_dict() if getattr(result, "edit_plan", None) else None,
                    "screen_context": dict(context) if isinstance(context, dict) else None,
                    "router_output": raw_output,
                    "router_trace": trace if isinstance(trace, dict) else {},
                    "router_ocr_text": trace.get("ocr_text") if isinstance(trace, dict) else None,
                    "router_latency_ms": round(
                        float(getattr(result, "latency_s", 0.0) or 0.0) * 1000,
                        3,
                    ),
                    "router_error": getattr(result, "error", None),
                }
            )
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "routing_completed",
                    "occurred_at": _utc_now(),
                    "session_id": int(getattr(result, "session_id", 0)),
                    "request_id": request_id,
                    "predicted_mode": str(getattr(result, "mode", "")),
                    "error": getattr(result, "error", None),
                },
            )

    def record_dictation_cleanup(self, session_id: int, enabled: bool) -> None:
        """Record the per-utterance choice without inventing a model request."""
        with self._lock:
            interaction_id = self._ensure_interaction_locked(int(session_id))
            record = self._interaction_data(interaction_id)
            record["mode"]["dictation_cleanup_enabled"] = bool(enabled)
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)

    def _save_screen_evidence_locked(self, interaction_id, record, context):
        """Keep the exact OCR frame beside its record; never in model input JSON."""
        if interaction_id in self._deleted_interactions:
            return
        evidence = getattr(context, "evidence", None)
        if not isinstance(evidence, dict) or not evidence:
            return
        saved = {key: value for key, value in evidence.items() if key != "screenshot_png"}
        saved["capture_id"] = context.get("capture_id", "")
        png = evidence.get("screenshot_png")
        if isinstance(png, bytes) and png:
            capture_id = str(saved["capture_id"])
            filename = f"screen-{capture_id}.png" if re.fullmatch(r"[a-f0-9]{32}", capture_id) else "screen-context.png"
            path = self._interaction_dir(interaction_id) / filename
            try:
                if not path.exists():
                    temporary = path.with_suffix(".png.tmp")
                    temporary.write_bytes(png)
                    temporary.replace(path)
                saved["screenshot_file"] = filename
            except OSError as exc:
                saved["screenshot_error"] = str(exc)
        record["screen_evidence"] = {**record.get("screen_evidence", {}), **saved}

    def record_inline_edit_intent(self, session_id: int) -> None:
        """Record native-confirmed conversion, including failures before an LLM call."""
        if int(session_id) <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(int(session_id))
            record = self._interaction_data(interaction_id)
            if record["mode"].get("user_intent") == "edit":
                return
            occurred_at = _utc_now()
            record["mode"].update({"user_intent": "edit", "selected": "edit",
                                   "intent_source": "input_method_conversion",
                                   "intent_confirmed_at": occurred_at})
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(interaction_id, {
                "type": "mode_intent", "mode": "edit", "session_id": int(session_id),
                "source": "input_method_conversion", "occurred_at": occurred_at,
            })

    def finish_pending_llm_request(self, request_id: int, *, status: str = "cancelled", reason: str = "") -> None:
        """Close only live requests; cancelling application cannot undo model completion."""
        if status not in {"cancelled", "failed"}:
            raise ValueError(status)
        with self._lock:
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is None:
                return
            record = self._interaction_data(interaction_id)
            request = next((r for r in record["llm"].get("requests", [])
                            if r.get("request_id") == int(request_id)), None)
            if request is None or request.get("status") != "processing":
                return
            completed_at = _utc_now()
            updates = {
                "status": status, "completed_at": completed_at, "end_reason": reason,
            }
            pipeline = self._active_edit_pipelines.pop(int(request_id), None)
            if pipeline is not None:
                pipeline.finish(status)
                updates["edit_pipeline"] = pipeline.snapshot()
            self._update_llm_request_locked(interaction_id, int(request_id), updates)
            self._append_event_locked(interaction_id, {
                "type": "llm_" + status, "request_id": int(request_id),
                "occurred_at": completed_at, "reason": reason,
            })

    def record_text_request(self, request) -> None:
        """Bind every dictation/edit LLM call to the utterance record."""
        from ..text_processing.automatic_prompts import AUTOMATIC_PROMPT_VERSION, automatic_system_prompt
        from ..text_processing.automatic_inputs import dictation_model_input, edit_model_input
        from ..text_processing.model import INPUT_ROUTING_ROUTED_EDIT, normalize_routed_edit_variant
        from ..text_processing.routed_edit_prompts import routed_edit_prompt_version, routed_edit_prompt
        from ..text_processing.routed_edit_processing import routed_edit_model_input
        request_id = int(getattr(request, "request_id", 0))
        session_id = int(getattr(request, "session_id", 0))
        if request_id <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            self._request_interactions[request_id] = interaction_id
            pipeline = getattr(request, "edit_pipeline", None)
            if pipeline is not None:
                self._active_edit_pipelines[request_id] = pipeline
            settings = getattr(request, "settings", None)
            mode = str(getattr(request, "mode", ""))
            raw_text = str(getattr(request, "raw_text", ""))
            target_text = str(getattr(request, "target_text", ""))
            context = getattr(request, "screen_context", None)
            # Do not wait for OCR here or retain mutable objects in the history cache.
            context = json.loads(json.dumps(dict(context), ensure_ascii=False)) if isinstance(context, dict) else None
            task_type = str(getattr(request, "task_type", ""))
            routing = getattr(request, "routing_mode", "manual")
            routed_edit = routing == INPUT_ROUTING_ROUTED_EDIT and mode == "edit"
            variant = normalize_routed_edit_variant(getattr(request, "routed_edit_variant", ""))
            if routed_edit:
                saved_context = getattr(request, "saved_context", None)
                model_input = routed_edit_model_input(raw_text, target_text, context,
                    dict(saved_context) if isinstance(saved_context, dict) else None)
            elif task_type == "dictation":
                model_input = dictation_model_input(raw_text, context)
            elif task_type == "edit":
                model_input = edit_model_input(raw_text, target_text, context, edit_plan=getattr(request, "edit_plan", None))
            else:
                model_input = self._llm_input(mode, raw_text, target_text, getattr(request, "polish_candidates", ()),
                                              getattr(request, "polish_glossary", ()))
            llm_request = {
                "request_id": request_id,
                "reexecuted": bool(getattr(request, "reexecuted", False)),
                "mode": mode,
                "routing_mode": routing,
                "provider": str(getattr(settings, "provider", "")),
                "model": str(getattr(settings, "model", "")),
                "base_url": str(getattr(settings, "base_url", "")),
                "prompt_version": routed_edit_prompt_version(variant) if routed_edit else AUTOMATIC_PROMPT_VERSION if task_type else PROMPT_VERSION,
                "task_type": str(getattr(request, "task_type", "")),
                "edit_plan": request.edit_plan.as_dict() if getattr(request, "edit_plan", None) else None,
                "system_prompt": (routed_edit_prompt(target_text, variant) if routed_edit else
                                  automatic_system_prompt(task_type, getattr(request, "edit_plan", None)) if task_type else ""),
                "screen_context": context,
                "input": model_input,
                "started_at": _utc_now(),
                "status": "processing",
            }
            record = self._interaction_data(interaction_id)
            if routed_edit:
                llm_request["routed_edit_variant"] = variant
                record["mode"]["routed_edit_variant"] = variant
            if routing == INPUT_ROUTING_ROUTED_EDIT:
                record["mode"].update(routing=routing, selected=mode, user_intent=mode)
            self._save_screen_evidence_locked(interaction_id, record, getattr(request, "screen_context", None))
            requests = record["llm"].setdefault("requests", [])
            requests[:] = [
                item for item in requests if int(item.get("request_id", 0)) != request_id
            ]
            requests.append(llm_request)
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "llm_started",
                    "occurred_at": _utc_now(),
                    "session_id": session_id,
                    "request_id": request_id,
                    "mode": mode,
                },
            )
        if routed_edit and getattr(request, "saved_context", None) is not None:
            self.record_saved_context(interaction_id, request_id, request.saved_context)

    def record_saved_context(self, interaction_id, request_id, context):
        """Pin image and cleanup evidence to this request, even after replacement."""
        with self._lock:
            generation = self._screen_generation
            self._update_llm_request_locked(interaction_id, request_id,
                {"saved_context_snapshot": {"status": "processing"}})

        def completed(future):
            try:
                value = future.result() if hasattr(future, "result") else future
            except Exception as exc:
                value = {"status": "unavailable", "reason": str(exc)}
            with self._lock:
                if (generation != self._screen_generation or interaction_id in self._deleted_interactions
                        or not self._interaction_path(interaction_id).is_file()):
                    return
                evidence = getattr(value, "evidence", {})
                saved = {**evidence.get("saved_screenshot", {}), **dict(value)}
                png = evidence.get("screenshot_png")
                capture_id = str(value.get("capture_id", ""))
                if isinstance(png, bytes) and png and re.fullmatch(r"[a-f0-9]{32}", capture_id):
                    filename = f"saved-screen-{capture_id}.png"
                    path = self._interaction_dir(interaction_id) / filename
                    try:
                        temporary = path.with_suffix(".png.tmp")
                        temporary.write_bytes(png)
                        temporary.replace(path)
                        saved["screenshot_file"] = filename
                    except OSError as exc:
                        saved["screenshot_error"] = str(exc)
                self._update_llm_request_locked(interaction_id, request_id,
                    {"saved_context_snapshot": saved, "saved_context": dict(value)})
                self._publish_history_locked(interaction_id, force=True)

        if hasattr(context, "add_done_callback"):
            context.add_done_callback(completed)
        else:
            completed(context)

    def record_llm_result(self, request_id: int, result) -> None:
        with self._lock:
            self._active_edit_pipelines.pop(int(request_id), None)
            branches = [_json_value(item) for item in getattr(result, "llm_branches", ())]
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is None:
                interaction_id = self._session_interactions.get(
                    int(getattr(result, "session_id", 0))
                )
            if interaction_id is None:
                return
            record = self._interaction_data(interaction_id)
            saved = next((r for r in record["llm"].get("requests", []) if r.get("request_id") == int(request_id)), {})
            if saved.get("status") == "cancelled" or (
                saved.get("status") == "failed" and "end_reason" in saved and "edit_pipeline" in saved
            ):
                return
            updates = {
                "completed_at": _utc_now(),
                "status": "failed" if getattr(result, "error", None) else "completed",
                "latency_ms": round(
                    float(getattr(result, "latency_s", 0.0) or 0.0) * 1000,
                    3,
                ),
                "used_llm": bool(getattr(result, "used_llm", False)),
                "raw_output": str(getattr(result, "model_output", "") or ""),
                "candidate_text": str(getattr(result, "final_text", "") or ""),
                "error": getattr(result, "error", None),
                "winner_branch": str(
                    getattr(result, "winner_branch", "") or saved.get("winner_branch", "")
                ),
                # The background race can finish before the winning result reaches the UI.
                "branches": branches or saved.get("branches", []),
            }
            routed_edit = getattr(result, "routing_mode", "") == "manual_routed_edit" and result.mode == "edit"
            if getattr(result, "task_type", "") or routed_edit:
                # Recorded from the serialized generation input, after OCR resolution
                # and validation. None distinguishes a failure before request creation.
                model_input = getattr(result, "model_input", None)
                updates["request_input"] = model_input
                if isinstance(model_input, dict):
                    updates["input"] = model_input
                    updates["screen_context"] = model_input.get("screen_context")
            if routed_edit:
                from ..text_processing.model import ROUTED_EDIT_BODY_VARIANTS, ROUTED_EDIT_HYBRID, normalize_routed_edit_variant
                variant = normalize_routed_edit_variant(getattr(result, "routed_edit_variant", ""))
                if variant == ROUTED_EDIT_HYBRID:
                    if getattr(result, "edit_pipeline", None) is not None:
                        updates["edit_pipeline"] = result.edit_pipeline
                    steps = list(getattr(result, "edit_steps", ()))
                    updates["edit_steps"] = steps
                    updates["system_prompt"] = "\n\n".join(step["system_prompt"] for step in steps)
                classification_type = "not_applicable" if variant in ROUTED_EDIT_BODY_VARIANTS else "llm_single_pass"
                plan = result.edit_plan.as_dict() if result.edit_plan else None
                updates.update(edit_plan=plan, classification_type=classification_type, task_type="edit",
                               routed_edit_variant=variant)
                record["mode"].update(routing="manual_routed_edit", task_type="edit", edit_plan=plan,
                    edit_routing_output=updates["raw_output"], edit_routing_error=updates["error"],
                    edit_routing_latency_ms=updates["latency_ms"], edit_routing_type=classification_type,
                    routed_edit_variant=variant)
                self._save_screen_evidence_locked(interaction_id, record, getattr(result, "screen_context", None))
                # _update_llm_request_locked reloads the record; save the mode
                # and filtered OCR evidence first instead of losing that update.
                self._write_json(self._interaction_path(interaction_id), record)
            self._update_llm_request_locked(interaction_id, int(request_id), updates)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "llm_completed",
                    "occurred_at": _utc_now(),
                    "session_id": int(getattr(result, "session_id", 0)),
                    "request_id": int(request_id),
                    "mode": str(getattr(result, "mode", "")),
                    "error": getattr(result, "error", None),
                },
            )

    def record_llm_branches(
        self,
        request_id: int,
        branches,
        winner_branch: str,
    ) -> None:
        """Finish the slow branch trace without changing the UI result."""
        with self._lock:
            rows = [_json_value(item) for item in tuple(branches or ())]
            if not rows:
                return
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is not None:
                self._update_llm_request_locked(
                    interaction_id,
                    int(request_id),
                    {
                        "branches": rows,
                        "winner_branch": str(winner_branch or ""),
                        "branches_collected_at": _utc_now(),
                    },
                )
                self._publish_history_locked(interaction_id, force=True)

    def record_llm_failure(self, request_id: int, error: str) -> None:
        """Persist a semantic failure discovered after a valid LLM response."""
        with self._lock:
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is not None:
                self._update_llm_request_locked(
                    interaction_id,
                    int(request_id),
                    {"status": "failed", "error": str(error)},
                )

    def feedback(
        self,
        request_id: int,
        action: str,
        *,
        error: str | None = None,
        final_text: str | None = None,
        manually_corrected: bool = False,
    ) -> None:
        normalized_action = str(action).strip().lower()
        if normalized_action not in _FEEDBACK_ACTIONS:
            raise ValueError(f"unsupported feedback action: {action}")
        with self._lock:
            event = {
                "action": normalized_action,
                "occurred_at": _utc_now(),
            }
            if error:
                event["error"] = str(error)
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is not None:
                record = self._interaction_data(interaction_id)
                unified_event = dict(event)
                unified_event["type"] = "feedback"
                unified_event["request_id"] = int(request_id)
                record["feedback"].append(unified_event)
                if (normalized_action == "abandoned" and record["outcome"].get("status")
                        in {"cancel", "cancelled", "undone", "native_undo_sent"}):
                    # Cancelling an utterance also cancels its model jobs. Job
                    # cleanup is diagnostic evidence, not a new input failure.
                    unified_event["preserves_application_outcome"] = True
                    record["updated_at"] = event["occurred_at"]
                    self._write_json(self._interaction_path(interaction_id), record)
                    self._append_event_locked(interaction_id, unified_event)
                    return
                record["outcome"].update(
                    {
                        "status": normalized_action,
                        "final_text": (
                            str(final_text) if final_text is not None else None
                        ),
                        "manually_corrected": bool(manually_corrected),
                        # Undo is explicit negative evidence. Successful
                        # application is recorded separately by
                        # record_acceptance, without asking for feedback.
                        "accepted": (
                            False if normalized_action == "cancel" else None
                        ),
                        "acceptance_strength": (
                            "explicit"
                            if normalized_action == "cancel"
                            else "pending_undo"
                        ),
                    }
                )
                record["updated_at"] = _utc_now()
                self._write_json(self._interaction_path(interaction_id), record)
                self._append_event_locked(interaction_id, unified_event)
                # A failed desktop write must refresh the visible history just
                # like record_application(), without waiting for another utterance.
                self._publish_history_locked(interaction_id, force=True)

    def abandon_request(self, request_id: int, error: str) -> None:
        with self._lock:
            if request_id in self._active_edit_pipelines:
                self.finish_pending_llm_request(request_id, reason=error)
        self.feedback(request_id, "abandoned", error=error)

    def record_application(
        self,
        *,
        action: str,
        session_id: int = 0,
        request_id: int = 0,
        mode: str = "",
        application: str = "",
        target_key: str = "",
        before_text: str | None = None,
        candidate_text: str | None = None,
        final_text: str | None = None,
        method: str = "automatic",
        error: str | None = None,
        interaction_id: str = "",
        occurred_at: str = "",
    ) -> str:
        """Append an application/cancel/undo event to one utterance."""
        with self._lock:
            if interaction_id:
                # Deferred events carry a stable id: session/request numbers
                # may have been reused after reconnect. Never recreate data
                # the user deleted while the event was waiting to be saved.
                if not self._interaction_path(interaction_id).is_file():
                    return ""
            else:
                interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is None:
                interaction_id = self._session_interactions.get(int(session_id))
            if interaction_id is None and int(session_id) > 0:
                interaction_id = self._ensure_interaction_locked(int(session_id))
            if interaction_id is None:
                return ""
            record = self._interaction_data(interaction_id)
            if method == "input_method":
                # Settlement/undo may arrive after focus moved. The owner
                # captured for this session takes precedence over the live client.
                target = record.get("target", {})
                application = target.get("application") or application
                target_key = target.get("key") or target_key
            occurred_at = occurred_at or _utc_now()
            event = {
                "type": "application",
                "action": str(action),
                "occurred_at": occurred_at,
                "session_id": int(session_id),
                "request_id": int(request_id),
                "mode": str(mode),
                "method": str(method),
            }
            if application:
                event["application"] = str(application)
            if target_key:
                event["target_key"] = str(target_key)
            if before_text is not None:
                event["before_text"] = str(before_text)
            if candidate_text is not None:
                event["candidate_text"] = str(candidate_text)
            if final_text is not None:
                event["final_text"] = str(final_text)
            if error:
                event["error"] = str(error)
            normalized_action = str(action)
            normalized_mode = str(mode)
            explicit_edit = method == "input_method" and record["mode"].get("user_intent") == "edit"
            if explicit_edit:
                normalized_mode = "edit"
                # Native restores the instruction as dictated text on failure or
                # cancellation. That is not a successful dictation intent label.
                if normalized_action == "applied" and mode == "dictation":
                    # Undo clears final_applied, and deleting an instruction can
                    # itself be undone even if its edit never succeeded. Retain
                    # verified edit application evidence across all history steps.
                    edit_applied = record["mode"].get("edit_ever_applied")
                    if edit_applied is None:
                        # Older records have no marker. Only an actual application
                        # receipt is proof; a completed model request is not.
                        edit_applied = record["mode"].get("final_applied") == "edit" or any(
                            item.get("type") == "application" and item.get("action") == "applied"
                            and item.get("mode") == "edit"
                            for item in self._read_jsonl(self._interaction_dir(interaction_id) / "events.jsonl"))
                        record["mode"]["edit_ever_applied"] = edit_applied
                    normalized_action = ("apply_failed" if error else "undone"
                                         if edit_applied else "cancelled")
                    event["restored_dictation"] = True
                event.update(mode=normalized_mode, action=normalized_action)
                if normalized_action == "apply_failed":
                    record["mode"].update({
                        "final_applied": "", "final_applied_at": None,
                        "training_target": "edit",
                        "training_target_source": "explicit_edit_intent",
                    })
            if normalized_mode:
                record["mode"]["selected"] = normalized_mode
            if normalized_action == "applied" and normalized_mode in {
                "dictation",
                "edit",
            }:
                if normalized_mode == "edit":
                    record["mode"]["edit_ever_applied"] = True
                # This is the stable binary-classification target. Unlike
                # ``selected``, it is written only by a real application and
                # cannot be changed by speculative/background LLM requests.
                record["mode"].update(
                    {
                        "final_applied": normalized_mode,
                        "final_applied_at": occurred_at,
                        "training_target": normalized_mode,
                        "training_target_source": "successful_application",
                    }
                )
            elif normalized_action in {"cancelled", "undone", "native_undo_sent"}:
                # An undone application is no longer a reliable accepted mode
                # label. A later successful conversion will populate it again.
                record["mode"].update(
                    {
                        "final_applied": "",
                        "final_applied_at": None,
                        "training_target": None,
                        "training_target_source": None,
                    }
                )
            if application:
                record.setdefault("target", {})["application"] = str(application)
            if target_key:
                record.setdefault("target", {})["key"] = str(target_key)
            record["outcome"].update(
                {
                    "status": normalized_action,
                    "error": str(error) if error else None,
                    "application_method": str(method),
                    "final_text": (
                        str(final_text) if final_text is not None else None
                    ),
                    "accepted": (
                        False
                        if normalized_action in {"cancelled", "undone", "apply_failed"}
                        else None
                        if normalized_action in {"applied", "native_undo_sent"}
                        else record["outcome"].get("accepted")
                    ),
                    "acceptance_strength": (
                        "unverified_undo"
                        if normalized_action == "native_undo_sent"
                        else "explicit"
                        if normalized_action in {"cancelled", "undone"}
                        else "pending_undo"
                        if normalized_action == "applied"
                        else record["outcome"].get("acceptance_strength")
                    ),
                }
            )
            record["updated_at"] = occurred_at
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(interaction_id, event)
            self._publish_history_locked(
                interaction_id,
                # History is a live projection, not the first ASR snapshot.
                # Republish every terminal application outcome so consumers
                # cannot remain stuck on the pre-routing fallback mode.
                force=True,
            )
            return interaction_id

    def record_acceptance(
        self,
        *,
        accepted: bool,
        session_id: int = 0,
        request_id: int = 0,
        strength: str,
        reason: str,
    ) -> bool:
        with self._lock:
            interaction_id = self._request_interactions.get(int(request_id))
            if interaction_id is None:
                interaction_id = self._session_interactions.get(int(session_id))
            if interaction_id is None:
                return False
            record = self._interaction_data(interaction_id)
            # Never replace an explicit rejection with a weaker inference.
            if (
                record.get("outcome", {}).get("accepted") is False
                and record.get("outcome", {}).get("acceptance_strength")
                == "explicit"
            ):
                return False
            event = {
                "type": "acceptance",
                "occurred_at": _utc_now(),
                "accepted": bool(accepted),
                "strength": str(strength),
                "reason": str(reason),
            }
            record["outcome"].update(
                {
                    "accepted": bool(accepted),
                    "acceptance_strength": str(strength),
                    "acceptance_reason": str(reason),
                }
            )
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(interaction_id, event)
            return True

    def record_mode_correction(
        self, session_id: int, *, previous_mode: str, corrected_mode: str
    ) -> None:
        session_id = int(session_id)
        if session_id <= 0:
            return
        with self._lock:
            interaction_id = self._ensure_interaction_locked(session_id)
            record = self._interaction_data(interaction_id)
            # A correction becomes a training label only after that
            # interpretation was actually applied. A failed or unsafe mode-switch
            # attempt must not replace the last successful mode.
            if (
                str(record.get("mode", {}).get("final_applied", ""))
                != str(corrected_mode)
            ):
                return
            record["mode"].update(
                {
                    "selected": str(corrected_mode),
                    "user_corrected": True,
                    "training_label": "positive",
                    "negative_mode": str(previous_mode),
                    "label_source": "explicit_mode_switch",
                    "label_recorded_at": _utc_now(),
                }
            )
            record.setdefault("outcome", {})["manually_corrected"] = True
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(interaction_id), record)
            self._append_event_locked(
                interaction_id,
                {
                    "type": "mode_corrected",
                    "occurred_at": _utc_now(),
                    "previous_mode": str(previous_mode),
                    "corrected_mode": str(corrected_mode),
                },
            )
            # Mode correction is the terminal semantic state of an explicit conversion.
            # Publish after every field above is committed so UI consumers never
            # have to infer completion from the earlier application callback.
            self._publish_history_locked(interaction_id, force=True)

    def interaction_id_for_session(self, session_id: int) -> str:
        with self._lock:
            return self._session_interactions.get(int(session_id), "")

    def association_member_for_session(
        self,
        session_id: int,
        *,
        target_key: str = "",
        mode: str = "",
        status: str = "",
    ) -> dict:
        """Return a lightweight pointer used by the recommendation engine."""
        with self._lock:
            interaction_id = self._session_interactions.get(int(session_id))
            if interaction_id is None or interaction_id in self._deleted_interactions:
                return {}
            record = self._interaction_data(interaction_id)
            return self._association_candidate(
                self._interaction_dir(interaction_id),
                record,
                target_key=target_key,
                mode=mode,
                status=status,
            )

    def record_manual_result(
        self,
        interaction_id: str,
        *,
        text: str,
        mode: str,
    ) -> str:
        """Attach a manual positive to an existing interaction without copying it."""
        value = str(text)
        if not value:
            raise ValueError("manual result cannot be empty")
        with self._lock:
            record = self._interaction_data(str(interaction_id))
            result_id = self._new_id("manual-result")
            record.setdefault("manual_results", []).append(
                {
                    "result_id": result_id,
                    "mode": str(mode),
                    "text": value,
                    "created_at": _utc_now(),
                }
            )
            record["outcome"]["manually_corrected"] = True
            record["updated_at"] = _utc_now()
            self._write_json(self._interaction_path(str(interaction_id)), record)
            return result_id

    def create_association(
        self,
        *,
        kind: str,
        subtype: str,
        chosen: dict,
        rejected: list[dict],
        source: str,
        relation_type: str = "",
    ) -> str:
        """Append one relationship row; original interaction data stays in place."""
        normalized_kind = str(kind).strip().lower()
        if normalized_kind not in {"asr", "llm"}:
            raise ValueError("association kind must be asr or llm")
        chosen_ref = self._association_reference(chosen)
        rejected_refs = [
            self._association_reference(item) for item in rejected
        ]
        if not rejected_refs:
            raise ValueError("association requires at least one rejected member")
        all_refs = [chosen_ref, *rejected_refs]
        interaction_ids = list(
            dict.fromkeys(
                str(item["interaction_id"]) for item in all_refs
            )
        )
        invalid_ids = [
            interaction_id
            for interaction_id in interaction_ids
            if _CURRENT_INTERACTION_ID.fullmatch(interaction_id) is None
        ]
        if invalid_ids:
            raise ValueError(
                "association member uses a legacy interaction id: "
                + ", ".join(invalid_ids)
            )
        with self._lock:
            if any(item in self._deleted_interactions for item in interaction_ids):
                raise ValueError("关联中有已删除的记录")
            records = {
                interaction_id: self._interaction_data(interaction_id)
                for interaction_id in interaction_ids
            }
            if normalized_kind == "llm":
                if not (
                    int(chosen_ref.get("request_id", 0)) > 0
                    or chosen_ref.get("result_id")
                ):
                    raise ValueError("LLM chosen member has no result reference")
                for reference in rejected_refs:
                    if int(reference.get("request_id", 0)) <= 0:
                        raise ValueError("LLM rejected member has no request reference")
            association_id = self._new_id(
                "asr-link" if normalized_kind == "asr" else "dpo-link"
            )
            row = {
                "schema_version": SCHEMA_VERSION,
                "association_id": association_id,
                "kind": normalized_kind,
                "subtype": str(subtype),
                "relation_type": str(relation_type),
                "source": str(source),
                "created_at": _utc_now(),
                "chosen": chosen_ref,
                "rejected": rejected_refs,
                "member_interaction_ids": interaction_ids,
            }
            rows = self._read_jsonl(self.association_index_path)
            rows.append(row)
            self._write_jsonl(self.association_index_path, rows)
            for interaction_id, record in records.items():
                ids = record.setdefault("association_ids", [])
                if association_id not in ids:
                    ids.append(association_id)
                memberships = record.setdefault("association_memberships", [])
                for role, references in (
                    ("chosen", [chosen_ref]),
                    ("rejected", rejected_refs),
                ):
                    for reference in references:
                        if reference["interaction_id"] != interaction_id:
                            continue
                        membership = {
                            "association_id": association_id,
                            "kind": normalized_kind,
                            "subtype": str(subtype),
                            "role": role,
                            "request_id": int(reference.get("request_id", 0)),
                            "result_id": str(reference.get("result_id", "")),
                        }
                        if membership not in memberships:
                            memberships.append(membership)
                record["updated_at"] = _utc_now()
                self._write_json(self._interaction_path(interaction_id), record)
            return association_id

    def load_associations(self) -> list[dict]:
        with self._lock:
            return self._read_jsonl(self.association_index_path)

    def load_association_candidates(
        self,
        kind: str,
        *,
        asr_subtype: str = "dictation_retry",
        limit: int = 40,
    ) -> list[dict]:
        """Load recent, unassociated records for the simple association center."""
        normalized_kind = str(kind).strip().lower()
        associations = self._read_jsonl(self.association_index_path)
        used = {
            interaction_id
            for association in associations
            if association.get("kind") == normalized_kind
            for interaction_id in association.get("member_interaction_ids", [])
        }
        rows: list[dict] = []
        paths = sorted(
            self.interactions_root.glob("*/record.json"),
            key=lambda path: path.parent.name,
            reverse=True,
        )
        for path in paths:
            if _CURRENT_INTERACTION_ID.fullmatch(path.parent.name) is None:
                continue
            if path.parent.name in used:
                continue
            try:
                record = self._read_json(path)
                candidate = self._association_candidate(path.parent, record)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            mode = str(candidate.get("mode", ""))
            if normalized_kind == "llm":
                if mode != "edit" or int(candidate.get("requestId", 0)) <= 0:
                    continue
            elif normalized_kind == "asr":
                expected_mode = (
                    "edit" if asr_subtype == "instruction_retry" else "dictation"
                )
                if mode != expected_mode:
                    continue
            else:
                continue
            rows.append(candidate)
            if len(rows) >= max(1, int(limit)):
                break
        return rows

    @staticmethod
    def _association_reference(value: dict) -> dict:
        interaction_id = str(value.get("interaction_id", "")).strip()
        if not interaction_id:
            raise ValueError("association member has no interaction id")
        reference = {
            "interaction_id": interaction_id,
            "record_path": f"interactions/{interaction_id}/record.json",
        }
        request_id = int(value.get("request_id", 0) or 0)
        if request_id > 0:
            reference["request_id"] = request_id
        result_id = str(value.get("result_id", "")).strip()
        if result_id:
            reference["result_id"] = result_id
        return reference

    @staticmethod
    def _association_candidate(
        interaction_dir: Path,
        record: dict,
        *,
        target_key: str = "",
        mode: str = "",
        status: str = "",
    ) -> dict:
        asr = record.get("asr", {})
        outcome = record.get("outcome", {})
        mode_record = record.get("mode", {})
        selected_mode = str(
            mode
            or mode_record.get("final_applied")
            or mode_record.get("selected", "")
        )
        requests = record.get("llm", {}).get("requests", [])
        selected_request = next(
            (
                item
                for item in reversed(requests)
                if str(item.get("mode", "")) == selected_mode
                and str(item.get("candidate_text", "") or "").strip()
            ),
            next(
                (
                    item for item in reversed(requests)
                    if str(item.get("candidate_text", "") or "").strip()
                ),
                {},
            ),
        )
        audio_file = str(record.get("audio", {}).get("file", "audio.wav"))
        audio_path = interaction_dir / audio_file
        manual_result = next(
            reversed(record.get("manual_results", [])), {}
        )
        created_at = str(record.get("created_at", ""))
        try:
            display_time = datetime.fromisoformat(created_at).astimezone().strftime(
                "%m-%d %H:%M:%S"
            )
        except ValueError:
            display_time = created_at
        return {
            "interactionId": str(record.get("interaction_id", interaction_dir.name)),
            "interaction_id": str(record.get("interaction_id", interaction_dir.name)),
            "sessionId": int(record.get("asr_session_id", 0) or 0),
            "session_id": int(record.get("asr_session_id", 0) or 0),
            "requestId": int(selected_request.get("request_id", 0) or 0),
            "request_id": int(selected_request.get("request_id", 0) or 0),
            "mode": selected_mode,
            "targetKey": str(target_key or record.get("target", {}).get("key", "")),
            "target_key": str(target_key or record.get("target", {}).get("key", "")),
            "asrText": str(asr.get("final_text", "") or ""),
            "asr_text": str(asr.get("final_text", "") or ""),
            "resultId": str(manual_result.get("result_id", "")),
            "result_id": str(manual_result.get("result_id", "")),
            "resultText": str(manual_result.get("text", "") or selected_request.get("candidate_text", "") or outcome.get("final_text", "") or ""),
            "result_text": str(manual_result.get("text", "") or selected_request.get("candidate_text", "") or outcome.get("final_text", "") or ""),
            "status": str(status or outcome.get("status", "recognized")),
            "statusLabel": str(status or outcome.get("status", "recognized")),
            "audioPath": str(audio_path) if audio_path.is_file() else "",
            "audio_path": str(audio_path) if audio_path.is_file() else "",
            "createdAt": created_at,
            "created_at": created_at,
            "displayTime": display_time,
        }


    def load_entries(self, limit: int | None = 100) -> list[dict]:
        """Load history once, then refresh only records this collector changed.

        Qt notifications can arrive out of order. Return the current cached
        projection, rather than trusting a possibly stale notification payload.
        Keep only lightweight display rows in memory, not audio or LLM traces.
        """
        with self._lock:
            initial_load = self._history_entries is None
            if initial_load:
                self._history_entries = {}
                paths = list(self.interactions_root.glob("*/record.json"))
            else:
                paths = [
                    self._interaction_path(interaction_id)
                    for interaction_id in self._history_dirty_ids
                ]
            for path in paths:
                interaction_id = path.parent.name
                if _CURRENT_INTERACTION_ID.fullmatch(interaction_id) is None:
                    continue
                try:
                    record = self._read_json(path)
                    if initial_load and record.get("outcome", {}).get("status") in {"apply_failed", "abandoned"}:
                        from .history_repair import recover_history_outcome
                        try:
                            events = self._read_jsonl(path.parent / "events.jsonl")
                        except (OSError, ValueError, TypeError):
                            events = []  # Missing/corrupt evidence cannot prove a repair.
                        repaired = recover_history_outcome(record,
                            events, repaired_at=_utc_now())
                        if repaired is not None:
                            self._write_json(path, repaired)
                            record = repaired
                    entry = self._history_entry(path.parent, record)
                except (OSError, ValueError, TypeError, KeyError):
                    entry = None
                if entry is None:
                    self._history_entries.pop(interaction_id, None)
                else:
                    self._history_entries[interaction_id] = entry
            if paths:
                self._history_rows = sorted(
                    self._history_entries.values(),
                    key=lambda item: (
                        str(item.get("createdAt", "")),
                        str(item.get("interactionId", "")),
                    ),
                    reverse=True,
                )
            self._history_dirty_ids.clear()
            # Callers/QML must not be able to modify the shared cached rows.
            rows = self._history_rows if limit is None else self._history_rows[: max(0, int(limit))]
            return [dict(row) for row in rows]

    def load_details(self, interaction_id: str) -> dict:
        """Read large evidence only when one row is expanded, within this store."""
        from .history_details import history_details
        if _CURRENT_INTERACTION_ID.fullmatch(str(interaction_id)) is None:
            return {"error": "没有可读取的记录"}
        with self._lock:
            directory = self._interaction_dir(interaction_id)
            path = directory / "record.json"
            if (interaction_id in self._deleted_interactions or self.interactions_root.is_symlink()
                    or directory.is_symlink() or path.is_symlink() or not path.is_file()):
                return {"error": "记录已删除或不可用"}
            return history_details(directory, self._read_json(path))

    def delete_entry(self, interaction_id: str) -> bool:
        """Delete one record and its links, without resetting live session bindings.

        Stage the directory while related JSON is updated. Failed metadata writes
        restore the record; failed file cleanup can be retried with the same ID.
        The in-memory tombstone suppresses delayed callbacks for this session.
        """
        interaction_id = str(interaction_id)
        if _CURRENT_INTERACTION_ID.fullmatch(interaction_id) is None:
            raise ValueError("invalid interaction id")
        with self._lock:
            directory = self._interaction_dir(interaction_id)
            staging_root = self.user_root / ".deleted-history"
            staged = staging_root / interaction_id
            if (self.interactions_root.is_symlink() or staging_root.is_symlink()
                    or directory.is_symlink() or staged.is_symlink()):
                raise ValueError("refusing a linked history directory")
            if directory.exists():
                if staged.exists() or not directory.is_dir():
                    raise ValueError("history deletion is already staged")
                if self._interaction_path(interaction_id).is_symlink():
                    raise ValueError("refusing a linked history record")
                associations = self._read_jsonl(self.association_index_path)
                removed = [row for row in associations
                           if interaction_id in row.get("member_interaction_ids", [])]
                removed_ids = {row["association_id"] for row in removed}
                other_ids = {member for row in removed for member in row["member_interaction_ids"]
                             if member != interaction_id}
                updates = []
                for other_id in other_ids:
                    if _CURRENT_INTERACTION_ID.fullmatch(str(other_id)) is None:
                        raise ValueError("invalid association member")
                    path = self._interaction_path(other_id)
                    if path.is_symlink() or path.parent.is_symlink():
                        raise ValueError("refusing a linked association record")
                    if not path.is_file():
                        continue
                    original = self._read_json(path)
                    updated = dict(original)
                    updated["association_ids"] = [value for value in original.get("association_ids", [])
                                                  if value not in removed_ids]
                    updated["association_memberships"] = [value for value in original.get("association_memberships", [])
                                                          if value.get("association_id") not in removed_ids]
                    updates.append((path, original, updated))
                staging_root.mkdir(parents=True, exist_ok=True)
                directory.rename(staged)
                written = []
                try:
                    for path, original, updated in updates:
                        self._write_json(path, updated)
                        written.append((path, original))
                    if removed:
                        self._write_jsonl(self.association_index_path, [row for row in associations if row not in removed])
                except Exception:
                    for path, original in reversed(written):
                        self._write_json(path, original)
                    staged.rename(directory)
                    raise
            elif not staged.is_dir():
                return False
            self._deleted_interactions.add(interaction_id)
            self._history_dirty_ids.add(interaction_id)
            self._published_interactions.discard(interaction_id)
            for session_id, value in self._session_interactions.items():
                if value == interaction_id:
                    self._pending_audio.pop(session_id, None)
                    self._pending_asr.pop(session_id, None)
                    self._pending_runtime_events_by_session.pop(session_id, None)
            # Staging is outside interactions, so a failed cleanup cannot make a
            # removed row reappear after restart. Retrying the same ID finishes it.
            shutil.rmtree(staged)
            return True

    def _deleted_record_path(self, path: Path) -> bool:
        return path.parent.parent == self.interactions_root and path.parent.name in self._deleted_interactions

    def is_deleted(self, interaction_id: str) -> bool:
        with self._lock:
            return interaction_id in self._deleted_interactions

    def clear(self) -> None:
        with self._lock:
            self.reset_runtime()
            if self.user_root.exists():
                shutil.rmtree(self.user_root)
            self.interactions_root.mkdir(parents=True, exist_ok=True)
            self._published_interactions.clear()
            self._history_entries = {}
            self._history_rows.clear()
            self._history_dirty_ids.clear()

    def close(self, *, wait: bool = False) -> None:
        del wait
        with self._lock:
            self._screen_generation += 1

    def _interaction_dir(self, interaction_id: str) -> Path:
        return self.interactions_root / str(interaction_id)

    def _interaction_path(self, interaction_id: str) -> Path:
        return self._interaction_dir(interaction_id) / "record.json"

    def _interaction_data(self, interaction_id: str) -> dict:
        if interaction_id in self._deleted_interactions:
            # Late persistence callbacks may still refer to a deleted live session.
            # Supply empty bookkeeping sections; all writes/publication below are
            # suppressed. No text/audio is retained and live input is not cancelled.
            return {"mode": {}, "llm": {}, "asr": {}, "audio": {},
                    "outcome": {}, "near_field": {}, "feedback": []}
        return self._read_json(self._interaction_path(interaction_id))

    def _ensure_interaction_locked(self, session_id: int) -> str:
        session_id = int(session_id)
        existing = self._session_interactions.get(session_id)
        if existing is not None:
            return existing
        updates = list(self._pending_asr.get(session_id, []))
        final_update = next(
            (row for row in reversed(updates) if row.get("kind") == "final"),
            {},
        )
        started_at = str(
            next(
                (
                    row.get("recorded_at")
                    for row in updates
                    if row.get("recorded_at")
                ),
                None,
            )
            or _utc_now()
        )
        base_interaction_id = (
            f"interaction_{_local_interaction_stamp(started_at)}"
        )
        interaction_id = base_interaction_id
        collision_index = 2
        while self._interaction_dir(interaction_id).exists() or interaction_id in self._deleted_interactions:
            interaction_id = f"{base_interaction_id}_{collision_index:02d}"
            collision_index += 1
        interaction_dir = self._interaction_dir(interaction_id)
        interaction_dir.mkdir(parents=True, exist_ok=False)
        record = {
            "schema_version": SCHEMA_VERSION,
            "interaction_id": interaction_id,
            "anonymous_user_id": self.user_id,
            "asr_session_id": session_id,
            "capture": dict(self._capture_configuration),
            "created_at": started_at,
            "updated_at": _utc_now(),
            "audio": {
                "file": "audio.wav",
                "sample_rate_hz": 16_000,
                "duration_ms": final_update.get("audio_duration_ms"),
                "available": False,
            },
            "asr": {
                "updates_file": "asr_updates.jsonl",
                "context": None,
                "backend": final_update.get("backend", ""),
                "model": final_update.get("model", ""),
                "final_text": final_update.get("text", ""),
                "latency_ms": final_update.get("latency_ms"),
                "audio_duration_ms": final_update.get("audio_duration_ms"),
                "error": final_update.get("error"),
                "final_recorded": bool(final_update),
                "training_label": None,
                "label_source": None,
                "label_recorded_at": None,
            },
            "imu": {
                "samples_file": None,
                "sample_count": 0,
                "sample_rate_hz": None,
                "dropped_samples": 0,
                "alignment_method": "",
            },
            "near_field": {
                "enabled": self._capture_configuration["speech_control_mode"] != "gesture",
                "audio_score": None,
                "activation_score": None,
                "imu_evidence_score": None,
                "context_score": None,
                "fusion_score": None,
                "fusion_weights": None,
                "model_version": None,
                "training_label": None,
                "label_source": None,
                "label_recorded_at": None,
            },
            "mode": {
                "routing": "manual",
                "fallback": "",
                "predicted": "",
                "selected": "",
                "final_applied": "",
                "final_applied_at": None,
                "training_target": None,
                "training_target_source": None,
                "user_corrected": False,
                "label_source": "system",
                "training_label": None,
                "negative_mode": "",
                "label_recorded_at": None,
            },
            "target": {},
            "llm": {"requests": []},
            "feedback": [],
            "outcome": {
                "status": "recognized" if final_update else "collecting",
                "final_text": None,
                "accepted": None,
                "acceptance_strength": None,
                "manually_corrected": False,
            },
            "association_ids": [],
            "association_memberships": [],
            "events_file": "events.jsonl",
        }
        self._write_json(self._interaction_path(interaction_id), record)
        self._write_jsonl(interaction_dir / "events.jsonl", [])
        self._write_jsonl(interaction_dir / "asr_updates.jsonl", updates)
        self._session_interactions[session_id] = interaction_id
        if self._pending_runtime_events:
            for event in self._pending_runtime_events:
                bound_event = {**event, "session_id": session_id}
                self._append_event_locked(interaction_id, bound_event)
                self._apply_runtime_evidence_locked(interaction_id, bound_event)
            self._pending_runtime_events.clear()
        session_runtime_events = self._pending_runtime_events_by_session.pop(
            session_id, []
        )
        for event in session_runtime_events:
            bound_event = {**event, "session_id": session_id}
            self._append_event_locked(interaction_id, bound_event)
            self._apply_runtime_evidence_locked(interaction_id, bound_event)
        audio = self._pending_audio.pop(session_id, None)
        if audio is not None:
            self._write_interaction_audio_locked(interaction_id, audio)
        return interaction_id

    def _write_asr_updates_locked(
        self, interaction_id: str, session_id: int
    ) -> None:
        self._write_jsonl(
            self._interaction_dir(interaction_id) / "asr_updates.jsonl",
            list(self._pending_asr.get(int(session_id), [])),
        )

    def _update_final_asr_locked(self, interaction_id: str, row: dict) -> None:
        if row.get("kind") != "final":
            return
        record = self._interaction_data(interaction_id)
        record["asr"].update(
            {
                "backend": row.get("backend", ""),
                "model": row.get("model", ""),
                "final_text": row.get("text", ""),
                "latency_ms": row.get("latency_ms"),
                "audio_duration_ms": row.get("audio_duration_ms"),
                "error": row.get("error"),
                "final_recorded": True,
            }
        )
        if record["outcome"].get("status") in {None, "", "pending", "collecting", "recording", "recognized"}:
            record["outcome"]["status"] = "recognized"
        record["updated_at"] = _utc_now()
        self._write_json(self._interaction_path(interaction_id), record)

    def _write_interaction_audio_locked(
        self, interaction_id: str, audio: np.ndarray
    ) -> None:
        path = self._interaction_dir(interaction_id) / "audio.wav"
        self._write_wav(path, audio)
        record = self._interaction_data(interaction_id)
        record["audio"].update(
            {
                "available": True,
                "duration_ms": int(round(len(audio) * 1000 / 16_000)),
                "sample_count": int(len(audio)),
            }
        )
        record["updated_at"] = _utc_now()
        self._write_json(self._interaction_path(interaction_id), record)

    def _publish_history_locked(
        self, interaction_id: str, *, force: bool = False, defer: bool = False
    ) -> dict | None:
        if interaction_id in self._deleted_interactions:
            return
        if interaction_id in self._published_interactions and not force:
            return
        record = self._interaction_data(interaction_id)
        has_final_asr = bool(record.get("asr", {}).get("final_recorded"))
        is_cancelled = str(record.get("outcome", {}).get("status", "")) == "cancelled"
        if not has_final_asr and not is_cancelled:
            return
        entry = self._history_entry(self._interaction_dir(interaction_id), record)
        if entry is None:
            return
        self._published_interactions.add(interaction_id)
        if defer:
            return entry
        if self._on_saved is not None:
            self._on_saved(entry)

    @staticmethod
    def _history_entry(interaction_dir: Path, record: dict) -> dict | None:
        from .automatic_history import automatic_history_details
        from .history_details import edit_route_summary
        audio = record.get("audio", {})
        audio_path = interaction_dir / str(audio.get("file", "audio.wav"))
        if not audio_path.is_file():
            return None
        asr = record.get("asr", {})
        text = str(asr.get("final_text", "") or "").strip()
        candidate_text = ModificationDatasetCollector._display_candidate_text(
            record
        )
        preference_eligible = any(
            str(request.get("candidate_text", "") or "").strip()
            for request in record.get("llm", {}).get("requests", [])
        )
        recorded_at = str(record.get("created_at", "") or "")
        try:
            when = datetime.fromisoformat(recorded_at).astimezone()
            display_time = when.strftime("%m-%d %H:%M:%S")
        except ValueError:
            display_time = recorded_at
        duration_ms = max(0, int(float(audio.get("duration_ms", 0) or 0)))
        imu = record.get("imu", {})
        imu_path = interaction_dir / str(imu.get("samples_file") or "imu.jsonl")
        imu_sample_count = max(0, int(imu.get("sample_count", 0) or 0))
        mode = record.get("mode", {})
        display_mode = str(
            mode.get("final_applied") or mode.get("selected") or ""
        )
        latest_edit = next((req for req in reversed(record.get("llm", {}).get("requests", []))
                            if req.get("mode") == "edit"), {})
        # Project the actual processing path, without reading audio or changing
        # the stored binary dictation/edit training label.
        processing_mode = "edit" if display_mode == "edit" else "raw"
        if processing_mode == "raw" and any(
            request.get("mode") in {"dictation", "polish"} and request.get("status") != "cancelled"
            for request in record.get("llm", {}).get("requests", [])
        ):
            processing_mode = "polish"
        outcome_status = str(
            record.get("outcome", {}).get("status", "") or ""
        )
        candidate_available = (
            ModificationDatasetCollector._display_candidate_available(record)
        )
        edit_before_text, edit_summary = (
            ModificationDatasetCollector._display_edit_details(
                record, display_mode
            )
        )
        # Multiple writes may share the millisecond updated_at timestamp.
        # Refresh an already-open manual detail panel when late OCR arrives.
        try:
            details_revision = str((interaction_dir / "record.json").stat().st_mtime_ns)
        except OSError:
            details_revision = str(record.get("updated_at", ""))
        return {
            "id": str(record.get("interaction_id", interaction_dir.name)),
            "interactionId": str(
                record.get("interaction_id", interaction_dir.name)
            ),
            "createdAt": recorded_at,
            "detailsRevision": details_revision,
            "displayTime": display_time,
            "text": text or "（未识别出文字）",
            "recognized": bool(text),
            "backend": str(asr.get("backend", "") or ""),
            "model": str(asr.get("model", "") or ""),
            "durationSeconds": duration_ms / 1000,
            "durationLabel": f"{duration_ms / 1000:.1f} 秒",
            "audioPath": str(audio_path),
            "recordPath": str(interaction_dir / "record.json"),
            "hasImu": imu_path.is_file() and imu_sample_count > 0,
            "imuSampleCount": imu_sample_count,
            "dataSummary": (
                f"音频已保存 · IMU {imu_sample_count} 条"
                if imu_path.is_file() and imu_sample_count > 0
                else "音频已保存 · IMU 未采集"
            ),
            "error": str(record.get("outcome", {}).get("error") or asr.get("error") or ""),
            "mode": display_mode,
            "processingMode": processing_mode,
            "reexecuted": any(request.get("reexecuted", False)
                              for request in record.get("llm", {}).get("requests", [])
                              if isinstance(request, dict)),
            "modeLabel": (
                "编辑指令"
                if display_mode == "edit"
                else "听写输入"
                if display_mode == "dictation"
                else "语音记录"
            ),
            "outcome": outcome_status,
            "candidateText": candidate_text,
            "candidateAvailable": candidate_available,
            "candidateEmpty": candidate_available and not bool(candidate_text),
            "editBeforeText": edit_before_text,
            "editSummary": edit_summary,
            "editRoute": edit_route_summary(latest_edit),
            "application": str(
                record.get("target", {}).get("application", "")
                or (asr.get("context") or {}).get("application", "") or ""
            ),
            "preferenceEligible": preference_eligible,
            "automaticDetails": automatic_history_details(interaction_dir, record),
            "dictationPreviewUpdatedAt": record.get("dictation_preview", {}).get("updated_at", ""),
        }

    @staticmethod
    def _display_candidate_text(record: dict) -> str:
        outcome = record.get("outcome", {})
        # This field is the result shown as applied in Voice History, not a
        # speculative model answer. Failed/unchanged candidates and restored
        # originals remain in the raw record for diagnostics and associations.
        if str(outcome.get("status", "")) not in {"applied", "confirm"}:
            return ""
        outcome_status = str(outcome.get("status", ""))
        final_value = outcome.get("final_text")
        final_text = str(final_value or "").strip()
        if outcome_status in {"applied", "confirm"} and final_value is not None:
            return final_text
        requests = record.get("llm", {}).get("requests", [])
        mode = record.get("mode", {})
        selected_mode = str(
            mode.get("final_applied") or mode.get("selected") or ""
        )
        for request in reversed(requests):
            if (
                str(request.get("mode", "")) == selected_mode
                and request.get("status") == "completed"
                and "candidate_text" in request
            ):
                return str(request.get("candidate_text") or "").strip()
        return ""

    @staticmethod
    def _display_candidate_available(record: dict) -> bool:
        outcome = record.get("outcome", {})
        outcome_status = str(outcome.get("status", ""))
        if outcome_status not in {"applied", "confirm"}:
            return False
        if (
            outcome_status in {"applied", "confirm"}
            and outcome.get("final_text") is not None
        ):
            return True
        mode = record.get("mode", {})
        selected_mode = str(
            mode.get("final_applied") or mode.get("selected") or ""
        )
        return any(
            str(request.get("mode", "")) == selected_mode
            and request.get("status") == "completed"
            and "candidate_text" in request
            for request in reversed(record.get("llm", {}).get("requests", []))
        )

    @staticmethod
    def _display_edit_details(
        record: dict, display_mode: str
    ) -> tuple[str, str]:
        if str(display_mode) != "edit":
            return "", ""
        outcome = record.get("outcome", {})
        outcome_status = str(outcome.get("status", ""))
        if outcome_status not in {"applied", "confirm", "undone", "native_undo_sent"}:
            return "", ""
        selected_request = next(
            (
                request
                for request in reversed(
                    record.get("llm", {}).get("requests", [])
                )
                if str(request.get("mode", "")) == "edit"
                and request.get("status") == "completed"
                and "candidate_text" in request
            ),
            None,
        )
        before_text = ""
        request_result = ""
        request_result_known = False
        if selected_request is not None:
            request_input = selected_request.get("input", {})
            if isinstance(request_input, dict):
                before_text = str(request_input.get("target_text", "") or "")
            request_result = str(
                selected_request.get("candidate_text", "") or ""
            )
            request_result_known = True

        if (
            outcome_status in {"applied", "confirm"}
            and outcome.get("final_text") is not None
        ):
            after_text = str(outcome.get("final_text") or "")
            result_known = True
        else:
            # An undo stores the restored original text in outcome.final_text.
            # Its edit summary must describe the result that was undone, not
            # compare the original text with itself.
            after_text = request_result
            result_known = request_result_known
        return before_text, _edit_change_summary(
            before_text, after_text, result_known=result_known
        )

    def _update_llm_request_locked(
        self, interaction_id: str, request_id: int, updates: dict
    ) -> None:
        record = self._interaction_data(interaction_id)
        requests = record["llm"].setdefault("requests", [])
        request = next(
            (
                item
                for item in requests
                if int(item.get("request_id", 0)) == int(request_id)
            ),
            None,
        )
        if request is None:
            request = {"request_id": int(request_id)}
            requests.append(request)
        request.update(_json_value(updates))
        record["updated_at"] = _utc_now()
        self._write_json(self._interaction_path(interaction_id), record)

    def _append_event_locked(self, interaction_id: str, event: dict) -> None:
        path = self._interaction_dir(interaction_id) / "events.jsonl"
        rows = self._read_jsonl(path)
        rows.append(_json_value(event))
        self._write_jsonl(path, rows)

    @staticmethod
    def _runtime_evidence_fields(message: str) -> dict:
        summary = str(message).splitlines()[0].strip()
        stage_match = re.match(r"^(STAGE[12])\b", summary, re.IGNORECASE)
        fields: dict[str, object] = {}
        if stage_match:
            fields["stage"] = stage_match.group(1).lower()
            fields["component"] = "detector"
        asr_match = re.match(
            r"^\[ASR\]\s+(START|END|ABORT|CANCEL)\b",
            summary,
            re.IGNORECASE,
        )
        if asr_match:
            fields["component"] = "asr_session"
            fields["phase"] = asr_match.group(1).lower()
        elif summary.startswith("[ASR TIMING]"):
            fields["component"] = "asr_timing"
        for key in ("sample", "score", "probability", "threshold", "t"):
            match = re.search(
                rf"\b{key}=\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))",
                summary,
                re.IGNORECASE,
            )
            if match is None:
                continue
            field_name = "time_s" if key == "t" else key
            fields[field_name] = (
                int(float(match.group(1)))
                if key == "sample"
                else float(match.group(1))
            )
        window_match = re.search(
            r"\bwindow=\[\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*"
            r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*\]",
            summary,
            re.IGNORECASE,
        )
        if window_match is not None:
            fields["window_start_s"] = float(window_match.group(1))
            fields["window_end_s"] = float(window_match.group(2))
        logits_match = re.search(
            r"\blogits=\(\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*"
            r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*\)",
            summary,
            re.IGNORECASE,
        )
        if logits_match is not None:
            fields["logits"] = [
                float(logits_match.group(1)),
                float(logits_match.group(2)),
            ]
        duration_match = re.search(
            r"\bduration=\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))s\b",
            summary,
            re.IGNORECASE,
        )
        if duration_match is not None:
            fields["duration_s"] = float(duration_match.group(1))
        rejects_match = re.search(r"\brejects=(\d+)\b", summary, re.IGNORECASE)
        if rejects_match is not None:
            fields["reject_count"] = int(rejects_match.group(1))
        reason_match = re.search(r"\breason=([^\s]+)", summary, re.IGNORECASE)
        if reason_match is not None:
            fields["reason"] = reason_match.group(1)
        decision = re.search(
            r"\b(ACTIVATE|REJECT|ACCEPT|TRIGGER|PASS)\b",
            summary,
            re.IGNORECASE,
        )
        if decision is not None:
            fields["decision"] = decision.group(1).lower()
        return fields

    def _apply_runtime_evidence_locked(
        self, interaction_id: str, event: dict
    ) -> None:
        stage = str(event.get("stage", ""))
        if not stage:
            return
        record = self._interaction_data(interaction_id)
        near_field = record["near_field"]
        score = event.get("score")
        decision = str(event.get("decision", "") or "").lower()
        if stage == "stage2":
            # ``near_field`` is compact training metadata. Per-window Stage2
            # evidence remains available in events.jsonl for diagnostics and
            # must not be duplicated into every Interaction record.
            activation_missing = near_field.get("activation_score") is None
            if decision in {"activate", "accept"} and activation_missing:
                if score is not None:
                    near_field["activation_score"] = float(score)
                    near_field["stage2_score"] = float(score)
                    near_field["audio_score"] = float(score)
                near_field["detector_decision"] = decision
            elif not decision and score is not None:
                near_field["stage2_score"] = float(score)
                near_field["audio_score"] = float(score)
        elif score is not None:
            near_field[f"{stage}_score"] = float(score)
        if event.get("threshold") is not None:
            near_field[f"{stage}_threshold"] = float(event["threshold"])
        if decision and stage != "stage2":
            near_field["detector_decision"] = decision
        record["updated_at"] = _utc_now()
        self._write_json(self._interaction_path(interaction_id), record)

    @staticmethod
    def _llm_input(mode: str, raw_text: str, target_text: str, polish_candidates=(), polish_glossary=()) -> dict:
        from ..text_processing.prompts import (
            DICTATION_PROMPT,
            polish_model_input,
            EDIT_FRAGMENT_PROMPT,
            EDIT_FULL_TEXT_PROMPT,
            EDIT_TOOL_REQUIRED_PROMPT,
        )

        if str(mode) == "polish":
            return polish_model_input(raw_text.strip(), polish_candidates, polish_glossary)
        if str(mode) == "edit":
            user_content = (
                "<待修改文本>\n"
                f"{target_text}\n"
                "</待修改文本>\n\n"
                "<修改要求>\n"
                f"{raw_text}\n"
                "</修改要求>"
            )
            return {
                "instruction": raw_text,
                "target_text": target_text,
                "user_content": user_content,
                "system_prompts": {
                    "fragment": EDIT_FRAGMENT_PROMPT + EDIT_TOOL_REQUIRED_PROMPT,
                    "full": EDIT_FULL_TEXT_PROMPT + EDIT_TOOL_REQUIRED_PROMPT,
                },
            }
        return {
            "instruction": raw_text,
            "target_text": "",
            "user_content": raw_text,
            "system_prompt": DICTATION_PROMPT,
        }

    @staticmethod
    def _read_jsonl(path: Path) -> list[dict]:
        if not path.is_file():
            return []
        rows: list[dict] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
        return rows

    @staticmethod
    def _new_id(prefix: str) -> str:
        stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S-%f")
        return f"{prefix}_{stamp}"

    def _prune_pending_locked(self) -> None:
        session_ids = sorted(set(self._pending_audio) | set(self._pending_asr))
        for session_id in session_ids[:-_MAX_PENDING_SESSIONS]:
            self._pending_audio.pop(session_id, None)
            self._pending_asr.pop(session_id, None)

    @staticmethod
    def _read_json(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_json(self, path: Path, data: dict) -> None:
        if self._deleted_record_path(path):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
        # All InteractionRecord writes pass through here under _lock, including
        # audio/ASR callbacks and changes that don't publish a UI notification.
        # Invalidate after the atomic write so load_entries sees the latest data.
        if path.name == "record.json" and path.parent.parent == self.interactions_root:
            self._history_dirty_ids.add(path.parent.name)

    def _write_jsonl(self, path: Path, rows: list[dict]) -> None:
        if self._deleted_record_path(path):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        temporary.replace(path)

    def _write_wav(self, path: Path, audio: np.ndarray) -> None:
        if self._deleted_record_path(path):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        pcm = np.rint(np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
        temporary = path.with_suffix(path.suffix + ".tmp")
        with wave.open(str(temporary), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16_000)
            output.writeframes(pcm.tobytes())
        temporary.replace(path)

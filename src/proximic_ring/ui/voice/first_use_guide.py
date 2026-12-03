"""A single, receipt-driven lesson in the focused editor."""
from PySide6.QtCore import QObject, QTimer, Signal

from ...gestures.gesture_settings import GESTURE_LABELS
from ...text_processing.model import INPUT_MODE_EDIT


class FirstUseVoiceGuide(QObject):
    changed = Signal()
    setting = "onboarding/voiceInputProgress"

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.inline = owner.inlineInput
        saved = owner._settings.value(self.setting, "input")
        # The old "edit" milestone only certified an input, not a polish.
        self.progress = saved if saved in {"need_polish", "need_edit", "complete"} else "input"
        self.key = None
        self.step = ""
        self._goal = ""
        self._written = False
        self._editing = False
        self._polish_receipt = None
        self._spoken_polish = False
        self._suspended = False
        self._focus_check = QTimer(self, interval=400)
        self._focus_check.timeout.connect(self._check_focus)
        owner.firstUseVoiceGuide = self
        owner.voiceGuideResetRequested.connect(self.reset)
        if self.inline.enabled:
            self.inline.began.connect(self._begin)
            self.inline.changed.connect(self._observe)
            self.inline.interrupted.connect(self._leave)
            self.inline.transactionSettled.connect(self._settled)
            self.inline.actionRequested.connect(self._action)
        else:
            owner.desktopVoiceBegan.connect(self._desktop_begin)
            owner.desktopVoiceWritten.connect(self._desktop_written)
            owner.transcriptChanged.connect(self._desktop_changed)
            owner.interactionChanged.connect(self._desktop_changed)
            owner.connectedChanged.connect(self._leave)
        owner.voiceTutorial.changed.connect(self._availability_changed)
        owner.settingsChanged.connect(self._availability_changed)
        owner.gestureSettingsChanged.connect(self._availability_changed)

    def reset(self):
        self._leave()
        self._save("input")

    def current_key(self):
        return (self.inline._epoch, self.inline._client_id, self.inline._utterance_id)

    def _available(self):
        return (self.progress != "complete" and self.owner.desktopOutputEnabled
                and not self.owner.voiceTutorial.active and not self.inline.stroke_mode)

    def _availability_changed(self):
        if not self._available():
            self._leave()
        elif self.step:
            self.changed.emit()

    def awaiting_polish_here(self):
        if (self.step not in {"polish", "polishing"} or not self._available()
                or self.key != self.current_key() or not self.inline.ready):
            return False
        pending = self.inline._pending_gesture_focus
        if pending and tuple(pending[0][:3]) != self.key:
            return False
        origin = self.inline._sentence_origin
        return not origin or self.inline._foreground_identity() == origin

    def edit_request_error(self, key, instruction):
        if self.key == tuple(key[:3]):
            if self._written:
                return "这句已经写好了。想再改，重新开口就行。"
            if self._goal == "input" and not self._opening_help_gesture():
                return "这里可以直接说，试着说一句想写的话。"
            if self._goal == "voice_polish" and "润色" not in instruction:
                return "这一步请说「润色上一句」。"
        return ""

    def _action(self, action):
        if action == "begin":
            self._detach()
            # Use explicit gestures for the lesson even in automatic mode. The
            # user's configured routing and polish preferences stay intact.
            self.inline.set_guided_manual(self._available())
        elif action in {"cancel", "reset", "redo", "retry_edit"}:
            self._leave()

    def _detach(self):
        self.key = None
        self._editing = self._written = self._suspended = False
        self._polish_receipt = None
        self._focus_check.stop()

    def _leave(self):
        self._detach()
        self._spoken_polish = False
        self._show("")
        if self.inline.enabled:
            self.inline.set_guided_manual(False)

    def _begin(self):
        if self._available() and self.inline.ready:
            # A fresh client cannot polish a sentence from a retired client.
            # Re-establish a real sentence here if that step was interrupted.
            fallback = self.progress == "need_polish" and self._spoken_polish and bool(self.inline._view.get("original"))
            self._start(self.current_key(), spoken_polish=fallback)
            self._observe()

    def _start(self, key, *, spoken_polish):
        self._detach()
        self.key = key
        self._goal = "edit" if self.progress == "need_edit" else "voice_polish" if spoken_polish else "input"
        self._spoken_polish = False
        self._show({"input": "speak", "edit": "edit_speak", "voice_polish": "polish_speak"}[self._goal])

    def _observe(self):
        if self.key is None:
            return
        state = self.inline._view
        phase = state.get("phase")
        saved = self.inline._source_return.saved
        if self._written and saved and not self.inline.ready:
            if (saved["epoch"], saved["client_id"], saved["utterance_id"]) == self.key:
                self._suspended = True
                self._focus_check.start()
                return
        if (self._suspended and self.inline.ready and self.inline._epoch == self.key[0]
                and self.inline._utterance_id == self.key[2]):
            self.key = self.current_key()
            self._suspended = False
        if (self.key != self.current_key() or not self.inline.ready or not self._available()
                or phase in {"idle", "undone", "interrupted", "error"}):
            self._leave()
            return
        if self.inline.session_basic_dictation and self._goal != "input":
            self._show("basic_editor")
            return
        if self._written and self.step in {"polish_begin", "edit_begin"}:
            # A write receipt can precede the last "editing" state update.
            # This instruction now waits for a new voice session.
            return
        self._editing |= bool(state.get("edit_requested")) or phase == "editing"
        if phase == "listening" and not self._editing:
            self._heard(state.get("raw") or "")
        elif phase == "polishing":
            self._show("polishing")
        elif phase in {"editing", "finishing"} or (phase == "listening" and self._editing):
            self._show("applying" if self._editing else "committing")
        elif phase == "dictated" and self._written and not state.get("awaiting_readback"):
            if self._goal == "input" and self.progress == "need_polish":
                if (state.get("polished") and not state.get("error") and self._polish_receipt is not None
                        and state.get("revision") == self._polish_receipt):
                    self._polished()
                elif not state.get("polished"):
                    self._offer_polish()
            elif self._goal != "input":
                # A system endpoint can finish audio without a ring action.
                self._show("polish_begin" if self._goal == "voice_polish" else "edit_begin")

    def _heard(self, words):
        if not words.strip():
            return
        if self._goal == "voice_polish" and "润色" not in words:
            self._show("polish_speak")
            return
        self._show({"input": "dictate", "edit": "apply_edit", "voice_polish": "apply_polish"}[self._goal])

    def _settled(self, key, phase, text, error, previous):
        if (previous or not self.key or tuple(key[:3]) != self.key or self.key != self.current_key()
                or not self._available()):
            return
        if phase in {"undone", "interrupted", "error"}:
            self._leave()
            return
        if error:
            if self.progress == "need_polish" and self._written:
                self._polish_receipt = None
                self._show("polish_begin" if self._spoken_polish else "polish")
            elif self._goal == "input":
                self._show("retry_input")
            else:
                self._show("polish_begin" if self._goal == "voice_polish" else "edit_begin")
            return
        if phase == "dictated" and self._goal == "input" and not self._editing and text.strip():
            if self._written:
                self._polish_receipt = key[3]
            else:
                self._written = True
                self._save("need_polish")
            self._observe()
        elif phase == "edited" and self._editing:
            if self._goal == "input" and not self._written:
                if text.strip() and self._opening_help_gesture():
                    # The palette can polish a dictated range. For an already
                    # applied edit, polish the new text through a spoken edit.
                    self._written = self._spoken_polish = True
                    self._save("need_polish")
                    self._show("polish_begin")
                    self._focus_check.start()
                else:
                    self._show("retry_input")
            elif self._goal == "edit" and self.progress == "need_edit":
                self._complete()
            elif self._goal == "voice_polish" and "润色" in (self.inline._view.get("raw") or ""):
                self._polished()
        elif phase == "dictated" and self._goal != "input":
            self._written = True
            self._spoken_polish = self._goal == "voice_polish"
            self._show("polish_begin" if self._spoken_polish else "edit_begin")
        elif phase == "dictated" and not self._written:
            self._show("retry_input")

    def _offer_polish(self):
        has_polish = (self._gesture("polish") and self.inline._view.get("can_polish", True)
                      and not self.inline.session_basic_dictation)
        self._spoken_polish = not has_polish
        self._show("polish_begin" if self._spoken_polish else "polish")
        self._focus_check.start()

    def _polished(self):
        self._written = True
        self._save("need_edit")
        self._show("edit_begin")
        self._focus_check.start()

    def _complete(self):
        self._save("complete")
        self._leave()

    def _check_focus(self):
        if self._suspended and not self.inline._source_return.saved:
            self._leave()
        elif self.inline._sentence_origin and self.inline._foreground_identity() != self.inline._sentence_origin:
            self._leave()

    def _desktop_begin(self, session):
        if self._available():
            self._start(session, spoken_polish=self.progress == "need_polish")

    def guiding_desktop(self):
        return not self.inline.enabled and self._available()

    def _desktop_changed(self):
        if self.key is None:
            return
        state = self.owner._interaction_state
        if self.owner._latest_asr_session_id != self.key or state in {"idle", "error", "no_result", "cancelled", "undone"}:
            self._leave()
        elif state == "listening":
            self._heard(self.owner._transcript_primary_text)
        elif state == "processing":
            self._show("committing" if self._goal == "input" else "applying")

    def _desktop_written(self, session, mode, has_text):
        if self.key != session or not self._available():
            return
        if self._goal == "input":
            if not has_text:
                self._show("retry_input")
            else:
                self._save("need_polish")
                self._show("polish_begin")
        elif mode == INPUT_MODE_EDIT:
            if self._goal == "edit":
                self._complete()
            elif "润色" in self.owner._transcript_primary_text:
                self._polished()
        else:
            self._show("polish_begin" if self._goal == "voice_polish" else "edit_begin")

    def _save(self, progress):
        if self.progress != progress:
            self.progress = progress
            self.owner._settings.setValue(self.setting, progress)
            self.owner._settings.sync()

    def _show(self, step):
        if self.step != step:
            self.step = step
            self.changed.emit()

    def _gesture(self, action):
        return next((g for g in self.owner.gestureBindings.get(action, ()) if g in GESTURE_LABELS), "")

    def _opening_help_gesture(self):
        if self.inline.enabled and (self.inline.session_basic_dictation or
                                    (self.inline._windows and "can_convert" not in self.inline._view)):
            return ""
        return self._gesture("switch_mode")

    def allows_conversion(self):
        if self.step in {"speak", "dictate"}:
            return bool(self._opening_help_gesture())
        return self.expected_action() == "switch_mode"

    # Called in the normal input gesture route before it can finish recording,
    # convert a composition, or dispatch a send. Outside-app shortcuts and
    # cancellation retain their existing route.
    def blocks_gesture(self, name, *, target=None):
        if not self.key or not self.step or not name or self.step == "basic_editor":
            return False
        if target and self.inline.enabled and tuple(target[:3]) != self.key:
            return False
        bindings = self.owner._gesture_bindings
        if name in bindings.undo or name not in (bindings.confirm + bindings.end + bindings.switch_mode
                                                 + bindings.send + bindings.polish):
            return False
        # Some ASR engines produce their first text only at the endpoint.
        # A silent/empty final never advances the lesson.
        if self.step == "speak" and name in bindings.end:
            return False
        if name in bindings.switch_mode and self.allows_conversion():
            return False
        action = self.expected_action()
        return action is None or name not in getattr(bindings, action)

    def expected_action(self):
        if self.step == "dictate":
            return "end"
        if self.step in {"edit_begin", "polish_begin", "retry_input"}:
            return "confirm"
        if self.step == "polish":
            return "polish"
        if self.step in {"apply_edit", "apply_polish"}:
            return "switch_mode"
        return None

    @staticmethod
    def _gesture_label(gesture):
        return {
            "double-index-pinch": "食指捏合两次", "double-middle-pinch": "中指捏合两次",
        }.get(gesture, GESTURE_LABELS.get(gesture, "").split("（")[0])

    def hint(self):
        if not self.step:
            return {}
        action = self.expected_action()
        gesture = self._gesture(action) if action else ""
        label = self._gesture_label(gesture)
        if action == "confirm" and self.owner.speechControlMode == "proximity":
            label, gesture = "靠近嘴边", ""
        captions = {
            "speak": ("直接说", "想写什么就说什么，比如「周五三点见」。"),
            "dictate": ("原话定稿", "说完后，把原话写入输入框。"),
            "committing": ("正在写入", "马上就能在这里看到刚说的话。"),
            "polish": ("润色", "意思不变，把刚才那句说得更顺一点。"),
            "polishing": ("正在润色", "改好后，还可以接着说想怎么改。"),
            "polish_begin": ("开始润色", "接着说「润色上一句」。"),
            "polish_speak": ("说「润色上一句」", "我来把刚写好的话说得更顺一点。"),
            "apply_polish": ("润色", "说完了，就用这个手势。"),
            "edit_begin": ("随心改", "识别错了？换主意了？直接说想怎么改。"),
            "edit_speak": ("想怎么改，直接说", "改错字、补一句、换个说法，都行。\n也能分段、翻译，或帮你重新写。"),
            "apply_edit": ("帮我改", "说完了，就按你的意思改。"),
            "applying": (("正在帮你写", "写好了就会出现在这里。") if self._goal == "input"
                         else ("正在帮你改", "改好的文字会出现在这里。")),
            "retry_input": ("再说一次", "想写什么就说什么。"),
            "basic_editor": ("换个输入框试试", "这里可以直接说。想改文字，换个地方再试。"),
        }
        title, detail = captions[self.step]
        alternative = ""
        if self.step in {"speak", "dictate"}:
            help_gesture = self._opening_help_gesture()
            if help_gesture and self.step == "speak":
                title = "直接说或者帮我说"
                detail = "想说什么都行。说个大意，我来帮你写。"
            elif help_gesture:
                alternative = f"{self._gesture_label(help_gesture)} · 帮我说"
                detail = "说完后，照原话写或让我帮你写。"
        if label:
            title = f"{label} · {title}"
        elif action:
            title = "请先设置" + {"end": "结束", "confirm": "开始", "polish": "润色", "switch_mode": "编辑"}[action] + "手势"
        return dict(title=title, alternative=alternative, detail=detail, gesture=gesture)

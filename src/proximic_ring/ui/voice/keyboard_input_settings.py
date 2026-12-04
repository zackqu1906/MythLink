"""Edit the macOS input method's own keyboard preferences from the desktop."""

import sys

from PySide6.QtCore import QEvent, QObject, Property, QTimer, QUrl, Signal, Slot

from ...voice.ime.input_method_install import BUNDLE_ID


_CHINESE_MODES = ("pinyin", "wubi", "doublePinyin")
_MODE_KEY = "MythlinkRimeKeyboardMode"
_CHINESE_MODE_KEY = "MythlinkRimeLastChineseMode"
_LEGACY_TOGGLE_KEY = "MythlinkRimeEnglishToggleEnabled"
_LEGACY_SHORTCUTS = {
    "pageBrackets": ("MythlinkRimePageShortcut", "brackets"),
    "selectSecondThird": ("MythlinkRimeCandidateShortcut", "punctuation"),
    "selectFourthFifth": ("MythlinkRimeCandidateShortcut", "punctuation"),
}
_HOTWORD_PATH_KEY = "MythlinkRimeHotwordPath"
_POLISH_ENABLED_KEY = "MythlinkRimeKeyboardPolishEnabled"
_POLISH_SCREEN_CONTEXT_ENABLED_KEY = "MythlinkRimeKeyboardPolishScreenContextEnabled"
_OPTIONS = {
    "layout": ("MythlinkRimeCandidateLayout", "vertical", ("vertical", "horizontal")),
    "fontSize": ("MythlinkRimeCandidateFontSize", 15, (13, 15, 18)),
    "asciiPunctuation": ("MythlinkRimeASCIIPunctuation", False, (False, True)),
    "polishEnabled": (_POLISH_ENABLED_KEY, False, (False, True)),
    "polishScreenContextEnabled": (_POLISH_SCREEN_CONTEXT_ENABLED_KEY, False, (False, True)),
    "wubiShowCodes": ("MythlinkRimeWubiShowCodes", False, (False, True)),
    "pageMinusPlus": ("MythlinkRimePageMinusPlus", True, (False, True)),
    "pageBrackets": ("MythlinkRimePageBrackets", False, (False, True)),
    "selectSecondThird": ("MythlinkRimeSelectSecondThird", False, (False, True)),
    "selectFourthFifth": ("MythlinkRimeSelectFourthFifth", False, (False, True)),
    "englishShortcut": (
        "MythlinkRimeEnglishShortcut", "shift", ("shift", "controlShiftSpace", "disabled"),
    ),
}


class KeyboardInputSettings(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values = {"scheme": "pinyin", **{name: entry[1] for name, entry in _OPTIONS.items()}}
        self._error = ""

    def _get(self, key):
        from CoreFoundation import CFPreferencesCopyAppValue

        return CFPreferencesCopyAppValue(key, BUNDLE_ID)

    def _write(self, entries):
        from CoreFoundation import CFPreferencesAppSynchronize, CFPreferencesSetAppValue

        for key, value in entries.items():
            CFPreferencesSetAppValue(key, value, BUNDLE_ID)
        return CFPreferencesAppSynchronize(BUNDLE_ID)

    @Property("QVariantMap", notify=changed)
    def values(self):
        return self._values

    @Property(str, notify=changed)
    def error(self):
        return self._error

    def share_hotword_path(self, path):
        absolute = str(path.absolute())
        if sys.platform == "darwin" and self._get(_HOTWORD_PATH_KEY) != absolute:
            self._write({_HOTWORD_PATH_KEY: absolute})

    def polish_enabled(self) -> bool:
        return sys.platform == "darwin" and self._get(_POLISH_ENABLED_KEY) is True

    def polish_screen_context_enabled(self) -> bool:
        return sys.platform == "darwin" and self._get(_POLISH_SCREEN_CONTEXT_ENABLED_KEY) is True

    @Slot()
    def refresh(self):
        if sys.platform != "darwin":
            return
        current = self._get(_MODE_KEY)
        scheme = self._get(_CHINESE_MODE_KEY) if current == "english" else current
        values = {"scheme": scheme if scheme in _CHINESE_MODES else "pinyin"}
        for name, (key, default, options) in _OPTIONS.items():
            value = self._get(key)
            if value in options:
                values[name] = value
                continue
            if name in _LEGACY_SHORTCUTS:
                legacy_key, legacy_value = _LEGACY_SHORTCUTS[name]
                default = self._get(legacy_key) == legacy_value
            elif name == "englishShortcut":
                legacy = self._get(_LEGACY_TOGGLE_KEY)
                if isinstance(legacy, bool):
                    default = "controlShiftSpace" if legacy else "disabled"
            values[name] = default
        self._values = values
        self.changed.emit()

    @Slot(str, "QVariant")
    def setValue(self, name, value):
        if sys.platform != "darwin":
            return
        if name == "scheme":
            if value not in _CHINESE_MODES:
                return
            entries = {_CHINESE_MODE_KEY: value}
            if self._get(_MODE_KEY) != "english":
                entries[_MODE_KEY] = value
        elif name in _OPTIONS:
            key, _, options = _OPTIONS[name]
            if value not in options:
                return
            entries = {key: value}
        else:
            return
        self._error = "" if self._write(entries) else "无法保存输入法设置。"
        self.refresh()


class KeyboardSettingsLink(QObject):
    """Route a settings link even when macOS delivers it during startup."""

    _url = QUrl("mythlink://settings/keyboard")

    def __init__(self, app):
        super().__init__(app)
        self._show = None
        self._pending = False
        app.installEventFilter(self)

    def set_handler(self, show):
        self._show = show
        if self._pending:
            self._pending = False
            QTimer.singleShot(0, show)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FileOpen and event.url() == self._url:
            if self._show is None:
                self._pending = True
            else:
                self._show()
            return True
        return False

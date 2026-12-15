"""Локальные настройки приложения, доступные без подключения к серверу."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from polmon.client import i18n, theme
from polmon.client.i18n import tr
from polmon.client.locales import AUTONYMS
from polmon.client.pages import Context, Page
from polmon.client.widgets import accessible, label, unit_suffix


class SettingsPage(Page):
    key = "settings"
    language_requested = Signal(str)
    theme_requested = Signal(str)
    interval_changed = Signal(int)

    def __init__(self, context: Context, parent=None):
        super().__init__(context, parent)
        self.language = QComboBox()
        for code in i18n.languages():
            self.language.addItem(AUTONYMS[code], code)
        self.appearance = QComboBox()
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        unit_suffix(self.interval, "second")
        try:
            seconds = int(context.settings.value("connection/poll_seconds", 3))
        except (ValueError, TypeError, OverflowError):
            seconds = 3
        self.interval.setValue(seconds if 1 <= seconds <= 60 else 3)
        form = QFormLayout()
        for widget, title in ((self.language, "settings.language"),
                              (self.appearance, "settings.theme"),
                              (self.interval, "settings.interval")):
            accessible(widget, title)
            form.addRow(label(title), widget)
        self.root.addLayout(form)
        self.root.addWidget(label("settings.hint", name="muted", wrap=True))
        self.root.addStretch()
        self.retranslate()
        self.language.activated.connect(
            lambda _: self.language_requested.emit(self.language.currentData())
        )
        self.appearance.activated.connect(
            lambda _: self.theme_requested.emit(self.appearance.currentData())
        )
        self.interval.valueChanged.connect(self._save_interval)

    def _save_interval(self, seconds):
        self.context.settings.setValue("connection/poll_seconds", seconds)
        self.interval_changed.emit(seconds * 1000)

    def retranslate(self):
        self.language.setCurrentIndex(self.language.findData(i18n.language()))
        self.appearance.clear()
        for name in theme.THEMES:
            self.appearance.addItem(tr(f"theme.{name}"), name)
        self.select_theme(self.context.settings.value("view/theme", "system"))

    def select_theme(self, name):
        self.appearance.setCurrentIndex(max(0, self.appearance.findData(name)))

"""Topologies: library, YAML editor, backend validation and structural inspection."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import yaml
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from polmon.client import i18n, theme
from polmon.client.api import ApiClientError
from polmon.client.errors import error_message, yaml_problem
from polmon.client.formatting import format_mebibytes, format_millicores
from polmon.client.i18n import Msg, bind_fn, bind_tip, tr
from polmon.client.pages import Context, Page, default_folder, write_document
from polmon.client.pages.canvas_runtime import CanvasRuntime
from polmon.client.pages.live_lab import LiveLab
from polmon.client.studio import TopologyStudio, TopologyStudioModel
from polmon.client.widgets import (
    RAW_ROLE,
    Card,
    StateView,
    StatusBadge,
    YamlEditor,
    button,
    confirm,
    danger_button,
    fill_table,
    make_table,
    monospace_font,
    muted,
    primary_button,
    tint,
)
from polmon.client.yamlmap import document_id, locate, reason_line
from polmon.core.errors import PolmonError

MAX_DOCUMENT_BYTES = 2_000_000


class TopologyEditorDialog(QDialog):
    def __init__(self, parent: QWidget, page: TopologiesPage) -> None:
        # Автономные модели нужны только при открытии схемы.
        from polmon.client.pages.echo_review import EchoReview
        from polmon.client.pages.incident_review import IncidentReview
        from polmon.client.pages.scenario_player import ScenarioPlayer

        super().__init__(parent)
        self.setObjectName("topologyEditorWindow")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.studio = TopologyStudio(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 6, 10, 0)
        self.launch = primary_button("topologies.deploy", name="launchCanvas")
        self.simulate = button("player.path")
        self.scenarios = button("player.open", name="canvasScenarios")
        self.back = button("player.back")
        self.review_button = primary_button("review.open", name="incidentReview")
        self.catalog = button("player.catalog")
        self.save = button("editor.save_as", name="saveCanvas")
        self.new = button("studio.new", name="newCanvas")
        bar.addWidget(self.new)
        bar.addWidget(self.save)
        bar.addWidget(self.back)
        bar.addWidget(self.review_button)
        bar.addStretch()
        bar.addWidget(self.launch)
        bar.addWidget(self.simulate)
        bar.addWidget(self.scenarios)
        bar.addWidget(self.catalog)
        layout.addLayout(bar)
        self.runtime = CanvasRuntime(page, self, page.vm_page)
        layout.addWidget(self.runtime)
        layout.addWidget(self.studio)
        self.player = ScenarioPlayer()
        self.review = IncidentReview(self)
        self.review_button.clicked.connect(lambda: self.review.begin(self.player))
        self.player.segment.currentIndexChanged.connect(
            lambda index: self.review_button.setEnabled(index >= 0)
        )
        self.player.source.currentIndexChanged.connect(self._review_state)
        self.player.target.currentIndexChanged.connect(self._review_state)
        layout.addWidget(self.player)
        self.scenarios.clicked.connect(self._playback)
        self.back.clicked.connect(self.edit)
        self.finished.connect(self.edit)
        self.edit()
        self.preview = QDialog(self)
        self.preview.resize(940, 650)
        self.model_view = LiveLab()
        QVBoxLayout(self.preview).addWidget(self.model_view)
        self.model_view.tabs.setTabVisible(0, False)
        self.model_view.tabs.setTabVisible(1, False)
        self.echo = EchoReview(self.model_view)
        self.model_view.tabs.addTab(self.echo, tr("echo.title"))
        self.preview.finished.connect(self.model_view.reset)
        self.simulate.clicked.connect(self._simulate)
        self.retranslate()

    def _playback(self):
        self.runtime.hide()
        self.studio.cancel_link()
        self.studio.hide()
        self.save.hide()
        self.player.show()
        self.back.show()
        self.scenarios.hide()
        self.launch.hide()
        self.simulate.hide()
        self.player.build(self.studio.model.document)
        self.review_button.show()
        self._review_state()

    def _review_state(self):
        self.review_button.setEnabled(bool(self.player.network))

    def edit(self):
        self.runtime.show()
        self.player.stop()
        self.player.hide()
        self.back.hide()
        self.review_button.hide()
        self.studio.show()
        self.save.show()
        self.scenarios.show()
        self.launch.show()
        self.simulate.show()

    def _simulate(self) -> None:
        self.model_view.build(self.studio.model.document)
        self.echo.build()
        self.preview.open()

    def retranslate(self) -> None:
        self.setWindowTitle(tr("studio.window"))
        self.preview.setWindowTitle(tr("vm.model"))
        self.model_view.retranslate()
        self.model_view.tabs.setTabText(3, tr("echo.title"))
        self.echo.render()
        self.player.retranslate()
        self.review.retranslate()
        self.studio.retranslate()
        self.runtime.refresh()

    def open_centered(self) -> None:
        parent = self.parentWidget()
        available = parent.screen().availableGeometry()
        frame = parent.frameGeometry()
        self.resize(
            min(available.width() - 32, max(950, frame.width() * 9 // 10)),
            min(available.height() - 72, max(620, frame.height() * 9 // 10)),
        )
        self.move(
            max(available.left(), min(frame.center().x() - self.width() // 2,
                                      available.right() - self.width())),
            max(available.top(), min(frame.center().y() - self.height() // 2,
                                     available.bottom() - self.height())),
        )
        self.open()
        QTimer.singleShot(0, self.studio, self.studio.fit)

    def reject(self) -> None:
        if self.player.isVisible():
            self.edit()
        elif not self.studio.cancel_link():
            super().reject()


def problem_rows(source: str, error: ApiClientError) -> list[tuple[object, object, object]]:
    """(line, location, message) for each validation problem of a 422 answer."""
    details = error.details if isinstance(error.details, dict) else {}
    rows: list[tuple[object, object, object]] = []
    errors = details.get("errors")
    if isinstance(errors, list):
        for item in errors:
            if isinstance(item, dict):
                location = str(item.get("location") or "")
                rows.append(
                    (
                        locate(source, location),
                        location or Msg("validation.document"),
                        error_message(item),
                    )
                )
    elif "problem_code" in details or isinstance(details.get("reason"), str):
        line = details.get("line")
        if not isinstance(line, int) and isinstance(details.get("reason"), str):
            line = reason_line(str(details["reason"]))
        rows.append((line, Msg("validation.yaml_syntax"), yaml_problem(details)))
    else:
        from polmon.client.errors import backend_message

        rows.append(
            (
                None,
                Msg("validation.document"),
                backend_message(error.message_code, error.params, str(error).split(": ", 1)[-1]),
            )
        )
    return rows


def _resource_notes(resources: object) -> str:
    """``48 МиБ, 75 миллиядер``: the resources of a node without services."""
    if not isinstance(resources, dict):
        return ""
    memory = format_mebibytes(resources.get("memory_mb"))
    return f"{memory}, {format_millicores(resources.get('cpu_millicores'))}"


class DocumentLibrary(Card):
    """YAML files of one folder; double-click (or Enter) opens one."""

    def __init__(self, title: str, key: str, page: Page) -> None:
        super().__init__(title, name=f"{key}Library")
        self.key = key
        self.page = page
        self.folder_label = muted()
        self.folder_label.setObjectName("caption")
        self.list = QListWidget()
        self.list.setObjectName(f"{key}Files")
        self.list.setFont(monospace_font())
        self.list.itemActivated.connect(
            lambda item: page.open_path(Path(item.data(Qt.ItemDataRole.UserRole)))
        )
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.SPACE["sm"])
        self.open_button = button("library.open", tip="library.open.tip", name="openFile")
        self.folder_button = button(
            "library.folder", "quiet", tip="library.folder.tip", name="chooseFolder"
        )
        self.open_button.clicked.connect(page.open_dialog)
        self.folder_button.clicked.connect(self.choose_folder)
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.folder_button)
        buttons.addStretch(1)
        self.add(self.folder_label)
        self.add(self.list, 1)
        self.body.addLayout(buttons)
        stored = page.context.settings.value(f"folders/{key}", "")
        self.set_folder(Path(str(stored)) if stored else default_folder(key))

    def choose_folder(self) -> None:
        folder = self.page.context.ask_folder(self, "library.folder.dialog", self.key)
        if folder is not None:
            self.set_folder(folder)

    def set_folder(self, folder: Path) -> None:
        self.folder = folder
        self.folder_label.setText(str(folder))
        self.folder_label.setToolTip(str(folder))
        self.list.clear()
        try:
            paths = sorted(path for path in folder.iterdir() if path.suffix in {".yml", ".yaml"})
        except OSError:
            paths = []
        for path in paths[:500]:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(str(path))
            self.list.addItem(item)


class TopologiesPage(Page):
    key = "topologies"

    def __init__(self, context: Context, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.path: Path | None = None
        self.saved_source = ""
        self.result: dict[str, object] | None = None
        self.validated_source: str | None = None
        self.problem_rows: list[tuple[object, object, object]] = []
        self._canvas_source: str | None = None
        self.vm_page = None
        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.setInterval(700)
        self._auto.timeout.connect(lambda: self.validate(quiet=True))
        self.new_button = primary_button("studio.new", name="newTopology")
        self.new_button.clicked.connect(self.new_topology)
        self.header_actions.addWidget(self.new_button)
        QShortcut(QKeySequence.StandardKey.New, self, self.new_topology)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        # -- left: library and backend-loaded topologies
        left = QSplitter(Qt.Orientation.Vertical)
        left.setChildrenCollapsible(False)
        self.library = DocumentLibrary("library.title", "topologies", self)
        left.addWidget(self.library)
        loaded_card = Card("topologies.loaded", name="loaded")
        self.loaded = QListWidget()
        self.loaded.setObjectName("loadedTopologies")
        self.loaded.setFont(monospace_font())
        bind_tip(self.loaded, "topologies.loaded.tip")
        self.loaded.itemActivated.connect(self.open_loaded)
        self.loaded_state = StateView(self.loaded)
        loaded_card.add(self.loaded_state, 1)
        self.unload_button = danger_button(
            "topologies.unload", tip="topologies.unload.tip", name="unloadButton"
        )
        self.unload_button.clicked.connect(self.unload_selected)
        self.loaded.itemSelectionChanged.connect(self.refresh_actions)
        loaded_card.add_action(self.unload_button)
        left.addWidget(loaded_card)
        left.setSizes([420, 260])
        splitter.addWidget(left)

        # -- centre: editor
        editor_card = Card(name="editor")
        header = QHBoxLayout()
        self.document_label = QLabel()
        self.document_label.setObjectName("cardTitle")
        self.document_name: str | None = None
        self.badge = StatusBadge()
        header.addWidget(self.document_label, 1)
        self.canvas_button = button("studio.open", name="openTopologyCanvas")
        self.canvas_button.clicked.connect(self.open_canvas)
        header.addWidget(self.canvas_button)
        self.save_button = button(
            "editor.save_as", "quiet", tip="editor.save_as.tip", name="saveAs"
        )
        header.addWidget(self.save_button)  # document commands sit with the document name
        header.addWidget(self.badge)
        editor_card.body.addLayout(header)
        self.editor = YamlEditor()
        self.editor.setObjectName("topologyEditor")
        self.canvas_dialog: TopologyEditorDialog | None = None
        editor_card.add(self.editor, 1)
        actions = QHBoxLayout()
        actions.setSpacing(theme.SPACE["sm"])
        self.validate_button = button(
            "editor.validate", tip="topologies.validate.tip", name="validateButton"
        )
        self.load_button = button("topologies.load", tip="topologies.load.tip", name="loadButton")
        self.deploy_button = primary_button(
            "topologies.deploy", tip="topologies.deploy.tip", name="deployTopology"
        )
        self.validate_button.clicked.connect(lambda: self.validate(quiet=False))
        self.load_button.clicked.connect(self.load_to_backend)
        self.deploy_button.clicked.connect(self.deploy)
        self.save_button.clicked.connect(self.save_as)
        for widget in (self.deploy_button, self.load_button, self.validate_button):
            actions.addWidget(widget)
        actions.addStretch(1)
        editor_card.body.addLayout(actions)
        splitter.addWidget(editor_card)

        # -- right: inspection
        inspect_card = Card("topologies.inspection", name="inspection")
        self.tabs = QTabWidget()
        self.tabs.setObjectName("topologyTabs")
        self.summary = make_table(
            ("column.property", "column.value", "column.admission"),
            stretch=1,
            sortable=False,
            name="topologySummary",
        )
        self.nodes = QTreeWidget()
        self.nodes.setObjectName("topologyNodes")
        bind_fn(
            self.nodes,
            lambda tree: tree.setHeaderLabels(
                [
                    tr(key)
                    for key in (
                        "column.node_interface",
                        "column.class",
                        "column.network",
                        "column.mac",
                        "column.ipv4",
                        "column.notes",
                    )
                ]
            ),
            tag="headers",
        )
        self.nodes.setAlternatingRowColors(True)
        self.networks = make_table(
            ("column.network", "column.subnet", "column.interfaces", "column.members"),
            stretch=3,
            mono=(0, 1),
            name="topologyNetworks",
        )
        self.problems = make_table(
            ("column.line", "column.location", "column.problem"),
            stretch=2,
            mono=(1,),
            name="topologyProblems",
        )
        self.problems.setWordWrap(True)
        self.problems.itemActivated.connect(self._goto_problem)
        for widget in (self.summary, self.nodes, self.networks, self.problems):
            self.tabs.addTab(widget, "")
        self.summary_state = StateView(self.tabs)
        inspect_card.add(self.summary_state, 1)
        splitter.addWidget(inspect_card)
        splitter.setSizes([220, 420, 600])
        for index, factor in enumerate((0, 2, 3)):  # growth goes to the editor and inspection
            splitter.setStretchFactor(index, factor)
        self.root.addWidget(splitter, 1)

        QShortcut(QKeySequence("Ctrl+Shift+V"), self, lambda: self.validate(quiet=False))
        self.session.topologies_changed.connect(self._refresh_loaded)
        self.session.connection_changed.connect(self._refresh_loaded)
        self.session.resources_changed.connect(self._refresh_summary)
        self.retranslate()
        self.refresh_actions()
        # Connected last: the editor signals while the page is still being built.
        self.editor.textChanged.connect(self._edited)

    def retranslate(self) -> None:
        if self.canvas_dialog is not None:
            self.canvas_dialog.retranslate()
        count = len(self.problem_rows)
        titles = (
            tr("topologies.tab.summary"),
            tr("topologies.tab.nodes"),
            tr("topologies.tab.networks"),
            tr("editor.tab.problems_count", count=count) if count else tr("editor.tab.problems"),
        )
        for index, title in enumerate(titles):
            self.tabs.setTabText(index, title)
        self._update_label()
        for index in range(self.nodes.topLevelItemCount()):
            item = self.nodes.topLevelItem(index)
            resources = item.data(5, Qt.ItemDataRole.UserRole)
            if isinstance(resources, dict):
                item.setText(5, _resource_notes(resources))
        self._refresh_summary()
        self._refresh_loaded()
        if self.problem_rows:
            fill_table(self.problems, self.problem_rows)
        self._update_state()

    def _update_state(self) -> None:
        if self.result or self.problem_rows:
            self.summary_state.show_content()
        elif self.source().strip():
            self.summary_state.show_empty(
                Msg("topologies.not_validated"), Msg("topologies.not_validated_hint")
            )
        else:
            self.summary_state.show_empty(
                Msg("topologies.no_document"), Msg("topologies.no_document_hint")
            )

    # -- documents ----------------------------------------------------------------------------

    def open_dialog(self) -> None:
        path = self.context.ask_open(self, "topologies.open.dialog", "topologies")
        if path is not None:
            self.open_path(path)

    def open_path(self, path: Path) -> None:
        try:
            if path.stat().st_size > MAX_DOCUMENT_BYTES:
                self.banner.show_message(
                    Msg("problem.too_large.title"),
                    Msg("editor.too_large", name=path.name),
                    "danger",
                )
                return
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            self.banner.show_problem(self.context.problem(error))
            return
        self.path = path
        self.saved_source = text
        self.set_source(text, path.name)
        self.session.log(Msg("log.opened", kind=Msg("document.topology"), path=path))

    def set_source(self, text: str, name: str | None) -> None:
        self.document_name = name
        self._canvas_source = None
        self.editor.setPlainText(text)
        self._update_label()
        self.validate(quiet=True)

    def restore_project(self, source: str, name: str) -> None:
        self.path = None
        self.saved_source = source
        self.document_name = name
        self._canvas_source = None
        self.editor.setPlainText(source)
        self._auto.stop()
        self._show_result(None, None)
        self._update_label()

    def new_topology(self) -> None:
        parent = self._dialog_parent()
        if (self.source().strip() and self.source() != self.saved_source
                and not confirm(parent, "studio.new", Msg("studio.replace"), "studio.new")):
            return
        self.start_blank_topology()

    def start_blank_topology(self) -> None:
        self.path = None
        identifier = f"lab-{uuid4().hex[:8]}"
        draft = TopologyStudioModel.empty_document(identifier)
        self.saved_source = yaml.safe_dump(draft, sort_keys=False)
        self._show_result(None, None)
        self.set_source(self.saved_source, identifier)
        self.open_canvas()

    def _dialog_parent(self) -> QWidget:
        if self.canvas_dialog and self.canvas_dialog.isVisible():
            return self.canvas_dialog
        return self

    def open_canvas(self) -> None:
        if not self.source().strip() and self.path is None:
            self.new_topology()
            return
        if self.canvas_dialog is None:
            self.canvas_dialog = TopologyEditorDialog(self.window(), self)
            self.canvas_dialog.new.clicked.connect(self.new_topology)
            self.canvas_dialog.save.clicked.connect(self.save_as)
            QShortcut(QKeySequence.StandardKey.Save, self.canvas_dialog, self.save)
            QShortcut(QKeySequence.StandardKey.New, self.canvas_dialog, self.new_topology)
            self.canvas_dialog.studio.source_changed.connect(self._studio_edited)
            self.canvas_dialog.studio.route_check.clicked.connect(self._route_scenario)
            self.canvas_dialog.launch.clicked.connect(self._launch_canvas)
            self.canvas_dialog.catalog.clicked.connect(self.canvas_dialog.accept)
            self.canvas_dialog.catalog.clicked.connect(lambda: self.context.navigate("scenarios"))
            self.canvas_dialog.player.export.clicked.connect(self._save_timeline)
            self.canvas_dialog.player.load.clicked.connect(self._open_timeline)
            self.canvas_dialog.review.export_requested.connect(self._save_review)
            self.canvas_dialog.echo.load.clicked.connect(self._load_echo)
            self.canvas_dialog.echo.save.clicked.connect(self._save_echo)
        self.canvas_dialog.edit()
        current = self.source()
        if current != self._canvas_source:
            try:
                self.canvas_dialog.studio.set_source(current)
            except (ValueError, TypeError, yaml.YAMLError):
                self.banner.show_message(
                    Msg("studio.window"), Msg("studio.error.yaml"), "warning"
                )
                return
            self._canvas_source = current
        self._canvas_actions()
        self.canvas_dialog.runtime.opened()
        if not self.canvas_dialog.isVisible():
            self.canvas_dialog.open_centered()
        else:
            self.canvas_dialog.studio.fit()

    def _load_echo(self):
        view = self.canvas_dialog.echo
        path = self.context.ask_open(view, "echo.load", "observations", "json")
        if path:
            try:
                view.restore(path)
            except (OSError, ValueError, RecursionError, PolmonError):
                QMessageBox.warning(view, tr("echo.load"), tr("echo.invalid"))

    def _save_echo(self):
        view = self.canvas_dialog.echo
        path = self.context.ask_save(view, "reports.save_json", "echo-observations.json", "json")
        if path:
            write_document(self, path, view.report(), "report")

    def _open_timeline(self):
        from polmon.scenarios.replay import read_replay

        player = self.canvas_dialog.player
        player.stop()
        path = self.context.ask_open(self.canvas_dialog, "player.load", "simulations", "json")
        if not path:
            return
        try:
            replay = read_replay(path)
        except (ValueError, OSError, RecursionError):
            QMessageBox.warning(self.canvas_dialog, tr("player.load"), tr("player.invalid"))
            return
        player.restore(replay)
        self.canvas_dialog._review_state()

    def _save_review(self):
        review = self.canvas_dialog.review
        path = self.context.ask_save(review, "review.export",
                                     f"study-{review.kind.currentData()}.json", "json")
        if path:
            write_document(self, path, review.report(), "report")

    def _save_timeline(self):
        from polmon.scenarios.replay import parse_replay

        player = self.canvas_dialog.player
        try:
            text = player.report()
            parse_replay((text + "\n").encode("utf-8"))
        except (ValueError, TypeError, RecursionError):
            QMessageBox.warning(self.canvas_dialog, tr("player.export"), tr("player.unsavable"))
            return
        path = self.context.ask_save(self.canvas_dialog, "player.export", "simulation.json", "json")
        if path:
            write_document(self, path, text, "report")

    def _canvas_actions(self) -> None:
        if self.canvas_dialog is None:
            return
        has_nodes = bool(self.canvas_dialog.studio.model.document["nodes"])
        self.canvas_dialog.runtime.refresh()
        self.canvas_dialog.launch.setEnabled(
            has_nodes and self.session.connected and not self.context.busy
            and not self.canvas_dialog.runtime.instance and not self.canvas_dialog.runtime.job
        )
        self.canvas_dialog.simulate.setEnabled(has_nodes)

    def _route_scenario(self) -> None:
        studio = self.canvas_dialog.studio
        route = studio.choose_route(check=True)
        if route is None:
            return
        doc = studio.model.document
        probe = {"kind": "tcp_probe", "target": route["target"], "service": route["service"]}
        scenario = {
            "id": "route-check",
            "required_topology": doc["id"],
            "initial_conditions": ["topology_deployed", "services_started"],
            "permitted_actions": ["tcp_probe"],
            "sequence": [
                dict(probe, id="server-ready", source=route["router"]),
                dict(probe, id="client-access", source=route["source"]),
            ],
            "timeout_seconds": 20,
            "success_conditions": [
                {"action": "server-ready", "field": "success", "equals": True},
                {"action": "client-access", "field": "success",
                 "equals": bool(doc.get("http_route"))},
            ],
            "cleanup_policy": "always",
        }
        self.canvas_dialog.accept()
        source = yaml.safe_dump(scenario, sort_keys=False)
        self.context.navigate("scenarios", {"route_check": source})

    def ensure_canvas_ids(self) -> None:
        model = self.canvas_dialog.studio.model
        raw = yaml.safe_load(self.source())
        if any("uuid" not in node for node in raw["nodes"]):
            self._studio_edited(model.source())

    def _launch_canvas(self) -> None:
        self.ensure_canvas_ids()
        self.canvas_dialog.accept()
        source = self.source()
        if not source.strip() or not self.session.connected or self.context.busy:
            return
        client = self.session.client()

        def launch(result):
            if source != self.source():
                return
            if result["resources"].get("l2_virtual_machines") and not self.session.l0_only:
                self.context.navigate("vm", {"draft": result["topology"]})
            else:
                self.context.navigate("deployment", {
                    "deploy_source": source, "resources": result["resources"],
                })

        self.context.run(Msg("operation.validate_topology"),
                         lambda *_: client.validate_topology(source),
                         on_success=launch, banner=self.banner)

    def source(self) -> str:
        return self.editor.toPlainText()

    def open_loaded(self, item: QListWidgetItem) -> None:
        topology_id = str(item.data(Qt.ItemDataRole.UserRole))
        if not confirm(
            self,
            "topologies.delete.confirm_title",
            Msg("topologies.delete.confirm", topology=topology_id),
            "topologies.delete.confirm_accept",
        ):
            return
        client = self.session.client()
        self.context.run(
            Msg("operation.fetch_topology", topology=topology_id),
            lambda token, report: client.topology(topology_id),
            on_success=lambda result: self._opened_loaded(result),  # type: ignore[arg-type]
            banner=self.banner,
        )

    def unload_selected(self) -> None:
        item = self.loaded.currentItem()
        if item is None:
            return
        topology_id = str(item.data(Qt.ItemDataRole.UserRole))
        client = self.session.client()
        self.context.run(
            Msg("operation.unload", topology=topology_id),
            lambda token, report: client.unload_topology(topology_id),
            on_success=lambda result: self._unloaded(topology_id),
            banner=self.banner,
        )

    def _unloaded(self, topology_id: str) -> None:
        self.session.known_topologies.discard(topology_id)
        self.context.navigate("refresh")

    def _opened_loaded(self, result: dict[str, object]) -> None:
        self.path = None
        self.set_source(
            str(result.get("normalized_yaml") or ""),
            tr("topologies.backend_copy", topology=result["topology_id"]),
        )

    def save(self) -> None:
        """Save to the opened file (Ctrl+S); ask for a path when there is none."""
        if self.path is None:
            self.save_as()
        elif write_document(self, self.path, self.source(), "topology"):
            self.saved_source = self.source()
            self._update_label()

    def save_as(self) -> None:
        suggested = (
            self.path.name if self.path else f"{document_id(self.source()) or 'topology'}.yml"
        )
        path = self.context.ask_save(self._dialog_parent(), "topologies.save.dialog",
                                     suggested, "yaml")
        if path is not None and write_document(self, path, self.source(), "topology"):
            self.path = path
            self.document_name = path.name
            self.saved_source = self.source()
            self._update_label()

    def _update_label(self) -> None:
        name = self.path.name if self.path else self.document_name
        dirty = self.source() != self.saved_source
        text = name or tr("topologies.untitled")
        self.document_label.setText(f"{text} •" if dirty else text)
        self.document_label.setToolTip(tr("editor.unsaved") if dirty else str(self.path or text))

    def _edited(self) -> None:
        self.editor.set_error_line(None)
        self._update_label()
        if self.validated_source is not None and self.source() != self.validated_source:
            self.badge.set_status("modified")
        if self.session.connected and self.source().strip():
            self._auto.start()
        self._update_state()
        self.refresh_actions()

    def _studio_edited(self, source: str) -> None:
        self.canvas_dialog.runtime.error = None
        self._canvas_source = source
        if source != self.source():
            self.editor.setPlainText(source)

    # -- backend actions ----------------------------------------------------------------------

    def validate(self, *, quiet: bool) -> None:
        source = self.source()
        if not source.strip():
            self._show_result(None, None)
            return
        if not self.session.connected:
            if not quiet:
                self.banner.show_message(
                    Msg("common.not_connected"), Msg("topologies.validate.offline"), "warning"
                )
            return
        client = self.session.client()
        self.context.run(
            Msg("operation.validate_topology"),
            lambda token, report: client.validate_topology(source),
            on_success=lambda result: self._show_result(source, result),  # type: ignore[arg-type]
            on_failure=lambda error: self._show_failure(source, error),
            banner=None if quiet else self.banner,
            quiet=quiet,
        )

    def load_to_backend(self) -> None:
        source = self.source()
        client = self.session.client()
        self.context.run(
            Msg("operation.load_topology"),
            lambda token, report: client.load_topology(source),
            on_success=lambda result: self._loaded(source, result),  # type: ignore[arg-type]
            on_failure=lambda error: self._show_failure(source, error),
            banner=self.banner,
        )

    def _loaded(self, source: str, result: dict[str, object]) -> None:
        self.session.known_topologies.add(str(result.get("topology_id")))
        self._show_result(source, result)
        self.session.log(Msg("log.topology_loaded", topology=result.get("topology_id")))
        self.context.navigate("refresh")

    def deploy(self) -> None:
        self.context.navigate(
            "deployment",
            {
                "deploy_source": self.source(),
                "resources": (self.result or {}).get("resources"),
            },
        )

    # -- results ------------------------------------------------------------------------------

    def _show_failure(self, source: str, error: BaseException) -> None:
        if source != self.source():
            return
        if not isinstance(error, ApiClientError) or error.status != 422:
            return
        rows = problem_rows(source, error)
        self.result = None
        self.validated_source = source
        self.problem_rows = rows
        fill_table(self.problems, rows)
        self.problems.resizeRowsToContents()
        self.problems.setProperty("count", len(rows))
        self.retranslate()
        self.tabs.setCurrentWidget(self.problems)
        self.badge.set_status("invalid")
        first = next((line for line, _, _ in rows if isinstance(line, int)), None)
        self.editor.set_error_line(first)
        self.refresh_actions()

    def _goto_problem(self, item) -> None:  # noqa: ANN001
        line_item = self.problems.item(item.row(), 0)
        if line_item is not None and line_item.text().isdigit():
            line = int(line_item.text())
            self.editor.goto_line(line)
            self.editor.set_error_line(line)

    def _show_result(self, source: str | None, result: dict[str, object] | None) -> None:
        if source is not None and source != self.source():
            return  # stale: the document changed while validating
        self.result = result
        self.validated_source = source
        self.badge.set_status("valid" if result else "")
        self.problem_rows = []
        self.problems.setRowCount(0)
        self.nodes.clear()
        self.networks.setRowCount(0)
        if result:
            self._fill_structure(result)
            if self.tabs.currentWidget() is self.problems:
                self.tabs.setCurrentWidget(self.summary)
        self.retranslate()
        self.refresh_actions()

    def _fill_structure(self, result: dict[str, object]) -> None:
        topology = result.get("topology") or {}
        assert isinstance(topology, dict)
        members: dict[str, list[str]] = {}
        mono = monospace_font()
        for node in topology.get("nodes") or []:
            services = ", ".join(
                f"{item['id']} {item['protocol']}/{item['port']} ({item['implementation']})"
                for item in node.get("services") or []
            )
            resources = node.get("resources")
            notes = services or _resource_notes(resources)
            display = str(node.get("name") or node["id"])
            if display != node["id"]:
                display = f"{display} [{node['id']}]"
            parent = QTreeWidgetItem(
                self.nodes, [display, node["class"].upper(), "", "", "", notes]
            )
            parent.setToolTip(0, str(node.get("uuid") or ""))
            if not services and isinstance(resources, dict):  # re-rendered on a language switch
                parent.setData(5, Qt.ItemDataRole.UserRole, resources)
            parent.setFont(0, mono)
            tint(parent, "info" if node["class"] == "l0" else "success", 1)
            for interface in node.get("interfaces") or []:
                child = QTreeWidgetItem(
                    parent,
                    [
                        interface["id"],
                        "",
                        interface["network"],
                        interface["mac"],
                        str(interface["ipv4"]),
                        "",
                    ],
                )
                for column in (0, 2, 3, 4):
                    child.setFont(column, mono)
                members.setdefault(interface["network"], []).append(node["id"])
        self.nodes.expandAll()
        for column in range(5):
            self.nodes.resizeColumnToContents(column)
        fill_table(
            self.networks,
            [
                (
                    network["id"],
                    network["ipv4_subnet"],
                    len(members.get(network["id"], [])),
                    ", ".join(members.get(network["id"], [])),
                )
                for network in topology.get("networks") or []
            ],
        )

    def _refresh_summary(self) -> None:
        result = self.result
        if not result:
            self.summary.setRowCount(0)
            return
        estimate = result.get("resources") or {}
        topology = result.get("topology") or {}
        assert isinstance(estimate, dict) and isinstance(topology, dict)
        limits = self.session.limits()
        snapshot = dict((self.session.resources or {}).get("snapshot") or {})
        reservations = (self.session.resources or {}).get("reservations") or {}
        for field in ("cpu_millicores", "disk_mb"):
            snapshot[field] = sum(row[field] for row in reservations.values())
        assert isinstance(snapshot, dict)
        deployed_here = self.session.deployed(str(result.get("topology_id")))

        def fit(requested: int, limit_key: str, active_key: str) -> tuple[str, str]:
            if limit_key not in limits:
                return "—", ""
            limit = int(limits[limit_key])  # type: ignore[arg-type]
            active = int(snapshot.get(active_key) or 0)
            if deployed_here:
                active = max(0, active - requested)
            free = limit - active
            verdict = "fits" if requested <= free else "exceeds"
            return tr(f"topologies.fit.{verdict}", free=free), verdict

        memory = int(result.get("reserved_memory_mb", estimate.get("memory_mb")) or 0)
        available = snapshot.get("available_memory_bytes")
        reserve = int(limits.get("memory_safety_threshold_mb") or 0)
        memory_fit: tuple[str, str] = ("—", "")
        if isinstance(available, int) and limits:
            committed = sum(
                row.get("reserved_memory_mb", row["memory_mb"])
                for name, row in reservations.items() if name != result.get("topology_id")
            )
            spare = available // 1_048_576 - reserve - committed
            verdict = "fits" if memory <= spare else "exceeds"
            fit_text = tr(f"topologies.fit.memory_{verdict}", spare=format_mebibytes(spare))
            memory_fit = (fit_text, verdict)
        l2 = estimate.get("l2_virtual_machines")
        vm_fit = ("", "")
        if l2:
            vm_fit = (
                (tr("deployment.review_vm"), "") if (
                    self.session.capabilities.get("vm") and not self.session.l0_only
                ) else (tr("topologies.fit.unsupported"), "exceeds")
            )
        rows = [
            ("summary.topology", result.get("topology_id"), ("", "")),
            ("summary.networks", len(topology.get("networks") or []), ("", "")),
            (
                "summary.endpoints",
                estimate.get("endpoint_count"),
                fit(
                    int(estimate.get("endpoint_count") or 0),
                    "max_endpoint_count",
                    "active_endpoints",
                ),
            ),
            ("summary.l0", estimate.get("l0_endpoints"), ("", "")),
            (
                "summary.l1",
                estimate.get("l1_namespaces"),
                fit(
                    int(estimate.get("l1_namespaces") or 0),
                    "max_active_namespaces",
                    "active_namespaces",
                ),
            ),
            (
                "summary.l2",
                l2,
                vm_fit,
            ),
            ("summary.memory", format_mebibytes(memory), memory_fit),
            ("summary.cpu", format_millicores(estimate.get("cpu_millicores")),
             fit(int(estimate.get("cpu_millicores") or 0), "max_cpu_millicores", "cpu_millicores")),
            ("summary.disk", format_mebibytes(estimate.get("disk_mb")),
             fit(int(estimate.get("disk_mb") or 0), "max_deployment_disk_mb", "disk_mb")),
            (
                "summary.deployed",
                tr("common.yes") if deployed_here else tr("common.no"),
                ("", ""),
            ),
        ]
        prediction = result.get("memory_prediction")
        prediction_labels = {
            "estimated": "prediction.estimated",
            "extrapolated": "prediction.extrapolated",
            "unsupported": "prediction.unsupported",
        }
        if isinstance(prediction, dict) and prediction.get("status") in prediction_labels:
            amount = prediction.get("with_margin_bytes")
            rows.append((
                "summary.prediction",
                format_mebibytes(amount / 2**20) if isinstance(amount, int) else "—",
                (tr(prediction_labels[prediction["status"]]), ""),
            ))
        if result.get("diagram_only"):
            rows.append(("studio.diagram", tr("common.yes"),
                         (tr("backend.topology.diagram_only"), "exceeds")))
        fill_table(self.summary, [(tr(key), value, verdict[0]) for key, value, verdict in rows])
        for row, (key, _, (_, verdict)) in enumerate(rows):
            item = self.summary.item(row, 2)
            first = self.summary.item(row, 0)
            if first is not None:
                first.setData(Qt.ItemDataRole.UserRole, key)
            if item is not None:
                item.setData(RAW_ROLE, verdict or None)
            if item is not None and verdict:
                bad = verdict == "exceeds"
                tint(item, "danger" if bad else "success")
                item.setText(
                    f"{theme.STATUS_GLYPHS['danger' if bad else 'success']} " f"{item.text()}"
                )

    def _refresh_loaded(self) -> None:
        self.loaded.clear()
        for item in self.session.backend_topologies:
            topology_id = str(item.get("topology_id"))
            marker = f"   ● {tr('status.deployed')}" if item.get("deployed") else ""
            entry = QListWidgetItem(f"{topology_id}{marker}")
            entry.setData(Qt.ItemDataRole.UserRole, topology_id)
            entry.setToolTip(
                tr(
                    "topologies.loaded.summary",
                    nodes=i18n.tr_n("count.nodes", int(item.get("node_count") or 0)),
                    networks=i18n.tr_n("count.networks", int(item.get("network_count") or 0)),
                )
            )
            if item.get("deployed"):
                tint(entry, "success")
            self.loaded.addItem(entry)
        if self.session.backend_topologies:
            self.loaded_state.show_content()
        elif self.session.connected:
            self.loaded_state.show_empty(
                Msg("topologies.loaded.empty"), Msg("topologies.loaded.empty_hint")
            )
        else:
            self.loaded_state.show_empty(Msg("common.offline"), Msg("common.offline_hint"))
        self._refresh_summary()

    def refresh_actions(self) -> None:
        self._canvas_actions()
        connected = self.session.connected
        has_text = bool(self.source().strip())
        self.validate_button.setEnabled(connected and has_text)
        self.load_button.setEnabled(connected and has_text)
        self.deploy_button.setEnabled(connected and has_text and not self.context.busy)
        self.save_button.setEnabled(has_text)
        self.loaded.setEnabled(connected)
        current = self.loaded.currentItem()
        deployed = current is not None and self.session.deployed(
            str(current.data(Qt.ItemDataRole.UserRole))
        )
        self.unload_button.setEnabled(connected and current is not None and not deployed)

    def activated(self, argument: object = None) -> None:
        if argument == "canvas":
            self.open_canvas()
            return
        if isinstance(argument, Path):
            self.open_path(argument)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

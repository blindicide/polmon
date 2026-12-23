"""Dashboard: backend identity and capabilities, live resource counters, admission limits and
the latest experiments — every number that matters visible at once."""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from polmon.client import theme
from polmon.client.formatting import (
    format_bytes,
    format_datetime,
    format_duration,
    format_mebibytes,
    format_millicores,
    format_percent,
)
from polmon.client.i18n import Msg, bind_text, tr
from polmon.client.pages import Context, Page
from polmon.client.state import ConnectionState
from polmon.client.widgets import (
    Card,
    CounterTile,
    KeyValueGrid,
    StateView,
    StatusBadge,
    button,
    fill_table,
    label,
    make_table,
)
from polmon.version import __version__

# Admission limits: (limits key, catalog key, renderer).
LIMIT_ROWS = (
    ("max_endpoint_count", "limit.max_endpoint_count", str),
    ("max_active_namespaces", "limit.max_active_namespaces", str),
    ("max_cpu_millicores", "limit.max_cpu_millicores", format_millicores),
    ("max_deployment_disk_mb", "limit.max_deployment_disk_mb", format_mebibytes),
    ("max_concurrent_experiments", "limit.max_concurrent_experiments", str),
    ("max_capture_bytes", "limit.max_capture_bytes", format_bytes),
    ("max_experiment_duration_seconds", "limit.max_experiment_duration_seconds", format_duration),
    ("memory_safety_threshold_mb", "limit.memory_safety_threshold_mb", format_mebibytes),
    ("max_data_directory_mb", "limit.max_data_directory_mb", format_mebibytes),
    ("disk_free_reserve_mb", "limit.disk_free_reserve_mb", format_mebibytes),
)
# Column-major: the first column holds the values that cannot wrap (URL, capabilities,
# latency in words), the second the short or wrapping ones (emulation level, versions,
# authentication).
IDENTITY_ROWS = (
    "dashboard.identity.url",
    "dashboard.identity.l1",
    "dashboard.identity.hybrid",
    "dashboard.identity.latency",
    "dashboard.identity.fidelity",
    "dashboard.identity.backend",
    "dashboard.identity.client",
    "dashboard.identity.auth",
)
RECENT_EXPERIMENTS = 6


class ResourceTiles(QWidget):
    """Live counters shared by the dashboard and the deployment page."""

    def __init__(
        self, context: Context, parent: QWidget | None = None, *, compact: bool = False
    ) -> None:
        super().__init__(parent)
        self.session = context.session
        spark = not compact  # compact tiles (deployment page) drop the sparklines
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(theme.SPACE["sm"])
        self.endpoints = CounterTile("tile.endpoints", sparkline=spark)
        self.namespaces = CounterTile("tile.namespaces", sparkline=spark)
        self.workload = CounterTile("tile.workload")
        self.rss = CounterTile("tile.rss", sparkline=spark)
        self.cpu = CounterTile("tile.cpu", sparkline=spark)
        self._cpu_sample: tuple[float, float] | None = None  # (process CPU seconds, wall time)
        self.headroom = CounterTile("tile.headroom", sparkline=spark)
        self.swap = CounterTile("tile.swap")
        self.data = CounterTile("tile.data")
        tiles = (
            self.endpoints,
            self.namespaces,
            self.workload,
            self.rss,
            self.cpu,
            self.headroom,
            self.swap,
            self.data,
        )
        for index, tile in enumerate(tiles):
            grid.addWidget(tile, index // 4, index % 4)
        self.session.resources_changed.connect(self.refresh)
        self.session.connection_changed.connect(self.refresh)
        self.refresh()

    def _current_cpu(self, seconds: object) -> float | None:
        """CPU use since the previous poll, as a percentage of one core."""
        if not isinstance(seconds, int | float):
            return None
        now = time.monotonic()
        previous, self._cpu_sample = self._cpu_sample, (float(seconds), now)
        if previous is None or now - previous[1] < 0.5 or seconds < previous[0]:
            return None  # first sample, too close together, or the backend restarted
        return max(0.0, (float(seconds) - previous[0]) / (now - previous[1]) * 100)

    def refresh(self, *, sample: bool = True) -> None:
        resources = self.session.resources
        if not resources or self.session.state is ConnectionState.DISCONNECTED:
            self._cpu_sample = None
            for tile in self.findChildren(CounterTile):
                tile.set("—", tr("tile.no_data"))
                if tile.sparkline is not None:
                    tile.sparkline.clear()
            return
        snapshot = resources.get("snapshot") or {}
        limits = resources.get("limits") or {}
        assert isinstance(snapshot, dict) and isinstance(limits, dict)

        def point(value: object) -> float | None:
            return value if sample and isinstance(value, int | float) else None

        endpoints = snapshot.get("active_endpoints") or 0
        namespaces = snapshot.get("active_namespaces") or 0
        self.endpoints.set(
            str(endpoints),
            tr("tile.limit", limit=limits.get("max_endpoint_count", "—")),
            point(endpoints),
        )
        self.namespaces.set(
            str(namespaces),
            tr("tile.limit", limit=limits.get("max_active_namespaces", "—")),
            point(namespaces),
        )
        secondary = tr(
            "tile.workload.detail", limit=limits.get("max_concurrent_experiments", "—")
        )
        if resources.get("benchmark_running"):
            secondary += " · " + tr("tile.workload.benchmark")
        self.workload.set(
            f"{resources.get('active_deployments', 0)} / {resources.get('active_experiments', 0)}",
            secondary,
        )
        rss = snapshot.get("process_rss_bytes")
        self.rss.set(format_bytes(rss), tr("tile.rss.detail"), point(rss))
        lifetime = snapshot.get("process_cpu_percent")
        seconds = snapshot.get("process_cpu_seconds")
        current = self._current_cpu(seconds) if sample else None
        self.cpu.set(
            format_percent(current) if current is not None else "…",
            tr(
                "tile.cpu.detail",
                lifetime=format_percent(lifetime),
                time=format_duration(seconds, milliseconds=False),
            ),
            current,
        )
        available = snapshot.get("available_memory_bytes")
        reserve = int(limits.get("memory_safety_threshold_mb") or 0) * 1_048_576
        if isinstance(available, int):
            headroom = available - reserve
            # Below zero new deployments are refused; under a quarter of the reserve is close.
            tone = "danger" if headroom <= 0 else "warning" if headroom < reserve / 4 else ""
            self.headroom.set(
                format_bytes(headroom),
                tr(
                    "tile.headroom.detail",
                    available=format_bytes(available),
                    reserve=format_bytes(reserve),
                ),
                point(headroom),
                tone,
            )
        else:
            self.headroom.set("—", tr("tile.not_reported"))
        swap = snapshot.get("swap_used_bytes")
        self.swap.set(
            format_bytes(swap),
            tr("tile.swap.detail") if isinstance(swap, int) else tr("tile.not_reported"),
        )
        used = resources.get("data_directory_bytes")
        limit_mb = limits.get("max_data_directory_mb")
        share = (
            used / (int(limit_mb) * 1_048_576)
            if isinstance(used, int) and isinstance(limit_mb, int) and limit_mb
            else 0.0
        )
        tone = "danger" if share >= 0.95 else "warning" if share >= 0.8 else ""
        self.data.set(
            format_bytes(used),
            tr(
                "tile.data.detail",
                limit=format_mebibytes(limit_mb),
                share=format_percent(100 * share, 0),
            ) if limit_mb else "",
            tone=tone,
        )


class LabDiagram(QWidget):
    """Схема классов эмуляции на стартовом экране, без данных стенда."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(self.width() / 340, self.height() / 165)
        painter.scale(scale, scale)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#324557"))
        for x in range(-160, 161, 16):
            for y in range(-64, 65, 16):
                painter.drawEllipse(QPointF(x, y), 1.1, 1.1)
        painter.setPen(QPen(QColor("#6596ac"), 2))
        painter.drawLine(-112, 0, 112, 0)
        for x, y in ((-112, -38), (0, 38), (112, -38)):
            painter.drawLine(x, 0, x, y)
        font = painter.font()
        font.setPixelSize(16)
        font.setBold(True)
        painter.setFont(font)
        for x, y, text in ((-112, -38, "L0"), (0, 38, "L1"), (112, -38, "L2")):
            painter.setBrush(QColor("#113f50"))
            painter.setPen(QPen(QColor("#65d6dc"), 1.6))
            box = QRectF(x - 31, y - 19, 62, 38)
            painter.drawRoundedRect(box, 9, 9)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            painter.setBrush(QColor("#65d6dc"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(x, 0), 4, 4)
        painter.end()


class DashboardPage(Page):
    key = "dashboard"
    local_requested = Signal()
    remote_requested = Signal()

    def __init__(self, context: Context, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.start = QWidget()
        start = QVBoxLayout(self.start)
        start.setContentsMargins(0, 0, 0, 0)
        start.setSpacing(theme.SPACE["lg"])
        welcome = QFrame()
        welcome.setObjectName("labWelcome")
        hero = QHBoxLayout(welcome)
        hero.setContentsMargins(26, 22, 26, 22)
        intro = QVBoxLayout()
        intro.setSpacing(theme.SPACE["md"])
        intro.addWidget(label("dashboard.start.title", name="welcomeTitle", wrap=True))
        linux = sys.platform == "linux"
        detail = "dashboard.start.detail"
        if linux:
            detail = ("dashboard.start.bundled" if getattr(sys, "frozen", False)
                      else "dashboard.start.linux")
        intro.addWidget(label(detail, name="welcomeDetail", wrap=True))
        actions = QHBoxLayout()
        self.launch = button("dashboard.start.lab" if linux else "dashboard.start.local",
                             "primary", name="launchLocal")
        self.remote = button("dashboard.start.remote", name="configureRemote")
        self.launch.clicked.connect(self.local_requested.emit)
        self.remote.clicked.connect(self.remote_requested.emit)
        actions.addWidget(self.launch)
        actions.addWidget(self.remote)
        actions.addStretch()
        intro.addLayout(actions)
        hero.addLayout(intro, 3)
        diagram = LabDiagram()
        diagram.setMinimumSize(204, 132)
        hero.addWidget(diagram, 2)
        start.addWidget(welcome)
        start.addWidget(label("dashboard.start.tools", name="cardTitle"))
        links = QHBoxLayout()
        links.setSpacing(theme.SPACE["md"])
        for key, description, action in (
            ("topologies", "dashboard.start.topologies", "dashboard.start.open_topologies"),
            ("scenarios", "dashboard.start.scenarios", "dashboard.start.open_scenarios"),
            ("optimizer", "dashboard.start.optimizer", "dashboard.start.open_optimizer"),
        ):
            card = Card(f"page.{key}.title")
            card.layout().setContentsMargins(18, 16, 18, 16)
            card.add(label(description, wrap=True, name="muted"), 1)
            link = button(action, name=f"open_{key}")
            link.clicked.connect(lambda checked=False, target=key: context.navigate(
                target, "canvas" if target == "topologies" else None
            ))
            card.add(link)
            links.addWidget(card, 1)
        start.addLayout(links)
        start.addStretch()
        self.root.addWidget(self.start, 1)
        self.references = button("references.title", name="openReferences")
        self.references.clicked.connect(lambda: context.navigate("scenarios", "references"))
        self.header_actions.addWidget(self.references)
        self.open_vm = button("dashboard.open_vm", name="openVm")
        self.open_vm.clicked.connect(lambda: context.navigate("vm"))
        self.header_actions.addWidget(self.open_vm)
        self.workspace = button("studio.open", "primary", name="openWorkspace")
        self.workspace.clicked.connect(lambda: context.navigate("topologies", "canvas"))
        self.header_actions.addWidget(self.workspace)
        top = QHBoxLayout()
        top.setSpacing(theme.SPACE["md"])
        identity = Card("dashboard.backend", name="backend")
        self.badge = StatusBadge("disconnected")
        identity.add_action(self.badge)
        self.identity = KeyValueGrid(IDENTITY_ROWS, columns=2, wrap_values=True)
        identity.add(self.identity)
        self.hint = label(wrap=True, name="muted")
        identity.add(self.hint)
        top.addWidget(identity, 3)

        limits = Card("dashboard.limits", hint="dashboard.limits.hint", name="limits")
        self.limits = KeyValueGrid([key for _, key, _ in LIMIT_ROWS], columns=2)
        limits.add(self.limits)
        top.addWidget(limits, 2)
        self.root.addLayout(top)

        counters = Card("dashboard.resources", hint="dashboard.resources.hint", name="resources")
        self.tiles = ResourceTiles(context)
        counters.add(self.tiles)
        self.root.addWidget(counters)

        recent = Card("dashboard.recent", name="recent")
        self.open_reports = button("dashboard.recent.open", "quiet", name="openReports")
        self.open_reports.clicked.connect(lambda: self.context.navigate("reports"))
        recent.add_action(self.open_reports)
        self.recent = make_table(
            (
                "column.experiment",
                "column.scenario",
                "column.topology",
                "column.status",
                "column.started",
            ),
            stretch=None,
            mono=(0, 2),
            name="recentExperiments",
        )
        self.recent_state = StateView(self.recent)
        recent.add(self.recent_state, 1)
        self.root.addWidget(recent, 1)
        self.panels = (identity, limits, counters, recent)

        # Three stacked sections must leave room for the banner and log dock with
        # taller system fonts too. Keep all content and sparklines; trim chrome,
        # rather than shrinking text or relaxing the supported window size.
        for card in self.panels:
            card.layout().setContentsMargins(
                theme.SPACE["md"], theme.SPACE["sm"], theme.SPACE["md"], theme.SPACE["sm"]
            )

        self.session.connection_changed.connect(self.refresh)
        self.session.resources_changed.connect(self.refresh)
        self.session.experiments_changed.connect(self._fill_recent)
        # An empty list does not change on connect, but its empty state does (offline → none yet).
        self.session.connection_changed.connect(lambda *_: self._fill_recent())
        self.refresh()
        self._fill_recent()

    def retranslate(self) -> None:
        self.refresh()
        self.tiles.refresh(sample=False)
        self._fill_recent()

    def refresh(self) -> None:
        session = self.session
        self.badge.set_status(session.state.value)
        connected = session.state is not ConnectionState.DISCONNECTED
        self.start.setVisible(not connected)
        self.references.setVisible(session.connected)
        self.workspace.setVisible(session.connected)
        self.open_vm.setVisible(
            session.connected and not session.l0_only and bool(session.capabilities.get("vm"))
        )
        for panel in self.panels:
            panel.setVisible(connected)
        bind_text(self.subtitle, "page.dashboard.subtitle" if connected else "dashboard.start.hint")
        grid = self.identity
        grid.set("dashboard.identity.url", session.url if connected else "—", mono=True)
        grid.set("dashboard.identity.backend", session.backend_version or "—")
        grid.set("dashboard.identity.client", __version__)
        grid.set(
            "dashboard.identity.auth",
            tr("dashboard.auth.token") if session.token else tr("dashboard.auth.none"),
        )
        latency = format_duration(session.latency) if session.latency is not None else "—"
        grid.set("dashboard.identity.latency", latency)
        capabilities = session.capabilities
        fidelity = capabilities.get("fidelity")
        grid.set(
            "dashboard.identity.fidelity",
            tr(f"fidelity.{fidelity}") if fidelity in {"l0_only", "linux_lab"} else "—",
        )
        for key, capability in (("l1", "l1"), ("hybrid", "hybrid_tap")):
            value = capabilities.get(capability)
            if session.connection_kind == "lab":
                value = session.lab_checks.get(key)
            if value is None:
                grid.set(f"dashboard.identity.{key}", "—")
            else:
                grid.set(
                    f"dashboard.identity.{key}",
                    tr("common.available") if value else tr("common.unavailable"),
                    tone="success" if value else "muted",
                )
        if not connected:
            self.hint.setText(tr("dashboard.disconnected_hint", version=__version__))
        elif session.problem is not None:
            self.hint.setText(f"{session.problem.title}: {session.problem.detail}")
        elif session.connected and session.connection_kind == "lab":
            def availability(key):
                if key not in session.lab_checks:
                    return "—"
                return tr("common.available" if session.lab_checks[key] else "common.unavailable")

            self.hint.setText(tr("dashboard.lab.status", l2=availability("l2"),
                                 console=availability("console"), vnc=availability("vnc")))
        else:
            self.hint.setText("")
        self.hint.setVisible(bool(self.hint.text()))
        limits = session.limits()
        for key, catalog_key, render in LIMIT_ROWS:
            self.limits.set(catalog_key, render(limits[key]) if key in limits else "—")
            self.limits.values[catalog_key].setProperty("raw", limits.get(key))

    def _fill_recent(self) -> None:
        experiments = self.session.experiments[:RECENT_EXPERIMENTS]
        fill_table(
            self.recent,
            [
                (
                    item.get("experiment_id"),
                    item.get("scenario_id"),
                    item.get("topology_id"),
                    item.get("status"),
                    format_datetime(item.get("started_at")),
                )
                for item in experiments
            ],
            colors={3: "status"},
        )
        if experiments:
            self.recent_state.show_content()
        elif self.session.connected:
            self.recent_state.show_empty(
                Msg("dashboard.recent.empty"), Msg("dashboard.recent.empty_hint")
            )
        else:
            self.recent_state.show_empty(
                Msg("dashboard.recent.offline"), Msg("dashboard.recent.offline_hint")
            )

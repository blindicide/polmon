"""Настройка служб на схеме, сериализация и проверка на реальном стенде."""

import os
from pathlib import Path
from uuid import UUID

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from polmon.client.i18n import tr
from polmon.client.studio import HTTPServicesDialog, TopologyStudio
from polmon.topology import parse_topology


@pytest.fixture
def studio(qtbot):
    editor = TopologyStudio()
    qtbot.addWidget(editor)
    net = editor.model.add_network()
    for kind in ("l0", "l1", "l2"):
        editor.model.connect(editor.model.add_node(kind), net)
    editor.show()
    return editor


def select(studio, node_id):
    studio.scene.clearSelection()
    studio.items["node", node_id].setSelected(True)


def configure(studio, node_id, port):
    select(studio, node_id)

    def edit():
        dialog = QApplication.activeModalWidget()
        dialog.add.click()
        dialog.rows[-1][2].setValue(port)
        dialog.save.click()

    QTimer.singleShot(0, edit)
    studio.services.click()


def test_services_from_inspector_round_trip(studio):
    select(studio, "l0-1")
    assert not studio.services.isEnabled()
    with pytest.raises(ValueError, match="service_class"):
        studio.model.set_http_services("l0-1", [])
    for name in ("l1-1", "l2-1"):
        configure(studio, name, 8085)
        assert studio.services.text() == tr("studio.services.count", count=1)
    source = studio.model.source()
    topology = parse_topology(source)
    for node in topology.nodes[1:]:
        assert isinstance(node.uuid, UUID)
        assert node.services[0].implementation == "static_http"
        assert node.services[0].port == 8085
    studio.model.undo_stack.undo()
    assert not parse_topology(studio.model.source()).nodes[2].services
    studio.model.undo_stack.redo()
    studio.set_source(source)
    assert parse_topology(studio.model.source()) == topology


def test_conflicts_and_read_only_services(studio, qtbot):
    node = studio.model.document["nodes"][1]
    original = {"id": "console", "implementation": "ssh", "protocol": "tcp", "port": 8080}
    node["services"] = [original.copy()]
    dialog = HTTPServicesDialog(studio, node)
    qtbot.addWidget(dialog)
    assert not dialog.rows[0][2].isEnabled()
    dialog.add.click()
    assert dialog.rows[1][2].value() == 8081
    dialog.rows[1][2].setValue(8080)
    assert not dialog.save.isEnabled()
    assert dialog.error.text() == tr("studio.error.service_conflict")
    with pytest.raises(ValueError, match="service_conflict"):
        studio.model.set_http_services(node["id"], dialog.values())
    dialog.rows[1][2].setValue(8082)
    dialog.add.click()
    dialog.add.click()
    assert not dialog.add.isEnabled() and dialog.save.isEnabled()
    dialog.rows[1][1].findChild(QPushButton).click()
    assert dialog.add.isEnabled() and len(dialog.values()) == 3
    assert dialog.values()[0] == original
    dialog.reject()
    assert node["services"] == [original]


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
def test_live_http_from_studio(studio, tmp_path):
    from polmon_l1_vm.images import ImageManifest
    from polmon_l1_vm.mixed import MixedBackend

    from polmon.api.vm import IMAGE_NAME, MANIFEST

    for name, port in (("l1-1", 8085), ("l2-1", 8086)):
        configure(studio, name, port)
    lab = parse_topology(studio.model.source())
    default = Path(__file__).resolve().parents[2] / "packaging/vm-image" / IMAGE_NAME
    vm = MixedBackend(
        vm_nodes=["l2-1"], directory=tmp_path / "run", mode="userns",
        base=Path(os.environ.get("POLMON_VM_TEST_IMAGE", default)),
        manifest=ImageManifest.model_validate(MANIFEST),
    )
    try:
        vm.create(lab)
        vm.start()
        vm.wait_ready()
        assert vm.lab.verify_isolated()
        for node, port in zip(lab.nodes[1:], (8085, 8086), strict=True):
            assert vm.probe_http(str(node.interfaces[0].ipv4), port, node.id)
    finally:
        vm.destroy()
    assert not vm.resources() and not list(vm.directory.iterdir())

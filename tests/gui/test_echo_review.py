import json
from pathlib import Path

import pytest

from polmon.client.i18n import tr


def test_observations_and_export(window, tmp_path, monkeypatch):
    window.set_language("ru")
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.studio.pair.click()
    dialog.simulate.click()
    view = dialog.echo
    dialog.model_view.tabs.setCurrentWidget(view)
    view.run.click()
    assert view.data["reference_match"] and len(view.data["frames"]) == 4
    assert view.table.rowCount() == 7
    assert len(dialog.model_view.scene.selectedItems()) == 2
    assert view.table.item(2, 5).text() == "Нет наблюдения"
    path = tmp_path / "echo.json"
    monkeypatch.setattr(page.context, "ask_save", lambda *_: path)
    monkeypatch.setattr(page.context, "ask_open", lambda *_: path)
    view.save.click()
    data = json.loads(path.read_text())
    assert data["comparison"] == {"l0": "match", "l1": "missing", "l2": "missing"}
    data["observations"]["l1"] = {"origin": "namespace", "observed_at": 100, "delivered": False}
    path.write_text(json.dumps(data))
    view.load.click()
    assert view.table.item(1, 5).text() == "Расхождение"
    window.set_language("en")
    assert view.table.item(1, 5).text() == tr("echo.different") == "Mismatch"
    assert view.table.item(2, 5).text() == "No observation"
    view.save.click()
    assert json.loads(path.read_text())["comparison"]["l1"] == "different"
    data["target_port"]["network"] = "elsewhere"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        view.restore(path)
    assert view.data["comparison"]["l1"] == "different"
    view.target.setCurrentIndex(0)
    view.run.click()
    assert view.data is None and not view.save.isEnabled()
    dialog.preview.close()
    dialog.accept()


def test_isolated_exchange(window):
    root = Path("docs/evidence/linux-92f9b06/f04")
    page = window.pages["topologies"]
    page.set_source((root / "l0.yml").read_text(), "l0.yml")
    page.open_canvas()
    dialog = page.canvas_dialog
    dialog.simulate.click()
    view = dialog.echo
    for language in ("ru", "en"):
        window.set_language(language)
        for node in range(1, 4):
            view.restore(root / f"node-{node:03}.json")
            assert view.data["comparison"] == {"l0": "match", "l1": "match", "l2": "missing"}
            assert view.data["reference_match"]
            assert len(view.data["frames"]) == (4 if node < 3 else 0)
    dialog.preview.close()
    dialog.accept()


def test_historical_three_level_comparison(window):
    root = Path("docs/evidence/paired-laptop")
    page = window.pages["topologies"]
    page.set_source((root / "l0.yml").read_text(), "l0.yml")
    page.open_canvas()
    dialog = page.canvas_dialog
    dialog.simulate.click()
    view = dialog.echo
    view.run.click()
    data = view.data.copy()
    rows = [json.loads(line) for line in (root / "raw.jsonl").read_text().splitlines()]
    origins = {"l0": "synthetic", "l1": "namespace", "l2": "guest"}
    data["observations"] = {
        r["arm"]: {"origin": origins[r["arm"]], "delivered": r["answers"][data["target"]],
                   "observed_at": None}
        for r in rows if r["block"] == 1 and r["arm"] in origins
    }
    path = Path("examples/observations/paired-block-1.json")
    assert json.loads(path.read_text())["observations"] == data["observations"]
    view.restore(path)
    assert view.data["comparison"] == dict.fromkeys(origins, "match")
    assert view.table.item(2, 3).text() == "—"
    dialog.preview.close()
    dialog.accept()

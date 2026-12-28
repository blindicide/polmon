import json

import pytest

from polmon.client.i18n import tr
from polmon.scenarios.verify_incident import verify_file


@pytest.mark.parametrize("case", ["mail", "arp", "dhcp"])
def test_review_and_export(window, tmp_path, monkeypatch, case):
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.scenarios.click()
    assert not dialog.review_button.isEnabled()
    dialog.back.click()
    dialog.studio.pair.click()
    dialog.scenarios.click()
    dialog.review_button.click()
    review = dialog.review
    assert review.isVisible()
    review.kind.setCurrentIndex(review.kind.findData(case))
    assert not review.export.isEnabled()
    for i in range(8):
        assert review.records.currentRow() == i
        assert review.feedback.text() == tr("review.choose")
        review.allow.click()
        assert not review.flag.isEnabled()
        review.next.click()
    assert review.scores.isVisible() and review.scores.rowCount() == 5
    path = tmp_path / "report.json"
    monkeypatch.setattr(page.context, "ask_save", lambda *_: path)
    review.export.click()
    assert verify_file(path)["operator"].cost == 15
    review.weight.setValue(0.5)
    scores = json.loads(review.report())["scores"]
    assert scores["accept_all"]["cost"] == 1.5 < scores["either"]["cost"]
    path = tmp_path / "low-cost.json"
    review.export.click()
    checked = verify_file(path)
    assert checked["operator"].cost == 1.5
    assert checked["operator"].precision is None
    review.weight.setValue(1)
    path = tmp_path / "unit-cost.json"
    review.export.click()
    report = json.loads(path.read_text())
    assert report["case"] == case and report["simulated"]
    assert report["context"]["network"] == dialog.player.network
    assert report["scores"]["operator"]["cost"] == 3
    assert report["scores"]["either"]["cost"] == 2
    review.kind.setCurrentIndex((review.kind.currentIndex() + 1) % 3)
    assert not review.current
    review.kind.setCurrentIndex(review.kind.findData(case))
    assert len(review.current) == 8
    review.reset.click()
    assert not review.scores.isVisible() and not review.current
    review.accept()
    dialog.accept()

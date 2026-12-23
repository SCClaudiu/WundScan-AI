"""Bedienoberfläche ohne Bildschirm (Qt „offscreen“), mit simulierten Antworten."""
import time

import pytest

pytest.importorskip("PySide6")
from conftest import EXAMPLES, Scripted

from aether.config import Config
from aether.gui.app import CloudDialog, MainWindow
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    win = MainWindow(Config.load(tmp_path, mode="TEST"), simulated=Scripted(delay_s=0.1))
    win.show()
    for name in ("quelle", "entwurf"):
        win.add_document(str(EXAMPLES / f"{name}.txt"), name)
    win.pump = lambda cond, t=15: pump(app, cond, t)
    yield win
    win.close()
    app.processEvents()


def pump(app, cond, timeout):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "Zeitüberschreitung"
        app.processEvents()
        time.sleep(0.01)


def status(win):
    return win.orch.store.run(win.run_id)["status"]


def test_full_run_with_pause(window):
    assert window.banner.isVisible()
    window.input.setPlainText("Prüfe den Entwurf")
    window._start()
    window.pump(lambda: status(window) == "laeuft")
    window._pause()
    window.pump(lambda: status(window) == "pausiert")
    assert window.resume_btn.isEnabled()
    window._resume()
    window.pump(lambda: not window._busy() and "39,3" in window.result.toPlainText())
    window.pump(window.start_btn.isEnabled)      # Abschlusssignal kommt nach dem Threadende an
    assert "38,3 °C" in window.report.toPlainText()
    assert window.progress.value() == window.progress.maximum() == 7
    assert all("Fertig" in c.state.text() for c in window.cards.values())
    assert not window.resume_btn.isEnabled()


def test_stop_and_resume(window):
    window.input.setPlainText("Prüfe")
    window._start()
    window.pump(lambda: window.orch.store.payload(window.run_id, "thanos.plan"))
    window._stop()
    window.pump(lambda: not window._busy() and window.resume_btn.isEnabled())
    assert status(window) == "gestoppt"
    window._resume()
    window.pump(lambda: status(window) == "fertig" and not window._busy())


def test_cloud_dialog_defaults_to_no(window):
    dialog = CloudDialog(window, "EDITOR", "x", "text", 0.1)
    default = [b for b in dialog.findChildren(type(window.start_btn)) if b.isDefault()]
    assert [b.text() for b in default] == ["Ablehnen"]


def test_question_and_delete(window):
    assert not window.ask_btn.isEnabled()
    window.input.setPlainText("Prüfe")
    window._start()
    window.pump(lambda: status(window) == "fertig" and window.ask_btn.isEnabled())
    window.input.setPlainText("Warum?")
    window.ask_btn.click()
    assert not window.ask_btn.isEnabled() and not window.pause_btn.isEnabled() and not window.delete_btn.isEnabled()
    window.pump(lambda: "Hier würde THANOS antworten" in window.chat.toPlainText() and window.ask_btn.isEnabled())
    old = window.project_id
    window.delete_current_project()
    assert window.project_id != old and window.docs.rowCount() == 0 and window.run_id is None
    assert "Warum?" not in window.chat.toPlainText()


def run_to_end(window, text="Prüfe"):
    window.input.setPlainText(text)
    window._start()
    window.pump(lambda: not window._busy() and status(window) == "fertig" and window.start_btn.isEnabled())


def test_result_view_cannot_load_anything(window, connections):
    window.result.show_markdown("# Titel\n\n![x](http://192.0.2.1/a.png) <img src='http://192.0.2.1/b.png'> [Link](http://192.0.2.1/)\n\n- **fett**")
    window.pump(lambda: True)
    assert "Titel" in window.result.toPlainText() and "**" not in window.result.toPlainText()
    assert not window.result.openLinks() and "<img src='http" in window.result.toPlainText()      # HTML bleibt sichtbarer Text
    assert connections == []


def test_history_switches_between_orders(window):
    run_to_end(window, "Erster Auftrag")
    first = window.run_id
    run_to_end(window, "Zweiter Auftrag")
    assert window.history.count() == 2 and window.run_id != first and "Zweiter" in window.history.currentText()
    window.history.setCurrentIndex(1)
    assert window.run_id == first and "39,3" in window.result.toPlainText() and "freigegeben" in window.verdict.text()


def test_only_checked_documents_are_used(window):
    window.docs.item(1, 0).setCheckState(Qt.Unchecked)
    run_to_end(window)
    assert [d["name"] for d in window.orch.store.run_documents(window.run_id)] == ["quelle.txt"]
    window.docs.item(1, 0).setCheckState(Qt.Checked)
    assert len(window.doc_ids) == 2


def test_drop_copy_and_save(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    (tmp_path / "zweiter_entwurf.txt").write_text("Temperatur 39,3 °C")
    window.docs.dropped.emit([str(tmp_path / "zweiter_entwurf.txt")])
    assert window.docs.item(2, 1).text() == "Entwurf"
    assert not window.copy_btn.isEnabled()
    run_to_end(window)
    window.copy_btn.click()
    assert "39,3" in QApplication.clipboard().text()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "kopie.md"), ""))
    window.save_btn.click()
    assert "39,3" in (tmp_path / "kopie.md").read_text()


def test_communication_is_readable(window):
    run_to_end(window)
    text = window.comm.toPlainText()
    assert "THANOS → ANALYST" in text and "VERIFIER → EDITOR" in text and "Weiter:" in text and "{" not in text


def test_revise_button(window):
    assert not window.revise_btn.isEnabled()
    run_to_end(window)
    first = window.run_id
    window.input.setPlainText("Bitte kürzer")
    window.revise_btn.click()
    window.pump(lambda: not window._busy() and status(window) == "fertig" and window.revise_btn.isEnabled())
    assert window.run_id != first and window.history.count() == 2 and len(window.doc_ids) == 2
    window._project_changed()
    assert len(window.doc_ids) == 2 and window.docs.rowCount() == 3       # erzeugter Entwurf sichtbar, aber nicht vorausgewählt

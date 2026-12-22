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

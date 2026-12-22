"""Desktop-Oberfläche (PySide6). Zeigt ausschließlich Zustände aus Datenbank und Orchestrator."""
from __future__ import annotations

import json
import threading

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..agents import AGENT_DEFS
from ..config import AGENTS, MODES, Config
from ..documents import SUFFIXES, DocumentError
from ..orchestrator import FINAL, Orchestrator, RunBusy, StepFailed
from ..providers import ProviderError, Router
from ..resources import measure

STATE = {"ausstehend": ("Ausstehend", "#64748b"), "laeuft": ("Arbeitet", "#38bdf8"), "fertig": ("Fertig", "#34d399"),
         "fehler": ("Fehler", "#f87171"), "blockiert": ("Blockiert", "#fb923c"), "pausiert": ("Pausiert", "#fbbf24"),
         "gestoppt": ("Gestoppt", "#94a3b8"), "unterbrochen": ("Unterbrochen", "#fb923c"),
         "pruefung_noetig": ("Prüfung nötig", "#fb923c")}
STYLE = """
* { font-size: 13px; color: #e2e8f0; }
QMainWindow, QDialog, QWidget { background: #0f172a; }
QTextBrowser, QPlainTextEdit, QTableWidget { background: #111c33; border: 1px solid #26344f; border-radius: 8px; padding: 6px; }
QFrame#karte { background: #15213b; border: 1px solid #26344f; border-radius: 10px; }
QFrame#karte QLabel, QFrame#karte QTextBrowser { background: transparent; border: none; }
QPushButton, QComboBox { background: #1e2c4a; border: 1px solid #334666; border-radius: 7px; padding: 6px 12px; }
QPushButton:hover { background: #2a3c63; } QPushButton:disabled { color: #64748b; background: #152038; }
QPushButton#haupt { background: #6d4fd8; border-color: #8b6ff0; font-weight: 600; } QPushButton#haupt:disabled { background: #2b2650; }
QHeaderView::section { background: #1a2743; border: none; padding: 5px; } QTableWidget { gridline-color: #26344f; }
QTabBar::tab { background: #15213b; padding: 7px 14px; border-radius: 6px; margin-right: 3px; } QTabBar::tab:selected { background: #2a3c63; }
QTabWidget::pane { border: none; } QProgressBar { background: #111c33; border: 1px solid #26344f; border-radius: 6px; text-align: center; height: 16px; }
QProgressBar::chunk { background: #6d4fd8; border-radius: 5px; }
QLabel#test { background: #b45309; color: white; font-weight: 700; padding: 6px; }
"""


class Bridge(QObject):
    """Bringt Ereignisse aus Arbeitsthreads sicher in den GUI-Thread."""
    event = Signal(dict)
    ask = Signal(object)


class Worker(QThread):
    done = Signal(str, str)      # Status, Fehlermeldung

    def __init__(self, orch: Orchestrator, run_id: str):
        super().__init__()
        self.orch, self.run_id = orch, run_id

    def run(self) -> None:
        try:
            self.done.emit(self.orch.execute(self.run_id), "")
        except Exception as exc:
            self.done.emit("fehler", str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__)


class AskWorker(QThread):
    done = Signal(str)

    def __init__(self, orch: Orchestrator, run_id: str, question: str):
        super().__init__()
        self.orch, self.run_id, self.question = orch, run_id, question

    def run(self) -> None:
        try:
            answer = self.orch.ask(self.run_id, self.question)
            text = self.orch.format_answer(answer) if answer else "Rückfrage gestoppt."
        except StepFailed:
            error = self.orch.store.one("SELECT detail FROM errors WHERE run_id=? ORDER BY id DESC LIMIT 1", (self.run_id,))
            text = f"Rückfrage nicht beantwortet. {error['detail']}"
        except Exception as exc:
            text = f"Rückfrage nicht beantwortet. {exc if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__}"
        self.done.emit(text)


class AgentCard(QFrame):
    def __init__(self, agent_id: str):
        super().__init__(objectName="karte")
        agent = AGENT_DEFS[agent_id]
        self.name = QLabel(f"<b style='color:{agent.color};font-size:15px'>{agent.id}</b><br>"
                           f"<span style='color:#94a3b8'>{agent.title}</span>")
        self.state = QLabel(alignment=Qt.AlignRight | Qt.AlignTop)
        self.model = QLabel()
        self.model.setStyleSheet("color:#94a3b8")
        self.body = QTextBrowser()
        self._text = None
        head = QHBoxLayout()
        head.addWidget(self.name, 1)
        head.addWidget(self.state)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.model)
        layout.addWidget(self.body, 1)
        self.show_steps([])

    def show_steps(self, steps: list[dict]) -> None:
        states = [s["status"] for s in steps]
        status = next((x for x in ("laeuft", "blockiert", "fehler") if x in states),
                      "fertig" if states and set(states) == {"fertig"} else "ausstehend")
        label, color = STATE[status]
        self.state.setText(f"<b style='color:{color}'>● {label}</b><br><span style='color:#94a3b8'>{states.count('fertig')}/{len(states)} Schritte</span>")
        self.model.setText(next((f"Modell: {s['model']}" for s in reversed(steps) if s["model"]), "Modell: –"))
        lines = []
        for s in reversed(steps):
            if s["status"] == "laeuft":
                lines.append(f"▶ {s['title']} …")
            elif s["handover"]:
                h = json.loads(s["handover"])
                lines.append(f"{'✓' if s['status'] == 'fertig' else '✗'} {s['title']}\n{h['summary']}"
                             + "".join(f"\n  ⚠ {b}" for b in h["blockers"]))
        text = "\n\n".join(lines) or "Noch keine Aktivität."
        if text != self._text:
            self._text = text
            self.body.setPlainText(text)

    def progress(self, tokens: int) -> None:
        self.model.setText(f"Antwort entsteht: {tokens} Textteile empfangen")


class CloudDialog(QDialog):
    """Zeigt den vollständigen Text, bevor irgendetwas das Gerät verlässt."""

    def __init__(self, parent, agent: str, model: str, text: str, cost: float):
        super().__init__(parent)
        self.setWindowTitle("Cloud-Übertragung freigeben?")
        self.resize(760, 560)
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        buttons = QDialogButtonBox()
        yes = buttons.addButton("Diesen Text übertragen", QDialogButtonBox.AcceptRole)
        no = buttons.addButton("Ablehnen", QDialogButtonBox.RejectRole)
        yes.setAutoDefault(False)
        no.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"{agent} möchte den folgenden Text an <b>{model}</b> senden.<br>Kosten: höchstens {cost:.3f} USD."))
        layout.addWidget(view, 1)
        layout.addWidget(buttons)


class ModelDialog(QDialog):
    def __init__(self, parent, config: Config, installed: list[str]):
        super().__init__(parent)
        self.setWindowTitle("Modellwahl pro Agent")
        self.boxes: dict[str, tuple[QComboBox, QComboBox]] = {}
        form = QFormLayout()
        for agent in AGENTS:
            local, cloud = QComboBox(), QComboBox()
            local.addItems(list(dict.fromkeys(["auto", *installed, config.local_models[agent]])))
            local.setCurrentText(config.local_models[agent])
            cloud.addItems(["– lokal –", *config.prices])
            cloud.setCurrentText(config.cloud_models.get(agent, "– lokal –"))
            cloud.setEnabled(config.mode in ("HYBRID", "CLOUD"))
            row = QHBoxLayout()
            row.addWidget(local)
            row.addWidget(cloud)
            form.addRow(agent, row)
            self.boxes[agent] = (local, cloud)
        buttons = QDialogButtonBox()
        buttons.addButton("Übernehmen", QDialogButtonBox.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Links lokales Modell, rechts Cloud-Modell (nur HYBRID/CLOUD).\n"
                                "Gilt für diese Sitzung; dauerhaft in aether.toml eintragen."))
        layout.addLayout(form)
        layout.addWidget(buttons)

    def apply(self, config: Config) -> None:
        for agent, (local, cloud) in self.boxes.items():
            config.local_models[agent] = local.currentText()
            config.cloud_models.pop(agent, None)
            if cloud.currentIndex() > 0:
                config.cloud_models[agent] = cloud.currentText()


class MainWindow(QMainWindow):
    def __init__(self, config: Config, simulated=None):
        super().__init__()
        self.config, self._simulated = config, simulated
        self.setWindowTitle("AETHER")
        self.resize(1440, 900)
        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event)
        self.bridge.ask.connect(self._on_ask)
        self.worker: Worker | AskWorker | None = None
        self.run_id: str | None = None
        self.project_id: str | None = None
        self.doc_ids: list[str] = []
        self.orch: Orchestrator | None = None
        self._paused = False
        self._build()
        self._make_orchestrator()
        self._load_projects()
        self._say("THANOS", "Bereit. Füge links Dokumente hinzu, beschreibe deinen Auftrag und drücke „Start“.")
        if open_runs := self.orch.recover():
            self._say("THANOS", f"{len(open_runs)} Auftrag/Aufträge nicht abgeschlossen. Projekt wählen und „Fortsetzen“ drücken.")
        self.timer = QTimer(self, interval=5000, timeout=self._measure)
        self.timer.start()
        self._measure()

    # --- Aufbau ---
    def _build(self) -> None:
        self.banner = QLabel("TEST-MODUS – alle Agentenantworten sind SIMULIERT", objectName="test", alignment=Qt.AlignCenter)
        self.project = QComboBox()
        self.project.currentIndexChanged.connect(self._project_changed)
        new_project = QPushButton("+ Projekt", clicked=self._new_project)
        self.delete_btn = QPushButton("Löschen …", clicked=self._delete_project)
        self.delete_btn.setToolTip("Projekt mit allen gespeicherten Texten und Ergebnissen löschen")
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.setCurrentText(self.config.mode)
        self.mode.currentTextChanged.connect(self._mode_changed)
        self.models_btn = QPushButton("Modelle …", clicked=self._choose_models)
        self.start_btn = QPushButton("▶ Start", objectName="haupt", clicked=self._start)
        self.pause_btn = QPushButton("⏸ Pause", clicked=self._pause)
        self.stop_btn = QPushButton("⏹ Stopp", clicked=self._stop)
        self.resume_btn = QPushButton("↻ Fortsetzen", clicked=self._resume)
        bar = QHBoxLayout()
        for w in (QLabel("Projekt"), self.project, new_project, self.delete_btn, QLabel("Modus"), self.mode, self.models_btn):
            bar.addWidget(w)
        self.project.setMinimumWidth(220)
        bar.addStretch(1)
        for w in (self.start_btn, self.pause_btn, self.stop_btn, self.resume_btn):
            bar.addWidget(w)

        self.chat = QTextBrowser()
        self.docs = QTableWidget(0, 3)
        self.docs.setHorizontalHeaderLabels(["Dokument", "Rolle", "Cloud"])
        self.docs.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.docs.verticalHeader().hide()
        self.docs.setMaximumHeight(170)
        self.docs.setEditTriggers(QTableWidget.NoEditTriggers)
        self.docs.cellDoubleClicked.connect(lambda r, c: c == 2 and self._toggle_cloud(self._doc_rows[r]))
        self.input = QPlainTextEdit(placeholderText="Auftrag an THANOS … (⌘/Strg + Eingabe startet)")
        self.input.setMaximumHeight(100)
        QShortcut(QKeySequence("Ctrl+Return"), self.input, activated=self._start)
        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel("<b style='color:#a78bfa;font-size:15px'>Chat mit THANOS</b>"))
        lay.addWidget(self.chat, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Dokumente"), 1)
        row.addWidget(QPushButton("+ Quelle", clicked=lambda: self._add_docs("quelle")))
        row.addWidget(QPushButton("+ Entwurf", clicked=lambda: self._add_docs("entwurf")))
        lay.addLayout(row)
        lay.addWidget(self.docs)
        lay.addWidget(self.input)
        self.ask_btn = QPushButton("Rückfrage zum letzten Ergebnis stellen", clicked=self._ask_question)
        self.ask_btn.setToolTip("THANOS beantwortet den eingegebenen Text als Frage zum Ergebnis. Das Ergebnis bleibt unverändert.")
        lay.addWidget(self.ask_btn)

        self.cards = {a: AgentCard(a) for a in AGENTS}
        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, card in enumerate(self.cards.values()):
            grid.addWidget(card, i // 2, i % 2)
        self.tasks = QTableWidget(0, 5)
        self.tasks.setHorizontalHeaderLabels(["Agent", "Aufgabe", "Status", "Versuche", "Checkpoint"])
        self.tasks.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tasks.verticalHeader().hide()
        self.tasks.setEditTriggers(QTableWidget.NoEditTriggers)
        self.comm, self.result, self.report = QTextBrowser(), QTextBrowser(), QTextBrowser()
        self.tabs = QTabWidget()
        for w, name in ((grid_w, "Agenten"), (self.tasks, "Aufgaben"), (self.comm, "Kommunikation"), (self.result, "Ergebnis"),
                        (self.report, "Prüfbericht")):
            self.tabs.addTab(w, name)
        self.progress = QProgressBar()
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.addWidget(self.tabs, 1)
        rlay.addWidget(self.progress)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([480, 960])
        self.res = QLabel()
        central = QWidget()
        main = QVBoxLayout(central)
        main.addWidget(self.banner)
        main.addLayout(bar)
        main.addWidget(split, 1)
        main.addWidget(self.res)
        self.setCentralWidget(central)
        quit_action = QAction("Beenden", self, shortcut=QKeySequence.Quit, triggered=self.close)
        self.menuBar().addMenu("AETHER").addAction(quit_action)

    def _make_orchestrator(self) -> None:
        store = self.orch.store if self.orch else None
        self.orch = Orchestrator(self.config, store, Router(self.config, self._approve, self._simulated), self.bridge.event.emit)
        self.banner.setVisible(self.config.mode == "TEST")
        self._buttons()

    # --- Projekte und Dokumente ---
    def _load_projects(self, select: str | None = None) -> None:
        rows = self.orch.store.rows("SELECT * FROM projects ORDER BY created_at DESC, rowid DESC")
        if not rows:
            self.orch.store.create_project("Mein erstes Projekt")
            return self._load_projects()
        self.project.blockSignals(True)
        self.project.clear()
        for r in rows:
            self.project.addItem(r["name"], r["id"])
        self.project.setCurrentIndex(max(0, self.project.findData(select)))
        self.project.blockSignals(False)
        self._project_changed()

    def _new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "Neues Projekt", "Projektname:")
        if ok and name.strip():
            self._load_projects(self.orch.store.create_project(name.strip()))

    def _delete_project(self) -> None:
        if self._busy():
            return
        box = QMessageBox(QMessageBox.Warning, "Projekt löschen", f"„{self.project.currentText()}“ endgültig löschen?\n\nGelöscht werden Chat, "
                          "gespeicherte Dokumenttexte, Zwischenschritte und Ergebnisse. Deine Originaldateien bleiben erhalten. "
                          "Sicherungen wie Time Machine können noch Kopien enthalten.", parent=self)
        yes = box.addButton("Endgültig löschen", QMessageBox.DestructiveRole)
        no = box.addButton("Abbrechen", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        if box.clickedButton() is yes:
            self.delete_current_project()

    def delete_current_project(self) -> None:
        try:
            self.orch.delete_project(self.project_id)
        except (RunBusy, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Projekt löschen", str(exc))
        self._load_projects()

    def _project_changed(self) -> None:
        self.project_id = self.project.currentData()
        self.doc_ids = [d["id"] for d in self.orch.store.rows("SELECT id FROM documents WHERE project_id=? ORDER BY rowid", (self.project_id,))]
        last = self.orch.store.one("SELECT id FROM runs WHERE project_id=? ORDER BY rowid DESC LIMIT 1", (self.project_id,))
        self.run_id = last["id"] if last else None
        self.chat.clear()
        for m in self.orch.store.rows("SELECT * FROM messages WHERE project_id=? ORDER BY id", (self.project_id,)):
            self._show_chat(m["sender"], m["body"])
        self._show_docs()
        self._refresh()

    def _add_docs(self, role: str) -> None:
        pattern = " ".join(f"*{s}" for s in sorted(SUFFIXES))
        files, _ = QFileDialog.getOpenFileNames(self, "Dokumente hinzufügen", "", f"Dokumente ({pattern})")
        for f in files:
            self.add_document(f, role)

    def add_document(self, path: str, role: str) -> None:
        try:
            self.doc_ids.append(self.orch.add_file(self.project_id, path, role))
        except DocumentError as exc:
            QMessageBox.warning(self, "Dokument", str(exc))
        self._show_docs()

    def _show_docs(self) -> None:
        rows = self.orch.store.rows("SELECT id,name,role,cloud_ok FROM documents WHERE project_id=? ORDER BY rowid", (self.project_id,))
        self.docs.setRowCount(len(rows))
        for i, d in enumerate(rows):
            for j, text in enumerate((d["name"], d["role"].capitalize(), "gesperrt" if not d["cloud_ok"] else "freigegeben")):
                item = QTableWidgetItem(text)
                self.docs.setItem(i, j, item)
        self.docs.setToolTip("Dokumente sind für die Cloud grundsätzlich gesperrt. Doppelklick auf „Cloud“ ändert die Freigabe.")
        self._doc_rows = rows

    def _toggle_cloud(self, doc: dict) -> None:
        if self._busy():
            return
        if not doc["cloud_ok"] and QMessageBox.question(
                self, "Cloud-Freigabe", f"„{doc['name']}“ für HYBRID/CLOUD freigeben?\nVor jeder Übertragung wird zusätzlich gefragt.") != QMessageBox.Yes:
            return
        self.orch.store.set_document_cloud(doc["id"], not doc["cloud_ok"])
        self._show_docs()

    # --- Steuerung ---
    def _busy(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def _mode_changed(self, mode: str) -> None:
        self.config.mode = mode
        self._make_orchestrator()

    def _choose_models(self) -> None:
        installed: list[str] = []
        if self.orch.router.ollama:
            try:
                installed = [m["name"] for m in self.orch.router.ollama.models(refresh=True)]
            except ProviderError as exc:
                QMessageBox.information(self, "Ollama", exc.detail)
        dialog = ModelDialog(self, self.config, installed)
        if dialog.exec():
            dialog.apply(self.config)

    def _start(self) -> None:
        text = self.input.toPlainText().strip()
        if self._busy() or not text:
            return
        self.input.clear()
        self._say("Du", text)
        self.run_id = self.orch.create(text, self.doc_ids, self.project_id)
        self._launch()

    def _ask_question(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or not self.ask_btn.isEnabled():
            return
        self.input.clear()
        self._say("Du", text)
        self.worker = AskWorker(self.orch, self.run_id, text)
        self.worker.done.connect(lambda answer: (self._refresh(), self._say("THANOS", answer)))
        self.worker.finished.connect(self._buttons)
        self.worker.start()
        self._buttons()

    def _resume(self) -> None:
        if self._paused:
            self._paused = False
            self.orch.unpause()
            return self._buttons()
        if self._busy() or not self.run_id:
            return
        mode = self.orch.store.run(self.run_id)["mode"]
        if mode != self.config.mode:
            QMessageBox.information(self, "Fortsetzen", f"Dieser Auftrag gehört zum Modus {mode}. Bitte zuerst dorthin wechseln.")
            return
        self._launch()

    def _launch(self) -> None:
        self._paused = False
        self.worker = Worker(self.orch, self.run_id)
        self.worker.done.connect(self._finished)
        self.worker.finished.connect(self._buttons)
        self.worker.start()
        self._buttons()

    def _pause(self) -> None:
        self._paused = True
        self.orch.pause()
        self._buttons()

    def _stop(self) -> None:
        self._paused = False
        self.orch.stop()

    def _finished(self, status: str, error: str) -> None:
        self._refresh()
        label = STATE[status][0]
        if status in FINAL:
            no = self.orch.best_round(self.run_id)
            audit = self.orch.store.payload(self.run_id, f"thanos.abschluss.{no}")
            text = f"{label}. {audit['abschlussbericht']}\n\nAbgelegt in: {self.orch.result_dir(self.run_id)}"
            if note := self.orch.scope_note(self.run_id):
                text += f"\n\nHinweis: {note}"
            if status == "pruefung_noetig":
                text = "Es bleiben Vorbehalte, die sich nicht automatisch klären ließen. Bitte prüfe den Bericht.\n\n" + text
            self.tabs.setCurrentWidget(self.result)
        else:
            last = self.orch.store.one("SELECT detail FROM errors WHERE run_id=? ORDER BY id DESC LIMIT 1", (self.run_id,))
            text = f"{label}. " + (error or (last["detail"] if last and status in ("fehler", "blockiert") else ""))
            text += "\nFertige Schritte bleiben erhalten; „Fortsetzen“ macht dort weiter."
        self._say("THANOS", text)

    def _buttons(self) -> None:
        busy = self._busy()
        self.start_btn.setEnabled(not busy)
        self.pause_btn.setEnabled(busy and not self._paused and isinstance(self.worker, Worker))
        self.stop_btn.setEnabled(busy)
        status = self.orch.store.run(self.run_id)["status"] if self.run_id else None
        self.resume_btn.setEnabled(self._paused if busy else status is not None and status not in FINAL)
        self.ask_btn.setEnabled(not busy and status in FINAL)
        for w in (self.project, self.mode, self.models_btn, self.delete_btn):
            w.setEnabled(not busy)

    # --- Anzeige ---
    def _say(self, who: str, text: str) -> None:
        if self.project_id and self.orch:
            self.orch.store.add_message(who, "THANOS" if who == "Du" else "Benutzer", text, project_id=self.project_id)
        self._show_chat(who, text)

    def _show_chat(self, who: str, text: str) -> None:
        from html import escape
        color = "#a78bfa" if who == "THANOS" else "#34d399"
        self.chat.append(f"<p><b style='color:{color}'>{escape(who)}</b><br>{escape(text).replace(chr(10), '<br>')}</p>")

    def _on_event(self, event: dict) -> None:
        if event["art"] == "ressourcen":
            return self.res.setText(event["text"])
        if event["run_id"] != self.run_id:
            return
        if event["art"] == "fortschritt":
            self.cards[event["agent"]].progress(event["tokens"])
        else:
            self._refresh()

    def _refresh(self) -> None:
        steps = self.orch.store.steps(self.run_id) if self.run_id else []
        for agent, card in self.cards.items():
            card.show_steps([s for s in steps if s["agent_id"] == agent])
        self.tasks.setRowCount(len(steps))
        for i, s in enumerate(steps):
            for j, text in enumerate((s["agent_id"], s["title"], STATE[s["status"]][0], str(s["attempts"]), s["checkpoint"])):
                self.tasks.setItem(i, j, QTableWidgetItem(text))
        done = sum(s["status"] == "fertig" for s in steps)
        self.progress.setMaximum(max(1, len(steps)))
        self.progress.setValue(done)
        status = STATE[self.orch.store.run(self.run_id)["status"]][0] if self.run_id else "Kein Auftrag"
        self.progress.setFormat(f"{status} – {done} von {len(steps)} bekannten Schritten")
        msgs = self.orch.store.rows("SELECT * FROM messages WHERE run_id=? ORDER BY id", (self.run_id,)) if self.run_id else []
        self.comm.setPlainText("\n\n".join(f"{m['sender']} → {m['recipient']}   {m['created_at']}\n"
                                           + json.dumps(json.loads(m["body"]), ensure_ascii=False, indent=2) for m in msgs)
                               or "Noch keine Übergaben.")
        for view, name in ((self.result, "ergebnis.md"), (self.report, "pruefbericht.md")):
            path = self.orch.result_dir(self.run_id) / name if self.run_id else None
            # Reiner Text: Modellausgaben dürfen keine Bilder/Links nachladen.
            view.setPlainText(path.read_text(encoding="utf-8") if path and path.exists() else "Noch kein Ergebnis.")
        self._buttons()

    def _measure(self) -> None:
        router = self.orch.router

        def work():
            m = measure(router)
            models = ("Ollama nicht erreichbar" if m["modelle"] is None else
                      ", ".join(f"{x['name']} {x['gb']:.1f} GB" for x in m["modelle"]) or "kein Modell geladen")
            text = (f"RAM {m['ram_belegt_prozent']:.0f} % von {m['ram_gesamt_gb']:.0f} GB · Swap {m['swap_gb']:.1f} GB · CPU {m['cpu_prozent']:.0f} % · "
                    f"AETHER {m['aether_mb']:.0f} MB · {models}")
            try:
                self.bridge.event.emit({"run_id": None, "art": "ressourcen", "text": text})
            except RuntimeError:
                pass    # Fenster wurde inzwischen geschlossen
        threading.Thread(target=work, daemon=True).start()

    # --- Cloud-Freigabe: Arbeitsthread wartet auf die Entscheidung im GUI-Thread ---
    def _approve(self, agent: str, model: str, text: str, cost: float) -> bool:
        box = {"args": (agent, model, text, cost), "ok": False, "ready": threading.Event()}
        self.bridge.ask.emit(box)
        box["ready"].wait()
        return box["ok"]

    def _on_ask(self, box: dict) -> None:
        try:
            box["ok"] = CloudDialog(self, *box["args"]).exec() == QDialog.Accepted
        finally:
            box["ready"].set()

    def closeEvent(self, event) -> None:
        if self._busy():
            self.orch.stop()
            if not self.worker.wait(15000):
                self._say("THANOS", "Ein Modellaufruf reagiert noch nicht. Bitte erneut schließen.")
                return event.ignore()
        self.timer.stop()
        event.accept()


def run_gui(config: Config) -> int:
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("AETHER")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow(config)
    window.show()
    return app.exec()

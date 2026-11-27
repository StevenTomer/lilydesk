"""Main window: the editor (any EditorBackend) beside the linked score."""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QDockWidget, QLabel, QMainWindow, QPlainTextEdit,
                             QSplitter, QToolBar)

from .edit.contextbar import ContextBar
from .edit.ops import EditError, EditOps
from .editor.backend import EditorBackend
from .link import ScoreLink
from .render import RenderResult, RenderService
from .score.scoremap import ScoreMap
from .score.scorepane import ScorePane


class MainWindow(QMainWindow):
    def __init__(self, backend: EditorBackend, render: RenderService):
        super().__init__()
        self.setWindowTitle("lilydesk")
        self.backend = backend
        self.render = render
        self.links: dict[int, ScoreLink] = {}      # buffer -> link of its last render
        self.results: dict[int, RenderResult] = {}
        self._rendering_buf = 0

        self.score = ScorePane()
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(backend.widget())
        split.addWidget(self.score)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.split = split

        self.log = QPlainTextEdit(readOnly=True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_dock = QDockWidget("LilyPond log", self)
        self.log_dock.setObjectName("log")
        self.log_dock.setWidget(self.log)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        self.log_dock.hide()

        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)

        # No keyboard shortcuts on purpose: every key belongs to Vim.
        # Actions are also :Lily commands, so they can be mapped in a vimrc.
        tb = QToolBar("Main")
        tb.setObjectName("main")
        tb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.addToolBar(tb)
        self.act_render = QAction("Engrave", self, triggered=self.render_now)
        self.act_auto = QAction("Auto-engrave", self, checkable=True, checked=True)
        self.act_sync = QAction("Sync cursor", self, checkable=True, checked=True)
        self.act_log = self.log_dock.toggleViewAction()
        self.act_entry = QAction("Note entry in score", self, checkable=True, checked=True)
        self.act_entry.setToolTip("Clicking a note keeps the focus in the score, where\n"
                                  "a–g, 0–6, arrows, +/-, . edit like Denemo (Esc: back to Vim)")
        for a in (self.act_render, self.act_auto, self.act_sync, self.act_entry, self.act_log):
            tb.addAction(a)
        for w in tb.findChildren(type(tb.widgetForAction(self.act_render))):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # WYSIWYG editing: :Lily commands, the context bar, score keys.
        self.ops = EditOps(backend, self._flash)
        self.ops.before_op = self._before_op
        self.ops.after_op = self._after_op
        self.ops.register()
        self.ctxbar = ContextBar(self)
        self.addToolBarBreak()
        self.addToolBar(self.ctxbar)
        self.ctxbar.command.connect(self.run_op)
        self.score.entryCommand.connect(self.run_op)
        self.score.leave.connect(self.backend.focus)
        backend.register_command("entry", lambda _a: self.score.setFocus())
        self.ctx_timer = QTimer(self, singleShot=True, interval=120)
        self.ctx_timer.timeout.connect(self._update_context)
        self._op_running = False

        self.idle = QTimer(self, singleShot=True, interval=1200)
        self.idle.timeout.connect(self._idle_render)

        backend.on_lines.append(self._on_lines)
        backend.on_cursor.append(self._on_cursor)
        backend.on_saved.append(lambda _p: self.render_now())
        backend.register_command("engrave", lambda _a: self.render_now())
        backend.register_command("auto", self._cmd_toggle(self.act_auto))
        backend.register_command("sync", self._cmd_toggle(self.act_sync))
        backend.register_command("log", lambda _a: self.log_dock.setVisible(not self.log_dock.isVisible()))
        if hasattr(backend, "signals"):
            backend.signals.buffer_changed.connect(self._on_buffer)
            backend.signals.exited.connect(self._editor_exited)
        render.started.connect(lambda: self.status.setText("Engraving…"))
        render.finished.connect(self._on_rendered)
        self.score.grobClicked.connect(self._on_grob_clicked)
        self.resize(1500, 950)
        QTimer.singleShot(0, self._initial)

    def _initial(self):
        w = self.split.width()
        self.split.setSizes([w // 2, w - w // 2])
        self.backend.focus()
        if self.backend.text().strip():
            self.render_now()

    @staticmethod
    def _cmd_toggle(action):
        def run(args):
            if args and args[0] in ("on", "off"):
                action.setChecked(args[0] == "on")
            else:
                action.toggle()
        return run

    # -- buffers --------------------------------------------------------------
    @property
    def buf(self) -> int:
        return getattr(self.backend, "buf", 1)

    @property
    def mirror(self):
        return getattr(self.backend, "mirror", None)

    def _on_buffer(self, buf: int):
        res = self.results.get(buf)
        if res and res.pdf:
            self.score.show_result(res.pdf, self.links[buf].map if buf in self.links else None)
        elif self.backend.text().strip():
            self.render_now()

    # -- engraving --------------------------------------------------------------
    def render_now(self):
        m = self.mirror
        if m is None:
            self.status.setText("Not a LilyPond buffer")
            return
        self.idle.stop()
        self._rendering_buf = self.buf
        path = self.backend.path() if hasattr(self.backend, "path") else ""
        self.render.render(m.text, m.tick, path)

    def _idle_render(self):
        if self.act_auto.isChecked():
            self.render_now()

    def _on_lines(self, *_):
        self.ctx_timer.start()
        if self._op_running:
            return
        if self.act_auto.isChecked():
            self.idle.start()

    # -- WYSIWYG ops --------------------------------------------------------------
    def run_op(self, line: str):
        """Run a :Lily op from a button or a key in the score."""
        try:
            self.ops.run(line)
        except EditError:
            pass   # already shown by _flash
        except KeyError as e:
            self._flash(f"unknown op {e}")

    def _before_op(self):
        self._op_running = True

    def _after_op(self, ok: bool):
        # Edits from ops re-engrave at once (no idle wait): that is the
        # WYSIWYG loop. Typing in Vim still waits for a pause.
        self._op_running = False
        if not ok:
            return
        self.ctx_timer.start()
        if self.act_auto.isChecked():
            QTimer.singleShot(0, self.render_now)

    def _flash(self, msg: str):
        self.statusBar().showMessage(msg, 4000)

    def _update_context(self):
        if self.mirror is None:
            return
        try:
            self.ctxbar.update_context(self.ops.context())
        except Exception as e:  # never let the bar break editing
            self._flash(f"context: {e}")

    def _on_rendered(self, res: RenderResult):
        buf = self._rendering_buf
        self.log.setPlainText(res.log)
        errors = [d for d in res.diagnostics if d.severity == "error"]
        if buf == self.buf:
            self.backend.show_diagnostics(res.diagnostics)
        if res.pdf:
            smap = ScoreMap.read(res.scoremap) if res.scoremap else None
            self.results[buf] = res
            if smap:
                self.links[buf] = ScoreLink(res, smap)
            if buf == self.buf:
                self.score.show_result(res.pdf, smap)
                self._on_cursor(*self.backend.cursor(), scroll=False)
        msg = f"Engraved in {res.seconds:.1f} s" if res.ok else "Engraving failed"
        if errors:
            msg += f" — {len(errors)} error(s) (:copen)"
        self.status.setText(msg)
        if not res.ok and not res.pdf:
            self.log_dock.show()

    # -- text <-> score -------------------------------------------------------
    def _on_cursor(self, line: int, col: int, scroll: bool = True):
        self.ctx_timer.start()
        if not self.act_sync.isChecked():
            return
        link, m = self.links.get(self.buf), self.mirror
        if not link or not m:
            return
        self.score.show_cursor(link.grobs_at(m, line, col), scroll=scroll)
        sel = self.backend.selection()
        self.score.show_selection(link.grobs_in(m, *sel) if sel else [])

    def _on_grob_clicked(self, grob, _mods):
        link, m = self.links.get(self.buf), self.mirror
        if not link or not m:
            return
        pos = link.text_position(grob, m)
        if pos is None:
            self.status.setText("That note's text was deleted since the last engraving")
            return
        self.backend.set_cursor(*pos)
        self.score.show_cursor([grob], scroll=False)
        self.ctx_timer.start()
        if not self.act_entry.isChecked():
            self.backend.focus()

    def _editor_exited(self, _code):
        self._editor_gone = True
        self.close()

    def closeEvent(self, ev):
        # Like gvim: closing the window is :confirm qa, so Vim asks about
        # unsaved buffers and removes its swap files. The window closes when
        # Vim exits.
        if hasattr(self.backend, "command") and not getattr(self, "_editor_gone", False):
            ev.ignore()
            self.backend.command("confirm qa")
            return
        self.render.cancel()
        super().closeEvent(ev)

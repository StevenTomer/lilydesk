"""Main window: the editor (any EditorBackend) beside the linked score."""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QDockWidget, QLabel, QMainWindow, QPlainTextEdit,
                             QSplitter, QToolBar, QVBoxLayout, QWidget)

# An edit first engraves only the bars around it when a whole engraving took
# longer than this (AndroLily's fast preview).
PREVIEW_THRESHOLD_S = 1.5

from .edit.contextbar import ContextBar
from .edit.ops import EditError, EditOps
from .edit.panels import LyricsPanel, SettingsDialog
from .edit import lilyedit
from .editor.backend import EditorBackend
from .link import ScoreLink
from .render import RenderResult, RenderService
from .score.scoremap import ScoreMap, window_around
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
        self.preview_render = RenderService(render.lilypond, self)
        self.preview_link: ScoreLink | None = None
        self._pending_full = None
        self.last_full: dict[int, float] = {}     # buffer -> seconds of its last whole engraving
        self.preview_mode = "auto"                 # auto | always | off

        self.score = ScorePane()
        self.preview = ScorePane()
        self.preview_box = QWidget()
        lay = QVBoxLayout(self.preview_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.preview_label = QLabel(" Preview: the bars around the edit — whole score in progress…")
        self.preview_label.setStyleSheet("background: #e08000; color: white; padding: 2px;")
        lay.addWidget(self.preview_label)
        lay.addWidget(self.preview)
        self.preview_box.hide()
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.preview_box)
        right.addWidget(self.score)
        right.setStretchFactor(0, 1)
        right.setStretchFactor(1, 2)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(backend.widget())
        split.addWidget(right)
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
        self.act_settings = QAction("Score settings…", self, triggered=self.open_settings)
        self.act_settings.setToolTip("Title, composer…, paper and staff size\n:Lily settings")
        for a in (self.act_render, self.act_auto, self.act_sync, self.act_entry, self.act_settings, self.act_log):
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
        for pane in (self.score, self.preview):
            pane.entryCommand.connect(self.run_op)
            pane.leave.connect(self.backend.focus)
            pane.grobClicked.connect(lambda g, mods, p=pane: self._on_grob_clicked(g, mods, p))
            pane.noteDragged.connect(lambda g, steps, p=pane: self._on_note_dragged(g, steps, p))
        backend.register_command("entry", lambda _a: self.score.setFocus())
        self.lyrics = LyricsPanel(self.backend.text, self._apply_lyrics, self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.lyrics)
        self.tabifyDockWidget(self.log_dock, self.lyrics)
        self.lyrics.hide()
        act_lyrics = self.lyrics.toggleViewAction()
        act_lyrics.setText("Lyrics")
        act_lyrics.setToolTip("The lyrics of the melody at the cursor, as plain text\n:Lily lyrics")
        tb.insertAction(self.act_log, act_lyrics)
        # From Vim: run after the command returns, so Vim isn't held while a form is open.
        backend.register_command("settings", lambda _a: QTimer.singleShot(0, self.open_settings))
        backend.register_command("lyrics", lambda _a: QTimer.singleShot(0, self.open_lyrics))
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
        backend.register_command("preview", self._cmd_preview)
        if hasattr(backend, "signals"):
            backend.signals.buffer_changed.connect(self._on_buffer)
            backend.signals.exited.connect(self._editor_exited)
        render.started.connect(lambda: self.status.setText(
            "Engraving the whole score…" if self.preview_box.isVisible() else "Engraving…"))
        render.finished.connect(self._on_rendered)
        self.preview_render.finished.connect(self._on_preview)
        # An editor that owns menus and shortcuts (the Qt editor; Vim has none).
        if getattr(backend, "actions", None):
            menu = self.menuBar().addMenu("&File")
            for a in backend.actions:
                menu.addAction(a)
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
    def _cmd_preview(self, args):
        if not args or args[0] not in ("auto", "always", "off"):
            raise ValueError(f"preview is {self.preview_mode}; :Lily preview auto|always|off")
        self.preview_mode = args[0]

    def render_now(self, preview: bool = True):
        """Engrave the buffer. For a slow score, first only the bars around
        the cursor (shown above the score), then the whole thing."""
        m = self.mirror
        if m is None:
            self.status.setText("Not a LilyPond buffer")
            return
        self.idle.stop()
        buf = self.buf
        path = self.backend.path() if hasattr(self.backend, "path") else ""
        self._pending_full = (m.text, m.tick, path, buf)
        link = self.links.get(buf)
        slow = self.last_full.get(buf, 0.0) > PREVIEW_THRESHOLD_S
        if preview and link and (self.preview_mode == "always" or
                                 (self.preview_mode == "auto" and slow)):
            moment = link.moment_near(m, *self.backend.cursor())
            if moment is not None:
                self.render.cancel()
                self.preview_render.render(m.text, m.tick, path, window_around(link.map, moment))
                self.status.setText("Engraving the bars around the edit…")
                return
        self.preview_render.cancel()
        self._start_full()

    def _start_full(self):
        if self._pending_full is None:
            return
        text, tick, path, buf = self._pending_full
        self._pending_full = None
        self._rendering_buf = buf
        self.render.render(text, tick, path)

    def _on_preview(self, res: RenderResult):
        pending = self._pending_full
        if res.pdf and res.scoremap and pending and pending[3] == self.buf and res.tick == pending[1]:
            smap = ScoreMap.read(res.scoremap)
            self.preview_link = ScoreLink(res, smap)
            self.preview.show_result(res.pdf, smap, crop=True)
            self.preview_box.show()
            self.status.setText(f"Preview in {res.seconds:.1f} s — engraving the whole score…")
            self._on_cursor(*self.backend.cursor(), scroll=False)
        self._start_full()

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

    def _cursor_offset(self) -> int:
        from .document import DocumentMirror
        return DocumentMirror(self.backend.text()).offset(*self.backend.cursor())

    def open_settings(self):
        if self.mirror is None:
            return
        dlg = SettingsDialog(lilyedit.settings(self.backend.text()), self)
        if dlg.exec() and dlg.values():
            self._before_op()
            try:
                self.ops.set_settings(dlg.values())
                ok = True
            except Exception as e:
                self._flash(str(e))
                ok = False
            self._after_op(ok)
        self.backend.focus()

    def open_lyrics(self, offset: int | None = None):
        if self.mirror is None:
            return
        if self.lyrics.load(self._cursor_offset() if offset is None else offset):
            self.lyrics.show()
            self.lyrics.raise_()

    def _apply_lyrics(self, old: str, new: str, cursor: int):
        self._before_op()
        self.ops.apply(old, new, cursor=cursor)
        self._after_op(True)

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
        if res.ok:
            self.last_full[buf] = res.seconds
        self.preview_box.hide()
        self.preview_link = None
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
        m = self.mirror
        if not m:
            return
        sel = self.backend.selection() if (self.links.get(self.buf) or self.preview_link) else None
        for pane, link in ((self.score, self.links.get(self.buf)), (self.preview, self.preview_link)):
            if link is None:
                continue
            pane.show_cursor(link.grobs_at(m, line, col), scroll=scroll)
            pane.show_selection(link.grobs_in(m, *sel) if sel else [])

    def _link_for(self, pane):
        return self.preview_link if pane is self.preview else self.links.get(self.buf)

    def _goto_grob(self, grob, pane) -> bool:
        link, m = self._link_for(pane), self.mirror
        if not link or not m:
            return False
        pos = link.text_position(grob, m)
        if pos is None:
            self.status.setText("That note's text was deleted since the last engraving")
            return False
        self.backend.set_cursor(*pos)
        return True

    def _on_grob_clicked(self, grob, _mods, pane=None):
        pane = pane or self.score
        if not self._goto_grob(grob, pane):
            return
        if grob.type == "LyricText":   # a sung word: its verse, in the lyrics panel
            self.open_lyrics()
            return
        pane.show_cursor([grob], scroll=False)
        self.ctx_timer.start()
        if self.act_entry.isChecked():
            pane.setFocus()
        else:
            self.backend.focus()

    def _on_note_dragged(self, grob, steps, pane):
        """A note head dragged up or down: that many scale steps (key-aware)."""
        if self._goto_grob(grob, pane):
            self.run_op(f"step {steps}")

    def _editor_exited(self, _code):
        self._editor_gone = True
        self.close()

    def closeEvent(self, ev):
        # The editor decides (Vim: :confirm qa, and the window closes when Vim
        # exits; the Qt editor: asks to save).
        if not getattr(self, "_editor_gone", False) and not self.backend.request_close():
            ev.ignore()
            return
        self.render.cancel()
        self.preview_render.cancel()
        super().closeEvent(ev)

"""Main window: the editor (any EditorBackend) beside the linked score."""
from __future__ import annotations

import os
import re
import time

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QActionGroup, QDesktopServices, QIcon, QGuiApplication, QKeySequence
from PyQt6.QtWidgets import (QDockWidget, QFileDialog, QInputDialog, QLabel, QMainWindow,
                             QMessageBox, QPlainTextEdit, QSplitter, QToolBar, QVBoxLayout,
                             QWidget)

# An edit first engraves only the bars around it when a whole engraving took
# longer than this (AndroLily's fast preview).
PREVIEW_THRESHOLD_S = 1.5

from .edit.keypad import Keypad, _applies
from .edit.ops import EditError, EditOps, before_item
from .edit import patterns as pt
from .edit.panels import LyricsPanel, NewScoreDialog, SettingsDialog, templates_dir
from .edit.patternpad import NewPatternDialog, PatternPad
from .edit.piano import PianoWidget
from .edit import lilyedit
from .editor.backend import EditorBackend
from .document import DocumentMirror
from .link import ScoreLink
from .midi.ui import MidiControls
from .render import RenderResult, RenderService, lilypond_version
from .edit import staves as staves_mod
from .score.scoremap import (ITEM_TYPES, ScoreMap, half_space, pitch_at, pitch_name, staff_order,
                             staff_start, window_around)
from .score.scorepane import ScorePane



def _mode_icon(kind: str, palette) -> QIcon:
    """The Select (a mouse pointer) and Enter notes (a note and a +) buttons'
    icons, in the text colour."""
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QBrush, QPainter, QPen, QPixmap, QPolygonF
    icon = QIcon()
    for size in (16, 22, 32, 48):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 24, size / 24)
        fg = palette.windowText().color()
        if kind == "select":
            arrow = QPolygonF([QPointF(*xy) for xy in
                               ((6, 2.5), (6, 19.5), (10, 15.5), (13, 22), (16, 20.6), (13.2, 14.3), (18.5, 14.3))])
            p.setPen(QPen(fg, 1.4))
            p.setBrush(QBrush(palette.base().color()))
            p.drawPolygon(arrow)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(fg))
            p.save()
            p.translate(7.5, 18.5)
            p.rotate(-22)
            p.drawEllipse(QPointF(0, 0), 4.2, 3.0)
            p.restore()
            p.setPen(QPen(fg, 1.6))
            p.drawLine(QPointF(11.3, 17.6), QPointF(11.3, 3))
            p.setPen(QPen(fg, 2.0))
            p.drawLine(QPointF(15.5, 7), QPointF(22.5, 7))
            p.drawLine(QPointF(19, 3.5), QPointF(19, 10.5))
        p.end()
        icon.addPixmap(pm)
    return icon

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
        # The score, with the edit bar above it.
        self.score_box = QWidget()
        lay = QVBoxLayout(self.score_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # Playback (its own bar), then the edit bar, above the score.
        self.playbar = QToolBar("Playback bar")
        self.playbar.setObjectName("playbar")
        self.playbar.setIconSize(QSize(22, 22))
        self.playbar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.playbar)
        self.scorebar = QToolBar("Score edit bar")
        self.scorebar.setObjectName("scorebar")
        self.scorebar.setIconSize(QSize(22, 22))
        self.scorebar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.scorebar)
        lay.addWidget(self.score)
        right.addWidget(self.score_box)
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

        # No keyboard shortcuts (and no Alt+letter menu keys) on purpose:
        # every key belongs to Vim — except Ctrl+Tab, editor <-> score. Actions are also :Lily commands, so they
        # can be mapped in a vimrc.
        self.act_render = QAction("Engrave", self, triggered=self.render_now)
        self.act_render.setToolTip("Engrave now\n:Lily engrave")
        self.act_auto = QAction("Engrave while editing", self, checkable=True, checked=True)
        self.act_auto.setToolTip("Engrave a moment after each change\n:Lily auto")
        self.act_sync = QAction("Show the cursor in the score", self, checkable=True, checked=True)
        self.act_sync.setToolTip(":Lily sync")
        self.act_log = self.log_dock.toggleViewAction()
        self.act_log.setText("LilyPond log")
        self.act_entry = QAction("Keep the focus in the score after a click", self,
                                 checkable=True, checked=True)
        self.act_entry.setToolTip("Clicking a note keeps the focus in the score, where\n"
                                  "a–g, 0–6, arrows, +/-, . edit like Denemo (Esc: back to Vim)")
        # Two modes for clicks in the score, like radio buttons.
        self.act_select = QAction(_mode_icon("select", self.palette()), "Select", self, checkable=True,
                                  checked=True)
        self.act_select.setToolTip("Select: a click selects a note or puts the cursor there\n"
                                   "N in the score switches\n:Lily enternotes off")
        self.act_enter = QAction(_mode_icon("enter", self.palette()), "Enter notes", self, checkable=True)
        self.act_enter.setToolTip("Enter notes: a click on a line or space of a staff puts that\n"
                                  "note there; a note value chosen is for the next note\n"
                                  "N in the score switches\n:Lily enternotes on")
        self.mode_group = QActionGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addAction(self.act_select)
        self.mode_group.addAction(self.act_enter)
        self.act_enter.toggled.connect(self._enter_toggled)
        # The one shortcut: the editor can't receive Ctrl+Tab in a terminal
        # Vim anyway, and nothing in Vim uses it by default.
        self.act_switch = QAction("Switch between editor and score", self, triggered=self.switch_focus)
        self.act_switch.setShortcuts([QKeySequence("Ctrl+Tab"), QKeySequence("Ctrl+Shift+Tab")])
        self.act_switch.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.act_switch.setToolTip("Ctrl+Tab\n:Lily entry (to the score)")
        self.addAction(self.act_switch)
        self.act_settings = QAction("Score settings…", self, triggered=self.open_settings)
        self.act_settings.setToolTip("Title, composer…, paper and staff size\n:Lily settings")

        # WYSIWYG editing: :Lily commands, the context bar, score keys.
        self.ops = EditOps(backend, self._flash)
        self.ops.before_op = self._before_op
        self.ops.after_op = self._after_op
        self.ops.register()
        self.ops.entry_duration_chosen = lambda _d: self.act_enter.setChecked(True)
        self.ops.entering = self.act_enter.isChecked
        backend.register_command("enternotes", self._cmd_enternotes)
        self.midi = MidiControls(self)
        self.keypad = Keypad(self, render.lilypond)
        self.keypad.command.connect(self.run_op)
        self._build_scorebar()
        # The Patterns pad (\music_pattern rhythms), a page beside the keypad's.
        self.patternpad = PatternPad(render.lilypond, self)
        lines = next((d for d in self.keypad.docks if d.objectName() == "keypad-lines"), None)
        if lines is not None:
            self.tabifyDockWidget(lines, self.patternpad)
        else:
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.patternpad)
        self.patternpad.command.connect(self.run_op)
        self.patternpad.newRequested.connect(self.new_pattern)
        self.patternpad.editRequested.connect(self.edit_pattern)
        self.patternpad.removeRequested.connect(self.remove_pattern)
        backend.register_command("new", lambda _a: QTimer.singleShot(0, self.new_score))
        backend.register_command("import", lambda a: QTimer.singleShot(0, lambda: __import__(
            "lilydesk.edit.importdialog", fromlist=["import_file"]).import_file(
                self, "musicxml" if a and a[0].lower() in ("musicxml", "xml", "mxl") else "midi")))
        self.keypad.changed.connect(self._refresh_scorebar)
        clip = QGuiApplication.clipboard()
        self.ops.clipboard_get = lambda: clip.text()
        self.ops.clipboard_set = lambda t: clip.setText(t)
        # The window layout (where the keypad pages float, their sizes) is
        # saved whenever it changes, not only on a clean exit.
        self._layout_timer = QTimer(self, singleShot=True, interval=800)
        self._layout_timer.timeout.connect(self._save_layout)
        self._layout_ready = False
        self._watch_docks()
        self.keypad.changed.connect(self._watch_docks)
        self.context_label = QLabel()
        self.statusBar().addPermanentWidget(self.context_label)
        for pane in (self.score, self.preview):
            pane.entryCommand.connect(self.run_op)
            pane.leave.connect(self.backend.focus)
            pane.grobClicked.connect(lambda g, mods, p=pane: self._on_grob_clicked(g, mods, p))
            pane.noteDragged.connect(lambda g, steps, p=pane: self._on_note_dragged(g, steps, p))
            pane.rangeSelected.connect(lambda gs, anchor, p=pane: self._on_range_selected(gs, p, anchor))
            pane.staffClicked.connect(lambda st, x, y, p=pane: self._on_staff_clicked(st, x, y, p))
        backend.register_command("entry", lambda _a: self.score.setFocus())
        self.lyrics = LyricsPanel(self.backend.text, self._apply_lyrics, self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.lyrics)
        self.tabifyDockWidget(self.log_dock, self.lyrics)
        # An on-screen piano for quick entry (dockable, like the keypad pages).
        self.piano = PianoWidget()
        self.piano.keyClicked.connect(self._on_piano_key)
        self.piano.keyReleased.connect(self._on_piano_release)
        self.piano_dock = QDockWidget("Piano", self)
        self.piano_dock.setObjectName("piano")
        self.piano_dock.setWidget(self.piano)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.piano_dock)
        self.lyrics.hide()
        self.act_lyrics = self.lyrics.toggleViewAction()
        self.act_lyrics.setText("Lyrics")
        self.act_lyrics.setToolTip("The lyrics of the melody at the cursor, as plain text\n:Lily lyrics")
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
        self._build_menus()
        self.resize(1500, 950)
        self._restore_layout()
        QTimer.singleShot(0, self._initial)

    # -- menus and layout -----------------------------------------------------------
    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("File")
        a = m.addAction("New score…", self.new_score)
        a.setToolTip("From a template, built in or yours\n:Lily new")
        if not getattr(self.backend, "actions", None):    # Vim: :e and :w do the rest
            m.addAction("Open…", self.open_dialog)
        m.addSeparator()
        from .edit.importdialog import import_file
        a = m.addAction("Import MIDI…", lambda: import_file(self, "midi"))
        a.setToolTip("A MIDI file as LilyPond, with LilyPond's midi2ly\n:Lily import midi")
        a = m.addAction("Import MusicXML…", lambda: import_file(self, "musicxml"))
        a.setToolTip("MusicXML (.musicxml, .xml, .mxl: from MuseScore, Finale, Sibelius, Dorico)\n"
                     "as LilyPond, with musicxml2ly\n:Lily import musicxml")
        m.addSeparator()
        m.addAction("Save as a template…", self.save_template)
        m.addAction("Open the templates folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(templates_dir())))
        # An editor that owns file actions (the Qt editor's Ctrl+N/O/S…).
        if getattr(self.backend, "actions", None):
            m.addSeparator()
            for a in self.backend.actions:
                m.addAction(a)

        m = mb.addMenu("Edit")
        for text, line in (("Reformat the file", "format"), ("Re-indent the file", "indent"),
                           ("Relative to absolute pitches", "rel2abs")):
            a = m.addAction(text, lambda line=line: self.run_op(line))
            a.setToolTip(f":Lily {line}")
        m.addAction("Transpose…", lambda: self.keypad.run(self.keypad.commands["transpose"]))
        m.addSeparator()
        m.addAction(self.act_settings)
        m.addAction(self.act_lyrics)

        m = mb.addMenu("Engrave")
        m.addAction(self.act_render)
        m.addAction(self.act_auto)
        sub = m.addMenu("Quick preview of the bars being edited")
        group = QActionGroup(self)
        for mode, text in (("auto", "When engraving is slow"), ("always", "Always"), ("off", "Never")):
            a = sub.addAction(text)
            a.setCheckable(True)
            a.setChecked(self.preview_mode == mode)
            a.setToolTip(f":Lily preview {mode}")
            a.triggered.connect(lambda _c=False, mode=mode: self._cmd_preview([mode]))
            group.addAction(a)
        self._preview_actions = {a.toolTip().split()[-1]: a for a in group.actions()}
        m.addSeparator()
        m.addAction(self.act_log)

        self.midi_menu = self.midi.build_menu(mb)

        m = mb.addMenu("View")
        m.addAction(self.act_switch)
        m.addSeparator()
        m.addAction(self.act_sync)
        m.addAction(self.act_entry)
        m.addAction(self.act_select)
        m.addAction(self.act_enter)
        m.addSeparator()
        self.keypad_menu = m.addMenu("Keypad")
        self._fill_keypad_menu()
        self.keypad.changed.connect(self._fill_keypad_menu)
        pba = self.playbar.toggleViewAction()
        pba.setText("Playback bar above the score")
        pba.toggled.connect(lambda on: QSettings().setValue("view/playbar", on))
        self.playbar.setVisible(QSettings().value("view/playbar", True, bool))
        m.addAction(pba)
        pia = self.piano_dock.toggleViewAction()
        pia.setText("Piano (on-screen keyboard)")
        m.addAction(pia)
        self.midi_menu.addSeparator()
        self.midi_menu.addAction(pba)
        self.midi_menu.addAction(pia)
        sba = self.scorebar.toggleViewAction()
        sba.setText("Edit bar above the score")
        sba.toggled.connect(lambda on: QSettings().setValue("view/scorebar", on))
        self.scorebar.setVisible(QSettings().value("view/scorebar", True, bool))
        m.addAction(sba)
        m.addSeparator()
        em = m.addMenu("Editor")
        em.setToolTipsVisible(True)
        from .__main__ import EDITOR_NAMES, EDITORS, editor_available
        group = QActionGroup(em)
        for kind in EDITORS:
            a = em.addAction(EDITOR_NAMES[kind])
            a.setCheckable(True)
            a.setData(kind)
            if not editor_available(kind):
                a.setEnabled(False)
                a.setToolTip("Not installed")
            a.triggered.connect(lambda _c=False, k=kind: self.choose_editor(k))
            group.addAction(a)
        self.editor_actions = group
        m.addAction("Reset the window layout", self._reset_layout)
        for menu in mb.findChildren(type(m)):
            menu.setToolTipsVisible(True)

    def _fill_keypad_menu(self):
        m = self.keypad_menu
        m.clear()
        for a in self.keypad.toggle_actions():
            m.addAction(a)
        a = self.patternpad.toggleViewAction()
        a.setText("Keypad: Patterns")
        m.addAction(a)
        m.addSeparator()
        m.addAction("Customize keypad…", self.keypad.customize)
        m.addAction("Restore the default keypad", self.keypad.reset)

    # The edit bar above the score: undo…paste, then what changes the item
    # at the cursor. Context-sensitive like the keypad (same commands).
    SCOREBAR = ["edit.copy", "edit.cut", "edit.paste", "edit.undo", "edit.redo", None, "step.up", "step.down", "octave.up", "octave.down", None,
                "prev", "next", None, "respell", None, "dir.up", "dir.down", "dir.auto"]

    def _build_scorebar(self):
        self._scorebar_actions = []
        for a in self.midi.scorebar_actions():
            if a is None:
                self.playbar.addSeparator()
            else:
                self.playbar.addAction(a)
        for w in self.playbar.findChildren(QWidget):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scorebar.addAction(self.act_select)
        self.scorebar.addAction(self.act_enter)
        self.scorebar.addSeparator()
        for cid in self.SCOREBAR:
            if cid is None:
                self.scorebar.addSeparator()
                continue
            cmd = self.keypad.commands[cid]
            a = QAction(self.keypad.icon(cmd, 22), cmd.name, self)
            a.setToolTip(cmd.name + (f"\n:Lily {cmd.lily}" if cmd.lily else ""))
            a.setCheckable(cmd.checked is not None)
            a.triggered.connect(lambda _c=False, cmd=cmd: self.keypad.run(cmd))
            self.scorebar.addAction(a)
            self._scorebar_actions.append((cmd, a))
        for w in self.scorebar.findChildren(QWidget):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._update_scorebar(None)

    def _refresh_scorebar(self):
        for cmd, a in self._scorebar_actions:
            a.setIcon(self.keypad.icon(cmd, 22))

    def _update_scorebar(self, ctx):
        for cmd, a in self._scorebar_actions:
            on = _applies(cmd, ctx) if ctx is not None else cmd.when == "any"
            a.setEnabled(on)
            if cmd.checked is not None:
                a.setChecked(bool(on and ctx is not None and ctx.selection < 2 and cmd.checked(ctx)))

    def _watch_docks(self):
        for d in self.findChildren(QDockWidget):
            if d.property("lilydesk_watched"):
                continue
            d.setProperty("lilydesk_watched", True)
            d.topLevelChanged.connect(self._layout_changed)
            d.dockLocationChanged.connect(self._layout_changed)
            d.visibilityChanged.connect(self._layout_changed)
            d.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Move, QEvent.Type.Resize) and isinstance(obj, QDockWidget) \
                and obj.isFloating():
            self._layout_changed()
        return super().eventFilter(obj, ev)

    def moveEvent(self, ev):
        super().moveEvent(ev)
        self._layout_changed()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._layout_changed()

    def _layout_changed(self, *_):
        if getattr(self, "_layout_ready", False):
            self._layout_timer.start()

    def _restore_layout(self):
        st = QSettings()
        self._default_state = self.saveState()
        geom = st.value("window/geometry")
        if geom is not None:
            self.restoreGeometry(geom)
        state = st.value("window/state")
        if state is not None:
            self.restoreState(state)

    def _reset_layout(self):
        self.restoreState(self._default_state)
        QSettings().remove("window/state")

    def _save_layout(self):
        st = QSettings()
        st.setValue("window/geometry", self.saveGeometry())
        st.setValue("window/state", self.saveState())

    def _initial(self):
        w = self.split.width()
        self.split.setSizes([w // 2, w - w // 2])
        self.backend.focus()
        if self.backend.text().strip():
            self.render_now()
        # From now on, layout changes are the user's: save them.
        QTimer.singleShot(1500, lambda: setattr(self, "_layout_ready", True))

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

    # -- new files and templates -------------------------------------------------
    def _start_dir(self) -> str:
        p = self.backend.path()
        return os.path.dirname(p) if p else os.path.expanduser("~")

    def new_score(self):
        dlg = NewScoreDialog(self._start_dir(), lilypond_version(self.render.lilypond), self)
        if dlg.exec() and dlg.path:
            self.backend.open_file(dlg.path)
            self.backend.focus()

    def open_dialog(self):
        path, _f = QFileDialog.getOpenFileName(self, "Open", self._start_dir(),
                                               "LilyPond (*.ly *.ily *.lyi);;All files (*)")
        if path:
            self.backend.open_file(path)
            self.backend.focus()

    def save_template(self):
        text = self.backend.text()
        if not text.strip():
            self.status.setText("Nothing to save as a template")
            return
        base = os.path.splitext(os.path.basename(self.backend.path() or "template"))[0]
        name, ok = QInputDialog.getText(self, "Save as a template",
                                        "Name (it appears in File ▸ New score):", text=base)
        name = re.sub(r"[^\w\- ()]+", "", name or "").strip()
        if not ok or not name:
            return
        path = os.path.join(templates_dir(), name + ".ly")
        if os.path.exists(path) and QMessageBox.question(
                self, "Save as a template", f"Replace your template “{name}”?") \
                != QMessageBox.StandardButton.Yes:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.status.setText(f"Saved the template “{name}” (as it is now: clear the music first "
                            "for a blank one)")

    # -- patterns ------------------------------------------------------------------
    def _update_patterns(self):
        text = self.backend.text()
        try:
            pats, has = self.ops.patterns(text)
        except Exception as e:  # never let it break engraving
            self._flash(f"patterns: {e}")
            return
        self.patternpad.set_patterns(pats, pt.time_signature(text), has)

    def new_pattern(self):
        text = self.backend.text()
        m = self.mirror
        rhythm, has_sel = "", False
        if m is not None:
            try:
                off = m.offset(*self.backend.cursor())
                targets = self.ops._targets(text, off, m)
                has_sel = bool(self.backend.selection())
                rhythm = pt.rhythm_of(text, targets)
            except Exception:
                pass
        pats, _has = self.ops.patterns(text)
        dlg = NewPatternDialog(self.ops.suggest_pattern_name(text), rhythm, has_sel, self)
        if dlg.exec():
            cmd = dlg.command()
            if not cmd:
                QMessageBox.warning(self, "New pattern", "A pattern needs a name (letters only) and a rhythm.")
                return
            try:
                self.ops.run(cmd)
            except EditError as e:       # said in a box: the status bar is easy to miss
                QMessageBox.warning(self, "New pattern", f"No pattern made: {e}")

    def edit_pattern(self, name: str):
        p = next((p for p in self.ops.patterns()[0] if p.name == name), None)
        if p is None:
            return
        rhythm = p.music.strip()
        if rhythm.startswith("{") and rhythm.endswith("}"):
            rhythm = rhythm[1:-1].strip()
        dlg = NewPatternDialog(name, rhythm, False, self, edit=True)
        if dlg.exec():
            new_name, music = dlg.values()
            if new_name and music:
                self.run_op(f"editpattern {name} {new_name} {music}")

    def remove_pattern(self, name: str):
        uses = len(pt._uses(self.backend.text(), name))
        msg = f"Remove the pattern \\{name}?"
        if uses:
            msg += (f"\n\nIt is used {uses} time{'s' if uses != 1 else ''}: those notes will be "
                    "written out in its rhythm, so the music stays the same.")
        if QMessageBox.question(self, "Remove pattern", msg) == QMessageBox.StandardButton.Yes:
            self.run_op(f"removepattern {name}")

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
        a = getattr(self, "_preview_actions", {}).get(args[0])
        if a is not None:
            a.setChecked(True)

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
        name, _, rest = line.partition(" ")
        if name in self.midi.commands:       # not an edit: no undo step, no engraving
            self.midi.commands[name](rest.split())
            return
        if name == "enternotes":
            self._cmd_enternotes(rest.split())
            return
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
            ctx = self.ops.context()
            self.keypad.update_context(ctx)
            self._update_scorebar(ctx)
            self.context_label.setText(self._describe(ctx))
        except Exception as e:  # never let the bar break editing
            self._flash(f"context: {e}")

    @staticmethod
    def _describe(ctx) -> str:
        if ctx.selection >= 2:
            return f"{ctx.selection} selected"
        if ctx.kind == "mark" and ctx.mark is not None:
            mk = ctx.mark
            names = {"text": "text", "dynamic": "dynamic", "articulation": "articulation",
                     "hairpin": "hairpin", "tempo": "tempo", "rehearsal": "rehearsal mark",
                     "fingering": "fingering", "slur": "slur", "phrasing": "phrasing slur",
                     "tie": "tie", "spanner": "spanner", "ottava": "ottava"}
            where = {"^": " (above)", "_": " (below)"}.get(mk.direction, "")
            value = f" “{mk.value}”" if mk.value and mk.kind in ("text", "tempo") else \
                (f" {mk.value}" if mk.value else "")
            return f"{names.get(mk.kind, mk.kind).capitalize()}{value}{where}"
        return {"note": "Note", "chord": "Chord", "rest": "Rest"}.get(ctx.kind, "") + \
            (f" {ctx.duration}" if ctx.duration and ctx.kind != "none" else "")

    def _on_rendered(self, res: RenderResult):
        buf = self._rendering_buf
        if buf == self.buf:
            self._update_patterns()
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
                self.midi.refresh()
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
            on = link.grobs_at(m, line, col)
            pane.show_cursor(on, scroll=scroll)
            caret = link.caret(m, line, col)
            if caret is None and pane.smap is not None:
                caret = self._empty_part_caret(pane.smap, m.text, m.offset(line, col))
            pane.show_caret(caret, scroll=scroll and not on)
            pane.show_selection(link.grobs_in(m, *sel) if sel else [])

    def _empty_part_caret(self, smap, text, off):
        """The score cursor in a part with no notes yet: at the start of the
        staff that shows it."""
        name = staves_mod.part_at(text, off)
        if name is None:
            return None
        order = staff_order(smap)
        for i, parts in enumerate(staves_mod.staff_parts(text)):
            if name in parts and i < len(order):
                start = staff_start(smap, order[i])
                return (start, True) if start else None
        return None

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

    def _on_staff_clicked(self, st, x, y, pane):
        """A click on a staff, not on a note: the cursor goes after the note
        or rest before that place in the staff (so a note typed next goes
        there); in a staff with no music yet, to the end of its part."""
        smap = pane.smap
        if smap is None:
            return
        items = [g for g in smap.grobs if g.staff == st.staff and g.type in ITEM_TYPES
                 and g.line is not None and g.moment is not None]
        sx0, sy0, sx1, sy1 = smap.page_rect(st)
        room = 6 * half_space(smap, st)

        def on_this_system(g):
            x0, y0, x1, y1 = smap.page_rect(g)
            return (g.book, g.page) == (st.book, st.page) and sy0 - room <= (y0 + y1) / 2 <= sy1 + room \
                and sx0 <= x0 <= sx1

        here = [g for g in items if on_this_system(g)]
        left = [g for g in here if smap.page_rect(g)[0] <= x]
        target = None
        if left:
            target = max(left, key=lambda g: smap.page_rect(g)[0])
        elif here:       # before this line's first note: after the one before it
            first = min(here, key=lambda g: g.moment)
            earlier = [g for g in items if g.moment < first.moment]
            if not earlier:      # before the part's first note: in front of it
                if self._goto_before(first, pane) and self.act_enter.isChecked():
                    self._enter_at(st, x, y, pane)
                return
            target = max(earlier, key=lambda g: g.moment)
        elif items:      # a line with nothing in this staff: after its music so far
            before = [g for g in items if (g.book, g.page, smap.page_rect(g)[1]) < (st.book, st.page, sy0)]
            target = max(before or items, key=lambda g: g.moment)
        if target is not None:
            if self.act_enter.isChecked():
                if self._goto_grob(target, pane):
                    self._enter_at(st, x, y, pane)
                return
            self._on_grob_clicked(target, None, pane)
            return
        if self._goto_empty_staff(st, y, pane) and self.act_enter.isChecked():
            self._enter_at(st, x, y, pane)

    def _goto_before(self, grob, pane) -> bool:
        """The cursor just before a note (the first of its part), so a note
        entered next goes in front of it."""
        link, m = self._link_for(pane), self.mirror
        if not link or not m:
            return False
        pos = link.text_position(grob, m)
        if pos is None:
            return False
        text = m.text
        self.backend.set_cursor(*m.position(before_item(text, m.offset(*pos))))
        self.status.setText("Before the first note: a note entered goes in front of it")
        self.ctx_timer.start()
        if self.act_entry.isChecked():
            pane.setFocus()
        else:
            self.backend.focus()
        return True

    def enter_keys(self, keys: list[int], add: bool = False):
        """Notes played (a MIDI keyboard, the on-screen piano): added to the
        chord at the cursor (add), or in Select mode with the cursor on a
        note (or a selection) replacing it and going on to the next, else
        entered after the cursor."""
        line = " ".join(str(k) for k in keys)
        if add:
            self.run_op("addkeys " + line)
            return
        sel = self.backend.selection()
        if self.act_select.isChecked() and (sel or self.ops.item_at_cursor()):
            if sel:
                self.backend.set_cursor(*sel[0])
            self.run_op("repitch " + line)
        else:
            self.run_op("keys " + line)

    def _on_piano_release(self, key: int):
        rec = self.midi.recorder
        if rec is not None:
            rec.note_off(key)
            self.midi.midi._send(bytes([0x80, key, 0]))

    def _on_piano_key(self, key: int, shift: bool):
        rec = self.midi.recorder
        if rec is not None:                    # held as long as the mouse is down
            rec.note_on(key)
            self.midi.midi._send(bytes([0x90, key, 90]))
            return
        self.midi.offer_fluid()
        self.midi.midi.play_keys([key], ensure=True)
        self.enter_keys([key], add=shift)

    def _enter_at(self, st, x, y, pane):
        """Enter notes: the note on the line or space clicked, after the
        cursor (which the click put after the note before that place)."""
        step, alter, octave, key = pitch_at(pane.smap, st, x, y)
        if not 0 <= key < 128:
            return
        self.run_op(f"keys {key}")
        self.status.setText(f"Entered {pitch_name(step, alter, octave)}"
                            f"{self.ops.entry_duration or ''}  (Select: N or the arrow button)")
        pane.setFocus()

    def _enter_toggled(self, on: bool):
        for pane in (self.score, self.preview):
            pane.enter_notes = on
        self.status.setText("Enter notes: click a line or space of a staff to put a note there"
                            if on else "Select: a click selects a note or puts the cursor there")

    def _cmd_enternotes(self, args):
        """:Lily enternotes [on|off] (no argument: switch)."""
        on = args[0] == "on" if args and args[0] in ("on", "off") else not self.act_enter.isChecked()
        (self.act_enter if on else self.act_select).setChecked(True)

    def _goto_empty_staff(self, st, y, pane) -> bool:
        """The end of the part that staff shows (the staves of the \\score
        in order; on a staff with two voices, the upper one for a click
        above the middle line)."""
        smap, text = pane.smap, self.backend.text()
        order = staff_order(smap)
        staves = staves_mod.staff_parts(text)
        try:
            parts = staves[order.index(st.staff)]
        except (ValueError, IndexError):
            parts = []
        if not parts:
            self.status.setText("Can't tell which part that staff is: put the cursor in it in the editor")
            return False
        _x0, sy0, _x1, sy1 = smap.page_rect(st)
        name = parts[0] if y <= (sy0 + sy1) / 2 or len(parts) == 1 else parts[-1]
        off = staves_mod.end_of(text, name)
        if off is None:
            return False
        self.backend.set_cursor(*DocumentMirror(text).position(off))
        self.status.setText(f"In \\{name}: type a note (a–g) to start it")
        self.ctx_timer.start()
        if self.act_entry.isChecked():
            pane.setFocus()
        else:
            self.backend.focus()
        return True

    def switch_focus(self):
        """Ctrl+Tab: from the editor to the score, and back."""
        if self.score.hasFocus() or self.preview.hasFocus():
            self.backend.focus()
        else:
            self.score.setFocus()

    def _on_range_selected(self, grobs, pane, anchor=None):
        """A box dragged on the score: select that music in the editor (one
        voice: the one nearest where the drag began)."""
        link, m = self._link_for(pane), self.mirror
        if not link or not m:
            return
        r = link.range_for(grobs, m, anchor)
        if r is None:
            return
        lo, hi = r
        self.backend.set_selection(m.position(lo), m.position(max(lo, hi - 1)))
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

    def choose_editor(self, kind: str):
        """The text editor lilydesk starts with (kept), and a restart into it."""
        from .__main__ import EDITOR_NAMES
        QSettings().setValue("editor", kind)
        if kind == getattr(self, "editor_kind", None):
            return
        name = EDITOR_NAMES[kind]
        ask = QMessageBox.question(self, "Editor", f"lilydesk will start with {name} from now on.\n\n"
                                   "Restart now? (You're asked about unsaved changes first.)")
        if ask != QMessageBox.StandardButton.Yes:
            self.status.setText(f"{name} from the next start")
            return
        path = self.backend.path()
        self.restart_args = ["--editor", kind] + ([path] if path else [])
        # Vim asks about unsaved files and closes the window itself once it
        # has quit; if that is cancelled, a later quit isn't a restart.
        self._restart_until = time.monotonic() + 120
        self.close()

    def mark_editor(self):
        for a in self.editor_actions.actions():
            a.setChecked(a.data() == getattr(self, "editor_kind", None))

    def closeEvent(self, ev):
        # The editor decides (Vim: :confirm qa, and the window closes when Vim
        # exits; the Qt editor: asks to save).
        if not getattr(self, "_editor_gone", False) and not self.backend.request_close():
            ev.ignore()
            return
        if getattr(self, "restart_args", None) is not None and \
                time.monotonic() > getattr(self, "_restart_until", 0):
            self.restart_args = None
        self._save_layout()
        self.midi.close()
        self.render.cancel()
        self.preview_render.cancel()
        super().closeEvent(ev)

"""A Frescobaldi-style editor: QPlainTextEdit with python-ly highlighting,
\\command completion and auto-indent, behind the same EditorBackend as the
embedded Neovim. Unlike Vim, it owns the usual shortcuts (Ctrl+S, Ctrl+Z…),
and :Lily commands are reached with Ctrl+K."""
from __future__ import annotations

import os
import shlex
from typing import Callable

import ly.lex
import ly.lex.lilypond as L
import ly.lex.scheme as Sc
import ly.words
from PyQt6.QtCore import QObject, QStringListModel, Qt, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QFont, QFontDatabase, QKeySequence,
                         QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextFormat)
from PyQt6.QtWidgets import (QCompleter, QFileDialog, QInputDialog, QMessageBox,
                             QPlainTextEdit, QTextEdit)

from ..document import DocumentMirror
from .backend import Diagnostic, EditorBackend, Hunk

INDENT = "  "


def _fmt(color: str, bold=False, italic=False) -> QTextCharFormat:
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Weight.Bold)
    if italic:
        f.setFontItalic(True)
    return f


# Close to Frescobaldi's default (light) colours.
STYLES = {
    "keyword": _fmt("#000080", bold=True),
    "command": _fmt("#0000c0"),
    "duration": _fmt("#008080"),
    "articulation": _fmt("#c000c0"),
    "dynamic": _fmt("#c000c0", bold=True),
    "string": _fmt("#c00000"),
    "comment": _fmt("#808080", italic=True),
    "scheme": _fmt("#a05000"),
    "markup": _fmt("#008000"),
    "lyric": _fmt("#006000"),
    "delimiter": _fmt("#000000", bold=True),
    "variable": _fmt("#0000ff"),
}


def token_style(t) -> str | None:
    if isinstance(t, (L.Comment, ly.lex.Comment)):
        return "comment"
    if isinstance(t, ly.lex.String):
        return "string"
    if isinstance(t, Sc.Scheme) or isinstance(t, L.SchemeStart):
        return "scheme"
    if isinstance(t, L.Markup):
        return "markup"
    if isinstance(t, L.Dynamic):
        return "dynamic"
    if isinstance(t, (L.Articulation, L.Direction)):
        return "articulation"
    if isinstance(t, L.Duration):
        return "duration"
    if isinstance(t, L.Keyword):
        return "keyword"
    if isinstance(t, (L.UserCommand, L.Variable, L.Name)):
        return "variable"
    if isinstance(t, L.Command):
        return "command"
    if isinstance(t, (L.LyricText, L.Lyric)):
        return "lyric"
    if isinstance(t, L.Delimiter):
        return "delimiter"
    return None


class LilyHighlighter(QSyntaxHighlighter):
    """python-ly's lexer, line by line; each block's end state is kept (as a
    small integer id) so a change re-highlights the following blocks only as
    far as their starting state actually changes."""

    def __init__(self, document):
        super().__init__(document)
        self._ids: dict[tuple, int] = {}
        self._states: list[tuple] = []

    def highlightBlock(self, text: str) -> None:
        prev = self.previousBlockState()
        if 0 <= prev < len(self._states):
            state = ly.lex.State.thaw(self._states[prev])
        else:
            state = ly.lex.state("lilypond")
        try:
            for t in state.tokens(text):
                style = token_style(t)
                if style:
                    self.setFormat(t.pos, len(t), STYLES[style])
        except Exception:   # a lexer hiccup must never break typing
            pass
        frozen = state.freeze()
        sid = self._ids.get(frozen)
        if sid is None:
            sid = self._ids[frozen] = len(self._states)
            self._states.append(frozen)
        self.setCurrentBlockState(sid)


def _completion_words() -> list[str]:
    words = set()
    for name in ("lilypond_keywords", "lilypond_music_commands", "markupcommands",
                 "markuplistcommands", "articulations", "ornaments", "fermatas",
                 "instrument_scripts", "repeat_scripts", "ancient_scripts"):
        words.update(getattr(ly.words, name, ()))
    words.update(("version", "header", "paper", "layout", "midi", "score", "book",
                  "new", "context", "with", "relative", "fixed", "transpose", "clef",
                  "key", "time", "tempo", "bar", "partial", "repeat", "alternative",
                  "tuplet", "grace", "addlyrics", "lyricsto", "markup", "major", "minor"))
    return sorted("\\" + w for w in words if w and w.replace("-", "").isalnum())


class LilyTextEdit(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(11)
        self.setFont(font)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 2)
        self.highlighter = LilyHighlighter(self.document())
        # The model needs a parent, or Python frees it under the completer.
        self.completer = QCompleter(QStringListModel(_completion_words(), self), self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseSensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.activated.connect(self._insert_completion)

    # -- completion ----------------------------------------------------------
    def _word_before(self) -> str:
        c = self.textCursor()
        line = c.block().text()[:c.positionInBlock()]
        i = len(line)
        while i > 0 and (line[i - 1].isalnum() or line[i - 1] == "-"):
            i -= 1
        return line[i - 1:] if i > 0 and line[i - 1] == "\\" else ""

    def _insert_completion(self, word: str) -> None:
        prefix = self._word_before()
        c = self.textCursor()
        c.insertText(word[len(prefix):])
        self.setTextCursor(c)

    def _update_completer(self) -> None:
        prefix = self._word_before()
        if len(prefix) < 3:
            self.completer.popup().hide()
            return
        self.completer.setCompletionPrefix(prefix)
        if self.completer.completionCount() == 0 or \
                (self.completer.completionCount() == 1 and self.completer.currentCompletion() == prefix):
            self.completer.popup().hide()
            return
        r = self.cursorRect()
        r.setWidth(self.completer.popup().sizeHintForColumn(0) + 30)
        self.completer.complete(r)

    # -- keys: auto-indent, completion ----------------------------------------
    def keyPressEvent(self, ev):
        popup = self.completer.popup()
        if popup.isVisible() and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab,
                                              Qt.Key.Key_Escape, Qt.Key.Key_Up, Qt.Key.Key_Down):
            ev.ignore()   # the popup handles these
            return
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not ev.modifiers():
            self._newline()
            return
        if ev.key() == Qt.Key.Key_Tab and not ev.modifiers():
            self.textCursor().insertText(INDENT)
            return
        super().keyPressEvent(ev)
        if ev.text() in ("}", ">"):
            self._dedent_closing()
        if ev.text():
            self._update_completer()

    def _newline(self) -> None:
        c = self.textCursor()
        line = c.block().text()
        before = line[:c.positionInBlock()]
        indent = line[:len(line) - len(line.lstrip())]
        code = before.split("%")[0].rstrip()
        if code.endswith(("{", "<<")):
            indent += INDENT
        c.beginEditBlock()
        c.insertText("\n" + indent)
        c.endEditBlock()
        self.setTextCursor(c)

    def _dedent_closing(self) -> None:
        """A '}' or '>>' typed on an otherwise empty line moves left a level."""
        c = self.textCursor()
        line = c.block().text()
        stripped = line.strip()
        if stripped not in ("}", ">>") or not line.startswith(INDENT):
            return
        c.beginEditBlock()
        c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, len(INDENT))
        c.removeSelectedText()
        c.endEditBlock()


class _Signals(QObject):
    buffer_changed = pyqtSignal(int)
    exited = pyqtSignal(int)


class QtTextBackend(EditorBackend):
    """Positions are characters, as in DocumentMirror; Qt counts UTF-16 code
    units, which only differ for characters outside the BMP (rare in .ly)."""

    def __init__(self, path: str | None = None) -> None:
        super().__init__()
        self.signals = _Signals()
        self.edit = LilyTextEdit()
        self.mirror = DocumentMirror("")
        self.buf = 1
        self._path = ""
        self._tick = 0
        self._ns: dict[str, list] = {}
        self._commands: dict[str, Callable[[list[str]], object]] = {}
        doc = self.edit.document()
        doc.contentsChanged.connect(self._changed)
        self.edit.cursorPositionChanged.connect(self._cursor_changed)
        self.edit.selectionChanged.connect(self._cursor_changed)
        self.actions = self._make_actions()
        if path:
            self.load(path)

    # -- files -----------------------------------------------------------------
    def load(self, path: str) -> None:
        text = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self._path = os.path.abspath(path)
        self._set_whole_text(text)
        self.buf += 1
        self.signals.buffer_changed.emit(self.buf)

    def _set_whole_text(self, text: str) -> None:
        self.edit.setPlainText(text)          # also resets undo
        self.edit.document().setModified(False)
        self.mirror = DocumentMirror(text)
        self._tick += 1
        self.mirror.tick = self._tick
        self._update_title()

    def path(self) -> str:
        return self._path

    def save(self, path: str | None = None) -> bool:
        path = path or self._path
        if not path:
            return self.save_as()
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.text())
        self._path = os.path.abspath(path)
        self.edit.document().setModified(False)
        self._update_title()
        for f in self.on_saved:
            f(self._path)
        return True

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self.edit, "Save as", self._path or "untitled.ly",
                                              "LilyPond (*.ly *.ily *.lyi);;All files (*)")
        return self.save(path) if path else False

    def open_dialog(self) -> None:
        if not self.maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(self.edit, "Open", os.path.dirname(self._path),
                                              "LilyPond (*.ly *.ily *.lyi);;All files (*)")
        if path:
            self.load(path)

    def new(self) -> None:
        if self.maybe_save():
            self._path = ""
            self._set_whole_text('\\version "2.24.0"\n\n')
            self.buf += 1
            self.signals.buffer_changed.emit(self.buf)

    def maybe_save(self) -> bool:
        if not self.edit.document().isModified():
            return True
        r = QMessageBox.question(self.edit, "Unsaved changes",
                                 f"Save changes to {os.path.basename(self._path) or 'untitled'}?",
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                 QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        return r == QMessageBox.StandardButton.Discard

    def request_close(self) -> bool:
        return self.maybe_save()

    def _update_title(self) -> None:
        w = self.edit.window()
        if w is not None:
            name = os.path.basename(self._path) if self._path else "untitled"
            w.setWindowTitle(f"{name}{' *' if self.edit.document().isModified() else ''} — lilydesk")

    def _make_actions(self) -> list[QAction]:
        def act(text, shortcut, slot):
            a = QAction(text, self.edit)
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            a.triggered.connect(slot)
            return a
        return [act("&New", "Ctrl+N", self.new),
                act("&Open…", "Ctrl+O", self.open_dialog),
                act("&Save", "Ctrl+S", self.save),
                act("Save &as…", "Ctrl+Shift+S", self.save_as),
                act("&Command…", "Ctrl+K", self.command_prompt)]

    # -- sync ------------------------------------------------------------------
    def _changed(self) -> None:
        new_lines = self.edit.toPlainText().split("\n")
        old_lines = self.mirror.lines
        if new_lines == old_lines:
            return
        p = 0
        n = min(len(old_lines), len(new_lines))
        while p < n and old_lines[p] == new_lines[p]:
            p += 1
        s = 0
        while s < n - p and old_lines[-1 - s] == new_lines[-1 - s]:
            s += 1
        self._tick += 1
        first, last, lines = p, len(old_lines) - s, new_lines[p:len(new_lines) - s]
        self.mirror.on_lines(first, last, lines, self._tick)
        self._emit_lines(first, last, lines, self._tick)
        self._update_title()

    def _cursor_changed(self) -> None:
        c = self.edit.textCursor()
        self._emit_cursor(c.blockNumber(), c.positionInBlock())

    # -- EditorBackend -------------------------------------------------------------
    def text(self) -> str:
        return self.edit.toPlainText()

    def apply_edits(self, hunks: list[Hunk], undo_label: str = "") -> None:
        if not hunks:
            return
        c = QTextCursor(self.edit.document())
        c.beginEditBlock()
        for h in sorted(hunks, key=lambda h: h.start, reverse=True):
            c.setPosition(h.start)
            c.setPosition(h.end, QTextCursor.MoveMode.KeepAnchor)
            c.insertText(h.text)
        c.endEditBlock()

    def _pos(self, line: int, col: int) -> int:
        block = self.edit.document().findBlockByNumber(max(0, line))
        if not block.isValid():
            return self.edit.document().characterCount() - 1
        return block.position() + min(col, block.length() - 1)

    def open_file(self, path: str) -> None:
        if self.maybe_save():
            self.load(path)

    def undo(self) -> None:
        self.edit.undo()

    def redo(self) -> None:
        self.edit.redo()

    def cursor(self):
        c = self.edit.textCursor()
        return c.blockNumber(), c.positionInBlock()

    def set_cursor(self, line: int, col: int) -> None:
        c = self.edit.textCursor()
        c.setPosition(self._pos(line, col))
        self.edit.setTextCursor(c)
        self.edit.ensureCursorVisible()

    def selection(self):
        c = self.edit.textCursor()
        if not c.hasSelection():
            return None
        doc = self.edit.document()

        def lc(pos):
            b = doc.findBlock(pos)
            return b.blockNumber(), pos - b.position()
        # Inclusive end, as Vim's visual selection.
        return lc(c.selectionStart()), lc(max(c.selectionStart(), c.selectionEnd() - 1))

    def set_selection(self, a, b) -> None:
        c = self.edit.textCursor()
        c.setPosition(self._pos(*a))
        c.setPosition(self._pos(*b) + 1, QTextCursor.MoveMode.KeepAnchor)
        self.edit.setTextCursor(c)

    def _refresh_extra(self) -> None:
        self.edit.setExtraSelections([s for sels in self._ns.values() for s in sels])

    def highlight(self, ns, ranges, style) -> None:
        sels = []
        for a, b in ranges:
            s = QTextEdit.ExtraSelection()
            s.cursor = QTextCursor(self.edit.document())
            s.cursor.setPosition(self._pos(*a))
            s.cursor.setPosition(self._pos(*b), QTextCursor.MoveMode.KeepAnchor)
            s.format.setBackground(QColor("#ffd8a0" if style == "LilydeskScore" else "#c8f0c8"))
            sels.append(s)
        self._ns[ns] = sels
        self._refresh_extra()

    def clear(self, ns) -> None:
        self._ns.pop(ns, None)
        self._refresh_extra()

    def show_diagnostics(self, diagnostics: list[Diagnostic]) -> None:
        sels = []
        for d in diagnostics:
            s = QTextEdit.ExtraSelection()
            s.cursor = QTextCursor(self.edit.document())
            start = self._pos(d.line, d.col)
            s.cursor.setPosition(start)
            s.cursor.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
            if not s.cursor.hasSelection():
                s.cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor)
            s.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            s.format.setUnderlineColor(QColor("red" if d.severity == "error" else "#d08000"))
            s.format.setToolTip(d.message)
            sels.append(s)
            # The whole line, faintly, so an error is easy to spot.
            line = QTextEdit.ExtraSelection()
            line.cursor = QTextCursor(self.edit.document().findBlockByNumber(d.line))
            line.format.setBackground(QColor("#fff0f0" if d.severity == "error" else "#fff8e8"))
            line.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sels.insert(0, line)
        self._ns["diagnostics"] = sels
        self._refresh_extra()

    def register_command(self, name, callback) -> None:
        self._commands[name] = callback

    def run_command(self, line: str):
        name, *args = shlex.split(line)
        if name not in self._commands:
            raise ValueError(f"unknown command '{name}'")
        return self._commands[name](args)

    def command_prompt(self) -> None:
        """Ctrl+K: type a :Lily command (with completion of its name)."""
        dlg = QInputDialog(self.edit)
        dlg.setWindowTitle("Lily command")
        dlg.setLabelText("Command (e.g. step 1, dur 8, mark staccato, key d major):")
        dlg.setComboBoxEditable(True)
        dlg.setComboBoxItems(sorted(self._commands))
        dlg.setTextValue("")
        if dlg.exec():
            try:
                self.run_command(dlg.textValue())
            except Exception as e:
                QMessageBox.warning(self.edit, "Lily command", str(e))
        self.edit.setFocus()

    def widget(self):
        return self.edit

    def focus(self) -> None:
        self.edit.setFocus()

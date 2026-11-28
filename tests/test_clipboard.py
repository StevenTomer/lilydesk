"""Undo/redo, select all, cut/copy/paste from the score (Ctrl+Z/Y/A/X/C/V)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from lilydesk.edit.ops import EditOps  # noqa: E402
from lilydesk.editor.fake import FakeBackend  # noqa: E402
from lilydesk.score.scorepane import entry_command  # noqa: E402
from tests.test_ops import at  # noqa: E402

app = QApplication.instance() or QApplication([])
SRC = "Sop = \\relative c'' { a2 a4 g a bes a2 }\nAlto = \\relative c' { f2 f4 g }\n"


class ClipboardTest(unittest.TestCase):
    def make(self, needle):
        be = FakeBackend(SRC)
        be.set_cursor(*at(SRC, needle))
        ops = EditOps(be)
        ops.register()
        board = {}
        ops.clipboard_set = lambda s: board.__setitem__("t", s)
        ops.clipboard_get = lambda: board.get("t", "")
        return be, ops, board

    def test_copy_paste_undo_redo(self):
        be, ops, board = self.make("a4")
        ops.run("copy")
        self.assertEqual(board["t"], "a4")
        ops.run("paste")
        self.assertIn("a2 a4 a4 g4 a", be.text())
        ops.run("undo")
        self.assertEqual(be.text(), SRC)
        ops.run("redo")
        self.assertIn("a2 a4 a4 g4 a", be.text())

    def test_cut(self):
        be, ops, board = self.make("bes")
        ops.run("cut")
        self.assertEqual(board["t"], "bes4")   # its duration written out
        self.assertIn("{ a2 a4 g a a2 }", be.text())

    def test_paste_text_from_elsewhere(self):
        be, ops, board = self.make("f4")
        board["t"] = "c'8 d"
        ops.run("paste")
        self.assertIn("f2 f4 c'8 d g", be.text())

    def test_select_all_is_the_passage(self):
        be, ops, _ = self.make("g a")
        ops.run("selectall")
        (l0, c0), (l1, c1) = be.selection()
        line = SRC.split("\n")[0]
        self.assertEqual((l0, l1), (0, 0))
        self.assertEqual(line[c0:c1 + 1], "a2 a4 g a bes a2")

    def test_score_keys(self):
        def key(k, mods=Qt.KeyboardModifier.ControlModifier):
            return entry_command(QKeyEvent(QKeyEvent.Type.KeyPress, k, mods))
        K = Qt.Key
        self.assertEqual([key(k) for k in (K.Key_Z, K.Key_Y, K.Key_A, K.Key_C, K.Key_X, K.Key_V)],
                         ["undo", "redo", "selectall", "copy", "cut", "paste"])
        self.assertEqual(key(K.Key_Z, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier), "redo")
        self.assertEqual(key(K.Key_A, Qt.KeyboardModifier.NoModifier), "note a")


if __name__ == "__main__":
    unittest.main()

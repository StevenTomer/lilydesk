"""The Frescobaldi-style Qt editor backend: same contract as NvimBackend."""
import os
import random
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from lilydesk.document import DocumentMirror  # noqa: E402
from lilydesk.edit.ops import EditOps  # noqa: E402
from lilydesk.editor.qttext import QtTextBackend, token_style  # noqa: E402

app = QApplication.instance() or QApplication([])
SRC = "\\relative c' {\n  c4 d e f\n  g1\n}\n"


class QtTextBackendTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.ly")
        with open(self.path, "w") as f:
            f.write(SRC)
        self.be = QtTextBackend(self.path)
        self.be.edit.show()

    def test_loaded_and_mirror_follows_typing(self):
        self.assertEqual(self.be.text(), SRC)
        self.be.set_cursor(1, 4)
        QTest.keyClicks(self.be.edit, "8 cis")
        self.assertIn("c48 cis d", self.be.text())
        self.assertEqual(self.be.mirror.text, self.be.text())

    def test_mirror_fuzz(self):
        rnd = random.Random(3)
        for _ in range(200):
            t = self.be.text()
            a = rnd.randint(0, len(t))
            b = rnd.randint(a, min(len(t), a + 5))
            ins = "".join(rnd.choice("ab \n{}") for _ in range(rnd.randint(0, 4)))
            self.be.apply_edits(DocumentMirror.hunks(t, t[:a] + ins + t[b:]))
            self.assertEqual(self.be.mirror.text, self.be.text())

    def test_apply_edits_one_undo_step(self):
        before = self.be.text()
        after = before.replace("c4 d e f", "c8 d16 e f4").replace("g1", "g2 a")
        self.be.apply_edits(DocumentMirror.hunks(before, after))
        self.assertEqual(self.be.text(), after)
        self.be.edit.undo()
        self.assertEqual(self.be.text(), before)

    def test_ops_work_with_selection(self):
        ops = EditOps(self.be)
        ops.register()
        self.be.set_selection((1, 2), (1, 7))     # c4 d e
        self.be.run_command("step 1")
        self.assertIn("d4 e f f", self.be.text())

    def test_autoindent_and_dedent(self):
        self.be.set_cursor(0, len("\\relative c' {"))
        QTest.keyClick(self.be.edit, Qt.Key.Key_Return)
        QTest.keyClicks(self.be.edit, "\\clef bass")
        self.assertIn("{\n  \\clef bass\n", self.be.text())
        QTest.keyClick(self.be.edit, Qt.Key.Key_Return)
        QTest.keyClicks(self.be.edit, "}")
        line = self.be.text().split("\n")[2]
        self.assertEqual(line, "}")

    def test_save_emits_saved(self):
        saved = []
        self.be.on_saved.append(saved.append)
        self.be.set_cursor(2, 2)
        QTest.keyClicks(self.be.edit, "r4 ")
        self.assertTrue(self.be.edit.document().isModified())
        self.be.save()
        self.assertEqual(saved, [os.path.abspath(self.path)])
        with open(self.path) as f:
            self.assertIn("r4 g1", f.read())

    def test_highlighting_styles(self):
        import ly.lex
        styles = {str(t): token_style(t) for t in ly.lex.state("lilypond").tokens(
            "{ \\clef \"bass\" c4-. d\\p % hi")}
        self.assertEqual(styles["\\clef"], "command")
        self.assertEqual(styles["4"], "duration")
        self.assertEqual(styles["\\p"], "dynamic")
        self.assertEqual(styles["% hi"], "comment")
        self.assertEqual(styles["bass"], "string")


if __name__ == "__main__":
    unittest.main()

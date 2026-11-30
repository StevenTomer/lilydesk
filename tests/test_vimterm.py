"""VimTermBackend against the real `vim` in a pty (Qt offscreen)."""
import os
import shutil
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from lilydesk.document import DocumentMirror  # noqa: E402
from lilydesk.edit.ops import EditOps  # noqa: E402

app = QApplication.instance() or QApplication([])


def wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def _have_vim():
    from lilydesk.editor.vimterm import find_vim
    v = find_vim()
    return os.path.isfile(v) or shutil.which(v)


@unittest.skipUnless(_have_vim(), "needs vim (and a pty: ConPTY on Windows)")
class VimTermTest(unittest.TestCase):
    def setUp(self):
        from lilydesk.editor.vimterm import VimTermBackend
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.ly")
        with open(self.path, "w") as f:
            f.write("\\relative c' {\n  c4 d e f\n  g1\n}\n")
        vimrc = os.path.join(self.dir, "vimrc")
        with open(vimrc, "w") as f:
            f.write("set nocompatible\nfiletype on\n")
        self.be = VimTermBackend([self.path], vimrc=vimrc, extra_args=["-n"])
        self.be.term.resize(800, 600)
        self.be.term.show()
        self.assertTrue(wait(lambda: self.be.mirror is not None and "g1" in self.be.text()),
                        "Vim did not connect")

    def tearDown(self):
        self.be.stop()

    def keys(self, s):
        self.be.term.pty.write(s.encode())

    def screen_text(self):
        return "\n".join(self.be.term.screen.display)

    def test_screen_shows_the_file(self):
        self.assertTrue(wait(lambda: "c4 d e f" in self.screen_text()))

    def test_typing_updates_mirror(self):
        self.keys("2G0wcwx8\x1b")
        self.assertTrue(wait(lambda: "x8 d e f" in self.be.text()), self.be.text())
        self.assertEqual(self.be.mirror.text.count("\n"), 3)   # Vim keeps the final newline aside

    def test_apply_edits_one_undo(self):
        before = self.be.text()
        after = before.replace("c4 d e f", "c8 d16 e f4").replace("g1", "g2 a")
        self.be.apply_edits(DocumentMirror.hunks(before, after))
        self.assertTrue(wait(lambda: self.be.text() == after), self.be.text())
        self.keys("u")
        self.assertTrue(wait(lambda: self.be.text() == before), self.be.text())

    def test_lily_in_macro_is_synchronous(self):
        ops = EditOps(self.be)
        ops.register()
        self.assertTrue(wait(lambda: False, 0.3) or True)
        # On c4: record "step up, then move to the next note", replay twice.
        self.keys("2G0w")
        wait(lambda: self.be.cursor() == (1, 2))
        self.keys("qq:Lily step 1\rwq2@q")
        # c4→d4, then the macro steps the next two notes: d→e, e→f
        self.assertTrue(wait(lambda: "d4 e f f" in self.be.text()), self.be.text())

    def test_visual_range(self):
        ops = EditOps(self.be)
        ops.register()
        wait(lambda: False, 0.3)
        self.keys("2G0wvee:Lily slur\r")
        self.assertTrue(wait(lambda: "c4( d)" in self.be.text()), self.be.text())

    def test_cursor_events(self):
        seen = []
        self.be.on_cursor.append(lambda l, c: seen.append((l, c)))
        self.keys("3G0w")
        self.assertTrue(wait(lambda: seen and seen[-1] == (2, 2)), seen)


if __name__ == "__main__":
    unittest.main()

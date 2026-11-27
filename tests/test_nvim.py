"""NvimBackend against a real `nvim --embed` (Qt offscreen)."""
import os
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from lilydesk.document import DocumentMirror  # noqa: E402
from lilydesk.editor.nvimbackend import NvimBackend  # noqa: E402

app = QApplication.instance() or QApplication([])


def wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class NvimBackendTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.ly")
        with open(self.path, "w") as f:
            f.write("\\relative c' {\n  c4 d e f\n  g1\n}\n")
        empty = os.path.join(self.dir, "vimrc")
        open(empty, "w").close()
        self.be = NvimBackend([self.path], vimrc=empty)
        self.assertTrue(wait(lambda: self.be.mirror is not None and "g1" in self.be.text()))

    def tearDown(self):
        self.be.stop()

    def nv(self, *a):
        return self.be.client.call(*a)

    def buffer_text(self):
        return "\n".join(self.nv("nvim_buf_get_lines", 0, 0, -1, False))

    def test_mirror_matches_buffer(self):
        self.assertEqual(self.be.text(), self.buffer_text())
        self.nv("nvim_command", "normal! 2Gwcwx8")
        self.assertTrue(wait(lambda: self.be.text() == self.buffer_text()))
        self.assertIn("x8 d", self.be.text())

    def test_apply_edits_is_one_undo_step(self):
        before = self.be.text()
        after = before.replace("c4 d e f", "c8 d16 e f4").replace("g1", "g2 a")
        self.be.apply_edits(DocumentMirror.hunks(before, after))
        self.assertTrue(wait(lambda: self.be.text() == after))
        self.assertEqual(self.buffer_text(), after)
        self.nv("nvim_command", "undo")
        self.assertTrue(wait(lambda: self.be.text() == before))

    def test_lily_command_and_macro(self):
        calls = []
        self.be.register_command("step", lambda args: calls.append(args))
        wait(lambda: False, 0.2)
        self.nv("nvim_command", "Lily step +1")
        self.assertEqual(calls, [["+1"]])
        # Record a macro that runs :Lily, then replay it twice.
        self.nv("nvim_input", "qq:Lily step 2<CR>q")
        wait(lambda: len(calls) == 2)
        self.nv("nvim_input", "2@q")
        self.assertTrue(wait(lambda: len(calls) == 4), calls)
        self.assertEqual(calls[1:], [["2"]] * 3)

    def test_visual_range_reaches_the_op(self):
        seen = []
        self.be.register_command("sel", lambda args: seen.append(self.be.selection()))
        wait(lambda: False, 0.2)
        # Typed as a user would: select, then ':' gives :'<,'>
        self.nv("nvim_input", "2G0wvee:Lily sel<CR>")
        self.assertTrue(wait(lambda: seen), "no call")
        self.assertEqual(seen[0], ((1, 2), (1, 5)))   # c4 d
        self.assertIsNone(self.be._req_sel)

    def test_unknown_op_is_reported_in_vim(self):
        self.nv("nvim_command", "silent! Lily nosuchop")
        err = self.nv("nvim_get_vvar", "errmsg")
        self.assertIn("nosuchop", err)

    def test_cursor_events_use_characters(self):
        seen = []
        self.be.on_cursor.append(lambda l, c: seen.append((l, c)))
        self.nv("nvim_input", "2G0fe")
        self.assertTrue(wait(lambda: seen and seen[-1] == (1, 7)), seen)
        self.be.set_cursor(2, 2)
        self.assertEqual(self.nv("nvim_win_get_cursor", 0), [3, 2])


if __name__ == "__main__":
    unittest.main()

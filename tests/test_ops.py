import unittest

from lilydesk.document import DocumentMirror
from lilydesk.edit.ops import EditError, EditOps
from lilydesk.editor.fake import FakeBackend


def at(text, needle, k=0):
    """(line, col) of the k-th occurrence of needle."""
    off = -1
    for _ in range(k + 1):
        off = text.index(needle, off + 1)
    return DocumentMirror(text).position(off)


class OpsTest(unittest.TestCase):
    def make(self, text, needle, k=0):
        be = FakeBackend(text)
        be.set_cursor(*at(text, needle, k))
        ops = EditOps(be)
        ops.register()
        return be, ops

    def cursor_text(self, be, n=3):
        m = DocumentMirror(be.text())
        off = m.offset(*be.cursor())
        return be.text()[off:off + n]

    def test_step_is_key_aware_and_one_undo(self):
        src = "\\relative { \\key g \\major e'4 d c }"
        be, ops = self.make(src, "e'4")
        ops.run("step 1")
        self.assertIn("fis'4 d", be.text())
        self.assertEqual(len(be.undo_stack), 1)
        be.undo()
        self.assertEqual(be.text(), src)

    def test_insert_note_nearest_octave_with_key(self):
        be, ops = self.make("\\relative { \\key d \\major d'4 }", "d'4")
        ops.run("note f")
        self.assertEqual(be.text(), "\\relative { \\key d \\major d'4 fis }")
        self.assertEqual(self.cursor_text(be), "fis")
        ops.run("note a 8")
        self.assertIn("fis a8", be.text())

    def test_duration_and_dot_keep_following(self):
        be, ops = self.make("{ c'4 d' e' }", "c'4")
        ops.run("dur 8")
        self.assertEqual(be.text(), "{ c'8 d'4 e' }")
        ops.run("dot")
        self.assertEqual(be.text(), "{ c'8. d'4 e' }")

    def test_marks_toggle(self):
        be, ops = self.make("{ c'4 d' }", "d'")
        ops.run("mark staccato")
        self.assertIn("d'-.", be.text())
        self.assertIn("staccato", ops.context().marks)
        ops.run("mark staccato")
        self.assertEqual(be.text(), "{ c'4 d' }")

    def test_selection_applies_to_every_item(self):
        src = "{ c'4 d' e' f' }"
        be, ops = self.make(src, "d'")
        be.set_selection(at(src, "d'"), at(src, "e'"))
        ops.run("step 1")
        self.assertEqual(be.text(), "{ c'4 e' f' f' }")

    def test_slur_over_selection(self):
        src = "{ c'4 d' e' f' }"
        be, ops = self.make(src, "c'")
        be.set_selection(at(src, "c'"), at(src, "e'"))
        ops.run("slur")
        self.assertEqual(be.text(), "{ c'4( d' e') f' }")

    def test_delete_lands_on_previous(self):
        be, ops = self.make("{ c'4 d' e' }", "e'")
        ops.run("delete")
        self.assertEqual(be.text(), "{ c'4 d' }")
        self.assertEqual(self.cursor_text(be, 2), "d'")

    def test_alter_and_respell(self):
        be, ops = self.make("{ c'4 d' }", "c'")
        ops.run("sharp")
        self.assertEqual(be.text(), "{ cis'4 d' }")
        ops.run("respell")
        self.assertEqual(be.text(), "{ des'4 d' }")

    def test_changes(self):
        be, ops = self.make("{ c'4 d' }", "d'")
        ops.run("time 3/4")
        self.assertIn("\\time 3/4 d'", be.text())
        ops.run("clef bass")
        self.assertIn("\\clef bass", be.text())

    def test_navigation(self):
        src = "{ c'4 <e' g'> r8 }"
        be, ops = self.make(src, "c'")
        ops.run("next")
        self.assertEqual(self.cursor_text(be, 1), "<")
        self.assertEqual(ops.context().kind, "chord")
        ops.run("next")
        self.assertEqual(ops.context().kind, "rest")
        ops.run("prev")
        self.assertEqual(self.cursor_text(be, 1), "<")

    def test_chord_brackets_mean_whole_chord(self):
        be, ops = self.make("{ <c' e'>4 g' }", "<")
        ops.run("step 1")
        self.assertEqual(be.text(), "{ <d' f'>4 g' }")
        self.assertEqual(self.cursor_text(be, 1), "<")
        ops.run("dur 2")
        self.assertEqual(be.text(), "{ <d' f'>2 g'4 }")

    def test_error_reported(self):
        msgs = []
        be = FakeBackend("{ }")
        ops = EditOps(be, msgs.append)
        with self.assertRaises(EditError):
            ops.run("step 1")
        self.assertTrue(msgs)


if __name__ == "__main__":
    unittest.main()

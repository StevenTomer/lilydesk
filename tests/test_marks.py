"""Marks (dynamics, text, articulations…) as things of their own."""
import unittest

from lilydesk.edit.marks import mark_at, mark_from, remove, replace_value, set_direction
from lilydesk.edit.ops import EditOps
from lilydesk.editor.fake import FakeBackend
from tests.test_ops import at

SRC = (r'\relative { \tempo "Allegro" 4 = 120 c4\mf d^"rit." e\< f\! g2\fermata '
       r'a4-\markup \italic "dolce" b-. \mark \default c1\ff '
       r'r2 d,8~^\markup {\italic "rit."} d16 f-1 g( a) b }'
       "\n\\lyricmode { la -- la __ }")


def span(m):
    return SRC[m.start:m.end]


class MarkParseTest(unittest.TestCase):
    def check(self, needle, kind, value, text, d=0):
        m = mark_at(SRC, SRC.index(needle) + d)
        self.assertIsNotNone(m, needle)
        self.assertEqual((m.kind, m.value, span(m)), (kind, value, text))

    def test_kinds(self):
        self.check(r"\tempo", "tempo", "Allegro 4 = 120", r'\tempo "Allegro" 4 = 120')
        self.check(r"\mf", "dynamic", "mf", r"\mf")
        self.check(r'"rit."', "text", "rit.", r'^"rit."')
        self.check(r"\<", "hairpin", "<", r"\<")
        self.check("fermata", "articulation", "fermata", r"\fermata")
        self.check("dolce", "text", "dolce", r'-\markup \italic "dolce"')
        self.check("-.", "articulation", "staccato", "-.")
        self.check(r"\default", "rehearsal", "", r"\mark \default")
        self.check(r'^\markup {', "text", "rit.", r'^\markup {\italic "rit."}')
        self.check("-1", "fingering", "1", "-1")
        self.check("( a", "slur", "slur-start", "(")
        self.check("a)", "slur", "slur-end", ")", d=1)
        self.check("~^", "tie", "tie", "~")

    def test_inside_a_markup(self):
        m = mark_at(SRC, SRC.index('italic "rit.'))
        self.assertEqual(span(m), r'^\markup {\italic "rit."}')

    def test_not_marks(self):
        self.assertIsNone(mark_at(SRC, SRC.index("-- la")))
        self.assertIsNone(mark_at(SRC, SRC.index("__ }")))
        self.assertIsNone(mark_at(SRC, SRC.index("c4")))
        self.assertIsNone(mark_from(r'\header { title = \markup "x" }', 19))

    def test_edits(self):
        mf = mark_at(SRC, SRC.index(r"\mf"))
        self.assertIn(r"c4\f d", replace_value(SRC, mf, "f"))
        self.assertIn(r"c4^\mf d", set_direction(SRC, mf, "up"))
        rit = mark_at(SRC, SRC.index('"rit."'))
        self.assertIn(r'd_"rit." e', set_direction(SRC, rit, "down"))
        self.assertIn(r'd^"a tempo" e', replace_value(SRC, rit, "a tempo"))
        stacc = mark_at(SRC, SRC.index("-."))
        self.assertIn("b^. ", set_direction(SRC, stacc, "up"))
        tempo = mark_at(SRC, SRC.index(r"\tempo"))
        self.assertTrue(remove(SRC, tempo)[0].startswith(r"\relative { c4\mf"))


class MarkOpsTest(unittest.TestCase):
    def make(self, text, needle):
        be = FakeBackend(text)
        be.set_cursor(*at(text, needle))
        ops = EditOps(be)
        ops.register()
        return be, ops

    def test_delete_on_a_mark_keeps_the_note(self):
        be, ops = self.make(r"\relative { c'4\mf d^\markup { \italic rit. } e }", r"\mf")
        ops.run("delete")
        self.assertEqual(be.text(), r"\relative { c'4 d^\markup { \italic rit. } e }")
        be.set_cursor(*at(be.text(), "rit"))
        ops.run("delete")
        self.assertEqual(be.text(), r"\relative { c'4 d e }")
        self.assertEqual(len(be.undo_stack), 2)

    def test_dynamic_on_a_dynamic_replaces_it(self):
        be, ops = self.make(r"\relative { c'4\mf d }", r"\mf")
        ops.run("mark ff")
        self.assertEqual(be.text(), r"\relative { c'4\ff d }")
        ops.run("mark ff")      # the same again: off
        self.assertEqual(be.text(), r"\relative { c'4 d }")

    def test_markdir_and_text(self):
        be, ops = self.make('\\relative { c\'4^"rit." d }', '"rit."')
        ops.run("down")
        self.assertIn('c\'4_"rit."', be.text())
        ops.run('text "a tempo"')
        self.assertIn('c\'4_"a tempo"', be.text())

    def test_context_is_the_mark(self):
        be, ops = self.make(r"\relative { c'4\p d }", r"\p")
        ctx = ops.context()
        self.assertEqual((ctx.kind, ctx.mark.value), ("mark", "p"))
        be.set_cursor(*at(be.text(), " d"))      # between items: the one before
        self.assertEqual(ops.context().kind, "note")

    def test_format(self):
        be, ops = self.make("{\nc4\n   {d}}\n", "c4")
        ops.run("format")
        self.assertEqual(be.text(), "{\n  c4\n  {d}\n}\n")


if __name__ == "__main__":
    unittest.main()

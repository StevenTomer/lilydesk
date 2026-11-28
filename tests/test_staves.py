"""New scores without rests, and finding a staff's part for a click."""
import unittest

from lilydesk.document import DocumentMirror
from lilydesk.edit import lilyedit as le
from lilydesk.edit import staves as sv
from lilydesk.edit.ops import EditOps
from lilydesk.editor.fake import FakeBackend


class StavesTest(unittest.TestCase):
    def test_new_score_has_no_rests(self):
        t = le.new_score("satb", bars=4, time="3/4")
        self.assertNotIn(" r", t.replace("\\relative", ""))
        self.assertIn("emptyBars = { s2.*4 }", t)
        self.assertIn("\\new Staff \\with { instrumentName = \"Soprano\" } << \\emptyBars \\soprano >>", t)
        self.assertNotIn("emptyBars", le.new_score("melody", bars=0))
        self.assertIn("\\repeat unfold 2 { s1 s4 }", le.new_score("melody", bars=2, time="5/4"))

    def test_staff_parts(self):
        self.assertEqual(sv.staff_parts(le.new_score("satb2", bars=4)),
                         [["soprano", "alto"], ["tenor", "bass"]])
        self.assertEqual(sv.staff_parts(le.new_score("lead", bars=4)), [["melody"]])
        text = ("keyTime = { \\key as \\major \\time 6/4 }\nlyr = \\lyricmode { la }\n"
                "S = \\relative c'' { c4 d }\nB = { c,4 }\n"
                "\\score { << \\new Staff << \\keyTime \\S \\new Lyrics \\lyr >> "
                "\\new Staff { \\clef bass \\B } >> }\n")
        self.assertEqual(sv.staff_parts(text), [["S"], ["B"]])

    def test_a_note_in_an_empty_part_goes_there(self):
        t = le.new_score("piano", bars=2)
        t = t.replace("right = \\relative c'' {\n  \\global\n  \n}",
                      "right = \\relative c'' {\n  \\global\n  c4 d e f\n}")
        be = FakeBackend(t)
        off = sv.end_of(t, "left")
        be.set_cursor(*DocumentMirror(t).position(off))
        ops = EditOps(be)
        ops.register()
        ops.run("note g")
        new = be.text()
        self.assertIn("c4 d e f\n}", new)                     # right untouched
        left = new[new.index("left ="):new.index("\\score")]
        self.assertRegex(left, r"\\clef bass\n  g4?\n}")


    def test_a_duration_in_an_empty_part_is_for_the_next_notes(self):
        # Not an edit of the empty bars (or anything outside the part).
        t = le.new_score("piano", bars=8)
        be = FakeBackend(t)
        be.set_cursor(*DocumentMirror(t).position(sv.end_of(t, "right")))
        ops = EditOps(be)
        chosen = []
        ops.entry_duration_chosen = chosen.append
        ops.register()
        ops.run("dur 4")
        self.assertEqual(be.text(), t)
        self.assertEqual(chosen, ["4"])
        self.assertEqual(ops.entry_duration, "4")
        with self.assertRaises(Exception):
            ops.run("dot")
        self.assertEqual(be.text(), t)
        ops.run("keys 67")
        self.assertRegex(be.text(), r"right = \\relative c'' \{\n  \\global\n  g4\n")

    def test_while_entering_a_duration_is_for_the_next_note(self):
        t = le.new_score("piano", bars=2).replace(
            "right = \\relative c'' {\n  \\global\n  \n}",
            "right = \\relative c'' {\n  \\global\n  g4 a b c\n}")
        be = FakeBackend(t)
        be.set_cursor(*DocumentMirror(t).position(t.index("c\n}")))
        ops = EditOps(be)
        ops.entering = lambda: True
        ops.register()
        ops.run("dur 2")
        self.assertEqual(be.text(), t)
        ops.run("dot")
        ops.run("keys 74")
        self.assertIn("g4 a b c d2.", be.text())

    def test_part_at(self):
        t = le.new_score("piano", bars=2)
        self.assertEqual(sv.part_at(t, sv.end_of(t, "left")), "left")
        self.assertEqual(sv.part_at(t, sv.end_of(t, "right")), "right")
        self.assertIsNone(sv.part_at(t, t.index("\\score")))

if __name__ == "__main__":
    unittest.main()

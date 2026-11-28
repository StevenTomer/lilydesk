r"""Rhythm patterns (\music_pattern from changepitch.ly)."""
import os
import tempfile
import unittest

from lilydesk.document import DocumentMirror
from lilydesk.edit import patterns as pt
from lilydesk.edit.ops import EditOps
from lilydesk.editor.fake import FakeBackend

INCLUDE = 'music_pattern = #(define-scheme-function (pattern) (ly:music?) pattern)\n' \
          'pa = \\music_pattern { c8. c16 c8 c4. }\npd = \\music_pattern { c4 c8 }\n'
SCORE = ('\\version "2.24.0"\n\\include "changepitch.ly"\n\\include "phrase-grid.ly"\n'
         '% pz = \\music_pattern { c1 }   (a comment: not a pattern)\n'
         'pa = \\music_pattern { as8. as16 as8 as4. }\n'
         'm = \\relative c\'\' { \\time 6/4 a8. b16 c8~ c4. r4 d4 }\n')


class PatternTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "changepitch.ly"), "w") as f:
            f.write(INCLUDE)
        self.path = os.path.join(self.dir, "song.ly")

    def test_find_includes_and_overrides(self):
        pats, has = pt.find(SCORE, self.path)
        self.assertTrue(has)
        self.assertEqual([(p.name, p.music) for p in pats],
                         [("pd", "{ c4 c8 }"), ("pa", "{ as8. as16 as8 as4. }")])
        self.assertEqual(pt.time_signature(SCORE), "6/4")
        self.assertEqual(pt.suggest_name(["pa", "pd"]), "pb")

    def test_rhythm_pitches_apply(self):
        pos = [SCORE.index(x) for x in ("a8.", "b16", "c8~", "c4.")]
        self.assertEqual(pt.rhythm_of(SCORE, pos), "{ c8. c16 c8~ c4. }")
        self.assertEqual(pt.pitches_of(SCORE, pos), ["a", "b", "c"])    # tied pair: one pitch
        new, start, end = pt.apply(SCORE, pos, "pa")
        self.assertEqual(new[start:end], "\\pa { a b c }")
        self.assertIn("{ \\time 6/4 \\pa { a b c } r4 d4 }", new)

    def test_new_pattern_from_selection(self):
        be = FakeBackend(SCORE)
        be.path = lambda: self.path
        m = DocumentMirror(SCORE)
        a = SCORE.index("a8.")
        be.set_selection(m.position(a), m.position(SCORE.index("c4.") + 2))
        ops = EditOps(be)
        ops.register()
        ops.run("newpattern")
        text = be.text()
        self.assertIn("pa = \\music_pattern { as8. as16 as8 as4. }\npb = \\music_pattern { c8. c16 c8~ c4. }", text)
        self.assertIn("\\pb { a b c } r4", text)
        self.assertEqual(len(be.undo_stack), 1)

    def test_new_pattern_needs_the_function(self):
        be = FakeBackend("m = { c4 d }\n")
        be.path = lambda: os.path.join(tempfile.mkdtemp(), "x.ly")
        ops = EditOps(be)
        ops.register()
        with self.assertRaises(Exception):
            ops.run("newpattern pq { c4 c8 }")

    def ops_for(self, text):
        be = FakeBackend(text)
        be.path = lambda: self.path
        ops = EditOps(be)
        ops.register()
        return be, ops

    def select(self, be, a, b):
        m = DocumentMirror(be.text())
        be.set_selection(m.position(a), m.position(b))

    def test_following_notes_keep_their_duration(self):
        # O Master: a pattern on "a4 g" in "a2 a4 g a bes" (a, bes are quarters)
        text = SCORE + "s = \\relative c'' { a2 a4 g a bes a2 }\n"
        be, ops = self.ops_for(text)
        ops.run("newpattern pb { c4. c8 }")
        t = be.text()
        i = t.index("a2 a4 g")
        self.select(be, i + 3, i + 6)
        ops.run("pattern pb")
        self.assertIn("{ a2 \\pb { a g } a4 bes a2 }", be.text())

    def test_new_name_avoids_any_definition(self):
        text = SCORE.replace("pa = \\music_pattern", "pb = #(define-music-function (x) (ly:music?) x)\npa = \\music_pattern")
        be, ops = self.ops_for(text)
        self.assertEqual(ops.suggest_pattern_name(), "pc")
        with self.assertRaises(Exception):
            ops.run("newpattern pb { c4 c8 }")
        ops.run("newpattern { c4 c8 }")      # no selection needed with a rhythm
        self.assertIn("pc = \\music_pattern { c4 c8 }", be.text())

    def test_edit_and_remove(self):
        text = SCORE + "s = \\relative c'' { \\pa { a b c } d4 \\pa { e f g } }\n"
        be, ops = self.ops_for(text)
        ops.run("editpattern pa pq { c4. c8 c4 }")
        t = be.text()
        self.assertIn("pq = \\music_pattern { c4. c8 c4 }\n", t)
        self.assertNotIn("\\pa", t)
        self.assertIn("{ \\pq { a b c } d4 \\pq { e f g } }", t)
        ops.run("removepattern pq")
        t = be.text()
        self.assertNotIn("pq", t)
        self.assertIn("{ a4. b8 c4 d4 e4. f8 g4 }", t)
        self.assertEqual(len(be.undo_stack), 2)
        with self.assertRaises(Exception):
            ops.run("removepattern pd")        # from changepitch.ly: not ours

    def test_expand_matches_changepitch(self):
        self.assertEqual(pt.expand("{ c8. c16 c8~ c4. r4 }", ["a", "b", "c", "d"]),
                         "a8. b16 c8~ c4. r4 d8.")
        self.assertEqual(pt.expand("{ c4 r8 c8 }", ["a", "b"]), "a4 r8 b8")


if __name__ == "__main__":
    unittest.main()

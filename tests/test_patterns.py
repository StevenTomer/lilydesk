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


if __name__ == "__main__":
    unittest.main()

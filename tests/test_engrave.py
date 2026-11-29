"""Against a real LilyPond (skipped without one)."""
import os
import shutil
import time
import unittest
from fractions import Fraction

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from lilydesk.render import RenderService, find_lilypond  # noqa: E402
from lilydesk.score.scoremap import (ScoreMap, caret_line, name_after_steps,  # noqa: E402
                                     pitch_name, staff_of, window_around)

app = QApplication.instance() or QApplication([])
EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples", "minuet.ly")


def engrave(text, window=None):
    rs = RenderService()
    out = []
    rs.finished.connect(out.append)
    rs.render(text, 1, os.path.abspath(EXAMPLE), window)
    end = time.monotonic() + 60
    while not out and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    return out[0]


@unittest.skipUnless(shutil.which(find_lilypond()), "LilyPond not installed")
class EngraveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(EXAMPLE, encoding="utf-8") as f:
            cls.text = f.read()
        cls.res = engrave(cls.text)
        cls.smap = ScoreMap.read(cls.res.scoremap)

    def test_score_map_has_notes_with_sources(self):
        heads = [g for g in self.smap.grobs if g.type == "NoteHead"]
        self.assertGreater(len(heads), 40)
        self.assertTrue(all(g.line and g.char is not None for g in heads))

    def test_drag_names_are_key_aware(self):
        fis = next(g for g in self.smap.grobs if g.type == "NoteHead" and g.pitch == "fis'")
        self.assertIsNotNone(staff_of(self.smap, fis))
        self.assertEqual(name_after_steps(self.smap, fis, 1), "g'")
        self.assertEqual(name_after_steps(self.smap, fis, -1), "e'")
        self.assertEqual(name_after_steps(self.smap, fis, 7), "fis''")

    def test_text_marks_are_in_the_map_and_the_caret_sits_on_a_staff(self):
        text = '\\version "2.24.0"\n\\relative { \\tempo "Allegro" c\'4\\mf d_"rit." e f }\n'
        res = engrave(text)
        smap = ScoreMap.read(res.scoremap)
        kinds = {g.type for g in smap.grobs if g.line}
        self.assertTrue({"TextScript", "MetronomeMark", "DynamicText"} <= kinds)
        head = next(g for g in smap.grobs if g.type == "NoteHead")
        page, x, y0, y1 = caret_line(smap, head)
        x0, _top, x1, _bottom = smap.page_rect(head)
        self.assertGreater(x, x1)
        self.assertGreater(y1 - y0, 4 * (x1 - x0) / 1.5)   # taller than the staff

    def test_midi_notes_match_the_score_map(self):
        from lilydesk.midi.smf import MidiFile
        self.assertTrue(self.res.midi)
        m = MidiFile.read(self.res.midi[0])
        ons = sorted({m.moment(e.tick) for e in m.events if e.is_note_on})
        heads = sorted({g.moment for g in self.smap.grobs if g.type == "NoteHead" and g.moment is not None})
        self.assertEqual(ons, heads)

    def test_every_score_gets_midi(self):
        # No \midi block: Play still has something to play.
        res = engrave('\\version "2.24.0"\n\\relative c\' { c4 d e f g1 }\n')
        self.assertTrue(res.ok, res.log[-500:])
        self.assertTrue(res.midi)
        self.assertTrue(res.pdf)

    def test_pitch_name(self):
        self.assertEqual(pitch_name(2, -0.5, 0), "es'")
        self.assertEqual(pitch_name(5, -0.5, -1), "as")
        self.assertEqual(pitch_name(0, 0.5, -2), "cis,")

    def test_window_preview_has_key_signature(self):
        start, end = window_around(self.smap, Fraction(13, 4))   # in bar 5
        self.assertEqual(start, Fraction(9, 4))                  # from bar 4
        res = engrave(self.text, (start, end))
        self.assertTrue(res.ok, res.log[-500:])
        smap = ScoreMap.read(res.scoremap)
        moments = [g.moment for g in smap.grobs if g.type == "NoteHead"]
        self.assertGreaterEqual(min(moments), start)
        keys = [g for g in smap.grobs if g.type == "KeySignature"]
        self.assertEqual(len(keys), 2)   # both staves, G major


if __name__ == "__main__":
    unittest.main()

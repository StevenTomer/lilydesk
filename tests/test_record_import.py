"""Recording in real time (two hands too), and importing MIDI and MusicXML
with LilyPond's own tools."""
import os
import shutil
import tempfile
import unittest
from fractions import Fraction

from lilydesk.document import DocumentMirror
from lilydesk.edit import lilyedit as le
from lilydesk.edit import staves as sv
from lilydesk.edit.ops import EditOps
from lilydesk.editor.fake import FakeBackend
from lilydesk.midi.record import Recorder


def midi(text):
    """The MIDI keys of the notes in text (not \\relative's or \\key's pitch)."""
    import re
    out = []
    for n in le.notes(text):
        if re.search(r"\\(key|relative)\s*$", text[:n.pos]):
            continue
        st, a, o = n.key()
        out.append(12 * (o + 4) + (0, 2, 4, 5, 7, 9, 11)[st] + int(a * 2))
    return out


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class RecorderTest(unittest.TestCase):
    def test_times_in_quarters_from_the_first_beat(self):
        clock = Clock()
        sent = []
        r = Recorder(sent.append, 60, 4, clock=clock)     # a beat a second
        r.start(clicks=False)                               # 4 beats of count-in
        r.note_on(60, 103.9)                                # a little early: counts from beat 0
        r.note_off(60, 105.0)
        r.feed(bytes([0x90, 64, 80]), 105.0)
        r.feed(bytes([0x90, 64, 0]), 105.5)                 # note-on at 0 is a note-off
        r.note_on(67, 106.0)
        clock.t = 107.0                                     # still held when stopped
        self.assertEqual(r.stop(), [(0.0, 1.0, 60), (1.0, 1.5, 64), (2.0, 3.0, 67)])

    def test_clicks_count_in_with_an_accent(self):
        import time
        sent = []
        r = Recorder(sent.append, 600, 3)                   # fast: a beat each 0.1 s
        r.start()
        time.sleep(0.45)
        r.stop()
        ons = [d for d in sent if d[0] == 0x99]
        self.assertGreaterEqual(len(ons), 4)
        self.assertEqual([d[1] for d in ons[:4]], [76, 77, 77, 76])   # bar starts accented


class WriteRecordingTest(unittest.TestCase):
    def ops_at(self, text, off):
        be = FakeBackend(text)
        be.set_cursor(*DocumentMirror(text).position(off))
        ops = EditOps(be)
        ops.register()
        return be, ops

    def test_into_an_empty_piano_score_with_two_hands(self):
        t = le.new_score("piano", bars=2)
        be, ops = self.ops_at(t, sv.end_of(t, "right"))
        played = [(0, 1, 72), (0, 1, 48), (1, 2, 74), (1, 3, 43), (2, 3, 76)]
        lower = (sv.end_of(t, "left"), False)
        n = ops.write_recording(played, Fraction(0), "16", lower, 60)
        self.assertEqual(n, 5)
        new = be.text()
        right = new[slice(*sv.definitions(new)["right"])]
        left = new[slice(*sv.definitions(new)["left"])]
        self.assertEqual(midi(right), [72, 74, 76])
        self.assertEqual(midi(left), [48, 43])
        self.assertRegex(right, r"c4 d4? e4?")
        self.assertRegex(left, r"c4 g2")

    def test_after_the_cursor_tied_over_the_bar(self):
        t = "m = \\relative c' { \\time 4/4 c2. }\n"
        be, ops = self.ops_at(t, t.index("c2."))
        ops.write_recording([(0, 2, 64)], Fraction(3, 4))   # a half note from beat 4
        self.assertIn("c2. e4~ e4", be.text())


def _lilypond():
    from lilydesk.render import find_lilypond
    lp = find_lilypond()
    return lp if shutil.which(lp) or os.path.exists(lp) else None


@unittest.skipUnless(_lilypond(), "needs LilyPond")
class ImportTest(unittest.TestCase):
    def test_midi(self):
        from lilydesk.edit import importer as im
        from tests.test_midi import smf
        d = tempfile.mkdtemp()
        p = os.path.join(d, "t.mid")
        with open(p, "wb") as f:
            f.write(smf())
        tracks = im.midi_tracks(p)
        self.assertEqual([t.notes for t in tracks], [2])
        text, _log = im.import_midi(_lilypond(), p, im.MidiOptions(tracks=[tracks[0].index]))
        self.assertIn("\\version", text)
        self.assertEqual(midi(text)[:2], [60, 64])

    def test_musicxml(self):
        from lilydesk.edit import importer as im
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
<note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
</measure></part></score-partwise>"""
        p = os.path.join(tempfile.mkdtemp(), "t.musicxml")
        with open(p, "w") as f:
            f.write(xml)
        text, _log = im.import_musicxml(_lilypond(), p)
        self.assertNotIn("pointAndClickOff", text)
        self.assertEqual(midi(text), [67, 66])

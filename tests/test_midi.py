"""MIDI: file reading, chords from a keyboard, entering played notes."""
import struct
import unittest
from fractions import Fraction

from lilydesk.edit.ops import EditOps
from lilydesk.editor.fake import FakeBackend
from lilydesk.midi.smf import ChordCollector, MidiFile
from lilydesk.midi.ui import duration_length
from tests.test_ops import at


def smf(division=384):
    def vl(n):
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.insert(0, 0x80 | (n & 0x7F))
            n >>= 7
        return bytes(out)
    t1 = vl(0) + b"\xff\x51\x03" + (1_000_000).to_bytes(3, "big")      # quarter = 60
    t1 += vl(division * 4) + b"\xff\x51\x03" + (500_000).to_bytes(3, "big")  # then 120
    t1 += vl(0) + b"\xff\x2f\x00"
    t2 = vl(0) + b"\x90\x3c\x40" + vl(division) + b"\x3c\x00"              # running status
    t2 += vl(division * 3) + b"\x90\x40\x40" + vl(division) + b"\x80\x40\x00" + vl(0) + b"\xff\x2f\x00"
    head = b"MThd" + struct.pack(">IHHH", 6, 1, 2, division)
    return head + b"MTrk" + struct.pack(">I", len(t1)) + t1 + b"MTrk" + struct.pack(">I", len(t2)) + t2


class MidiFileTest(unittest.TestCase):
    def test_parse_and_time(self):
        m = MidiFile.parse(smf())
        self.assertEqual([(e.tick, e.data.hex()) for e in m.events],
                         [(0, "903c40"), (384, "903c00"), (1536, "904040"), (1920, "804000")])
        self.assertEqual(m.seconds(1536), 4.0)            # four quarters at 60
        self.assertEqual(m.seconds(1920), 4.5)            # then one at 120
        self.assertEqual(m.tick_at(4.25), 1728)
        self.assertEqual(m.moment(1536), Fraction(1))
        self.assertEqual(m.index_at(1536), 2)
        self.assertTrue(m.events[0].is_note_on and not m.events[1].is_note_on)

    def test_tempo_change_while_playing(self):
        import time
        from lilydesk.midi.service import Player
        from lilydesk.midi.smf import Event, Tempo
        # A note-on every eighth at quarter = 60: every half second.
        m = MidiFile(384, [Event(192 * i, bytes([0x90, 60, 64])) for i in range(6)], [Tempo(0, 1_000_000)])
        sent = []
        p = Player(lambda d: sent.append((time.monotonic(), d)) if d[0] == 0x90 else None)
        t0 = time.monotonic()
        p.play(m)
        time.sleep(0.75)                 # two notes (0, 0.5 s) played
        p.set_speed(2.0)                 # then twice as fast: 0.25 s apart
        while p.playing():
            time.sleep(0.01)
        times = [t - t0 for t, _d in sent]
        self.assertEqual(len(times), 6)
        self.assertAlmostEqual(times[2], 0.875, delta=0.06)   # 0.75 + (1.0 - 0.75 s of score) / 2
        self.assertAlmostEqual(times[5] - times[2], 0.75, delta=0.06)
        p.set_speed(1.0)

    def test_durations(self):
        self.assertEqual(duration_length("4."), Fraction(3, 8))
        self.assertEqual(duration_length("8*2/3"), Fraction(1, 12))
        self.assertEqual(duration_length("breve"), 2)


class KeyboardTest(unittest.TestCase):
    def test_chords_are_keys_held_together(self):
        got = []
        c = ChordCollector(got.append)
        c.note_on(60); c.note_on(64); c.note_off(60); c.note_on(67)
        c.note_off(64); c.note_off(67)
        c.note_on(72); c.note_off(72)
        c.note_off(50)                    # never pressed: ignored
        self.assertEqual(got, [[60, 64, 67], [72]])

    def test_played_keys_are_entered_spelled_for_the_key(self):
        t = "\\relative c' { \\key d \\major d4 e }"
        be = FakeBackend(t)
        be.set_cursor(*at(t, "e }"))
        ops = EditOps(be)
        ops.register()
        ops.run("keys 66")
        ops.run("keys 62 66 69")
        ops.run("keys 49")
        self.assertEqual(be.text(), "\\relative c' { \\key d \\major d4 e fis <d fis a> cis, }")

    def test_music_made_relative_where_it_is_used(self):
        # The hymn layout: tagged phrases in one variable, \relative applied
        # per part with \keepWithTag.
        t = ("S = #(define-music-function (m) (ly:music?) #{ \\tag #'S $m #})\n"
             "T = #(define-music-function (m) (ly:music?) #{ \\tag #'T $m #})\n"
             "All = {\n  << \\S { es,4 as g f2. } \\T { c'4 c g f2. } >>\n"
             "  << \\S { f4 as } \\T { as4 as } >>\n}\n"
             "Sop = \\relative c'' { \\keepWithTag #'S \\All }\n"
             "Ten = \\relative c { \\keepWithTag #'T \\All }\n")
        be = FakeBackend(t)
        be.set_cursor(*at(t, "f2. } \\T"))
        ops = EditOps(be)
        ops.register()
        ops.run("keys 68 72")          # A flat 4 and C 5, after the soprano's f'
        self.assertIn("\\S { es,4 as g f2. <as c> }", be.text())
        t = be.text()
        be.set_cursor(*at(t, "as4 as }"))
        ops.run("keys 55")             # G 3 after the tenor's a flat (as)
        self.assertIn("\\T { as4 g as } >>", be.text())


if __name__ == "__main__":
    unittest.main()

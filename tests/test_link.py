import unittest

from lilydesk.document import DocumentMirror
from lilydesk.editor.fake import FakeBackend
from lilydesk.link import ScoreLink


class _G:
    def __init__(self, name, col, line=1, voice=1, kind="NoteHead"):
        self.name, self.line, self.char, self.type = name, line, col, kind
        self.voice, self.staff = voice, 1


class _Map:
    def __init__(self, grobs):
        self.grobs = grobs

    def objects_from(self, _source):
        return self.grobs


class _Res:
    def __init__(self, text):
        self.text, self.tick, self.source = text, 0, "x.ly"


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.text = "{ <c' e'>4 g' }"
        self.link = ScoreLink(_Res(self.text), _Map([_G("c", 3), _G("e", 6), _G("g", 11)]))

    def names(self, m, col):
        return [g.name for g in self.link.grobs_at(m, 0, col)]

    def test_chord_brackets_and_duration_mean_the_chord(self):
        m = DocumentMirror(self.text)
        self.assertEqual(self.names(m, 2), ["c", "e"])
        self.assertEqual(self.names(m, 9), ["c", "e"])
        self.assertEqual(self.names(m, 6), ["e"])
        self.assertEqual(self.names(m, 11), ["g"])

    def test_positions_follow_edits(self):
        be = FakeBackend(self.text)
        m = DocumentMirror(self.text)
        be.on_lines.append(m.on_lines)
        be.apply_edits(DocumentMirror.hunks(self.text, "{ r4 <c' e'>4 g' }"))
        g = self.link.entries[2][0]
        self.assertEqual(self.link.text_position(g, m), (0, 14))
        self.assertEqual([x.name for x in self.link.grobs_at(m, 0, 14)], ["g"])



class BoxTest(unittest.TestCase):
    """A box over a two-voice staff whose voices are separate variables,
    with the key from a shared one (O Master Let Me Walk With Thee)."""
    TEXT = ("keyTime = { \\key f \\major }\n"
            "Sop = { a2 a4 g a bes a2 f g1 }\n"
            "Alto = { f2 f4 g f c f e d2. }\n")

    def test_one_voice_one_stretch(self):
        lines = self.TEXT.split("\n")
        key = _G("key", lines[0].index("\\key"), 1, voice=None, kind="KeySignature")
        sop = [_G("a", lines[1].index("a2"), 2), _G("a", lines[1].index("a4"), 2),
               _G("g", lines[1].index("g a"), 2)]
        alto = [_G("f", lines[2].index("f2"), 3, voice=2), _G("f", lines[2].index("f4"), 3, voice=2)]
        grobs = [key] + sop + alto
        link = ScoreLink(_Res(self.TEXT), _Map(grobs))
        m = DocumentMirror(self.TEXT)
        lo, hi = link.range_for(grobs, m, sop[0])
        self.assertEqual(self.TEXT[lo:hi], "a2 a4 g")
        lo, hi = link.range_for(grobs, m, alto[1])
        self.assertEqual(self.TEXT[lo:hi], "f2 f4")


if __name__ == "__main__":
    unittest.main()

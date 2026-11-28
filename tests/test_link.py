import unittest

from lilydesk.document import DocumentMirror
from lilydesk.editor.fake import FakeBackend
from lilydesk.link import ScoreLink


class _G:
    def __init__(self, name, col):
        self.name, self.line, self.char, self.type = name, 1, col, "NoteHead"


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


if __name__ == "__main__":
    unittest.main()

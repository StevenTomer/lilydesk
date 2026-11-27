import random
import unittest

from lilydesk.document import DocumentMirror
from lilydesk.editor.fake import FakeBackend


class HunkTest(unittest.TestCase):
    def test_minimal_hunk(self):
        old = "\\relative { c'4 d e f }"
        new = "\\relative { c'4 d8 e f }"
        hs = DocumentMirror.hunks(old, new)
        self.assertEqual(len(hs), 1)
        self.assertEqual(DocumentMirror.apply_hunks(old, hs), new)

    def test_random_roundtrip(self):
        rnd = random.Random(1)
        alphabet = "abcdefg' ,{}\n48"
        for _ in range(300):
            old = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 40)))
            new = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 40)))
            self.assertEqual(DocumentMirror.apply_hunks(old, DocumentMirror.hunks(old, new)), new)


class MirrorSyncTest(unittest.TestCase):
    def test_mirror_follows_backend_fuzz(self):
        rnd = random.Random(2)
        be = FakeBackend("line one\nline two\nthree")
        mirror = DocumentMirror(be.text())
        be.on_lines.append(mirror.on_lines)
        alphabet = "ab\nc "
        for _ in range(500):
            t = be.text()
            a = rnd.randint(0, len(t))
            b = rnd.randint(a, min(len(t), a + 6))
            ins = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 5)))
            new = t[:a] + ins + t[b:]
            be.apply_edits(DocumentMirror.hunks(t, new))
            self.assertEqual(mirror.text, be.text())

    def test_single_undo_step(self):
        be = FakeBackend("{ c d e }")
        be.apply_edits(DocumentMirror.hunks(be.text(), "{ c4 d8 e16 }"))
        be.undo()
        self.assertEqual(be.text(), "{ c d e }")

    def test_map_offset(self):
        be = FakeBackend("aaa\nbbb\nccc")
        m = DocumentMirror(be.text())
        be.on_lines.append(m.on_lines)
        t0 = m.tick
        off = m.offset(2, 1)  # the 2nd 'c'
        be.apply_edits([*DocumentMirror.hunks(be.text(), "aaa\nXXbbb\nccc")])
        new = m.map_offset(off, t0)
        self.assertEqual(m.text[new], "c")
        self.assertEqual(m.position(new), (2, 1))


if __name__ == "__main__":
    unittest.main()

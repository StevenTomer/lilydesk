import unittest

from lilydesk.document import DocumentMirror
from lilydesk.edit.ops import EditError, EditOps
from lilydesk.editor.fake import FakeBackend


def at(text, needle, k=0):
    """(line, col) of the k-th occurrence of needle."""
    off = -1
    for _ in range(k + 1):
        off = text.index(needle, off + 1)
    return DocumentMirror(text).position(off)


class Replace(unittest.TestCase):
    T = "m = \\relative c'' { \\key d \\major g4-. a b r c }\n"

    def run_at(self, needle, line):
        be = FakeBackend(self.T)
        be.set_cursor(*at(self.T, needle))
        ops = EditOps(be)
        ops.register()
        ops.run(line)
        return be

    def test_repitch_keeps_duration_and_marks_and_moves_on(self):
        be = self.run_at("g4", "repitch 66")               # F sharp 4 for g'
        self.assertIn("{ \\key d \\major fis,4-. a b r c }", be.text())
        m = DocumentMirror(be.text())
        self.assertEqual(be.text()[m.offset(*be.cursor())], "a")

    def test_repitch_a_chord_and_a_rest(self):
        be = self.run_at("b r", "repitch 62 66 69")
        self.assertIn("a <d, fis a> r c'", be.text())
        be = self.run_at("r c", "repitch 69")
        self.assertIn("b a c }", be.text())

    def test_on_an_item(self):
        be = FakeBackend(self.T)
        ops = EditOps(be)
        be.set_cursor(*at(self.T, "a b"))
        self.assertTrue(ops.item_at_cursor())
        be.set_cursor(*at(self.T, " }"))
        self.assertFalse(ops.item_at_cursor())

    def test_addkeys(self):
        be = self.run_at("a b", "addkeys 73")
        self.assertIn("<a cis>", be.text())


class Navigation(unittest.TestCase):
    T = "S = \\relative c'' {\n  g4 a b c\n}\nB = \\relative c { c1 }\n"

    def setUp(self):
        self.be = FakeBackend(self.T)
        self.ops = EditOps(self.be)
        self.ops.register()
        self.m = DocumentMirror(self.T)

    def selected(self):
        a, b = self.be.selection()
        return self.T[self.m.offset(*a):self.m.offset(*b) + 1]

    def test_back_from_the_first_note_is_before_it(self):
        self.be.set_cursor(*at(self.T, "a b"))
        self.ops.run("prev")
        self.assertEqual(self.m.offset(*self.be.cursor()), self.T.index("g4"))
        self.ops.run("prev")
        self.assertEqual(self.m.offset(*self.be.cursor()), self.T.index("g4") - 1)
        self.ops.run("keys 64")          # entered in front
        self.assertIn("  e,4 g4 a b c", self.be.text())

    def test_next_stays_in_the_part(self):
        self.be.set_cursor(*at(self.T, "c\n}"))
        self.ops.run("next")
        self.assertEqual(self.m.offset(*self.be.cursor()), self.T.index("c\n}"))

    def test_shift_arrows_select(self):
        self.be.set_cursor(*at(self.T, "a b"))
        self.ops.run("extend 1")
        self.assertEqual(self.selected(), "a b")
        self.ops.run("extend 1")
        self.assertEqual(self.selected(), "a b c")
        self.ops.run("extend -1")
        self.ops.run("extend -1")
        self.ops.run("extend -1")
        self.assertEqual(self.selected(), "g4 a")
        self.ops.run("next")             # an arrow alone: no selection
        self.assertIsNone(self.be.selection())


class OpsTest(unittest.TestCase):
    def make(self, text, needle, k=0):
        be = FakeBackend(text)
        be.set_cursor(*at(text, needle, k))
        ops = EditOps(be)
        ops.register()
        return be, ops

    def cursor_text(self, be, n=3):
        m = DocumentMirror(be.text())
        off = m.offset(*be.cursor())
        return be.text()[off:off + n]

    def test_step_is_key_aware_and_one_undo(self):
        src = "\\relative { \\key g \\major e'4 d c }"
        be, ops = self.make(src, "e'4")
        ops.run("step 1")
        self.assertIn("fis'4 d", be.text())
        self.assertEqual(len(be.undo_stack), 1)
        be.undo()
        self.assertEqual(be.text(), src)

    def test_insert_note_nearest_octave_with_key(self):
        be, ops = self.make("\\relative { \\key d \\major d'4 }", "d'4")
        ops.run("note f")
        self.assertEqual(be.text(), "\\relative { \\key d \\major d'4 fis }")
        self.assertEqual(self.cursor_text(be), "fis")
        ops.run("note a 8")
        self.assertIn("fis a8", be.text())

    def test_duration_and_dot_keep_following(self):
        be, ops = self.make("{ c'4 d' e' }", "c'4")
        ops.run("dur 8")
        self.assertEqual(be.text(), "{ c'8 d'4 e' }")
        ops.run("dot")
        self.assertEqual(be.text(), "{ c'8. d'4 e' }")

    def test_marks_toggle(self):
        be, ops = self.make("{ c'4 d' }", "d'")
        ops.run("mark staccato")
        self.assertIn("d'-.", be.text())
        self.assertIn("staccato", ops.context().marks)
        ops.run("mark staccato")
        self.assertEqual(be.text(), "{ c'4 d' }")

    def test_selection_applies_to_every_item(self):
        src = "{ c'4 d' e' f' }"
        be, ops = self.make(src, "d'")
        be.set_selection(at(src, "d'"), at(src, "e'"))
        ops.run("step 1")
        self.assertEqual(be.text(), "{ c'4 e' f' f' }")

    def test_slur_over_selection(self):
        src = "{ c'4 d' e' f' }"
        be, ops = self.make(src, "c'")
        be.set_selection(at(src, "c'"), at(src, "e'"))
        ops.run("slur")
        self.assertEqual(be.text(), "{ c'4( d' e') f' }")

    def test_delete_lands_on_previous(self):
        be, ops = self.make("{ c'4 d' e' }", "e'")
        ops.run("delete")
        self.assertEqual(be.text(), "{ c'4 d' }")
        self.assertEqual(self.cursor_text(be, 2), "d'")

    def test_alter_and_respell(self):
        be, ops = self.make("{ c'4 d' }", "c'")
        ops.run("sharp")
        self.assertEqual(be.text(), "{ cis'4 d' }")
        ops.run("respell")
        self.assertEqual(be.text(), "{ des'4 d' }")

    def test_changes(self):
        be, ops = self.make("{ c'4 d' }", "d'")
        ops.run("time 3/4")
        self.assertIn("\\time 3/4 d'", be.text())
        ops.run("clef bass")
        self.assertIn("\\clef bass", be.text())

    def test_navigation(self):
        src = "{ c'4 <e' g'> r8 }"
        be, ops = self.make(src, "c'")
        ops.run("next")
        self.assertEqual(self.cursor_text(be, 1), "<")
        self.assertEqual(ops.context().kind, "chord")
        ops.run("next")
        self.assertEqual(ops.context().kind, "rest")
        ops.run("prev")
        self.assertEqual(self.cursor_text(be, 1), "<")

    def test_chord_brackets_mean_whole_chord(self):
        be, ops = self.make("{ <c' e'>4 g' }", "<")
        ops.run("step 1")
        self.assertEqual(be.text(), "{ <d' f'>4 g' }")
        self.assertEqual(self.cursor_text(be, 1), "<")
        ops.run("dur 2")
        self.assertEqual(be.text(), "{ <d' f'>2 g'4 }")

    def test_error_reported(self):
        msgs = []
        be = FakeBackend("{ }")
        ops = EditOps(be, msgs.append)
        with self.assertRaises(EditError):
            ops.run("step 1")
        self.assertTrue(msgs)


if __name__ == "__main__":
    unittest.main()


class SettingsAndLyricsTest(unittest.TestCase):
    def test_header_paper_staffsize(self):
        be = FakeBackend('\\version "2.24.0"\n{ c\'4 }\n')
        ops = EditOps(be)
        ops.run('header title "My Song"')
        ops.run("header composer Anon")
        ops.run("paper letter landscape")
        ops.run("staffsize 18")
        t = be.text()
        self.assertIn('title = "My Song"', t)
        self.assertIn('composer = "Anon"', t)
        self.assertIn('#(set-default-paper-size "letterlandscape")', t)
        self.assertIn("#(set-global-staff-size 18)", t)
        ops.run("header title")
        self.assertNotIn("title", be.text())


class LyricsPanelTest(unittest.TestCase):
    SRC = ("\\version \"2.24.0\"\nmelody = \\relative { c'4 d e f | g2 g }\n"
           "\\score { \\new Staff { \\melody } \\addlyrics { Twin -- kle twin -- kle lit -- tle } }\n")

    def setUp(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from lilydesk.edit.panels import LyricsPanel
        self.be = FakeBackend(self.SRC)
        self.ops = EditOps(self.be)
        self.panel = LyricsPanel(self.be.text, lambda old, new, pos: self.ops.apply(old, new, cursor=pos))

    def test_load_from_lyrics_edit_and_add_verse(self):
        self.assertTrue(self.panel.load(self.SRC.index("twin")))
        self.assertEqual(self.panel.verses_in_panel(), ["Twin-kle twin-kle lit-tle"])
        self.assertIn("1: 6 syllables", self.panel.check.text())   # melody in a variable
        self.panel.tabs.widget(0).setPlainText("Twin-kle twin-kle lit-tle star")
        self.panel.add_verse()
        self.panel.tabs.widget(1).setPlainText("Up a-bove the world so")
        self.panel.apply()
        t = self.be.text()
        self.assertIn("lit -- tle star", t)
        self.assertIn("Up a -- bove the world so", t)
        self.assertEqual(len(self.be.undo_stack), 1)
        self.assertEqual(self.panel.tabs.count(), 2)

    def test_remove_first_verse_keeps_second(self):
        self.panel.load(self.SRC.index("twin"))
        self.panel.add_verse()
        self.panel.tabs.widget(1).setPlainText("Up a-bove the world so high")
        self.panel.apply()
        self.panel.tabs.widget(0).setPlainText("")
        self.panel.apply()
        t = self.be.text()
        self.assertNotIn("Twin", t)
        self.assertIn("Up a -- bove", t)


    def test_inline_melody_counts_notes(self):
        from lilydesk.edit.panels import LyricsPanel
        src = "\\relative { c'4 d e f | g2 g }\n\\addlyrics { Twin -- kle twin -- kle lit -- tle }\n"
        be = FakeBackend(src)
        panel = LyricsPanel(be.text, lambda *a: None)
        panel.load(src.index("d e"))
        self.assertIn("6/6 ✓", panel.check.text())
        panel.tabs.widget(0).setPlainText("Twin-kle twin-kle")
        self.assertIn("4/6 fewer", panel.check.text())

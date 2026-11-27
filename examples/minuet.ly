\version "2.24.0"
\header { title = "Minuet" composer = "lilydesk example" }

upper = \relative c'' {
  \clef treble \key g \major \time 3/4
  d4 g,8 a b c | d4 g, g | e'4 c8 d e fis | g4 g, g |
  c4 d8 c b a | b4 c8 b a g | fis4 g8 a b g | a2. |
}

lower = \relative c' {
  \clef bass \key g \major \time 3/4
  << { b2 a4 | b2. } \\ { g2 fis4 | g2. } >> | c2. | b2. |
  a2. | g2. | d'4 b g | d'2 d,4 |
}

\score {
  \new PianoStaff << \new Staff \upper \new Staff \lower >>
  \layout { }
  \midi { \tempo 4 = 120 }
}

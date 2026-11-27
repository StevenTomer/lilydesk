\version "2.24.0"
\header { title = "Twinkle" }

melody = \relative c' {
  \key c \major \time 4/4
  c4 c g' g | a a g2 | f4 f e e | d d c2 |
}

\score {
  <<
    \new Staff { \melody }
    \addlyrics { Twin -- kle twin -- kle lit -- tle star, how I won -- der what you are. }
  >>
  \layout { }
}

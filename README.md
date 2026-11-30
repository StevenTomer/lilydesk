# lilydesk

LilyPond editing in your own Vim, beside a linked score: Frescobaldi's
point-and-click and cursor sync, with a real (Neo)Vim as the editor, so your
vimrc, plugins and macros all work.

Status: early. Working now: embedded Neovim (your `~/.vimrc` and plugins),
engraving on save or after a pause, click a note to jump to it, cursor and
visual selection highlighted in the score, LilyPond errors in the quickfix
list (`:copen`) and as diagnostics, WYSIWYG editing with a keypad (below),
a Frescobaldi-style Qt editor and a Vim 9 terminal backend, MIDI playback
and note entry from a MIDI keyboard.

The menus (Edit, Engrave, View) have no Alt+letter keys, so every key still
goes to Vim (except Ctrl+Tab, which switches between the editor and the
score); everything in them is also a `:Lily` command.

## Choosing the editor

View ▸ Editor chooses the text editor lilydesk starts with: **Neovim**
(embedded, the default), **Vim 9** (your own, in a terminal) or the
**Standard editor** (no Vim: a Frescobaldi-style editor with the usual
shortcuts). The choice is kept, and lilydesk offers to restart into it at
once with the same file (asking about unsaved changes first). `--editor
nvim|vim|qt` on the command line overrides it for that run. An editor that
isn't installed is greyed out, and if the chosen one goes missing lilydesk
starts in the standard editor and says why.

## Real Vim 9

`./lilydesk.sh --editor vim file.ly` runs your own `vim` in a terminal in
the window, with your vimrc exactly as it is (only LilyPond's syntax files
are added to 'runtimepath', and 'ttymouse' is set to sgr for the terminal).
lilydesk_vim.vim connects back over Vim's JSON channel; `:Lily` waits for
the app's answer and makes its edits before returning, so macros replay
exactly. On Windows it runs the vim.exe of an installed Vim (vim.org's
installer, Chocolatey or Scoop) through Windows' own console (ConPTY, via
pywinpty). Not yet: the system clipboard from this Vim (use Neovim, or a
Vim built with +clipboard).

## The Frescobaldi-style editor

`./lilydesk.sh --editor qt file.ly` uses a plain Qt editor instead of Vim:
python-ly syntax colours, `\command` completion, auto-indent, wavy
underlines on LilyPond errors, and the usual shortcuts (Ctrl+O/S/N, Ctrl+Z).
Everything else — the linked score, the keypad, Denemo keys, drag,
preview, lyrics — works the same; `:Lily` commands are on Ctrl+K.

## WYSIWYG editing

Every edit is a `:Lily` command acting on the note/chord/rest under the
cursor, or on everything in the visual selection. Each is one undo step, so
`u` undoes it and macros can record it.

### The keypad

Pages of picture buttons (drawn with LilyPond's own music font) for note
values, pitch, articulations, dynamics, lines, groups, bar lines and
changes of clef, key, time and tempo; each tooltip names its `:Lily`
command. Buttons dim when they don't apply to what the cursor is on, and
light up for what is set (the note's value, its articulations).

Each page is a dock window: by default Notes sits above Marks, with Lines
and Score as tabs behind them. Drag a page by its title to dock it
elsewhere or to float it on its own (double-click the title to float or
re-dock); close the ones you don't use (View ▸ Keypad brings them back).
Right-click a button to replace or remove it, or an empty slot to put a
button there; View ▸ Keypad ▸ Customize keypad… arranges pages, rows,
columns and button size, and can show the page that fits what the cursor
is on. The layout — which pages float, where, and their sizes — is saved
as soon as it changes, so it survives even when lilydesk doesn't get to
close normally; View ▸ Reset the window layout and "Restore the default
keypad" undo it.

### Rhythm patterns

With changepitch.ly's `\music_pattern`, `pa = \music_pattern { c8. c16
c8 c4. }` names a rhythm and `\pa { es f g f }` plays those pitches in it. A
score without changepitch.ly gets lilydesk's copy (Gilles Thibault's
changePitch from the LilyPond Snippet Repository, with `\music_pattern`
added) next to it, included, with its first pattern.
The **Patterns** page of the keypad shows the patterns the file can use
(its own and its includes'), each drawn as its rhythm, engraved by
LilyPond in the score's time signature. Click one to put the selected
notes in that rhythm (`\pa { their pitches }`; a tied pair is one pitch),
or, with nothing selected, to write `\pa {  }` after the cursor. **+ New
pattern** makes one from the rhythm of the selected notes (named pb, pc…
or as you like) and puts those notes in it; the definition goes after the
file's others. `:Lily pattern pa`, `:Lily newpattern [name] [{ rhythm }]
[apply]`. A file without `\music_pattern` gets `\include
"changepitch.ly"` if that file is next to it. The note after a pattern
gets its duration written out, so it keeps its length. A new pattern's
name is never one the file already defines.

Right-click a pattern to **edit** it (its rhythm or name: uses follow a new
name) or **remove** it: where it was used, the notes it played are written
out in its rhythm, so the music doesn't change. Patterns from an include
are edited there. `:Lily editpattern pa [newname] { rhythm }`, `:Lily
removepattern pa`.

### Marks

Click a dynamic, "rit.", a tempo or rehearsal mark, an articulation, a
fingering, a slur, tie or hairpin in the score and the mark itself is
selected (the status bar says what it is), not its note:

- Delete removes just the mark;
- another dynamic replaces it (`mf` → `f`; the same one again removes it);
- ▲ ▼ ↕ (`:Lily up`, `:Lily down`, `:Lily markdir auto`) put it above or
  below the staff, or let LilyPond decide;
- ✎ (`:Lily text "a tempo"`) changes a text mark's words.

The same works from Vim with the cursor on the mark (`\mf`, `^"rit."`).

### The cursor in the score

A blue line in the score shows where the editor's cursor is: just after the
note it is on (where `:Lily note`, and typing a–g in the score, put the
next note), and the note itself is boxed. Dragging a box on the score
selects that music (visual mode in Vim): the notes of one voice, the one
nearest where you start dragging, since Vim selects one stretch of text
and voices are often written in separate variables.

**Ctrl+Tab** (or Ctrl+Shift+Tab) switches the keyboard between the editor
and the score — the one shortcut lilydesk takes from Vim.

### The edit bar and editing keys in the score

Above the score: undo, redo, select all, cut, copy, paste, then up/down a
step, up/down an octave, previous/next note, the other spelling (C♯ ⇄ D♭)
and, for a selected mark, above/below/automatic. They dim when they don't
apply to what the cursor is on (View ▸ "Edit bar above the score" hides
it). With the score focused, Ctrl+Z / Ctrl+Y (or Ctrl+Shift+Z) undo and
redo in the editor, Ctrl+A selects the music of the passage the cursor is
in (e.g. the soprano's variable), and Ctrl+X / C / V cut, copy and paste
music: copied notes go to the clipboard as text and paste after the note
at the cursor sounding as they did, whatever the octave marks around them
(`:Lily undo`, `redo`, `selectall`, `cut`, `copy`, `paste`). The left button never scrolls the
score; the wheel and Page Up/Down do (Shift+wheel: left and right,
Ctrl+wheel: zoom). A click on a staff away from any note puts the cursor
after the note before that place, so the next note you type goes there
(before a part's first note: in front of it); on a staff with no music
yet, at the end of its part.

Two buttons on the edit bar choose what a click in the score does (N in
the score switches, `:Lily enternotes on|off`):

- **Select** (the arrow): a click selects a note or puts the cursor there.
- **Enter notes** (the note with +): a click on a line or space of a staff
  puts that note there, after the note before the place clicked, with the
  key signature's sharps or flats (a ghost note under the mouse shows
  which). A note value (or the dot) chosen now is for the next note, not
  the one just entered. A click on a note still selects it.

Choosing a note value in a part with no notes yet sets it for the notes to
come and switches to Enter notes.

| Command | Does |
|---|---|
| `note g [8]`, `rest [4]` | insert after the cursor (nearest octave, key-aware) |
| `chord e` | add a note to the chord / make one |
| `pitch a` | change the note's name, nearest octave |
| `step ±n`, `octave ±n` | move by scale steps / octaves |
| `dur 8.`, `dot` | duration (also used for new notes), toggle dot |
| `sharp`, `flat`, `natural`, `respell` | accidentals, other spelling |
| `mark staccato` / `accent` / `p` / `mf` / `tie` / `slur-start` … | toggle a mark |
| `slur`, `cresc`, `decresc` | over the selection (or start one here) |
| `tuplet 3/2`, `grace`, `ottava 1` | wrap the selection |
| `key d major`, `time 3/4`, `clef bass`, `bar "|."`, `tempo 4=96`, `text "dolce" [below] [bold] [italic]` | changes here (the Lines page's text button asks for the words, above or below, bold or italic) |
| `transpose c d`, `rel2abs` | the selection, or the whole file |
| `format`, `indent` | reformat / re-indent the file (python-ly, like Frescobaldi) |
| `up`, `down`, `markdir auto` | the mark at the cursor above / below / either |
| `next`, `prev`, `delete`, `entry` | move, delete, focus the score for note entry |
| `header title "…"`, `paper a4 [landscape]`, `staffsize 18` | score settings |
| `settings`, `lyrics`, `preview auto\|always\|off` | open the forms; fast preview mode |

Example mappings for a vimrc (only active in LilyPond buffers):

    autocmd FileType lilypond nnoremap <buffer> <M-Up>   <Cmd>Lily step 1<CR>
    autocmd FileType lilypond nnoremap <buffer> <M-Down> <Cmd>Lily step -1<CR>
    autocmd FileType lilypond nnoremap <buffer> <LocalLeader>. <Cmd>Lily mark staccato<CR>

### Denemo-style keys in the score

Click a note (or `:Lily entry`): the score takes the keyboard (orange
frame) until Esc. `a`–`g` insert a note after the cursor, Shift+letter
adds it to the chord, Alt+letter changes the pitch; `0`–`6` set the
duration (whole … 64th); `.` dot; `+`/`-` sharp/flat; `'`/`,` octave;
↑/↓ step (Ctrl: octave); ←/→ previous/next in the part (← from the first
note: before it, where a note entered goes in front); Shift+←/→ select
note by note; Delete/Backspace delete; `r`
rest; `~` tie; `(` `)` slur; `<` `>` hairpins. Turn off View ▸ "Keep the
focus in the score after a click" to have clicks put the focus back in Vim
instead.

Drag a note head up or down to move it by scale steps (key-aware): a ghost
note with its new name follows the mouse, Esc cancels. It is `:Lily step n`
on that note, so `u` undoes it.

### Score settings and lyrics

"Score settings…" (`:Lily settings`) edits the title, composer and other
header fields, the paper size and the staff size; from Vim, `:Lily header
title "Minuet in G"`, `:Lily paper letter landscape`, `:Lily staffsize 18`.

The Lyrics panel (`:Lily lyrics`, or click a sung word in the score) shows
the verses of the melody at the cursor as plain text — `Twin-kle star_`
for `Twin -- kle star __` — with a syllables/notes count per verse. Apply
writes all changed verses as one undo step; "+ Verse" adds `\addlyrics`,
and emptying a verse removes it.

### Fast preview

When engraving the whole file takes more than 1.5 s, an edit first engraves
only the bars around it (from the bar before to two bars after), shown in a
strip above the score, then the whole score replaces it. `:Lily preview
auto|always|off` changes this. The preview reprints the key signature where
it starts, which LilyPond's own `showLastLength` doesn't.

## MIDI

**Playback**: ▶ on the playback bar (above the edit bar), Space in the score, Ctrl+Shift+Space
anywhere, or `:Lily play` plays the score from the note at the cursor
(MIDI ▸ Play from the start, `:Lily play start`); the same again stops
(`:Lily stop`). The notes sounding are outlined in green and kept in view.
It plays to MIDI ▸ Output: the **built-in synth** (FluidSynth with a General
MIDI soundfont, run inside lilydesk and played note by note, so playback,
MIDI thru and the piano sound at once, through PipeWire, PulseAudio or
ALSA; on Fedora `dnf install fluidsynth-libs fluid-soundfont-gm`, on
Debian/Ubuntu `apt install libfluidsynth3 fluid-soundfont-gm`; on Windows,
see below) or a MIDI port,
such as a keyboard's own sounds. Every score plays, also one without a
`\midi` block.

Beside ▶ and ■, the position slider shows how far through it is (time, and
the bar number). Click or drag it to go elsewhere, playing on from there;
⏮ (Home in the score, `:Lily rewind`) goes back to the beginning, and
`:Lily seek 12` to bar 12. After a stop or a seek, Play carries on from
there; once you move the cursor, Play starts at the cursor again.

The tempo box (♩ =) plays faster or slower than the score's tempo, also
while playing: type a number or use its arrows; the whole performance
scales, tempo changes and all, and the score itself isn't changed. ↺ goes
back to the score's tempo (`:Lily tempo 80`, `:Lily tempo score`).

**Note entry**: choose your keyboard in MIDI ▸ Input, and switch keyboard
input on or off with the keyboard button on the playback bar (MIDI ▸ MIDI
keyboard input, `:Lily midiinput on|off`). Each note or chord you play
(keys held together are one chord, so it may be spread a little) goes in
after the cursor at the entry duration, spelled for the key signature and
at the octave you played, in `\relative` music too (`:Lily keys 60 64
67`). In **Select** mode with the cursor on a note, chord or rest (or with
notes selected), what you play **replaces** it instead, keeping its
duration and marks, and the cursor moves on to the next, so you can play
over a passage note by note (`:Lily repitch 60`). It works whether Vim or
the score has the focus. A keyboard chosen once is connected again
whenever it's plugged in. The speaker button (MIDI thru, `:Lily thru`)
sounds what you play through MIDI ▸ Output, for a keyboard without its own
sound.

**Piano**: the Piano dock (View or MIDI ▸ Piano) is an on-screen keyboard,
C2 to C7: a click enters that note just as a MIDI keyboard's would (and
sounds it), Shift+click adds it to the chord at the cursor (`:Lily addkeys
64`). The playback bar can be hidden from the MIDI or View menu.

**Recording**: ● on the playback bar (MIDI ▸ Record, `:Lily record`)
counts in a bar of clicks, then takes down what you play on the MIDI
keyboard or the Piano dock, in time with the clicks, until you press it
again. It is written after the cursor (or into an empty part): rhythms
rounded to the nearest sixteenth or eighth, keys played together as
chords, gaps as rests, notes tied across bar lines, spelled for the key.
With **two hands** (on by default), notes below middle C go into the part
of the staff below, from the same moment: record both hands of a piano
piece at once. MIDI ▸ Recording sets the clicks' tempo, the rhythm grid
and two hands (`:Lily record tempo 90`, `:Lily record grid 8`,
`:Lily record hands 1`). The clicks are woodblocks on MIDI ▸ Output.

Music that is made relative where it is used, as in
`Sop = \relative c'' { \keepWithTag #'S \AllMeasures }`, is read the way
LilyPond reads it, so notes entered into its `\S { … }` phrases get the
right octaves.

**Soundfont**: MIDI ▸ Built-in synth shows what is sounding (FluidSynth
and its soundfont) and lets you choose a SoundFont of your own (.sf2 or
.sf3) instead of the one found by itself, or go back to that default
(`:Lily soundfont ~/sf/Piano.sf2`, `:Lily soundfont default`). A file
FluidSynth can't load is refused and the soundfont before stays.

**The built-in synth on Windows** is FluidSynth too. The first time it's needed, lilydesk offers to download FluidSynth's
own Windows build (LGPL-2.1, about 3 MB) and the GeneralUser GS soundfont
by S. Christian Collins (about 31 MB) into `%LOCALAPPDATA%\lilydesk` (also
MIDI ▸ Get the built-in synth…), each checked against a fixed checksum.
A FluidSynth installed already (Program Files, Scoop, Chocolatey, PATH) and a
soundfont in `C:\soundfonts` are used as they are. Until then, or if it
won't start, lilydesk plays through Windows' own GS synth, which is still
in MIDI ▸ Output.

Linux MIDI goes through the ALSA sequencer (your user needs access to
`/dev/snd/seq`, which a desktop login gives), Windows MIDI through WinMM;
neither needs anything installed for Python.

## Importing MIDI and MusicXML

File ▸ Import MIDI… (`:Lily import midi`) turns a MIDI file into LilyPond
with LilyPond's own midi2ly, as Frescobaldi does: choose how to round the
rhythms, whether to allow triplets, the key (or the file's), absolute or
relative pitches, and which tracks to take (one staff each; drum tracks
start unticked). File ▸ Import MusicXML… (`:Lily import musicxml`) does
the same for MusicXML from MuseScore, Finale, Sibelius or Dorico
(.musicxml, .xml or compressed .mxl) with musicxml2ly: voices stay voices
and parts become staves; its page layout is dropped unless you keep it.
Both are brought up to date with convert-ly, saved as a .ly file where you
choose, and opened.

## New scores and templates

File ▸ New score… (`:Lily new`) starts a score from a template: melody,
piano, voice and piano, choir (four staves or two), lead sheet, string
quartet — with the title, composer, key, time and tempo. The parts start
empty (no rests to write over); a number of empty bars (`emptyBars`,
invisible spacers beside each part) show the staves to click in, and the
music grows past them — or from one of **your** templates: File ▸ Save as a template…
keeps the file you're editing (e.g. a hymn laid out the way you like,
with its includes) in ~/.local/share/lilydesk/templates, and a new score
from it gets the new title and composer. Save it beside the files it
`\include`s. The new file opens in the editor (`:edit` in Vim); File ▸
Open… does the same for an existing one.

## Formatting: the lilypond-format Vim plugin

lilydesk's Vims load `lilydesk/vim/lilypond-format`, which works on its own
in any Vim 8+, gvim or Neovim too:

- `:LilyFormat` reformats the file (indentation, spacing, a line per
  closing brace) the way Frescobaldi's Reformat does;
- `:[range]LilyIndent` re-indents lines, using the whole file for context;
- `gq{motion}` re-indents those lines.

It uses python-ly's `ly` command (`pip install python-ly`; Frescobaldi
brings it too), following 'shiftwidth' and 'expandtab'. Options:
`g:lilypond_ly` (the command, e.g. `['python3', '-m', 'ly']`),
`g:lilypond_format_on_save`, `g:lilypond_format_gq`. With vim-plug, in
your own gvim:

    Plug 'StevenTomer/lilydesk', {'rtp': 'lilydesk/vim/lilypond-format'}

## Install on Windows

Download `lilydesk-<version>-setup.exe` (the `lilydesk-windows-installer`
artifact of a CI run) and run it: it installs for you alone, without
administrator rights, into `%LOCALAPPDATA%\Programs\lilydesk`, with its own
Neovim 0.11.6 and LilyPond 2.26.0, so nothing else is needed. The Start
menu gets lilydesk (with the editor chosen in View ▸ Editor), lilydesk
(Vim 9), for which install Vim from vim.org, and lilydesk (Qt editor);
optionally a desktop shortcut and opening .ly files with it. A LilyPond on
PATH, or `$LILYPOND`, is used instead of the bundled one. The built-in
synth offers to download FluidSynth the first time it's needed (see MIDI).

`packaging/windows/build.ps1` builds it (PyInstaller, then Inno Setup),
with Neovim and LilyPond pinned by checksum; CI builds it on every push,
installs it silently and runs `lilydesk --check` on the installed copy.

## Install on Linux

    sudo apt install neovim lilypond pipx      # Debian/Ubuntu; use your distro's packages elsewhere
    pipx install git+https://github.com/StevenTomer/lilydesk
    lilydesk --install-desktop                 # optional: adds it to the application menu
    lilydesk score.ly

View ▸ Editor (or `--editor vim|qt`) switches to your own Vim 9 (needs
`vim`) or the standard editor. Update with `pipx upgrade lilydesk`.

To work on it from a clone:

    python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
    ./lilydesk.sh examples/minuet.ly
    .venv/bin/python -m pytest tests

`:Lily engrave`, `:Lily auto [on|off]`, `:Lily sync [on|off]` and `:Lily log`
control the app from Vim, so they can go in mappings and macros. The app takes
no keyboard shortcuts of its own: every key belongs to Vim.

Your vimrc runs as if in Vim: `has('nvim')` is false inside it (only inside
it; plugins see Neovim), gvim-only `guioptions` lines are skipped, and
vim-plug uses `~/.vim/plugged`. Set `g:lilydesk_vimrc_as_vim = 0` with
`--cmd` to turn the first part off.

License: AGPL-3.0-or-later. `lilydesk/edit/lilyedit.py` and
`lilydesk/lyfiles/*.ly` come from AndroLily (see `LILYEDIT_SOURCE`).

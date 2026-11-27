# lilydesk

LilyPond editing in your own Vim, beside a linked score: Frescobaldi's
point-and-click and cursor sync, with a real (Neo)Vim as the editor, so your
vimrc, plugins and macros all work.

Status: early. Working now: embedded Neovim (your `~/.vimrc` and plugins),
engraving on save or after a pause, click a note to jump to it, cursor and
visual selection highlighted in the score, LilyPond errors in the quickfix
list (`:copen`) and as diagnostics, and WYSIWYG editing (below). Planned:
MIDI playback and input, a Frescobaldi-style Qt editor and a Vim 9 terminal
backend.

## Real Vim 9

`./lilydesk.sh --editor vim file.ly` runs your own `vim` in a terminal in
the window, with your vimrc exactly as it is (only LilyPond's syntax files
are added to 'runtimepath', and 'ttymouse' is set to sgr for the terminal).
lilydesk_vim.vim connects back over Vim's JSON channel; `:Lily` waits for
the app's answer and makes its edits before returning, so macros replay
exactly. Not yet: the system clipboard from this Vim (use Neovim, or a Vim
built with +clipboard), and Windows (needs pywinpty).

## The Frescobaldi-style editor

`./lilydesk.sh --editor qt file.ly` uses a plain Qt editor instead of Vim:
python-ly syntax colours, `\command` completion, auto-indent, wavy
underlines on LilyPond errors, and the usual shortcuts (Ctrl+O/S/N, Ctrl+Z).
Everything else — the linked score, the context bar, Denemo keys, drag,
preview, lyrics — works the same; `:Lily` commands are on Ctrl+K.

## WYSIWYG editing

Every edit is a `:Lily` command acting on the note/chord/rest under the
cursor, or on everything in the visual selection. Each is one undo step, so
`u` undoes it and macros can record it. The context bar shows the buttons
for what the cursor is on (each tooltip names its command) and re-engraves
at once.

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
| `key d major`, `time 3/4`, `clef bass`, `bar "|."`, `tempo 4=96`, `text "dolce"` | changes here |
| `transpose c d`, `rel2abs` | the selection, or the whole file |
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
↑/↓ step (Ctrl: octave); ←/→ previous/next; Delete/Backspace delete; `r`
rest; `~` tie; `(` `)` slur; `<` `>` hairpins. Turn off "Note entry in
score" to have clicks put the focus back in Vim instead.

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

## Install on Linux

    sudo apt install neovim lilypond pipx      # Debian/Ubuntu; use your distro's packages elsewhere
    pipx install git+https://github.com/StevenTomer/lilydesk
    lilydesk --install-desktop                 # optional: adds it to the application menu
    lilydesk score.ly

`--editor vim` uses your own Vim 9 instead of Neovim (needs `vim`), and
`--editor qt` a Frescobaldi-style editor. Update with `pipx upgrade lilydesk`.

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

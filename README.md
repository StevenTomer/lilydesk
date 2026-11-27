# lilydesk

LilyPond editing in your own Vim, beside a linked score: Frescobaldi's
point-and-click and cursor sync, with a real (Neo)Vim as the editor, so your
vimrc, plugins and macros all work.

Status: early. Working now: embedded Neovim (your `~/.vimrc` and plugins),
engraving on save or after a pause, click a note to jump to it, cursor and
visual selection highlighted in the score, LilyPond errors in the quickfix
list (`:copen`) and as diagnostics. The plan also covers MIDI playback and
input, WYSIWYG editing ported from AndroLily, a Frescobaldi-style Qt editor
and a Vim 9 terminal backend.

## Run from source (Linux)

    sudo apt install neovim lilypond python3-venv
    python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
    ./lilydesk.sh examples/minuet.ly

`:Lily engrave`, `:Lily auto [on|off]`, `:Lily sync [on|off]` and `:Lily log`
control the app from Vim, so they can go in mappings and macros. The app takes
no keyboard shortcuts of its own: every key belongs to Vim.

Your vimrc runs as if in Vim: `has('nvim')` is false inside it (only inside
it; plugins see Neovim), gvim-only `guioptions` lines are skipped, and
vim-plug uses `~/.vim/plugged`. Set `g:lilydesk_vimrc_as_vim = 0` with
`--cmd` to turn the first part off.

License: AGPL-3.0-or-later. `lilydesk/edit/lilyedit.py` and
`lilydesk/lyfiles/*.ly` come from AndroLily (see `LILYEDIT_SOURCE`).

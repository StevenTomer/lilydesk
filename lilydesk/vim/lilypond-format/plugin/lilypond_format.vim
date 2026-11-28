" lilypond-format: indent and reformat LilyPond files with python-ly's `ly`
" (the engine Frescobaldi uses). Works in Vim 8+, gvim and Neovim.
"
"   :LilyFormat            reformat the whole file (indent, spacing, line
"                          breaks after braces), as Frescobaldi's Reformat
"   :[range]LilyIndent     re-indent lines (default: all), using the whole
"                          file for context, so a fragment indents correctly
"   gq{motion}             re-indents those lines (via 'formatexpr')
"
" Options:
"   g:lilypond_ly              the ly command: a string, or a list such as
"                              ['python3', '-m', 'ly'] (default: 'ly')
"   g:lilypond_format_on_save  1: :LilyFormat before every write (default 0)
"   g:lilypond_format_gq       0: leave 'formatexpr' alone (default 1)
"
" The indent width follows 'shiftwidth', tabs follow 'expandtab'.

if exists('g:loaded_lilypond_format')
  finish
endif
let g:loaded_lilypond_format = 1

command! -bar LilyFormat call lilypond#format#reformat()
command! -bar -range=% LilyIndent call lilypond#format#indent(<line1>, <line2>)

augroup lilypond_format
  autocmd!
  autocmd FileType lilypond call lilypond#format#setup()
  autocmd BufWritePre *.ly,*.ily,*.lyi
        \ if get(g:, 'lilypond_format_on_save', 0) | call lilypond#format#reformat() | endif
augroup END

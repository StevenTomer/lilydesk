" lilydesk bootstrap for the embedded Neovim (nvim --embed -u <this file>).
" Loads the user's own Vim setup, then the lilydesk integration.

" 1. Make ~/.vim visible to Neovim (plugins, autoload, colors).
let s:vimdir = has('win32') ? expand('~/vimfiles') : expand('~/.vim')
if isdirectory(s:vimdir)
  execute 'set runtimepath^=' . fnameescape(s:vimdir)
  execute 'set runtimepath+=' . fnameescape(s:vimdir . '/after')
  execute 'set packpath^=' . fnameescape(s:vimdir)
endif

" LilyPond's own Vim files (syntax, indent, ftplugin), if the app found them.
if exists('g:lilydesk_lilypond_vim') && isdirectory(g:lilydesk_lilypond_vim)
  execute 'set runtimepath+=' . fnameescape(g:lilydesk_lilypond_vim)
endif

" The lilypond-format plugin (:LilyFormat, :LilyIndent, gq).
execute 'set runtimepath+=' . fnameescape(expand('<sfile>:p:h') . '/lilypond-format')

" 2. Source the user's vimrc. Lines that only gvim understands
"    (guioptions) are commented out first so they cannot raise errors.
let s:vimrc = get(g:, 'lilydesk_vimrc', '')
if empty(s:vimrc)
  for s:f in [expand('~/.vimrc'), expand('~/_vimrc'), s:vimdir . '/vimrc']
    if filereadable(s:f) | let s:vimrc = s:f | break | endif
  endfor
endif
if !empty(s:vimrc) && filereadable(s:vimrc)
  " Plugins stay in the Vim tree (vim-plug would use stdpath('data') in Neovim).
  let g:plug_home = get(g:, 'plug_home', s:vimdir . '/plugged')
  let s:lines = map(readfile(s:vimrc),
        \ {_, l -> l =~# '^\s*set\s\+guioptions' ? '" [lilydesk] ' . l : l})
  " The vimrc sees itself as running in Vim (only the vimrc, not plugins), so
  " its has('nvim') branches pick ~/.vim and never fetch a second vim-plug.
  if get(g:, 'lilydesk_vimrc_as_vim', 1)
    call map(s:lines, {_, l -> substitute(l, "has(\\s*['\"]nvim['\"]\\s*)", '0', 'g')})
  endif
  let s:tmp = tempname() . '.vim'
  call writefile(s:lines, s:tmp)
  let $MYVIMRC = s:vimrc
  execute 'source' fnameescape(s:tmp)
  call delete(s:tmp)
endif

" python-ly's ly, from lilydesk's own Python, unless the vimrc chose one.
if !exists('g:lilypond_ly') && exists('g:lilydesk_ly')
  let g:lilypond_ly = g:lilydesk_ly
endif

" 3. lilydesk integration (:Lily commands, events to the app).
execute 'source' fnameescape(expand('<sfile>:p:h') . '/lilydesk.vim')

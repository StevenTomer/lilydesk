" lilydesk bootstrap for the embedded Neovim (nvim --embed -u <this file>).
" Loads the user's own Vim setup, then the lilydesk integration.

" 1. Make ~/.vim visible to Neovim (plugins, autoload, colors).
let s:vimdir = has('win32') ? expand('~/vimfiles') : expand('~/.vim')
if isdirectory(s:vimdir)
  execute 'set runtimepath^=' . fnameescape(s:vimdir)
  execute 'set runtimepath+=' . fnameescape(s:vimdir . '/after')
  execute 'set packpath^=' . fnameescape(s:vimdir)
endif

" 2. Source the user's vimrc. Lines that only gvim understands
"    (guioptions) are commented out first so they cannot raise errors.
let s:vimrc = get(g:, 'lilydesk_vimrc', '')
if empty(s:vimrc)
  for s:f in [expand('~/.vimrc'), expand('~/_vimrc'), s:vimdir . '/vimrc']
    if filereadable(s:f) | let s:vimrc = s:f | break | endif
  endfor
endif
if !empty(s:vimrc) && filereadable(s:vimrc)
  let s:lines = map(readfile(s:vimrc),
        \ {_, l -> l =~# '^\s*set\s\+guioptions' ? '" [lilydesk] ' . l : l})
  let s:tmp = tempname() . '.vim'
  call writefile(s:lines, s:tmp)
  let $MYVIMRC = s:vimrc
  execute 'source' fnameescape(s:tmp)
  call delete(s:tmp)
endif

" 3. lilydesk integration (:Lily commands, events to the app).
execute 'source' fnameescape(expand('<sfile>:p:h') . '/lilydesk.vim')

" lilydesk integration for Neovim. g:lilydesk_chan is set by the app
" (the RPC channel of the embedding process) before this file is sourced.

" :Lily <op> [args] - every app action, usable in mappings and macros.
function! LilydeskComplete(arglead, cmdline, pos) abort
  return filter(copy(get(g:, 'lilydesk_ops', [])), 'v:val =~# "^" . a:arglead')
endfunction
" From visual mode, `:` inserts '<,'> : the selection goes with the command.
function! LilydeskSelection(range) abort
  if a:range == 0
    return v:null
  endif
  let a = getcharpos("'<")
  let b = getcharpos("'>")
  if visualmode() ==# 'V'
    let a[2] = 1
    let b[2] = strchars(getline(b[1]))
  endif
  return [[a[1] - 1, a[2] - 1], [b[1] - 1, max([0, min([b[2], strchars(getline(b[1]))]) - 1])]]
endfunction
command! -range -nargs=+ -complete=customlist,LilydeskComplete Lily
      \ call rpcrequest(g:lilydesk_chan, 'lily', <q-args>, LilydeskSelection(<range>))

augroup lilydesk
  autocmd!
  autocmd CursorMoved,CursorMovedI * call rpcnotify(g:lilydesk_chan, 'cursor',
        \ bufnr(), line('.') - 1, charcol('.') - 1)
  autocmd ModeChanged * call rpcnotify(g:lilydesk_chan, 'mode', mode())
  autocmd BufWritePost * call rpcnotify(g:lilydesk_chan, 'saved', bufnr(), expand('<afile>:p'))
  autocmd BufEnter * call rpcnotify(g:lilydesk_chan, 'bufenter', bufnr(), expand('<afile>:p'))
augroup END

" Apply hunks as ONE undo step. hunks: [[l0, c0, l1, c1, [lines]], ...] in
" byte positions, sorted from last to first so earlier edits keep positions.
lua << LUA
function _G.lilydesk_apply(buf, hunks)
  for i, h in ipairs(hunks) do
    if i > 1 then vim.cmd('silent! undojoin') end
    vim.api.nvim_buf_set_text(buf, h[1], h[2], h[3], h[4], h[5])
  end
end
LUA

" Highlights the app draws in the buffer (the note under the score cursor,
" playback). `default` so a colorscheme or vimrc can override them.
function! s:Colors() abort
  highlight default LilydeskScore guibg=#5a3a10 gui=bold
  highlight default LilydeskPlay guibg=#1f4f2f
endfunction
call s:Colors()
augroup lilydesk_colors
  autocmd!
  autocmd ColorScheme * call s:Colors()
augroup END

" Clipboard through the app (works on Wayland, X11 and Windows without
" xclip/wl-clipboard/win32yank), unless the vimrc chose a provider.
if !exists('g:clipboard')
  let g:clipboard = {
        \ 'name': 'lilydesk',
        \ 'copy': {
        \   '+': {lines, regtype -> rpcnotify(g:lilydesk_chan, 'clip_set', '+', lines, regtype)},
        \   '*': {lines, regtype -> rpcnotify(g:lilydesk_chan, 'clip_set', '*', lines, regtype)},
        \ },
        \ 'paste': {
        \   '+': {-> rpcrequest(g:lilydesk_chan, 'clip_get', '+')},
        \   '*': {-> rpcrequest(g:lilydesk_chan, 'clip_get', '*')},
        \ },
        \ }
endif

" Re-attach after :e! and similar (Neovim detaches buffer updates on reload).
augroup lilydesk_reload
  autocmd!
  autocmd BufReadPost * call rpcnotify(g:lilydesk_chan, 'bufenter', bufnr(), expand('<afile>:p'))
augroup END

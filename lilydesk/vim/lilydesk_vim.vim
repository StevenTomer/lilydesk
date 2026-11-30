" lilydesk integration for the user's own Vim 9 (sourced with -S after the
" vimrc, so the vimrc runs untouched). Talks to the app over a JSON channel.
" g:lilydesk_port and g:lilydesk_token come from --cmd.

if !exists('g:lilydesk_port') || !has('channel')
  finish
endif

" python-ly's ly (for :LilyFormat), from lilydesk's own Python, unless the
" vimrc chose one.
if !exists('g:lilypond_ly') && exists('g:lilydesk_ly')
  let g:lilypond_ly = g:lilydesk_ly
endif

" The embedding terminal speaks SGR mouse reports.
if exists('+ttymouse')        " (not in Windows' console Vim)
  set ttymouse=sgr
endif

let s:ch = ch_open('127.0.0.1:' . g:lilydesk_port, {'mode': 'json', 'waittime': 5000})
let s:attached = {}
let s:music_ext = '\v\.(ly|ily|lyi)$'

function! s:Send(msg) abort
  if ch_status(s:ch) ==# 'open'
    call ch_sendexpr(s:ch, a:msg)
  endif
endfunction

function! s:IsMusic(buf) abort
  return getbufvar(a:buf, '&filetype') ==# 'lilypond' || bufname(a:buf) =~? s:music_ext
endfunction

" Buffer changes: lines [start, end) of the old text became these lines.
function! s:Listener(bufnr, start, end, added, changes) abort
  call s:Send(['lines', a:bufnr, a:start - 1, a:end - 1,
        \ getbufline(a:bufnr, a:start, a:end - 1 + a:added),
        \ getbufvar(a:bufnr, 'changedtick')])
endfunction

function! s:Attach(buf) abort
  if !s:IsMusic(a:buf)
    return
  endif
  if !has_key(s:attached, a:buf)
    let s:attached[a:buf] = listener_add(function('s:Listener'), a:buf)
  endif
  call s:Send(['lines', a:buf, 0, -1, getbufline(a:buf, 1, '$'), getbufvar(a:buf, 'changedtick')])
  call s:Send(['bufenter', a:buf, fnamemodify(bufname(a:buf), ':p')])
  call s:Cursor()
endfunction

function! s:Cursor() abort
  call s:Send(['cursor', bufnr(), line('.') - 1, charcol('.') - 1])
endfunction

augroup lilydesk
  autocmd!
  autocmd BufEnter,BufReadPost,FileType * call s:Attach(bufnr())
  autocmd CursorMoved,CursorMovedI * call s:Cursor()
  autocmd ModeChanged * call s:Send(['mode', mode()])
  autocmd BufWritePost * call s:Send(['saved', bufnr(), expand('<afile>:p')])
  autocmd VimLeavePre * call ch_close(s:ch)
augroup END

call s:Send(['hello', g:lilydesk_token])
call s:Attach(bufnr())

" -- :Lily ---------------------------------------------------------------
function! LilydeskComplete(arglead, cmdline, pos) abort
  return filter(copy(get(g:, 'lilydesk_ops', [])), 'v:val =~# "^" . a:arglead')
endfunction

function! s:Selection(range) abort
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

" Synchronous, so a macro's next keys see the edit: the app answers with the
" edits to make, and they are made before this returns.
function! s:Lily(args, range) abort
  call listener_flush()
  let r = ch_evalexpr(s:ch, ['lily', a:args, s:Selection(a:range),
        \ [line('.') - 1, charcol('.') - 1]], {'timeout': 30000})
  if type(r) == v:t_dict && has_key(r, 'error')
    echohl ErrorMsg | echomsg 'Lily: ' . r.error | echohl None
    return
  endif
  if type(r) == v:t_dict && has_key(r, 'actions')
    call LilydeskDo(r.actions)
  endif
endfunction
command! -range -nargs=+ -complete=customlist,LilydeskComplete Lily call s:Lily(<q-args>, <range>)

" -- what the app asks for --------------------------------------------------
" actions: ['replace', first, last, lines] (0-based lines first..last become
" lines), ['cursor', line, col], ['select', [l, c], [l, c]] — all one undo step.
function! LilydeskDo(actions) abort
  let first = 1
  for a in a:actions
    if a[0] ==# 'replace'
      if !first
        silent! undojoin
      endif
      let first = 0
      let [l0, l1, lines] = a[1:3]
      let old = l1 - l0 + 1
      let new = len(lines)
      if new >= old
        call setline(l0 + 1, lines[: old - 1])
        if new > old
          call append(l0 + old, lines[old :])
        endif
      else
        if new > 0
          call setline(l0 + 1, lines)
        endif
        silent call deletebufline('%', l0 + 1 + new, l0 + old)
      endif
    elseif a[0] ==# 'undo'
      silent undo
    elseif a[0] ==# 'redo'
      silent redo
    elseif a[0] ==# 'cursor'
      " Put the cursor there (in visual mode it would stretch the selection).
      if mode() =~# "^[vV\<C-v>sS\<C-s>]"
        execute "normal! \<Esc>"
      endif
      call setcursorcharpos(a[1] + 1, a[2] + 1)
    elseif a[0] ==# 'select'
      execute "normal! \<Esc>"
      call setcursorcharpos(a[1][0] + 1, a[1][1] + 1)
      normal! v
      call setcursorcharpos(a[2][0] + 1, a[2][1] + 1)
    endif
  endfor
  call listener_flush()
  redraw
  return 1
endfunction

function! LilydeskEdit(path) abort
  execute 'confirm edit' fnameescape(a:path)
  redraw
endfunction

function! LilydeskSel() abort
  if mode() !~# "^[vV\<C-v>]"
    return v:null
  endif
  let a = getcharpos('v')
  let b = getcharpos('.')
  let pa = [a[1] - 1, a[2] - 1]
  let pb = [b[1] - 1, b[2] - 1]
  return pa[0] < pb[0] || (pa[0] == pb[0] && pa[1] <= pb[1]) ? [pa, pb] : [pb, pa]
endfunction

" Highlights from the app (score cursor, playback): text properties.
function! LilydeskHl(buf, ns, ranges, group) abort
  let type = 'lilydesk_' . a:ns
  if empty(prop_type_get(type))
    call prop_type_add(type, {'highlight': a:group, 'priority': 200})
  endif
  call prop_remove({'type': type, 'bufnr': a:buf, 'all': 1})
  for r in a:ranges
    let l0 = getbufline(a:buf, r[0] + 1)
    let l1 = getbufline(a:buf, r[2] + 1)
    if empty(l0) || empty(l1)
      continue
    endif
    let c0 = byteidx(l0[0], r[1]) + 1
    let c1 = byteidx(l1[0], r[3]) + 1
    if c0 > 0 && c1 > 0
      silent! call prop_add(r[0] + 1, c0, {'type': type, 'bufnr': a:buf,
            \ 'end_lnum': r[2] + 1, 'end_col': c1})
    endif
  endfor
endfunction

function! LilydeskDiag(buf, items) abort
  call setqflist([], 'r', {'title': 'LilyPond', 'items': map(copy(a:items),
        \ {_, d -> {'bufnr': a:buf, 'lnum': d.line + 1, 'col': d.col + 1,
        \           'text': d.message, 'type': d.severity ==# 'error' ? 'E' : 'W'}})})
endfunction

function! s:Colors() abort
  highlight default LilydeskScore ctermbg=94 guibg=#5a3a10 cterm=bold gui=bold
  highlight default LilydeskPlay ctermbg=22 guibg=#1f4f2f
endfunction
call s:Colors()
autocmd lilydesk ColorScheme * call s:Colors()

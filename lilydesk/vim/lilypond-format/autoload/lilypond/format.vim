" lilypond-format: see plugin/lilypond_format.vim.

function! lilypond#format#setup() abort
  if get(g:, 'lilypond_format_gq', 1)
    setlocal formatexpr=lilypond#format#formatexpr()
    let b:undo_ftplugin = (exists('b:undo_ftplugin') ? b:undo_ftplugin . '|' : '')
          \ . 'setlocal formatexpr<'
  endif
endfunction

" ly <command> on the whole buffer; returns its output lines, or v:null
" (with the error shown) if it failed.
function! s:Run(command) abort
  let ly = get(g:, 'lilypond_ly', 'ly')
  let cmd = type(ly) == v:t_list ? copy(ly) : [ly]
  if !executable(cmd[0])
    echohl ErrorMsg
    echomsg 'lilypond-format: ' . cmd[0] . ' not found (install python-ly, or set g:lilypond_ly)'
    echohl None
    return v:null
  endif
  let width = shiftwidth()
  let tmp = tempname() . '.ly'
  call writefile(getline(1, '$'), tmp)
  let cmd += ['-d', 'indent-width=' . width, '-d', 'indent-tabs=' . (&expandtab ? 'false' : 'true'),
        \ a:command, tmp]
  let out = systemlist(join(map(cmd, 'shellescape(v:val)'), ' '))
  let failed = v:shell_error
  call delete(tmp)
  if failed
    echohl ErrorMsg
    echomsg 'lilypond-format: ' . join(out, ' ')
    echohl None
    return v:null
  endif
  return out
endfunction

" Replace lines first..last with new, touching only the lines that differ
" (so marks and folds elsewhere stay), as one undo step.
function! s:Replace(first, last, new) abort
  let old = getline(a:first, a:last)
  let n = min([len(old), len(a:new)])
  let head = 0
  while head < n && old[head] ==# a:new[head]
    let head += 1
  endwhile
  let tail = 0
  while tail < n - head && old[-1 - tail] ==# a:new[-1 - tail]
    let tail += 1
  endwhile
  let olds = old[head : len(old) - 1 - tail]
  let news = a:new[head : len(a:new) - 1 - tail]
  if empty(olds) && empty(news)
    return 0
  endif
  let at = a:first + head
  let k = min([len(olds), len(news)])
  if k > 0
    call setline(at, news[: k - 1])
  endif
  if len(news) > k
    call append(at + k - 1, news[k :])
  elseif len(olds) > k
    silent execute (at + k) . ',' . (at + len(olds) - 1) . 'delete _'
  endif
  return 1
endfunction

function! lilypond#format#reformat() abort
  let out = s:Run('reformat')
  if out is v:null
    return
  endif
  " ly ends the file with a newline; a trailing empty item is not a line.
  if !empty(out) && out[-1] ==# '' && getline('$') !=# ''
    call remove(out, -1)
  endif
  let view = winsaveview()
  if s:Replace(1, line('$'), out)
    call winrestview(view)
  endif
endfunction

function! lilypond#format#indent(first, last) abort
  let out = s:Run('indent')
  if out is v:null
    return
  endif
  if len(out) < line('$')
    return   " indent never changes the line count; something is off
  endif
  let view = winsaveview()
  call s:Replace(a:first, a:last, out[a:first - 1 : a:last - 1])
  call winrestview(view)
endfunction

" gq: re-indent the lines (music has no paragraphs to reflow). In insert
" mode (automatic formatting while typing) let Vim do its usual thing.
function! lilypond#format#formatexpr() abort
  if mode() =~# '[iR]'
    return 1
  endif
  call lilypond#format#indent(v:lnum, v:lnum + v:count - 1)
  return 0
endfunction

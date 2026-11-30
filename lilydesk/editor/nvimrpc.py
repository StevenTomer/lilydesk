"""Minimal msgpack-RPC client for `nvim --embed`, driven by the Qt event loop.

pynvim brings its own asyncio/greenlet loop, which fights Qt's; the protocol is
small enough to speak directly over QProcess pipes.

    [0, msgid, method, params]   request
    [1, msgid, error, result]    response
    [2, method, params]          notification
"""
from __future__ import annotations

import os
import sys
from typing import Any, Callable

import msgpack
from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal


class NvimError(Exception):
    pass


class NvimClient(QObject):
    notification = pyqtSignal(str, list)
    exited = pyqtSignal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.readyReadStandardError.connect(self._stderr)
        self.proc.finished.connect(lambda code, _status: self.exited.emit(code))
        self._unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)
        self._next_id = 1
        self._callbacks: dict[int, Callable[[Any, Any], None] | None] = {}
        self._sync_results: dict[int, tuple[Any, Any]] = {}
        self._pending_notifications: list[tuple[str, list]] = []
        self._in_sync = 0
        # name -> handler(args) -> result, for rpcrequest() calls from Vim
        self.request_handlers: dict[str, Callable[[list], Any]] = {}

    # -- process ----------------------------------------------------------
    def start(self, nvim: str, args: list[str], env: dict[str, str] | None = None,
              cwd: str | None = None) -> None:
        if env:
            penv = QProcessEnvironment.systemEnvironment()
            for k, v in env.items():
                penv.insert(k, v)
            self.proc.setProcessEnvironment(penv)
        if cwd:
            self.proc.setWorkingDirectory(cwd)
        self.proc.start(nvim, ["--embed", *args])
        if not self.proc.waitForStarted(10000):
            raise NvimError(f"could not start {nvim}: {self.proc.errorString()}")

    def stop(self) -> None:
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.finished.disconnect()
            self.proc.kill()
            self.proc.waitForFinished(2000)

    # -- sending ----------------------------------------------------------
    def _send(self, obj) -> None:
        self.proc.write(msgpack.packb(obj, use_bin_type=True))

    def request(self, method: str, *params, callback: Callable[[Any, Any], None] | None = None) -> None:
        """Asynchronous request; callback(error, result) is optional."""
        msgid = self._next_id
        self._next_id += 1
        self._callbacks[msgid] = callback
        self._send([0, msgid, method, list(params)])

    def notify(self, method: str, *params) -> None:
        self._send([2, method, list(params)])

    def call(self, method: str, *params, timeout_ms: int = 5000):
        """Blocking request. Nvim may send other messages meanwhile; requests
        from Vim are answered, notifications are queued until we return."""
        msgid = self._next_id
        self._next_id += 1
        self._callbacks[msgid] = None
        self._send([0, msgid, method, list(params)])
        self._in_sync += 1
        try:
            while msgid not in self._sync_results:
                if not self.proc.waitForReadyRead(timeout_ms):
                    if msgid in self._sync_results:
                        break
                    raise NvimError(f"timeout waiting for {method}")
                self._read()
        finally:
            self._in_sync -= 1
        err, result = self._sync_results.pop(msgid)
        if not self._in_sync:
            self._flush_notifications()
        if err:
            raise NvimError(err[1] if isinstance(err, list) and len(err) > 1 else str(err))
        return result

    def lua(self, code: str, *args):
        return self.call("nvim_exec_lua", code, list(args))

    # -- receiving --------------------------------------------------------
    def _stderr(self) -> None:
        data = bytes(self.proc.readAllStandardError()).decode(errors="replace")
        if data.strip():
            sys.stderr.write("[nvim] " + data)

    def _read(self) -> None:
        self._unpacker.feed(bytes(self.proc.readAllStandardOutput()))
        for msg in self._unpacker:
            kind = msg[0]
            if kind == 1:
                _, msgid, err, result = msg
                if msgid in self._callbacks:
                    cb = self._callbacks.pop(msgid)
                    if cb is None:
                        self._sync_results[msgid] = (err, result)
                    else:
                        cb(err, result)
            elif kind == 2:
                _, method, params = msg
                if self._in_sync:
                    self._pending_notifications.append((method, params))
                else:
                    self.notification.emit(method, params)
            elif kind == 0:
                _, msgid, method, params = msg
                self._answer(msgid, method, params)

    def _answer(self, msgid, method, params) -> None:
        handler = self.request_handlers.get(method)
        if handler is None:
            self._send([1, msgid, f"lilydesk: no handler for {method}", None])
            return
        try:
            result = handler(params)
        except Exception as e:  # report the error inside Vim
            self._send([1, msgid, f"{type(e).__name__}: {e}", None])
        else:
            self._send([1, msgid, None, result])

    def _flush_notifications(self) -> None:
        while self._pending_notifications:
            method, params = self._pending_notifications.pop(0)
            self.notification.emit(method, params)


def find_nvim() -> str:
    exe = "nvim.exe" if os.name == "nt" else "nvim"
    here = os.path.dirname(os.path.abspath(__file__))
    bundled = os.path.join(here, "..", "..", ".tools", "nvim", "bin", exe)
    if os.path.exists(bundled):
        return os.path.normpath(bundled)
    from shutil import which
    from ..frozen import bundled
    return which(exe) or bundled("nvim", "bin", exe) or exe

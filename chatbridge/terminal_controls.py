"""Controles de tecla limitados al terminal de la ejecución actual."""

from __future__ import annotations

import asyncio
import os
import sys

try:
    import termios
    import tty
except ImportError:  # pragma: no cover - disponible en Linux/macOS
    termios = None
    tty = None


class TerminalKeyControls:
    """Lee P/R/F solo desde el TTY de ChatBridge y restaura su modo al salir."""

    def __init__(self, on_pause, on_resume, on_finish, *, input_stream=None, output=print):
        self.input_stream = input_stream or sys.stdin
        self.output = output
        self._callbacks = {"p": on_pause, "r": on_resume, "f": on_finish}
        self._loop = None
        self._descriptor = None
        self._original_mode = None
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> bool:
        if termios is None or tty is None or not self.input_stream.isatty():
            return False
        try:
            self._descriptor = self.input_stream.fileno()
            self._original_mode = termios.tcgetattr(self._descriptor)
            tty.setcbreak(self._descriptor)
            self._loop = asyncio.get_running_loop()
            self._loop.add_reader(self._descriptor, self._read_available)
        except (OSError, ValueError, RuntimeError, termios.error):
            self._restore_mode()
            return False
        self._active = True
        self.output("Controles en este terminal: P pausa · R reanuda · F finalización segura · Ctrl+C también finaliza.")
        return True

    def _read_available(self) -> None:
        if self._descriptor is None:
            return
        try:
            data = os.read(self._descriptor, 128)
        except OSError:
            self.close()
            return
        for value in data:
            self.dispatch_key(chr(value))

    def dispatch_key(self, value: str) -> bool:
        callback = self._callbacks.get(value.lower()) if len(value) == 1 else None
        if callback is None:
            return False
        callback()
        return True

    def close(self) -> None:
        if self._loop is not None and self._descriptor is not None:
            try:
                self._loop.remove_reader(self._descriptor)
            except (RuntimeError, ValueError):
                pass
        self._active = False
        self._restore_mode()
        self._loop = None
        self._descriptor = None
        self._original_mode = None

    def _restore_mode(self) -> None:
        if termios is not None and self._descriptor is not None and self._original_mode is not None:
            try:
                termios.tcsetattr(self._descriptor, termios.TCSADRAIN, self._original_mode)
            except (OSError, termios.error, ValueError):
                pass

    def __enter__(self) -> TerminalKeyControls:
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

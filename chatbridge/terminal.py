"""Helpers para imprimir texto no confiable sin secuencias de control del terminal."""

from __future__ import annotations

import re


_TERMINAL_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[P^_].*?\x1b\\|[@-_])"
    r"|\x9b[0-?]*[ -/]*[@-~]|\x9d.*?(?:\x07|\x9c)",
    re.DOTALL,
)


def sanitize_terminal_text(value: object, *, allow_newlines: bool = False) -> str:
    """Elimina secuencias ANSI/OSC y controles C0/C1 de texto dinámico."""
    text = _TERMINAL_ESCAPE.sub("", str(value)).replace("\r\n", "\n").replace("\r", " ")
    safe: list[str] = []
    for character in text:
        codepoint = ord(character)
        if character == "\n" and allow_newlines:
            safe.append(character)
        elif codepoint < 0x20 or 0x7F <= codepoint <= 0x9F:
            safe.append(" ")
        else:
            safe.append(character)
    return "".join(safe)

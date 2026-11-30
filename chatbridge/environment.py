"""Detección de herramientas instaladas sin acceder a secretos.

Este módulo solo consulta versiones, opciones de ayuda y estados resumidos de
autenticación. No lee ni muestra tokens, cookies o historiales de conversación.
"""

from __future__ import annotations

import json
import importlib.util
import importlib.metadata
import os
import platform
import stat
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Sequence

from .terminal import sanitize_terminal_text
from .config import setup_config_path
from .persistence import state_directory


def first_line(command: Sequence[str], *, timeout: float = 3.0) -> str:
    """Devuelve la primera línea de salida, o ``no disponible``."""
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "no disponible"
    output = result.stdout or result.stderr
    return next((line.strip() for line in output.splitlines() if line.strip()), "no disponible")


def supports_option(command: Sequence[str], option: str, *, timeout: float = 3.0) -> bool:
    """Comprueba una opción de ayuda sin imprimir ni guardar el texto."""
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return option in f"{result.stdout}\n{result.stderr}"


def auth_summary(command: Sequence[str]) -> str:
    """Resume estado de autenticación sin devolver la salida del comando."""
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "no verificable"

    # Solo se inspecciona texto en memoria. Nunca se imprime ni se persiste.
    output = f"{result.stdout}\n{result.stderr}".lower()
    if "invalid" in output and "token" in output:
        return "credencial inválida"
    if "logged in using" in output or "logged in to github.com" in output:
        return "autenticado" if result.returncode == 0 else "no autenticado"
    if "not logged in" in output or "failed to log in" in output:
        return "no autenticado"
    return "no verificable"


def configured_codex_defaults() -> tuple[str, str]:
    """Lee solo el modelo y el esfuerzo configurados, sin alterar el archivo."""
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    try:
        settings = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return "no detectado", "no detectado"
    model = settings.get("model", "predeterminado")
    effort = settings.get("model_reasoning_effort", "predeterminado")
    return str(model), str(effort)


def hyprland_workspace_query() -> str:
    """Informa si el socket permite consultar workspaces; no cambia el foco."""
    if not shutil.which("hyprctl"):
        return "hyprctl no disponible"
    try:
        result = subprocess.run(
            ["hyprctl", "-j", "workspaces"],
            check=False,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if result.returncode != 0:
            return "socket no disponible"
        workspaces = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return "socket no disponible"
    ids = {workspace.get("id") for workspace in workspaces if isinstance(workspace, dict)}
    return "workspace 5 detectado" if 5 in ids else "workspace 5 no detectado"


def browser_binary() -> str | None:
    """Localiza un navegador disponible sin iniciarlo ni abrir perfiles."""
    for name in ("brave", "brave-browser", "chromium", "chromium-browser"):
        candidate = shutil.which(name)
        if candidate:
            return candidate
    return None


def private_config_status(path: Path | None = None) -> str:
    """Comprueba ubicación, tipo y permisos sin leer la configuración."""
    target = path or setup_config_path()
    try:
        if target.is_symlink():
            return "enlace simbólico; no verificada"
        info = target.stat()
    except FileNotFoundError:
        return "no existe todavía"
    except OSError:
        return "no accesible"
    if not stat.S_ISREG(info.st_mode):
        return "no es un archivo regular"
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
        return "presente, permisos o propietario por revisar"
    return "presente, propietario actual y permisos 0600"


def recovery_status(directory: Path | None = None) -> str:
    """Comprueba disponibilidad de metadatos de recuperación sin leer su contenido."""
    target = directory or state_directory()
    try:
        if target.is_symlink():
            return "ruta no segura"
        if not target.exists():
            return "disponible; todavía no hay estado guardado"
        if not target.is_dir():
            return "ruta no disponible"
        if stat.S_IMODE(target.stat().st_mode) & 0o077:
            return "permisos privados por revisar"
        count = sum(1 for path in target.glob("*.json") if path.is_file() and not path.is_symlink())
    except OSError:
        return "no accesible"
    return f"disponible; {count} sesión(es) local(es)"


def detect_environment(*, config_path: Path | None = None) -> dict[str, str]:
    """Recoge un resumen local apto para imprimir y adjuntar a documentación."""
    try:
        release = platform.freedesktop_os_release()
        operating_system = f"{release.get('PRETTY_NAME', platform.system())} ({release.get('VERSION_ID', 'versión desconocida')})"
    except (OSError, AttributeError):
        operating_system = platform.system()

    wayland = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" and bool(
        os.environ.get("WAYLAND_DISPLAY")
    )
    browser = browser_binary()
    codex = shutil.which("codex")
    git = shutil.which("git")
    gh = shutil.which("gh")
    uv = shutil.which("uv")
    codex_model, codex_effort = configured_codex_defaults()
    codex_exec = [codex, "exec", "--help"] if codex else []
    codex_resume = [codex, "exec", "resume", "--help"] if codex else []

    return {
        "system": operating_system,
        "kernel": platform.release(),
        "wayland": "sí" if wayland else "no detectado",
        "hyprland": first_line(["Hyprland", "--version"]),
        "hyprland_workspaces": hyprland_workspace_query(),
        "playwright": _playwright_version(),
        "browser": first_line([browser, "--version"]) if browser else "Brave/Chromium no instalado",
        "python": platform.python_version(),
        "python_venv": "disponible" if importlib.util.find_spec("venv") else "no disponible",
        "python_pip": first_line([sys.executable, "-m", "pip", "--version"]),
        # A mise shim may install a missing tool when executed, so only inspect its path.
        "uv": "shim de mise detectado; versión no verificada" if uv else "no instalado",
        "codex_cli": first_line([codex, "--version"]) if codex else "no instalado",
        "codex_auth": auth_summary([codex, "login", "status"]) if codex else "no verificable",
        "codex_model": f"{codex_model} (preferencia declarativa)",
        "codex_reasoning": f"{codex_effort} (preferencia declarativa)",
        "supervisor_model": "el valor configurado es declarativo; no se verifica ni cambia aquí",
        "codex_jsonl": "sí" if codex and supports_option(codex_exec, "--json") else "no detectado",
        "codex_final_output_file": "sí" if codex and supports_option(codex_exec, "--output-last-message") else "no detectado",
        "codex_resume": "sí" if codex and supports_option(codex_resume, "--json") and supports_option(codex_resume, "--output-last-message") else "no detectado",
        "git": first_line([git, "--version"]) if git else "no instalado",
        "github_cli": first_line([gh, "--version"]) if gh else "no instalado",
        "github_auth": auth_summary([gh, "auth", "status"]) if gh else "no verificable",
        "private_config": private_config_status(config_path),
        "session_recovery": recovery_status(),
    }


def _playwright_version() -> str:
    if importlib.util.find_spec("playwright") is None:
        return "no instalado en este Python"
    try:
        return f"disponible ({importlib.metadata.version('playwright')})"
    except importlib.metadata.PackageNotFoundError:
        return "módulo disponible; versión no detectada"


def main(config_path: Path | None = None) -> None:
    for name, value in detect_environment(config_path=config_path).items():
        print(f"{sanitize_terminal_text(name)}: {sanitize_terminal_text(value)}")


if __name__ == "__main__":
    main()

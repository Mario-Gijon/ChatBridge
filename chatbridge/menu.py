"""Menú local breve que reutiliza los comandos ya disponibles."""

from __future__ import annotations

from pathlib import Path
import sys

from .config import ChatBridgeConfig, ConfigurationError, default_config_path, load_config, setup_config_path
from .demo import main as run_demo
from .environment import detect_environment
from .runtime import main_configured_session, main_resume_session, main_list_sessions
from .setup import main_setup
from .terminal import sanitize_terminal_text


def print_diagnostics(output=print, *, config_path: Path | None = None) -> None:
    output("Diagnóstico local de ChatBridge (no inicia modelos ni imprime credenciales)")
    for name, value in detect_environment(config_path=config_path).items():
        output(f"{sanitize_terminal_text(name)}: {sanitize_terminal_text(value)}")


def _configured_session(config_override: Path | None, project_root: Path, output=print) -> int:
    target = config_override or default_config_path(project_root)
    try:
        config = load_config(target)
    except ConfigurationError as error:
        print(f"Configuración inválida: {sanitize_terminal_text(error)}", file=sys.stderr)
        return 2
    if config.supervisor_adapter == "mock":
        output("Configuración guardada. El supervisor mock se reserva al demo y no se combina con Codex real.")
        output("Configura un supervisor web expresamente autorizado antes de iniciar una sesión real.")
        return 0
    return main_configured_session(config)


def _resume_session(config_override: Path | None, project_root: Path, input_fn, output) -> int:
    result = main_list_sessions()
    if result != 0:
        return result
    try:
        session_id = input_fn("ID de la sesión que quieres recuperar: ").strip()
    except (EOFError, KeyboardInterrupt):
        output("Recuperación cancelada; no se inició Codex.")
        return 1
    if not session_id:
        output("No se indicó una sesión.")
        return 1
    target = config_override or default_config_path(project_root)
    try:
        config = load_config(target)
    except ConfigurationError as error:
        print(f"Configuración inválida: {sanitize_terminal_text(error)}", file=sys.stderr)
        return 2
    return main_resume_session(config, session_id)


def _demo_config() -> ChatBridgeConfig:
    working = Path.cwd().resolve()
    return ChatBridgeConfig(
        working_directory=working,
        authorized_repositories=(working,),
        supervisor_adapter="mock",
        supervisor_model="Instant",
        codex_model=None,
        codex_reasoning_effort=None,
        preferred_workspace=5,
        max_exchanges=0,
    )


def interactive_menu(
    *,
    config_path: Path | None = None,
    project_root: Path | None = None,
    input_fn=input,
    output=print,
) -> int:
    """Presenta las opciones de usuario; sin argumentos, solo abre este menú."""
    root = (project_root or Path(__file__).resolve().parent.parent).resolve()
    while True:
        output("")
        output("ChatBridge")
        output("1. Iniciar proyecto nuevo")
        output("2. Continuar proyecto existente")
        output("3. Recuperar sesión interrumpida")
        output("4. Consultar sesiones anteriores")
        output("5. Configuración")
        output("6. Ejecutar demostración")
        output("7. Diagnóstico del entorno")
        output("0. Salir")
        try:
            choice = input_fn("Selecciona una opción: ").strip()
        except (EOFError, KeyboardInterrupt):
            output("Saliendo de ChatBridge.")
            return 0

        if choice == "0":
            return 0
        if choice in {"1", "2", "5"}:
            result = main_setup(config_path, new_project=choice == "1")
            if result != 0:
                continue
            if choice in {"1", "2"}:
                return _configured_session(config_path or setup_config_path(), root, output)
            continue
        if choice == "3":
            return _resume_session(config_path, root, input_fn, output)
        if choice == "4":
            main_list_sessions()
            continue
        if choice == "6":
            return run_demo(_demo_config())
        if choice == "7":
            print_diagnostics(output, config_path=config_path)
            continue
        output("Opción no válida; elige una opción del menú.")


__all__ = ["interactive_menu", "print_diagnostics"]

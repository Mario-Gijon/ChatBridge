"""Comandos locales de ChatBridge."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

from .config import ConfigurationError, default_config_path, load_config
from .codex import run_read_only_test
from .demo import main as run_demo
from .integration import main_read_only_web_test
from .environment import main as run_diagnostics
from .menu import interactive_menu
from .runtime import (
    main_configured_session,
    main_list_sessions,
    main_resume_session,
    main_session_status,
    run_local_web_demo,
)
from .setup import main_setup
from . import __version__


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Prototipo local de intercambio ChatBridge")
    parser.add_argument("--version", action="version", version=f"ChatBridge {__version__}")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--setup", action="store_true", help="prepara o reutiliza una configuración local privada")
    modes.add_argument("--demo", action="store_true", help="ejecuta varios intercambios simulados")
    modes.add_argument("--demo-web", action="store_true", help="integra una página local temporal con el desarrollador simulado")
    modes.add_argument(
        "--demo-web-long",
        action="store_true",
        help="prueba visible de ~60 s con actividad local y observación de workspace/foco",
    )
    modes.add_argument(
        "--test-codex",
        action="store_true",
        help="consulta real opcional de solo lectura; pide confirmación antes de usar cuota",
    )
    modes.add_argument(
        "--test-web-codex",
        action="store_true",
        help="prueba local opcional de dos turnos con Codex real, sandbox read-only y confirmación de cuota",
    )
    modes.add_argument(
        "--run",
        action="store_true",
        help="ejecuta la configuración con Codex real tras confirmación interactiva",
    )
    modes.add_argument("--sessions", action="store_true", help="enumera las sesiones locales de ChatBridge")
    modes.add_argument("--status", metavar="ID", help="muestra el estado privado de una sesión")
    modes.add_argument("--resume", metavar="ID", help="recupera una sesión tras validar proyecto, configuración e historial")
    modes.add_argument("--diagnose", action="store_true", help="muestra capacidades locales sin iniciar modelos")
    parser.add_argument("--config", type=Path, help="archivo TOML privado; por defecto la configuración de usuario o la heredada local")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="ejecuta --demo-web o --demo-web-long sin ventana visible",
    )
    arguments = parser.parse_args()
    requested_mode = (
        arguments.setup,
        arguments.demo,
        arguments.demo_web,
        arguments.demo_web_long,
        arguments.test_codex,
        arguments.test_web_codex,
        arguments.run,
        arguments.sessions,
        arguments.status,
        arguments.resume,
        arguments.diagnose,
    )
    if not any(requested_mode):
        if arguments.headless:
            parser.error("--headless solo se aplica a --demo-web o --demo-web-long")
        return interactive_menu(config_path=arguments.config, project_root=project_root)
    if arguments.headless and not (arguments.demo_web or arguments.demo_web_long):
        parser.error("--headless solo se aplica a --demo-web o --demo-web-long")

    if arguments.setup:
        return main_setup(arguments.config)
    if arguments.sessions:
        return main_list_sessions()
    if arguments.status:
        return main_session_status(arguments.status)
    if arguments.diagnose:
        run_diagnostics(arguments.config)
        return 0

    config_path = arguments.config or default_config_path(project_root)
    try:
        config = load_config(config_path)
    except ConfigurationError as error:
        print(f"Configuración inválida: {error}", file=sys.stderr)
        return 2
    if arguments.test_codex:
        return run_read_only_test(config)
    if arguments.test_web_codex:
        return main_read_only_web_test(config)
    if arguments.run:
        return main_configured_session(config)
    if arguments.resume:
        return main_resume_session(config, arguments.resume)
    if arguments.demo_web or arguments.demo_web_long:
        return asyncio.run(
            run_local_web_demo(
                config,
                force_headless=arguments.headless,
                prolonged=arguments.demo_web_long,
            )
        )
    return run_demo(config)


if __name__ == "__main__":
    raise SystemExit(main())

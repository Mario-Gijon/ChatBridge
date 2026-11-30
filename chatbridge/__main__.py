"""Punto de entrada: ``python -m chatbridge --demo``."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .config import ConfigurationError, default_config_path, load_config
from .demo import main as run_demo


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Prototipo local de intercambio ChatBridge")
    parser.add_argument("--demo", action="store_true", help="ejecuta varios intercambios simulados")
    parser.add_argument("--config", type=Path, help="archivo TOML local; por defecto config.toml o config.example.toml")
    arguments = parser.parse_args()
    if not arguments.demo:
        parser.error("en este hito solo está disponible --demo")

    config_path = arguments.config or default_config_path(project_root)
    try:
        config = load_config(config_path)
    except ConfigurationError as error:
        print(f"Configuración inválida: {error}", file=sys.stderr)
        return 2
    return run_demo(config)


if __name__ == "__main__":
    raise SystemExit(main())

"""Carga y valida la configuración local de ChatBridge."""

from __future__ import annotations

from dataclasses import dataclass
import tomllib
from pathlib import Path


class ConfigurationError(ValueError):
    """Configuración ausente o inválida."""


@dataclass(frozen=True, slots=True)
class ChatBridgeConfig:
    working_directory: Path
    authorized_repositories: tuple[Path, ...]
    supervisor_adapter: str
    supervisor_model: str
    codex_model: str | None
    codex_reasoning_effort: str | None
    preferred_workspace: int
    max_exchanges: int


_ALLOWED_KEYS = {
    "project": {"working_directory", "authorized_repositories"},
    "supervisor": {"adapter", "model"},
    "codex": {"model", "reasoning_effort"},
    "desktop": {"preferred_workspace"},
    "session": {"max_exchanges"},
}


def _section(document: dict[str, object], name: str) -> dict[str, object]:
    value = document.get(name, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"La sección [{name}] debe ser una tabla TOML")
    unknown = set(value) - _ALLOWED_KEYS[name]
    if unknown:
        raise ConfigurationError(f"Clave no reconocida en [{name}]")
    return value


def _required_string(section: dict[str, object], key: str, table: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"[{table}].{key} debe ser texto no vacío")
    return value


def _optional_string(section: dict[str, object], key: str, table: str) -> str | None:
    value = section.get(key, "")
    if not isinstance(value, str):
        raise ConfigurationError(f"[{table}].{key} debe ser texto")
    return value.strip() or None


def _resolve_directory(value: str, *, base: Path, label: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ConfigurationError(f"No existe el directorio configurado para {label}") from error
    if not resolved.is_dir():
        raise ConfigurationError(f"El valor configurado para {label} no es un directorio")
    return resolved


def _positive_integer(value: object, *, label: str, allow_zero: bool = False) -> int:
    if type(value) is not int or value < (0 if allow_zero else 1):
        lower_bound = "0 o mayor" if allow_zero else "1 o mayor"
        raise ConfigurationError(f"{label} debe ser un entero {lower_bound}")
    return value


def load_config(path: Path) -> ChatBridgeConfig:
    """Carga TOML; las rutas relativas se resuelven desde el archivo."""
    config_path = Path(path).expanduser()
    try:
        document = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigurationError("No se encontró el archivo de configuración") from error
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigurationError("No se pudo leer la configuración TOML") from error

    unknown_sections = set(document) - set(_ALLOWED_KEYS)
    if unknown_sections:
        raise ConfigurationError("La configuración contiene una sección no reconocida")

    sections = {name: _section(document, name) for name in _ALLOWED_KEYS}
    project = sections["project"]
    working_text = _required_string(project, "working_directory", "project")
    working_directory = _resolve_directory(
        working_text,
        base=config_path.parent,
        label="project.working_directory",
    )

    repositories_value = project.get("authorized_repositories")
    if not isinstance(repositories_value, list) or not repositories_value:
        raise ConfigurationError("[project].authorized_repositories debe contener al menos un directorio")
    if any(not isinstance(value, str) or not value.strip() for value in repositories_value):
        raise ConfigurationError("Cada repositorio autorizado debe ser texto no vacío")
    repositories = tuple(
        _resolve_directory(value, base=config_path.parent, label="project.authorized_repositories")
        for value in repositories_value
    )
    if len(set(repositories)) != len(repositories):
        raise ConfigurationError("La lista de repositorios autorizados contiene duplicados")

    supervisor = sections["supervisor"]
    adapter = supervisor.get("adapter", "mock")
    if adapter != "mock":
        raise ConfigurationError("En el Hito 01 solo está disponible el adaptador supervisor 'mock'")
    supervisor_model = supervisor.get("model", "Instant")
    if not isinstance(supervisor_model, str) or not supervisor_model.strip():
        raise ConfigurationError("[supervisor].model debe ser texto no vacío")

    codex = sections["codex"]
    desktop = sections["desktop"]
    session = sections["session"]

    return ChatBridgeConfig(
        working_directory=working_directory,
        authorized_repositories=repositories,
        supervisor_adapter=adapter,
        supervisor_model=supervisor_model.strip(),
        codex_model=_optional_string(codex, "model", "codex"),
        codex_reasoning_effort=_optional_string(codex, "reasoning_effort", "codex"),
        preferred_workspace=_positive_integer(
            desktop.get("preferred_workspace", 5),
            label="desktop.preferred_workspace",
        ),
        max_exchanges=_positive_integer(
            session.get("max_exchanges", 0),
            label="session.max_exchanges",
            allow_zero=True,
        ),
    )


def default_config_path(project_root: Path) -> Path:
    """Prefiere configuración local ignorada por Git y luego la plantilla."""
    local_config = Path.cwd() / "config.toml"
    if local_config.is_file():
        return local_config
    return project_root / "config.example.toml"

"""Carga y valida la configuración local de ChatBridge."""

from __future__ import annotations

from dataclasses import dataclass
import math
import ipaddress
import os
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from .browser import BrowserPageSelectors, BrowserSupervisorError, BrowserSupervisor


class ConfigurationError(ValueError):
    """Configuración ausente o inválida."""


@dataclass(frozen=True, slots=True)
class BrowserSupervisorConfig:
    page_url: str
    authorized_origin: str
    selectors: BrowserPageSelectors
    timeout_seconds: float = 45.0
    headless: bool = False
    executable_path: str | None = None
    profile_directory: Path | None = None
    provider_automation_authorized: bool = False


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
    codex_conversation_id: str | None = None
    browser: BrowserSupervisorConfig | None = None
    supervisor_conversation_mode: str = "existing"
    startup_mode: str = "wait"
    initial_prompt_file: Path | None = None
    reference_documents: tuple[Path, ...] = ()
    reference_images: tuple[Path, ...] = ()


_ALLOWED_KEYS = {
    "project": {"working_directory", "authorized_repositories", "reference_documents", "reference_images"},
    "supervisor": {"adapter", "model", "browser", "conversation_mode"},
    "codex": {"model", "reasoning_effort", "conversation_id"},
    "desktop": {"preferred_workspace"},
    "session": {"max_exchanges", "startup_mode", "initial_prompt_file"},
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
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in value):
        raise ConfigurationError(f"[{table}].{key} no puede contener caracteres de control")
    return value


def _optional_string(section: dict[str, object], key: str, table: str) -> str | None:
    value = section.get(key, "")
    if not isinstance(value, str):
        raise ConfigurationError(f"[{table}].{key} debe ser texto")
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in value):
        raise ConfigurationError(f"[{table}].{key} no puede contener caracteres de control")
    return value.strip() or None


def _positive_number(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{label} debe ser un número positivo")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ConfigurationError(f"{label} debe ser un número positivo")
    return result


def _local_web_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "http" or not parsed.hostname:
            return False
        if parsed.hostname.lower() == "localhost":
            return True
        return ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def _browser_config(value: object, *, base: Path, repositories: tuple[Path, ...]) -> BrowserSupervisorConfig | None:
    if not isinstance(value, dict):
        raise ConfigurationError("[supervisor.browser] debe ser una tabla")
    allowed = {
        "url", "authorized_origin", "timeout_seconds", "headless", "executable_path",
        "profile_directory", "provider_automation_authorized", "selectors",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ConfigurationError("Clave no reconocida en [supervisor.browser]")

    page_url = _optional_string(value, "url", "supervisor.browser")
    authorized_origin = _optional_string(value, "authorized_origin", "supervisor.browser")
    selectors_value = value.get("selectors", {})
    if not isinstance(selectors_value, dict):
        raise ConfigurationError("[supervisor.browser.selectors] debe ser una tabla")
    selector_keys = {
        "composer", "send_button", "assistant_messages", "message_id_attribute",
        "completion_attribute", "completion_value", "history_ready", "human_intervention", "error_indicator",
    }
    if set(selectors_value) - selector_keys:
        raise ConfigurationError("Clave no reconocida en [supervisor.browser.selectors]")

    headless = value.get("headless", False)
    provider_authorized = value.get("provider_automation_authorized", False)
    if type(headless) is not bool or type(provider_authorized) is not bool:
        raise ConfigurationError("headless y provider_automation_authorized deben ser booleanos")
    timeout = _positive_number(value.get("timeout_seconds", 45.0), label="timeout_seconds")
    executable = _optional_string(value, "executable_path", "supervisor.browser")
    profile_text = _optional_string(value, "profile_directory", "supervisor.browser")
    profile_directory = None
    if profile_text is not None:
        profile_directory = Path(profile_text).expanduser()
        if not profile_directory.is_absolute():
            profile_directory = base / profile_directory
        profile_directory = profile_directory.resolve()
        if any(
            profile_directory == root
            or profile_directory.is_relative_to(root)
            or root.is_relative_to(profile_directory)
            for root in repositories
        ):
            raise ConfigurationError("El perfil del navegador debe permanecer fuera de los repositorios")

    selectors = None
    if any(key in selectors_value for key in selector_keys):
        required = (
            "composer", "send_button", "assistant_messages", "message_id_attribute",
            "completion_attribute", "completion_value", "history_ready",
        )
        missing = [key for key in required if key not in selectors_value]
        if missing:
            raise ConfigurationError("Faltan selectores o señal de finalización del supervisor web")
        try:
            selectors = BrowserPageSelectors(
                composer=selectors_value["composer"],
                send_button=selectors_value["send_button"],
                assistant_messages=selectors_value["assistant_messages"],
                message_id_attribute=selectors_value["message_id_attribute"],
                completion_attribute=selectors_value["completion_attribute"],
                completion_value=selectors_value["completion_value"],
                history_ready=selectors_value["history_ready"],
                human_intervention=selectors_value.get("human_intervention") or None,
                error_indicator=selectors_value.get("error_indicator") or None,
            )
        except (TypeError, ValueError) as error:
            raise ConfigurationError("La configuración de selectores web no es válida") from error

    if not page_url and not authorized_origin and selectors is None:
        return None
    if page_url is None or authorized_origin is None or selectors is None:
        raise ConfigurationError("URL, origen autorizado y selectores son obligatorios para el adaptador web")
    if not provider_authorized and not _local_web_origin(authorized_origin):
        raise ConfigurationError("La automatización externa requiere autorización explícita del proveedor")
    try:
        BrowserSupervisor(page_url, authorized_origin=authorized_origin, selectors=selectors)
    except BrowserSupervisorError as error:
        raise ConfigurationError("URL u origen del supervisor web no válidos") from error
    return BrowserSupervisorConfig(
        page_url,
        authorized_origin,
        selectors,
        timeout,
        headless,
        executable,
        profile_directory,
        provider_authorized,
    )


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


def _resolve_file(value: str, *, base: Path, label: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ConfigurationError(f"No existe el archivo configurado para {label}") from error
    if not resolved.is_file():
        raise ConfigurationError(f"El valor configurado para {label} no es un archivo")
    return resolved


def _file_list(value: object, *, base: Path, label: str) -> tuple[Path, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ConfigurationError(f"{label} debe ser una lista de rutas de archivo")
    files = tuple(_resolve_file(item, base=base, label=label) for item in value)
    if len(set(files)) != len(files):
        raise ConfigurationError(f"{label} contiene rutas duplicadas")
    return files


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
    reference_documents = _file_list(
        project.get("reference_documents"), base=config_path.parent, label="project.reference_documents"
    )
    reference_images = _file_list(
        project.get("reference_images"), base=config_path.parent, label="project.reference_images"
    )

    supervisor = sections["supervisor"]
    adapter = supervisor.get("adapter", "mock")
    if not isinstance(adapter, str) or adapter not in {"mock", "browser"}:
        raise ConfigurationError("El adaptador supervisor debe ser 'mock' o 'browser'")
    supervisor_model = supervisor.get("model", "Instant")
    if not isinstance(supervisor_model, str) or not supervisor_model.strip():
        raise ConfigurationError("[supervisor].model debe ser texto no vacío")
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in supervisor_model):
        raise ConfigurationError("[supervisor].model no puede contener caracteres de control")
    supervisor_conversation_mode = supervisor.get("conversation_mode", "existing")
    if not isinstance(supervisor_conversation_mode, str) or supervisor_conversation_mode not in {"new", "existing"}:
        raise ConfigurationError("[supervisor].conversation_mode debe ser 'new' o 'existing'")
    browser = _browser_config(supervisor.get("browser", {}), base=config_path.parent, repositories=repositories)
    if adapter == "browser" and browser is None:
        raise ConfigurationError("El adaptador 'browser' requiere [supervisor.browser] completo")

    codex = sections["codex"]
    desktop = sections["desktop"]
    session = sections["session"]
    startup_mode = session.get("startup_mode", "wait")
    if not isinstance(startup_mode, str) or startup_mode not in {"wait", "initial_prompt", "initial_instruction"}:
        raise ConfigurationError("[session].startup_mode no es válido")
    initial_prompt_text = _optional_string(session, "initial_prompt_file", "session")
    initial_prompt_file = (
        _resolve_file(initial_prompt_text, base=config_path.parent, label="session.initial_prompt_file")
        if initial_prompt_text is not None
        else None
    )
    if startup_mode == "initial_prompt" and initial_prompt_file is None:
        raise ConfigurationError("El modo initial_prompt requiere [session].initial_prompt_file")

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
        codex_conversation_id=_optional_string(codex, "conversation_id", "codex"),
        browser=browser,
        supervisor_conversation_mode=supervisor_conversation_mode,
        startup_mode=startup_mode,
        initial_prompt_file=initial_prompt_file,
        reference_documents=reference_documents,
        reference_images=reference_images,
    )


def default_config_path(project_root: Path) -> Path:
    """Prefiere la configuración local de usuario, luego la heredada y la plantilla."""
    user_config = setup_config_path()
    if user_config.is_file():
        return user_config
    local_config = Path.cwd() / "config.toml"
    if local_config.is_file():
        return local_config
    return project_root / "config.example.toml"


def setup_config_path(override: Path | None = None) -> Path:
    """Ruta de configuración privada; nunca se ubica dentro del proyecto objetivo."""
    if override is not None:
        path = Path(override).expanduser()
        return Path(os.path.abspath(path if path.is_absolute() else Path.cwd() / path))
    xdg_value = os.environ.get("XDG_CONFIG_HOME", "")
    xdg_home = Path(xdg_value).expanduser() if xdg_value else Path.home() / ".config"
    if not xdg_home.is_absolute():
        xdg_home = Path.home() / ".config"
    return xdg_home / "chatbridge" / "config.toml"

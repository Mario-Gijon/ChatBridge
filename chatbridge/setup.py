"""Asistente interactivo para guardar la configuración privada de ChatBridge."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import tomllib

from .config import (
    BrowserSupervisorConfig,
    ChatBridgeConfig,
    ConfigurationError,
    load_config,
    setup_config_path,
)
from .progress import sanitize_terminal_text


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _array(values: tuple[Path, ...] | list[Path]) -> str:
    return "[" + ", ".join(_quote(str(value)) for value in values) + "]"


def _serialize(config: ChatBridgeConfig) -> str:
    lines = [
        "# Configuración privada creada por python -m chatbridge --setup.",
        "# Los cambios de modelo del supervisor y el workspace son declarativos.",
        "",
        "[project]",
        f"working_directory = {_quote(str(config.working_directory))}",
        f"authorized_repositories = {_array(config.authorized_repositories)}",
        f"reference_documents = {_array(config.reference_documents)}",
        f"reference_images = {_array(config.reference_images)}",
        "",
        "[supervisor]",
        f"adapter = {_quote(config.supervisor_adapter)}",
        f"model = {_quote(config.supervisor_model)}",
        f"conversation_mode = {_quote(config.supervisor_conversation_mode)}",
    ]
    if config.browser is not None:
        browser = config.browser
        selectors = browser.selectors
        lines.extend([
            "",
            "[supervisor.browser]",
            f"url = {_quote(browser.page_url)}",
            f"authorized_origin = {_quote(browser.authorized_origin)}",
            f"timeout_seconds = {browser.timeout_seconds:g}",
            f"headless = {'true' if browser.headless else 'false'}",
            f"executable_path = {_quote(browser.executable_path or '')}",
            f"profile_directory = {_quote(str(browser.profile_directory) if browser.profile_directory else '')}",
            f"provider_automation_authorized = {'true' if browser.provider_automation_authorized else 'false'}",
            "",
            "[supervisor.browser.selectors]",
            f"composer = {_quote(selectors.composer)}",
            f"send_button = {_quote(selectors.send_button)}",
            f"assistant_messages = {_quote(selectors.assistant_messages)}",
            f"message_id_attribute = {_quote(selectors.message_id_attribute)}",
            f"completion_attribute = {_quote(selectors.completion_attribute)}",
            f"completion_value = {_quote(selectors.completion_value)}",
            f"history_ready = {_quote(selectors.history_ready)}",
            f"human_intervention = {_quote(selectors.human_intervention or '')}",
            f"error_indicator = {_quote(selectors.error_indicator or '')}",
        ])
    lines.extend([
        "",
        "[codex]",
        f"model = {_quote(config.codex_model or '')}",
        f"reasoning_effort = {_quote(config.codex_reasoning_effort or '')}",
        f"conversation_id = {_quote(config.codex_conversation_id or '')}",
        "",
        "[desktop]",
        f"preferred_workspace = {config.preferred_workspace}",
        "",
        "[session]",
        f"max_exchanges = {config.max_exchanges}",
        f"startup_mode = {_quote(config.startup_mode)}",
        f"initial_prompt_file = {_quote(str(config.initial_prompt_file) if config.initial_prompt_file else '')}",
        "",
    ])
    return "\n".join(lines)


def _single_line(value: str, label: str) -> str:
    result = value.strip()
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in result):
        raise ConfigurationError(f"{label} no puede contener caracteres de control")
    return result


def _existing_directory(value: str, label: str) -> Path:
    try:
        path = Path(_single_line(value, label)).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise ConfigurationError(f"No existe el directorio indicado para {label}") from error
    if not path.is_dir():
        raise ConfigurationError(f"El valor indicado para {label} no es un directorio")
    return path


def _existing_files(value: str, label: str) -> tuple[Path, ...]:
    if not value.strip():
        return ()
    result: list[Path] = []
    for item in value.split(";"):
        try:
            path = Path(_single_line(item, label)).expanduser().resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as error:
            raise ConfigurationError(f"No existe un archivo indicado para {label}") from error
        if not path.is_file():
            raise ConfigurationError(f"Un valor indicado para {label} no es un archivo")
        if path not in result:
            result.append(path)
    return tuple(result)


def _ask(input_fn, label: str, default: str = "") -> str:
    prompt = sanitize_terminal_text(label)
    if default:
        prompt += f" [{sanitize_terminal_text(default)}]"
    answer = input_fn(prompt + ": ")
    answer = _single_line(answer, label)
    return answer or default


def _ask_clearable(input_fn, label: str, default: str = "") -> str:
    prompt = sanitize_terminal_text(label)
    if default:
        prompt += f" [{sanitize_terminal_text(default)}; escribe - para vaciar]"
    answer = _single_line(input_fn(prompt + ": "), label)
    return "" if answer == "-" else answer or default


def _ask_choice(input_fn, label: str, default: str, choices: tuple[str, ...]) -> str:
    while True:
        answer = _ask(input_fn, f"{label} ({'/'.join(choices)})", default).lower()
        if answer in choices:
            return answer


def _from_existing(config: ChatBridgeConfig) -> dict[str, object]:
    return {
        "working_directory": config.working_directory,
        "authorized_repositories": config.authorized_repositories,
        "supervisor_adapter": config.supervisor_adapter,
        "supervisor_model": config.supervisor_model,
        "supervisor_conversation_mode": config.supervisor_conversation_mode,
        "codex_model": config.codex_model or "",
        "codex_reasoning_effort": config.codex_reasoning_effort or "",
        "codex_conversation_id": config.codex_conversation_id or "",
        "preferred_workspace": config.preferred_workspace,
        "max_exchanges": config.max_exchanges,
        "startup_mode": config.startup_mode,
        "initial_prompt_file": config.initial_prompt_file,
        "reference_documents": config.reference_documents,
        "reference_images": config.reference_images,
        "browser": config.browser,
    }


def _is_inside(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def _is_git_worktree_path(path: Path) -> bool:
    current = path if path.is_dir() else path.parent
    while True:
        marker = current / ".git"
        if (
            marker.is_file()
            or (marker.is_dir() and (marker / "HEAD").is_file())
            or (
                (current / "HEAD").is_file()
                and (current / "objects").is_dir()
                and (current / "config").is_file()
            )
        ):
            return True
        if current.parent == current:
            return False
        current = current.parent


def _write_private_config(path: Path, content: str, config: ChatBridgeConfig) -> None:
    original = path.expanduser()
    if original.is_symlink():
        raise ConfigurationError("La ruta del archivo de configuración no puede ser un enlace simbólico")
    resolved = original.resolve(strict=False)
    if _is_git_worktree_path(resolved):
        raise ConfigurationError("La configuración debe guardarse fuera de cualquier repositorio Git")
    protected_roots = (config.working_directory, *config.authorized_repositories)
    if _is_inside(resolved, protected_roots):
        raise ConfigurationError("La configuración debe guardarse fuera del proyecto y de sus repositorios")
    if resolved.exists() and not resolved.is_file():
        raise ConfigurationError("La ruta de configuración existente no es un archivo")

    parent = resolved.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if parent.name == "chatbridge":
        parent.chmod(0o700)
    with tempfile.TemporaryDirectory(prefix="setup-", dir=parent) as temporary:
        check_path = Path(temporary) / "config.toml"
        check_path.write_text(content, encoding="utf-8")
        os.chmod(check_path, 0o600)
        load_config(check_path)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".config-", dir=parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, resolved)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _collect_config(input_fn, defaults: dict[str, object]) -> ChatBridgeConfig:
    default_working = str(defaults.get("working_directory") or Path.cwd())
    working = _existing_directory(_ask(input_fn, "Directorio de trabajo", default_working), "directorio de trabajo")
    default_repositories = ";".join(str(item) for item in defaults.get("authorized_repositories", (working,)))
    repositories = tuple(dict.fromkeys(
        _existing_directory(item, "repositorio autorizado")
        for item in _ask(input_fn, "Repositorios autorizados separados por ;", default_repositories).split(";")
        if item.strip()
    ))
    if not repositories:
        raise ConfigurationError("Selecciona al menos un repositorio autorizado")
    if not any(working == repo or working.is_relative_to(repo) for repo in repositories):
        raise ConfigurationError("El directorio de trabajo debe estar dentro de un repositorio autorizado")

    adapter = _ask_choice(input_fn, "Adaptador del supervisor", str(defaults.get("supervisor_adapter", "mock")), ("mock", "browser"))
    supervisor_mode = _ask_choice(
        input_fn,
        "Conversación del supervisor (declarativo; no se selecciona automáticamente)",
        str(defaults.get("supervisor_conversation_mode", "existing")),
        ("new", "existing"),
    )

    model = _ask(input_fn, "Modelo previsto del supervisor (declarativo; por defecto Instant)", str(defaults.get("supervisor_model", "Instant")))

    codex_model = _ask_clearable(input_fn, "Modelo Codex (vacío hereda el CLI)", str(defaults.get("codex_model", ""))) or None
    effort = _ask_clearable(input_fn, "Razonamiento Codex (vacío hereda el CLI)", str(defaults.get("codex_reasoning_effort", ""))) or None
    existing_id = str(defaults.get("codex_conversation_id", ""))
    thread_choice = _ask_choice(input_fn, "Conversación Codex", "continue" if existing_id else "new", ("new", "continue"))
    conversation_id = None
    if thread_choice == "continue":
        conversation_id = _ask(input_fn, "ID explícito de conversación Codex", existing_id)
        if not conversation_id:
            raise ConfigurationError("Para continuar hace falta un ID de conversación explícito")

    max_default = str(defaults.get("max_exchanges", 0))
    max_text = _ask(input_fn, "Máximo de intercambios (0 ilimitado)", max_default)
    try:
        max_exchanges = int(max_text)
    except ValueError as error:
        raise ConfigurationError("El máximo de intercambios debe ser un entero") from error
    if max_exchanges < 0:
        raise ConfigurationError("El máximo de intercambios no puede ser negativo")
    workspace_text = _ask(input_fn, "Workspace preferido (declarativo)", str(defaults.get("preferred_workspace", 5)))
    try:
        preferred_workspace = int(workspace_text)
    except ValueError as error:
        raise ConfigurationError("El workspace debe ser un entero positivo") from error
    if preferred_workspace < 1:
        raise ConfigurationError("El workspace debe ser un entero positivo")

    startup_default = str(defaults.get("startup_mode", "wait"))
    startup_mode = _ask_choice(
        input_fn,
        "Inicio (A esperar mensaje nuevo, B prompt local autorizado, C instrucción inicial al supervisor)",
        {"wait": "a", "initial_prompt": "b", "initial_instruction": "c"}.get(startup_default, "a"),
        ("a", "b", "c"),
    )
    startup_mode = {"a": "wait", "b": "initial_prompt", "c": "initial_instruction"}[startup_mode]
    prompt_file = None
    if startup_mode == "initial_prompt":
        previous = defaults.get("initial_prompt_file")
        selected = _ask(input_fn, "Ruta del archivo de prompt inicial", str(previous or ""))
        prompt_file = Path(_single_line(selected, "archivo de prompt")).expanduser().resolve(strict=True)
        if not prompt_file.is_file() or not prompt_file.read_text(encoding="utf-8").strip():
            raise ConfigurationError("El prompt inicial debe ser un archivo de texto no vacío")

    reference_documents = _existing_files(
        _ask_clearable(input_fn, "Documentos de referencia (rutas separadas por ;)", ";".join(map(str, defaults.get("reference_documents", ())))),
        "documentos de referencia",
    )
    reference_images = _existing_files(
        _ask_clearable(input_fn, "Referencias visuales (rutas separadas por ;)", ";".join(map(str, defaults.get("reference_images", ())))),
        "referencias visuales",
    )

    browser: BrowserSupervisorConfig | None = None
    if adapter == "browser":
        previous_browser = defaults.get("browser")
        if previous_browser is None:
            page_url = _ask(input_fn, "URL del chat autorizado", "http://127.0.0.1:8765/chat")
            origin = _ask(input_fn, "Origen autorizado", "http://127.0.0.1:8765")
            timeout_text = _ask(input_fn, "Timeout en segundos", "45")
            headless_text = _ask_choice(input_fn, "Modo de navegador", "visible", ("visible", "headless"))
            headless = headless_text == "headless"
            executable = _ask_clearable(input_fn, "Ejecutable Brave/Chromium (vacío autodetecta)") or None
            profile_text = _ask_clearable(input_fn, "Perfil dedicado opcional, fuera del proyecto")
            provider_authorized = _ask_choice(
                input_fn,
                "¿El proveedor autoriza expresamente esta automatización?",
                "no",
                ("yes", "no"),
            ) == "yes"
            selectors = None
        else:
            page_url = _ask(input_fn, "URL del chat autorizado", previous_browser.page_url)
            origin = _ask(input_fn, "Origen autorizado", previous_browser.authorized_origin)
            timeout_text = _ask(input_fn, "Timeout en segundos", str(previous_browser.timeout_seconds))
            headless_text = _ask_choice(
                input_fn,
                "Modo de navegador",
                "headless" if previous_browser.headless else "visible",
                ("visible", "headless"),
            )
            headless = headless_text == "headless"
            executable = _ask_clearable(input_fn, "Ejecutable Brave/Chromium (vacío autodetecta)", previous_browser.executable_path or "") or None
            profile_text = _ask_clearable(
                input_fn,
                "Perfil dedicado opcional, fuera del proyecto",
                str(previous_browser.profile_directory or ""),
            )
            previous_authorization = (
                previous_browser.provider_automation_authorized
                and origin == previous_browser.authorized_origin
            )
            if origin.startswith("https://"):
                provider_authorized = _ask_choice(
                    input_fn,
                    "¿El proveedor autoriza expresamente esta automatización?",
                    "yes" if previous_authorization else "no",
                    ("yes", "no"),
                ) == "yes"
            else:
                provider_authorized = False
            selectors = previous_browser.selectors
        try:
            timeout_seconds = float(timeout_text)
        except ValueError as error:
            raise ConfigurationError("El timeout debe ser un número positivo") from error
        if timeout_seconds <= 0:
            raise ConfigurationError("El timeout debe ser un número positivo")
        if selectors is None:
            from .browser import BrowserPageSelectors
            selectors = BrowserPageSelectors(
                composer=_ask(input_fn, "Selector del campo de mensaje", "#composer"),
                send_button=_ask(input_fn, "Selector del botón de envío", "#send"),
                assistant_messages=_ask(input_fn, "Selector de mensajes del supervisor", 'article[data-role="assistant"]'),
                message_id_attribute=_ask(input_fn, "Atributo ID estable del mensaje", "data-message-id"),
                completion_attribute=_ask(input_fn, "Atributo de finalización fiable", "data-complete"),
                completion_value=_ask(input_fn, "Valor que significa respuesta completa", "true"),
                history_ready=_ask(input_fn, "Selector visible que confirma que terminó de cargar el historial", "#history-ready"),
                human_intervention=_ask(input_fn, "Selector opcional de intervención humana", "#human") or None,
                error_indicator=_ask(input_fn, "Selector opcional de error", "#error") or None,
            )
        browser = BrowserSupervisorConfig(
            page_url=page_url,
            authorized_origin=origin,
            selectors=selectors,
            timeout_seconds=timeout_seconds,
            headless=headless,
            executable_path=executable,
            profile_directory=(
                (Path.cwd() / Path(profile_text).expanduser()).resolve(strict=False)
                if profile_text and not Path(profile_text).expanduser().is_absolute()
                else (Path(profile_text).expanduser().resolve(strict=False) if profile_text else None)
            ),
            provider_automation_authorized=provider_authorized,
        )
    return ChatBridgeConfig(
        working_directory=working,
        authorized_repositories=repositories,
        supervisor_adapter=adapter,
        supervisor_model=model,
        codex_model=codex_model,
        codex_reasoning_effort=effort,
        preferred_workspace=preferred_workspace,
        max_exchanges=max_exchanges,
        codex_conversation_id=conversation_id,
        browser=browser,
        supervisor_conversation_mode=supervisor_mode,
        startup_mode=startup_mode,
        initial_prompt_file=prompt_file,
        reference_documents=reference_documents,
        reference_images=reference_images,
    )


def _prepare_new_project_directory(input_fn, output) -> tuple[Path, bool]:
    raw = _single_line(input_fn("Directorio vacío para el proyecto nuevo: "), "directorio nuevo")
    if not raw:
        raise ConfigurationError("Indica la ruta del directorio nuevo")
    path = Path(raw).expanduser().resolve(strict=False)
    created = False
    if path.exists():
        if not path.is_dir():
            raise ConfigurationError("La ruta del proyecto nuevo no es un directorio")
        if any(item.name != ".git" for item in path.iterdir()):
            raise ConfigurationError("El directorio no está vacío; usa la opción de proyecto existente")
    else:
        path.mkdir(parents=True)
        created = True
    output(f"Directorio de proyecto preparado: {sanitize_terminal_text(path)}")
    return path, created


def main_setup(
    config_path: Path | None = None,
    *,
    new_project: bool = False,
    input_fn=input,
    output=print,
) -> int:
    """Reutiliza o edita una configuración privada, sin tocar el proyecto."""
    target = setup_config_path(config_path)
    if target.is_symlink() or _is_git_worktree_path(target.resolve(strict=False)):
        output("No se leyó ni modificó la ruta: la configuración debe estar fuera de Git y no ser un enlace simbólico.")
        return 2
    if new_project and target.is_file():
        output(f"Ya existe una configuración local en {sanitize_terminal_text(target)}.")
        output("Para conservarla, sal y usa otra ruta privada con --config.")
        try:
            confirmation = _single_line(
                input_fn("Escribe REEMPLAZAR para sustituirla por la configuración del proyecto nuevo: "),
                "confirmación",
            )
        except (EOFError, KeyboardInterrupt):
            output("Configuración cancelada; no se modificó el proyecto ni la configuración actual.")
            return 1
        if confirmation != "REEMPLAZAR":
            output("Configuración cancelada; no se modificó el proyecto ni la configuración actual.")
            return 1
    old: ChatBridgeConfig | None = None
    if target.is_file() and not new_project:
        try:
            old = load_config(target)
        except ConfigurationError:
            old = None
        if old is not None:
            reuse = _ask_choice(input_fn, f"Ya existe {target}; ¿reutilizar?", "yes", ("yes", "no"))
            if reuse == "yes":
                output(f"Configuración reutilizada: {sanitize_terminal_text(target)}")
                output("No se modificaron los archivos del proyecto.")
                return 0

    created_project_path: Path | None = None
    created_project_directory = False
    try:
        if new_project:
            working, created_project_directory = _prepare_new_project_directory(input_fn, output)
            created_project_path = working
            defaults = {
                "working_directory": working,
                "authorized_repositories": (working,),
                "supervisor_adapter": "mock",
                "supervisor_model": "Instant",
                "supervisor_conversation_mode": "new",
            }
        else:
            defaults = _from_existing(old) if old is not None else {}
        config = _collect_config(input_fn, defaults)
        serialized = _serialize(config)
        tomllib.loads(serialized)
        _write_private_config(target, serialized, config)
    except (EOFError, KeyboardInterrupt):
        output("Configuración cancelada; no se inició Codex ni se modificó el proyecto.")
        if created_project_directory and created_project_path is not None:
            try:
                created_project_path.rmdir()
            except OSError:
                pass
        return 1
    except (ConfigurationError, OSError, UnicodeError, ValueError) as error:
        output(f"No se guardó la configuración: {sanitize_terminal_text(error)}")
        if created_project_directory and created_project_path is not None:
            try:
                created_project_path.rmdir()
            except OSError:
                pass
        return 2
    output(f"Configuración privada guardada: {sanitize_terminal_text(target)}")
    output("Valores declarativos: modelo/conversación del supervisor y workspace preferido.")
    output("No se escribieron archivos en el proyecto seleccionado ni se guardaron credenciales.")
    return 0

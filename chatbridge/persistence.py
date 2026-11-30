"""Private, minimal session state for conservative recovery."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import asdict, is_dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any

from .config import ChatBridgeConfig


FORMAT_VERSION = 1
_SESSION_ID = re.compile(r"^[a-f0-9]{24}$")
_HASH = re.compile(r"^[a-f0-9]{64}$")


class SessionPersistenceError(RuntimeError):
    """Invalid, private, or unavailable local recovery state."""


def state_directory() -> Path:
    value = os.environ.get("XDG_STATE_HOME", "")
    candidate = Path(value).expanduser() if value else Path.home() / ".local/state"
    if not candidate.is_absolute():
        candidate = Path.home() / ".local/state"
    return candidate / "chatbridge" / "sessions"


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def configuration_fingerprint(
    config: ChatBridgeConfig,
    *,
    effective_model: str | None,
    effective_reasoning: str | None,
) -> str:
    """Hash the effective choices without copying prompt/document contents."""
    initial_prompt_hash = None
    if config.initial_prompt_file is not None:
        try:
            initial_prompt_hash = hashlib.sha256(config.initial_prompt_file.read_bytes()).hexdigest()
        except OSError as error:
            raise SessionPersistenceError("No se pudo comprobar el prompt inicial configurado") from error
    browser = config.browser
    browser_settings = None
    if browser is not None:
        from urllib.parse import urlsplit

        browser_settings = {
            "origin": browser.authorized_origin,
            "page_identity": hashlib.sha256(
                f"{urlsplit(browser.page_url).scheme}://{urlsplit(browser.page_url).netloc}"
                f"{urlsplit(browser.page_url).path or '/'}".encode("utf-8")
            ).hexdigest(),
            "selectors": _jsonable(browser.selectors),
            "timeout_seconds": browser.timeout_seconds,
            "headless": browser.headless,
            "executable_path": browser.executable_path,
            "profile_directory": str(browser.profile_directory) if browser.profile_directory else None,
            "provider_automation_authorized": browser.provider_automation_authorized,
        }
    summary = {
        "working_directory": str(config.working_directory.resolve()),
        "authorized_repositories": [str(path.resolve()) for path in config.authorized_repositories],
        "supervisor_adapter": config.supervisor_adapter,
        "supervisor_model": config.supervisor_model,
        "supervisor_conversation_mode": config.supervisor_conversation_mode,
        "browser": browser_settings,
        "codex_conversation_id": config.codex_conversation_id,
        "effective_model": effective_model,
        "effective_reasoning": effective_reasoning,
        "preferred_workspace": config.preferred_workspace,
        "max_exchanges": config.max_exchanges,
        "startup_mode": config.startup_mode,
        "initial_prompt_file": str(config.initial_prompt_file) if config.initial_prompt_file else None,
        "initial_prompt_sha256": initial_prompt_hash,
        "reference_documents": [str(path) for path in config.reference_documents],
        "reference_images": [str(path) for path in config.reference_images],
    }
    canonical = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SessionLease(AbstractContextManager["SessionLease"]):
    """Linux flock held for one ChatBridge session and optional Codex thread."""

    def __init__(self, store: SessionStore, session_id: str, conversation_id: str | None = None):
        self.store = store
        self.session_id = session_id
        self.conversation_id = conversation_id
        self._descriptors: list[int] = []

    def __enter__(self) -> SessionLease:
        try:
            self._descriptors.append(self.store._lock_file(f"session-{self.session_id}.lock"))
            if self.conversation_id:
                key = hashlib.sha256(self.conversation_id.encode("utf-8")).hexdigest()
                self._descriptors.append(self.store._lock_file(f"codex-{key}.lock"))
        except SessionPersistenceError:
            self.__exit__(None, None, None)
            raise
        return self

    def lock_conversation(self, conversation_id: str) -> None:
        if self.conversation_id == conversation_id:
            return
        key = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()
        descriptor = self.store._lock_file(f"codex-{key}.lock")
        self._descriptors.append(descriptor)
        self.conversation_id = conversation_id

    def __exit__(self, exc_type, exc, traceback) -> None:
        for descriptor in reversed(self._descriptors):
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)
        self._descriptors.clear()


class SessionStore:
    def __init__(self, directory: Path | None = None, *, protected_paths: tuple[Path, ...] = ()):
        self.directory = (directory or state_directory()).expanduser().absolute()
        self.protected_paths = tuple(path.resolve(strict=False) for path in protected_paths)

    def _ensure_directory(self) -> None:
        path = self.directory
        try:
            resolved_before_create = path.resolve(strict=False)
            if any(
                resolved_before_create == root or resolved_before_create.is_relative_to(root)
                for root in self.protected_paths
            ):
                raise SessionPersistenceError("El estado de sesión no puede guardarse dentro de un repositorio autorizado")
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            app_root = path.parent
            for candidate in (app_root, path):
                if candidate.is_symlink() or not candidate.is_dir():
                    raise SessionPersistenceError("La ruta del estado privado no es un directorio seguro")
                os.chmod(candidate, 0o700)
            resolved = path.resolve(strict=True)
            if any(resolved == root or resolved.is_relative_to(root) for root in self.protected_paths):
                raise SessionPersistenceError("El estado de sesión no puede guardarse dentro de un repositorio autorizado")
        except SessionPersistenceError:
            raise
        except OSError as error:
            raise SessionPersistenceError("No se pudo preparar el directorio privado de sesiones") from error

    def _session_path(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
            raise SessionPersistenceError("El identificador de sesión no es válido")
        return self.directory / f"{session_id}.json"

    @staticmethod
    def new_session_id() -> str:
        return secrets.token_hex(12)

    def create(self, record: dict[str, Any]) -> str:
        self._ensure_directory()
        session_id = str(record.get("session_id") or self.new_session_id())
        path = self._session_path(session_id)
        if path.exists():
            raise SessionPersistenceError("La sesión ya existe")
        now = time.time()
        complete = {
            "format_version": FORMAT_VERSION,
            "session_id": session_id,
            "created_at": now,
            "updated_at": now,
            "completed_exchanges": 0,
            "state": "preparando",
            "phase": "created",
            "startup_applied": False,
            "pending_operation": None,
            "shutdown": "not_requested",
            "supervisor_history_hashes": [],
            **record,
        }
        complete["session_id"] = session_id
        self._write_json(path, complete, require_absent=True)
        return session_id

    def load(self, session_id: str) -> dict[str, Any]:
        self._ensure_directory()
        path = self._session_path(session_id)
        try:
            if path.is_symlink():
                raise SessionPersistenceError("El archivo de sesión no es seguro")
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "r", encoding="utf-8") as source:
                record = json.load(source)
        except SessionPersistenceError:
            raise
        except FileNotFoundError as error:
            raise SessionPersistenceError("No se encontró la sesión local") from error
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise SessionPersistenceError("El estado de sesión está dañado o no se puede leer") from error
        if (
            not isinstance(record, dict)
            or type(record.get("format_version")) is not int
            or record.get("format_version") != FORMAT_VERSION
        ):
            raise SessionPersistenceError("La versión del estado de sesión no es compatible")
        if record.get("session_id") != session_id:
            raise SessionPersistenceError("El identificador del archivo no coincide")
        self._validate_record(record)
        return record

    @staticmethod
    def _validate_record(record: dict[str, Any]) -> None:
        if any(not isinstance(record.get(field), str) for field in ("state", "phase", "shutdown")):
            raise SessionPersistenceError("El estado de sesión carece de campos básicos válidos")
        string_fields = (
            "supervisor_adapter", "supervisor_model", "supervisor_conversation_mode", "startup_mode",
            "working_directory", "model", "reasoning", "codex_conversation_id",
        )
        for field in string_fields:
            value = record.get(field)
            if value is not None and not isinstance(value, str):
                raise SessionPersistenceError("El estado de sesión contiene campos incompatibles")
        for field in ("created_at", "updated_at"):
            value = record.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            ):
                raise SessionPersistenceError("El estado de sesión contiene fechas incompatibles")
        exchanges = record.get("completed_exchanges", 0)
        if isinstance(exchanges, bool) or not isinstance(exchanges, int) or exchanges < 0:
            raise SessionPersistenceError("El contador de intercambios no es válido")
        for field in ("startup_applied", "codex_work_started", "shutdown_attempted", "supervisor_reply_pending"):
            if field in record and not isinstance(record[field], bool):
                raise SessionPersistenceError("El estado de sesión contiene indicadores incompatibles")
        for field in ("shutdown_codex_complete", "shutdown_report_delivered", "shutdown_requested"):
            if field in record and record[field] is not None and not isinstance(record[field], bool):
                raise SessionPersistenceError("El estado de cierre no es válido")
        fingerprint = record.get("configuration_fingerprint")
        if fingerprint is not None and (not isinstance(fingerprint, str) or not _HASH.fullmatch(fingerprint)):
            raise SessionPersistenceError("La huella de configuración no es válida")
        history = record.get("supervisor_history_hashes", [])
        if not isinstance(history, list) or any(not isinstance(value, str) or not _HASH.fullmatch(value) for value in history):
            raise SessionPersistenceError("La instantánea del historial del supervisor no es válida")
        repositories = record.get("authorized_repositories", [])
        if not isinstance(repositories, list) or any(not isinstance(value, str) for value in repositories):
            raise SessionPersistenceError("La lista de repositorios autorizados no es válida")
        operation = record.get("pending_operation")
        if operation is not None:
            if not isinstance(operation, dict) or operation.get("kind") not in {
                "prompt", "response", "shutdown_report"
            }:
                raise SessionPersistenceError("La operación pendiente no es válida")
            if "status" in operation and not isinstance(operation["status"], str):
                raise SessionPersistenceError("El estado de la operación pendiente no es válido")
        supervisor = record.get("supervisor_identity")
        if supervisor is not None:
            if not isinstance(supervisor, dict):
                raise SessionPersistenceError("La identidad del supervisor no es válida")
            identity_hash = supervisor.get("fingerprint")
            if identity_hash is not None and (
                not isinstance(identity_hash, str) or not _HASH.fullmatch(identity_hash)
            ):
                raise SessionPersistenceError("La identidad del supervisor no es válida")

    def update(self, session_id: str, **changes: Any) -> dict[str, Any]:
        record = self.load(session_id)
        record.update(_jsonable(changes))
        record["updated_at"] = time.time()
        self._write_json(self._session_path(session_id), record)
        return record

    def write_pending(self, session_id: str, kind: str, text: str) -> None:
        if kind not in {"prompt", "response", "shutdown_report"} or not isinstance(text, str):
            raise SessionPersistenceError("El contenido pendiente no es válido")
        self._session_path(session_id)
        self._ensure_directory()
        path = self.directory / f"{session_id}.{kind}.pending.json"
        self._write_json(path, {"kind": kind, "text": text})

    def read_pending(self, session_id: str, kind: str | None = None) -> tuple[str, str] | None:
        self._ensure_directory()
        self._session_path(session_id)
        if kind is not None and kind not in {"prompt", "response", "shutdown_report"}:
            raise SessionPersistenceError("El tipo de contenido pendiente no es válido")
        path = self.directory / (
            f"{session_id}.{kind}.pending.json" if kind else f"{session_id}.pending.json"
        )
        try:
            if path.is_symlink():
                raise SessionPersistenceError("El archivo pendiente no es seguro")
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "r", encoding="utf-8") as source:
                pending = json.load(source)
        except FileNotFoundError:
            return None
        except SessionPersistenceError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise SessionPersistenceError("El contenido pendiente está dañado") from error
        if not isinstance(pending, dict) or pending.get("kind") not in {"prompt", "response", "shutdown_report"} or not isinstance(pending.get("text"), str):
            raise SessionPersistenceError("El contenido pendiente tiene un formato incompatible")
        if kind is not None and pending["kind"] != kind:
            raise SessionPersistenceError("El tipo de contenido pendiente no coincide con su registro")
        return pending["kind"], pending["text"]

    def clear_pending(self, session_id: str, kind: str | None = None) -> None:
        self._session_path(session_id)
        kinds = (kind,) if kind is not None else ("prompt", "response", "shutdown_report")
        try:
            for pending_kind in kinds:
                if pending_kind not in {"prompt", "response", "shutdown_report"}:
                    raise SessionPersistenceError("El tipo de contenido pendiente no es válido")
                path = self.directory / f"{session_id}.{pending_kind}.pending.json"
                if path.is_symlink():
                    raise SessionPersistenceError("El archivo pendiente no es seguro")
                path.unlink(missing_ok=True)
            self._fsync_directory()
        except OSError as error:
            raise SessionPersistenceError("No se pudo eliminar el contenido pendiente") from error

    def list_sessions(self) -> list[dict[str, Any]]:
        self._ensure_directory()
        records: list[dict[str, Any]] = []
        try:
            entries = sorted(self.directory.glob("*.json"))
        except OSError as error:
            raise SessionPersistenceError("No se pudieron enumerar las sesiones") from error
        for path in entries:
            if path.name.endswith(".pending.json") or not _SESSION_ID.fullmatch(path.stem):
                continue
            records.append(self.load(path.stem))
        return records

    def lease(self, session_id: str, conversation_id: str | None = None) -> SessionLease:
        self._ensure_directory()
        self._session_path(session_id)
        return SessionLease(self, session_id, conversation_id)

    def _lock_file(self, name: str) -> int:
        self._ensure_directory()
        path = self.directory / name
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.chmod(path, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            try:
                os.close(descriptor)
            except (OSError, UnboundLocalError):
                pass
            raise SessionPersistenceError("Esta sesión o conversación ya la utiliza otro proceso de ChatBridge") from error
        except OSError as error:
            try:
                os.close(descriptor)
            except (OSError, UnboundLocalError):
                pass
            raise SessionPersistenceError("No se pudo bloquear la sesión local") from error
        return descriptor

    def _write_json(self, path: Path, value: dict[str, Any], *, require_absent: bool = False) -> None:
        self._ensure_directory()
        if path.parent != self.directory or path.is_symlink():
            raise SessionPersistenceError("El destino de estado local no es seguro")
        if require_absent and path.exists():
            raise SessionPersistenceError("La sesión ya existe")
        temporary = self.directory / f".{secrets.token_hex(12)}.tmp"
        payload = json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            if require_absent and path.exists():
                temporary.unlink(missing_ok=True)
                raise SessionPersistenceError("La sesión ya existe")
            os.replace(temporary, path)
            os.chmod(path, 0o600)
            self._fsync_directory()
        except SessionPersistenceError:
            raise
        except OSError as error:
            temporary.unlink(missing_ok=True)
            raise SessionPersistenceError("No se pudo guardar atómicamente el estado privado") from error

    def _fsync_directory(self) -> None:
        descriptor = os.open(self.directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

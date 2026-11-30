"""Adaptador DOM de Playwright con una única página por ejecución."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import ipaddress
from pathlib import Path
import time
from typing import AsyncIterator
from urllib.parse import urlsplit

from .supervisor import Supervisor


class BrowserSupervisorError(RuntimeError):
    """Error seguro, sin URL ni contenido de la página."""


class BrowserDependencyError(BrowserSupervisorError):
    pass


class BrowserAuthorizationError(BrowserSupervisorError):
    pass


class BrowserConnectionError(BrowserSupervisorError):
    pass


class BrowserSelectorError(BrowserSupervisorError):
    pass


class BrowserTimeoutError(BrowserSupervisorError):
    pass


class BrowserDuplicateSendError(BrowserSupervisorError):
    pass


@dataclass(frozen=True, slots=True)
class BrowserPageSelectors:
    """Selectores y señal verificable de una interfaz de chat."""

    composer: str
    send_button: str
    assistant_messages: str
    message_id_attribute: str = "data-message-id"
    completion_attribute: str = "data-complete"
    completion_value: str = "true"
    history_ready: str = ""
    human_intervention: str | None = None
    error_indicator: str | None = None

    def __post_init__(self) -> None:
        required = (
            self.composer,
            self.send_button,
            self.assistant_messages,
            self.message_id_attribute,
            self.completion_attribute,
            self.completion_value,
            self.history_ready,
        )
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise ValueError("Los selectores, el atributo de ID y la señal de finalización son obligatorios")
        for selector in (self.human_intervention, self.error_indicator):
            if selector is not None and (not isinstance(selector, str) or not selector.strip()):
                raise ValueError("Un selector opcional debe omitirse o contener texto")


def _normalized_origin(value: str) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise BrowserAuthorizationError("La URL del navegador no es válida") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise BrowserAuthorizationError("La URL debe ser HTTP(S), sin credenciales, consulta ni fragmento")

    hostname = parsed.hostname.lower()
    is_loopback = hostname == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            is_loopback = False
    if parsed.scheme != "https" and not is_loopback:
        raise BrowserAuthorizationError("Las páginas no locales deben usar HTTPS")

    default_port = 443 if parsed.scheme == "https" else 80
    port_part = f":{port}" if port is not None and port != default_port else ""
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    return f"{parsed.scheme}://{host_part}{port_part}"


def _page_identity(value: str) -> tuple[str, str]:
    origin = _normalized_origin(value)
    path = urlsplit(value).path or "/"
    return origin, path


def _validated_profile_path(value: str | Path) -> Path:
    path = Path(value).expanduser().resolve()
    if path == Path(path.anchor):
        raise BrowserAuthorizationError("La ruta del perfil no puede ser la raíz del sistema")

    home = Path.home().resolve()
    common_profiles = (
        home / ".config/BraveSoftware/Brave-Browser",
        home / ".config/chromium",
        home / ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser",
    )
    for profile in common_profiles:
        profile = profile.resolve()
        if path == profile or path.is_relative_to(profile) or profile.is_relative_to(path):
            raise BrowserAuthorizationError("El perfil debe ser dedicado a ChatBridge")
    return path


def _dedicated_profile_directory(value: str | Path) -> Path:
    path = _validated_profile_path(value)

    marker = path / ".chatbridge-profile"
    try:
        if path.exists():
            if not path.is_dir():
                raise BrowserAuthorizationError("La ruta de perfil dedicada debe ser un directorio")
            if marker.is_file():
                return path
            if any(path.iterdir()):
                raise BrowserAuthorizationError("La carpeta existente no está marcada como perfil de ChatBridge")
        else:
            path.mkdir(parents=True)
        marker.write_text("ChatBridge dedicated Playwright profile v1\n", encoding="utf-8")
    except BrowserAuthorizationError:
        raise
    except OSError as error:
        raise BrowserConnectionError("No se pudo preparar el perfil dedicado") from error
    return path


class BrowserSupervisor(Supervisor):
    """Control DOM en un único navegador/contexto/página durante la ejecución.

    Nunca conecta a un navegador existente. Si se configura un perfil dedicado,
    Playwright crea un contexto persistente en esa ruta; no se importan ni se
    inspeccionan cookies, tokens o credenciales.
    """

    def __init__(
        self,
        page_url: str,
        *,
        authorized_origin: str,
        selectors: BrowserPageSelectors,
        executable_path: str | Path | None = None,
        headless: bool = False,
        profile_directory: str | Path | None = None,
        timeout_seconds: float = 45.0,
        poll_seconds: float = 0.05,
    ) -> None:
        if urlsplit(authorized_origin).path not in {"", "/"}:
            raise BrowserAuthorizationError("El origen autorizado no debe contener una ruta")
        self._origin = _normalized_origin(authorized_origin)
        if _normalized_origin(page_url) != self._origin:
            raise BrowserAuthorizationError("La URL debe pertenecer al origen autorizado")
        if timeout_seconds <= 0 or poll_seconds <= 0:
            raise ValueError("Los tiempos límite deben ser positivos")
        self.page_url = page_url
        self._expected_page = _page_identity(page_url)
        self.selectors = selectors
        self.executable_path = str(executable_path) if executable_path is not None else None
        self.headless = headless
        self.profile_directory = _validated_profile_path(profile_directory) if profile_directory is not None else None
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds

        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._seen_message_ids: set[str] = set()
        self._send_pending = False
        self._io_lock = asyncio.Lock()
        self._closed = False
        self._browser_disconnected = False
        self._page_crashed = False
        self._unexpected_page = False

    @property
    def recovery_supported(self) -> bool:
        """Whether the configured page/profile can identify the same chat after restart."""
        return self.profile_directory is not None and self._expected_page[1] not in {"", "/"}

    @property
    def recovery_identity(self) -> str:
        """A non-reversible page identity; raw URL paths are not written to session state."""
        material = f"{self._expected_page[0]}{self._expected_page[1]}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    async def recovery_history_hashes(self) -> list[str]:
        """Return hashes of consumed assistant IDs, never text or unconsumed messages."""
        self._check_connected()
        return sorted(
            hashlib.sha256(value.encode("utf-8")).hexdigest()
            for value in self._seen_message_ids
        )

    async def reconcile_recovery(
        self,
        *,
        identity: str,
        history_hashes: list[str],
        allow_new_messages: bool,
    ) -> None:
        """Verify same configured chat and restore the known history boundary."""
        await self.start()
        self._check_connected()
        if not self.recovery_supported:
            raise BrowserAuthorizationError(
                "La recuperación automática requiere un perfil dedicado y una URL específica de conversación"
            )
        if identity != self.recovery_identity:
            raise BrowserAuthorizationError("La identidad de la conversación del supervisor cambió")
        expected = set(history_hashes)
        if any(not isinstance(value, str) or len(value) != 64 for value in history_hashes):
            raise BrowserAuthorizationError("La instantánea privada del historial no es válida")
        messages = self._page.locator(self.selectors.assistant_messages)
        snapshot = await self._message_signature(messages)
        current_hash_to_id = {
            hashlib.sha256(value.encode("utf-8")).hexdigest(): value for value in snapshot
        }
        current = set(current_hash_to_id)
        if not expected.issubset(current) or (not allow_new_messages and current != expected):
            raise BrowserAuthorizationError(
                "El historial del supervisor cambió de forma que no permite reanudar sin riesgo"
            )
        self._seen_message_ids = {
            message_id
            for history_hash, message_id in current_hash_to_id.items()
            if history_hash in expected
        }

    async def __aenter__(self) -> BrowserSupervisor:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.close()

    async def start(self) -> None:
        """Abre la interfaz una vez; las llamadas posteriores reutilizan la página."""
        if self._closed:
            raise BrowserConnectionError("El adaptador ya está cerrado")
        if self._page is not None:
            self._check_connected()
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as error:
            raise BrowserDependencyError(
                "Instala las dependencias con python -m pip install -r requirements.txt"
            ) from error

        try:
            self._playwright = await async_playwright().start()
            launch_options: dict[str, object] = {"headless": self.headless}
            if self.executable_path is not None:
                executable = Path(self.executable_path).expanduser()
                if not executable.is_file():
                    raise BrowserConnectionError("No se encontró el ejecutable configurado")
                launch_options["executable_path"] = str(executable)

            if self.profile_directory is None:
                self._browser = await self._playwright.chromium.launch(**launch_options)
                self._browser.on("disconnected", self._on_browser_disconnected)
                self._context = await self._browser.new_context(accept_downloads=False)
                self._page = await self._context.new_page()
            else:
                profile = _dedicated_profile_directory(self.profile_directory)
                self._context = await self._playwright.chromium.launch_persistent_context(
                    str(profile),
                    **launch_options,
                    accept_downloads=False,
                )
                pages = list(self._context.pages)
                self._page = pages[0] if pages else await self._context.new_page()
                for extra_page in pages[1:]:
                    await extra_page.close()

            self._context.on("page", self._on_extra_page)
            self._page.on("crash", self._on_page_crash)
            self._page.set_default_timeout(self.timeout_seconds * 1000)
            await self._context.route("**/*", self._guard_navigation)
            if self._page.url != self.page_url:
                await self._page.goto(
                    self.page_url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_seconds * 1000,
                )
            self._check_connected()
            if await self._pending_interruption() is None:
                try:
                    await self._page.locator(self.selectors.history_ready).first.wait_for(
                        state="visible",
                        timeout=self.timeout_seconds * 1000,
                    )
                except Exception as error:
                    raise BrowserTimeoutError(
                        "La interfaz no confirmó que el historial inicial terminó de cargar"
                    ) from error
                await self._page.locator(self.selectors.composer).first.wait_for(state="visible")
            await self._snapshot_initial_history()
        except BrowserSupervisorError:
            await self.close()
            raise
        except Exception as error:
            await self.close()
            raise BrowserConnectionError("No se pudo abrir la página autorizada") from error

    def _on_browser_disconnected(self, _browser) -> None:
        self._browser_disconnected = True

    def _on_page_crash(self, _page) -> None:
        self._page_crashed = True

    def _on_extra_page(self, page) -> None:
        if page is not self._page:
            self._unexpected_page = True

    async def _snapshot_initial_history(self) -> None:
        messages = self._page.locator(self.selectors.assistant_messages)
        deadline = time.monotonic() + min(self.timeout_seconds, 5.0)
        previous_signature = None
        stable_since = time.monotonic()
        while time.monotonic() < deadline:
            self._check_connected()
            signature = await self._message_signature(messages)
            now = time.monotonic()
            if signature != previous_signature:
                previous_signature = signature
                stable_since = now
            elif now - stable_since >= min(0.2, self.timeout_seconds / 2):
                self._seen_message_ids.update(signature)
                return
            await asyncio.sleep(self.poll_seconds)
        raise BrowserTimeoutError("El historial inicial no se estabilizó")

    async def _message_snapshot(self, messages, *, target_id: str | None = None) -> list[dict[str, str | None]]:
        """Lee IDs y, solo del objetivo, finalización/texto en una operación DOM atómica."""
        snapshot = await messages.evaluate_all(
            """(items, config) => items.map(item => {
                const id = item.getAttribute(config.idAttribute);
                const record = {id};
                if (config.targetId !== null && id === config.targetId) {
                    record.completion = item.getAttribute(config.completionAttribute);
                    if (record.completion === config.completionValue) {
                        record.text = item.innerText;
                    }
                }
                return record;
            })""",
            {
                "idAttribute": self.selectors.message_id_attribute,
                "completionAttribute": self.selectors.completion_attribute,
                "completionValue": self.selectors.completion_value,
                "targetId": target_id,
            },
        )
        if not isinstance(snapshot, list):
            raise BrowserSelectorError("No se pudo obtener una instantánea del historial")
        return snapshot

    async def _message_signature(self, messages) -> tuple[str, ...]:
        snapshot = await self._message_snapshot(messages)
        signature: list[str] = []
        for record in snapshot:
            message_id = record.get("id")
            if not isinstance(message_id, str) or not message_id:
                raise BrowserSelectorError("Cada respuesta debe tener un ID DOM estable")
            signature.append(message_id)
        if len(signature) != len(set(signature)):
            raise BrowserSelectorError("Los IDs DOM de respuesta deben ser únicos")
        return tuple(signature)

    async def _guard_navigation(self, route) -> None:
        request = route.request
        if request.is_navigation_request():
            try:
                is_primary_frame = request.frame == self._page.main_frame
                is_other_main_frame = request.frame == request.frame.page.main_frame and not is_primary_frame
                unexpected_url = is_primary_frame and _page_identity(request.url) != self._expected_page
            except Exception:
                is_primary_frame = False
                is_other_main_frame = True
                unexpected_url = False
            if is_other_main_frame or unexpected_url:
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    def _check_connected(self) -> None:
        if self._closed or self._page is None or self._context is None:
            raise BrowserConnectionError("El navegador no está iniciado")
        if self._page_crashed or self._browser_disconnected:
            raise BrowserConnectionError("El navegador o la página se desconectaron")
        if self._page.is_closed() or self._context.is_closed():
            raise BrowserConnectionError("El navegador o la página se desconectaron")
        if self._unexpected_page or len(self._context.pages) != 1:
            raise BrowserAuthorizationError("La interfaz abrió una página adicional no configurada")
        if _page_identity(self._page.url) != self._expected_page:
            raise BrowserAuthorizationError("La página cambió de URL durante la ejecución")
        if self._browser is not None and not self._browser.is_connected():
            raise BrowserConnectionError("El navegador o la página se desconectaron")

    async def _is_visible(self, selector: str | None) -> bool:
        if selector is None:
            return False
        locator = self._page.locator(selector)
        if await locator.count() == 0:
            return False
        return await locator.first.is_visible()

    async def _pending_interruption(self) -> str | None:
        if await self._is_visible(self.selectors.human_intervention):
            return "REQUIRES_HUMAN"
        if await self._is_visible(self.selectors.error_indicator):
            raise BrowserSupervisorError("La página mostró un indicador de error")
        return None

    async def send(self, message: str) -> None:
        if not isinstance(message, str) or not message:
            raise ValueError("El mensaje debe ser texto no vacío")
        await self.start()
        async with self._io_lock:
            self._check_connected()
            if self._send_pending:
                raise BrowserDuplicateSendError(
                    "El envío anterior no está confirmado; no se repetirá"
                )
            if await self._pending_interruption() is not None:
                raise BrowserSupervisorError("La página requiere intervención humana antes del envío")
            composer = self._page.locator(self.selectors.composer)
            send_button = self._page.locator(self.selectors.send_button)
            if await composer.count() != 1 or await send_button.count() != 1:
                raise BrowserSelectorError("Los selectores deben identificar un campo y un botón")
            if not await composer.is_visible():
                raise BrowserSelectorError("El campo configurado no está visible")
            try:
                await composer.evaluate(
                    """(element, value) => {
                        if (element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement) {
                            const setter = Object.getOwnPropertyDescriptor(
                                Object.getPrototypeOf(element), 'value'
                            )?.set;
                            if (!setter) throw new Error('No hay setter de value');
                            setter.call(element, value);
                        } else if (element.isContentEditable) {
                            element.textContent = value;
                        } else {
                            throw new Error('El compositor no es un campo de texto compatible');
                        }
                        element.dispatchEvent(new InputEvent('input', {
                            bubbles: true,
                            composed: true,
                            inputType: 'insertText',
                            data: value,
                        }));
                        element.dispatchEvent(new Event('change', {bubbles: true, composed: true}));
                    }""",
                    message,
                )
            except Exception as error:
                raise BrowserSelectorError("No se pudo actualizar el compositor sin enfocarlo") from error

            if not await send_button.is_visible() or not await send_button.is_enabled():
                raise BrowserSelectorError("El botón de envío no está visible o habilitado")

            # DOM click no activa la ventana del sistema como un click de entrada.
            # Si su resultado es incierto, el mensaje queda pendiente y no se repite.
            self._send_pending = True
            try:
                await send_button.evaluate("button => button.click()")
            except Exception as error:
                raise BrowserConnectionError("El envío no se pudo confirmar; no se repetirá") from error

    async def receive(self) -> AsyncIterator[str]:
        message = await self._receive_complete_message()
        for offset in range(0, len(message), 4096):
            yield message[offset : offset + 4096]

    async def _receive_complete_message(self) -> str:
        await self.start()
        try:
            async with self._io_lock:
                deadline = time.monotonic() + self.timeout_seconds
                candidate_id: str | None = None
                while time.monotonic() < deadline:
                    self._check_connected()
                    interruption = await self._pending_interruption()
                    if interruption is not None:
                        return interruption

                    messages = self._page.locator(self.selectors.assistant_messages)
                    snapshot = await self._message_snapshot(messages, target_id=candidate_id)
                    signature_values = [record.get("id") for record in snapshot]
                    if any(not isinstance(message_id, str) or not message_id for message_id in signature_values):
                        raise BrowserSelectorError("Cada respuesta debe tener un ID DOM estable")
                    signature = tuple(signature_values)
                    if len(signature) != len(set(signature)):
                        raise BrowserSelectorError("Los IDs DOM de respuesta deben ser únicos")
                    new_ids = [message_id for message_id in signature if message_id not in self._seen_message_ids]
                    if candidate_id is None and len(new_ids) > 1:
                        raise BrowserSelectorError(
                            "Aparecieron varias respuestas nuevas; el orden es ambiguo"
                        )
                    if candidate_id is None and new_ids:
                        candidate_id = new_ids[0]

                    if candidate_id is not None:
                        matching = [record for record in snapshot if record.get("id") == candidate_id]
                        if not matching:
                            raise BrowserSelectorError("La respuesta nueva desapareció del DOM")
                        if len(matching) != 1:
                            raise BrowserSelectorError("La respuesta nueva no tiene un ID único")
                        complete = matching[0].get("completion")
                        if complete == self.selectors.completion_value:
                            text = matching[0].get("text")
                            if not isinstance(text, str):
                                raise BrowserSelectorError("No se pudo leer la respuesta final")
                            if not text.strip():
                                raise BrowserSupervisorError("La página marcó una respuesta vacía como completa")
                            self._seen_message_ids.add(candidate_id)
                            self._send_pending = False
                            return text
                    await asyncio.sleep(self.poll_seconds)
                raise BrowserTimeoutError("No apareció una respuesta nueva con señal de finalización")
        except BrowserSupervisorError:
            raise
        except Exception as error:
            raise BrowserConnectionError("No se pudo recibir la respuesta de la página") from error

    async def close(self) -> None:
        """Cierra explícitamente la página, contexto y navegador."""
        if self._closed:
            return
        self._closed = True
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

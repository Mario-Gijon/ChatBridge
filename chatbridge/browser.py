"""Adaptador de supervisor web en navegador Playwright aislado.

Este módulo opera únicamente sobre el DOM visible de una página cuya URL y
origen autoriza explícitamente quien lo instancia. No se conecta a perfiles
existentes ni exporta estado de navegador.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
from pathlib import Path
import time
from typing import AsyncIterator
from urllib.parse import urlsplit

from .supervisor import Supervisor


class BrowserSupervisorError(RuntimeError):
    """Error seguro del adaptador, sin URL ni contenido de la página."""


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
    """Selectores CSS que describen la interfaz de una página de chat."""

    composer: str
    send_button: str
    assistant_messages: str
    streaming_indicator: str
    human_intervention: str | None = None
    error_indicator: str | None = None
    message_id_attribute: str | None = "data-message-id"

    def __post_init__(self) -> None:
        required = (self.composer, self.send_button, self.assistant_messages, self.streaming_indicator)
        if any(not isinstance(selector, str) or not selector.strip() for selector in required):
            raise ValueError("Los selectores de entrada, envío, respuesta y progreso son obligatorios")
        for selector in (self.human_intervention, self.error_indicator):
            if selector is not None and (not isinstance(selector, str) or not selector.strip()):
                raise ValueError("Un selector opcional debe omitirse o contener texto")
        if self.message_id_attribute is not None and (
            not isinstance(self.message_id_attribute, str) or not self.message_id_attribute.strip()
        ):
            raise ValueError("El atributo de ID debe omitirse o contener texto")


def _normalized_origin(value: str, *, url_may_have_path: bool) -> str:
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
        raise BrowserAuthorizationError("Solo se admiten URLs HTTP(S) sin credenciales, consultas ni fragmento")
    if not url_may_have_path and parsed.path not in {"", "/"}:
        raise BrowserAuthorizationError("El origen autorizado debe ser solo esquema, host y puerto")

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
    return f"{parsed.scheme}://{hostname}{port_part}"


class BrowserSupervisor(Supervisor):
    """Supervisor DOM-only en un navegador headless y contexto recién creado.

    ``authorized_origin`` debe coincidir con el origen de ``page_url``. La
    navegación principal queda limitada a ese origen; no se siguen redirecciones
    de página a un dominio distinto. No se leen cookies, almacenamiento web,
    encabezados de autenticación, perfiles ni endpoints de la aplicación.
    """

    def __init__(
        self,
        page_url: str,
        *,
        authorized_origin: str,
        selectors: BrowserPageSelectors,
        executable_path: str | Path | None = None,
        timeout_seconds: float = 45.0,
        settle_seconds: float = 0.25,
        poll_seconds: float = 0.05,
        fragment_size: int = 4096,
    ) -> None:
        self._origin = _normalized_origin(authorized_origin, url_may_have_path=False)
        if _normalized_origin(page_url, url_may_have_path=True) != self._origin:
            raise BrowserAuthorizationError("La URL debe pertenecer al origen autorizado")
        if (
            timeout_seconds <= 0
            or settle_seconds < 0
            or settle_seconds > timeout_seconds
            or poll_seconds <= 0
            or fragment_size < 1
        ):
            raise ValueError("Los límites de tiempo y tamaño deben ser positivos")
        self.page_url = page_url
        self.selectors = selectors
        self.executable_path = str(executable_path) if executable_path is not None else None
        self.timeout_seconds = timeout_seconds
        self.settle_seconds = settle_seconds
        self.poll_seconds = poll_seconds
        self.fragment_size = fragment_size

        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._cursor = 0
        self._seen_message_ids: set[str] = set()
        self._send_pending = False
        self._io_lock = asyncio.Lock()
        self._closed = False
        self._page_crashed = False

    async def __aenter__(self) -> BrowserSupervisor:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.close()

    async def start(self) -> None:
        """Abre la página y establece el cursor después de los mensajes previos."""
        if self._closed:
            raise BrowserConnectionError("El adaptador ya está cerrado")
        if self._page is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as error:
            raise BrowserDependencyError(
                "Instala las dependencias del proyecto con python -m pip install -r requirements.txt"
            ) from error

        try:
            self._playwright = await async_playwright().start()
            launch_options = {"headless": True}
            if self.executable_path is not None:
                path = Path(self.executable_path).expanduser()
                if not path.is_file():
                    raise BrowserConnectionError("No se encontró el ejecutable de navegador configurado")
                launch_options["executable_path"] = str(path)
            self._browser = await self._playwright.chromium.launch(**launch_options)
            self._browser.on("disconnected", lambda _: setattr(self, "_page_crashed", True))
            self._context = await self._browser.new_context(accept_downloads=False)
            self._page = await self._context.new_page()
            self._page.on("crash", lambda _: setattr(self, "_page_crashed", True))
            self._page.set_default_timeout(self.timeout_seconds * 1000)
            await self._context.route("**/*", self._guard_main_navigation)
            await self._page.goto(self.page_url, wait_until="domcontentloaded", timeout=self.timeout_seconds * 1000)
            if await self._pending_interruption() is None:
                await self._page.locator(self.selectors.composer).first.wait_for(state="visible")
            await self._snapshot_initial_history()
        except BrowserSupervisorError:
            await self.close()
            raise
        except Exception as error:
            await self.close()
            raise BrowserConnectionError("No se pudo abrir la página autorizada") from error

    async def _snapshot_initial_history(self) -> None:
        """Espera a que la vista termine de hidratar el historial previo."""
        messages = self._page.locator(self.selectors.assistant_messages)
        deadline = time.monotonic() + max(
            self.settle_seconds + self.poll_seconds,
            min(self.timeout_seconds, 5.0),
        )
        previous_signature = None
        stable_since = time.monotonic()
        while time.monotonic() < deadline:
            signature = []
            count = await messages.count()
            for index in range(count):
                item = messages.nth(index)
                message_id = None
                if self.selectors.message_id_attribute:
                    message_id = await item.get_attribute(self.selectors.message_id_attribute)
                signature.append((message_id, await item.inner_text()))
            current_signature = tuple(signature)
            now = time.monotonic()
            if current_signature != previous_signature:
                previous_signature = current_signature
                stable_since = now
            elif now - stable_since >= self.settle_seconds:
                self._cursor = count
                if self.selectors.message_id_attribute:
                    self._seen_message_ids.update(
                        message_id
                        for message_id, _ in current_signature
                        if message_id
                    )
                return
            await asyncio.sleep(self.poll_seconds)
        raise BrowserTimeoutError("El historial de la página no se estabilizó")

    async def _guard_main_navigation(self, route) -> None:
        request = route.request
        try:
            main_frame_navigation = request.is_navigation_request() and request.frame == self._page.main_frame
        except Exception:
            main_frame_navigation = False
        if main_frame_navigation:
            try:
                origin = _normalized_origin(request.url, url_may_have_path=True)
            except BrowserAuthorizationError:
                origin = ""
            if origin != self._origin:
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    def _check_connected(self) -> None:
        if self._closed or self._page is None or self._browser is None:
            raise BrowserConnectionError("El navegador no está iniciado")
        if self._page_crashed or self._page.is_closed() or not self._browser.is_connected():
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
            interruption = await self._pending_interruption()
            if interruption is not None:
                raise BrowserSupervisorError("La página requiere intervención humana antes del envío")
            if self._send_pending:
                raise BrowserDuplicateSendError(
                    "Ya hay un envío sin respuesta nueva; se detuvo para evitar duplicados"
                )

            composer = self._page.locator(self.selectors.composer)
            send_button = self._page.locator(self.selectors.send_button)
            if await composer.count() != 1 or await send_button.count() != 1:
                raise BrowserSelectorError("Los selectores de entrada y envío deben identificar un elemento cada uno")
            try:
                await composer.fill(message)
            except Exception as error:
                raise BrowserSelectorError("No se pudo escribir en el campo configurado") from error

            # Un error al pulsar no permite saber con certeza si la página ya
            # aceptó el mensaje. Mantenerlo pendiente impide reenviarlo.
            self._send_pending = True
            try:
                await send_button.click()
            except Exception as error:
                raise BrowserConnectionError("El envío quedó sin confirmación; no se repetirá automáticamente") from error

    async def receive(self) -> AsyncIterator[str]:
        message = await self._receive_complete_message()
        for offset in range(0, len(message), self.fragment_size):
            yield message[offset : offset + self.fragment_size]

    async def _receive_complete_message(self) -> str:
        await self.start()
        try:
            async with self._io_lock:
                self._check_connected()
                deadline = time.monotonic() + self.timeout_seconds
                candidate_index: int | None = None
                candidate_id: str | None = None
                previous_text: str | None = None
                completion_started: float | None = None
                streaming_was_visible = False

                while time.monotonic() < deadline:
                    self._check_connected()
                    interruption = await self._pending_interruption()
                    if interruption is not None:
                        return interruption

                    messages = self._page.locator(self.selectors.assistant_messages)
                    count = await messages.count()
                    if candidate_index is None:
                        if self.selectors.message_id_attribute:
                            for index in range(count):
                                message_id = await messages.nth(index).get_attribute(
                                    self.selectors.message_id_attribute
                                )
                                if message_id and message_id not in self._seen_message_ids:
                                    candidate_index = index
                                    candidate_id = message_id
                                    break
                        elif count > self._cursor:
                            candidate_index = self._cursor
                        if candidate_index is not None:
                            previous_text = None
                            completion_started = None
                            streaming_was_visible = False

                    if candidate_index is not None:
                        if candidate_index >= count:
                            candidate_index = None
                        else:
                            text = await messages.nth(candidate_index).inner_text()
                            streaming = await self._is_visible(self.selectors.streaming_indicator)
                            now = time.monotonic()
                            if text != previous_text:
                                previous_text = text
                                completion_started = None
                            if streaming:
                                streaming_was_visible = True
                                completion_started = None
                            elif text.strip():
                                if completion_started is None or streaming_was_visible:
                                    completion_started = now
                                    streaming_was_visible = False
                                if now - completion_started >= self.settle_seconds:
                                    if candidate_id:
                                        self._seen_message_ids.add(candidate_id)
                                    self._cursor = max(self._cursor + 1, candidate_index + 1)
                                    self._send_pending = False
                                    return text
                    await asyncio.sleep(self.poll_seconds)

                raise BrowserTimeoutError(
                    "No apareció una respuesta nueva y completa dentro del límite de espera"
                )
        except BrowserSupervisorError:
            raise
        except Exception as error:
            raise BrowserConnectionError("No se pudo recibir la respuesta de la página") from error

    async def close(self) -> None:
        """Cierra la página, el contexto temporal, el navegador y Playwright."""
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

"""Pruebas del navegador contra la página efímera de loopback."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from chatbridge.browser import (
    BrowserAuthorizationError,
    BrowserConnectionError,
    BrowserDuplicateSendError,
    BrowserPageSelectors,
    BrowserSelectorError,
    BrowserSupervisor,
    BrowserSupervisorError,
    BrowserTimeoutError,
)
from chatbridge.config import ChatBridgeConfig
from chatbridge.local_web import LocalSupervisorWeb
from chatbridge.mock import MockDeveloper
from chatbridge.persistence import SessionStore
from chatbridge.session import INITIAL_SUPERVISOR_INSTRUCTION, SessionRunner, SessionState


def selectors() -> BrowserPageSelectors:
    return BrowserPageSelectors(
        composer="#composer",
        send_button="#send",
        assistant_messages="article[data-role='assistant']",
        message_id_attribute="data-message-id",
        completion_attribute="data-complete",
        completion_value="true",
        history_ready="#history-ready",
        human_intervention="#human",
        error_indicator="#error",
    )


class BrowserAuthorizationTests(unittest.TestCase):
    def test_requires_explicit_secure_matching_origin_and_path(self):
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor("http://example.com/chat", authorized_origin="http://example.com", selectors=selectors())
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor("https://example.com/chat", authorized_origin="https://other.example", selectors=selectors())
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor("https://example.com/chat?query=x", authorized_origin="https://example.com", selectors=selectors())
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor("https://user:blocked@example.com/chat", authorized_origin="https://example.com", selectors=selectors())
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor("https://example.com/chat", authorized_origin="https://example.com/other", selectors=selectors())

    def test_rejects_standard_browser_profiles_for_persistent_mode(self):
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor(
                "http://127.0.0.1:8000/chat",
                authorized_origin="http://127.0.0.1:8000",
                selectors=selectors(),
                profile_directory=Path.home() / ".config/chromium",
            )

    def test_recovery_requires_a_dedicated_profile_and_conversation_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            dedicated = BrowserSupervisor(
                "http://127.0.0.1:8000/chat/room-7",
                authorized_origin="http://127.0.0.1:8000",
                selectors=selectors(),
                profile_directory=Path(temporary) / "profile",
            )
            self.assertTrue(dedicated.recovery_supported)
            self.assertEqual(len(dedicated.recovery_identity), 64)
            self.assertNotIn("room-7", dedicated.recovery_identity)

        temporary_context = BrowserSupervisor(
            "http://127.0.0.1:8000/chat/room-7",
            authorized_origin="http://127.0.0.1:8000",
            selectors=selectors(),
        )
        generic_chat = BrowserSupervisor(
            "http://127.0.0.1:8000/",
            authorized_origin="http://127.0.0.1:8000",
            selectors=selectors(),
            profile_directory=Path("/tmp/chatbridge-test-profile"),
        )
        self.assertFalse(temporary_context.recovery_supported)
        self.assertFalse(generic_chat.recovery_supported)


class BrowserRecoveryReconciliationTests(unittest.IsolatedAsyncioTestCase):
    def make_stub(self, message_ids: tuple[str, ...]) -> BrowserSupervisor:
        browser = BrowserSupervisor(
            "http://127.0.0.1:8000/chat/room-7",
            authorized_origin="http://127.0.0.1:8000",
            selectors=selectors(),
            profile_directory=Path("/tmp/chatbridge-recovery-test-profile"),
        )
        browser._page = object()
        browser._context = object()
        browser._closed = False
        browser._message_signature = lambda _messages: asyncio.sleep(0, result=message_ids)
        browser._check_connected = lambda: None
        browser.start = lambda: asyncio.sleep(0)
        browser._page = SimplePage()
        return browser

    async def test_history_reconciliation_uses_hashes_and_allows_only_declared_new_messages(self):
        browser = self.make_stub(("old-a", "old-b", "new-c"))
        old_hashes = sorted(hashlib.sha256(value.encode()).hexdigest() for value in ("old-a", "old-b"))
        await browser.reconcile_recovery(
            identity=browser.recovery_identity,
            history_hashes=old_hashes,
            allow_new_messages=True,
        )
        self.assertEqual(browser._seen_message_ids, {"old-a", "old-b"})

        with self.assertRaises(BrowserAuthorizationError):
            await browser.reconcile_recovery(
                identity=browser.recovery_identity,
                history_hashes=old_hashes,
                allow_new_messages=False,
            )

    async def test_persisted_history_boundary_excludes_unconsumed_new_message(self):
        browser = self.make_stub(("old-a", "new-c"))
        browser._seen_message_ids = {"old-a"}

        hashes = await browser.recovery_history_hashes()

        self.assertEqual(hashes, [hashlib.sha256(b"old-a").hexdigest()])


class SimplePage:
    def locator(self, _selector):
        return self


_PLAYWRIGHT_AVAILABLE = importlib.util.find_spec("playwright") is not None
_BROWSER_EXECUTABLE = shutil.which("brave") or shutil.which("chromium")


@unittest.skipUnless(
    _PLAYWRIGHT_AVAILABLE and _BROWSER_EXECUTABLE,
    "requiere Playwright y Brave/Chromium para pruebas locales",
)
class BrowserLocalIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.web: LocalSupervisorWeb | None = None
        self.supervisors: list[BrowserSupervisor] = []

    async def asyncTearDown(self):
        for supervisor in self.supervisors:
            await supervisor.close()
        if self.web is not None:
            self.web.close()

    def make_web(self, *, messages=None, mode="sequence") -> LocalSupervisorWeb:
        web = LocalSupervisorWeb(messages=messages or (
            "BEGIN_CODEX_PROMPT\nPrimer prompt\nEND_CODEX_PROMPT",
            "BEGIN_CODEX_PROMPT\nSegundo prompt\ncon dos líneas\nEND_CODEX_PROMPT",
            "PROJECT_FINISHED",
        ), mode=mode).start()
        self.web = web
        return web

    def make_supervisor(
        self,
        web: LocalSupervisorWeb,
        *,
        timeout_seconds: float = 2.0,
        profile_directory: Path | None = None,
        page_url: str | None = None,
    ) -> BrowserSupervisor:
        supervisor = BrowserSupervisor(
            page_url or web.url,
            authorized_origin=web.origin,
            selectors=selectors(),
            executable_path=_BROWSER_EXECUTABLE,
            headless=True,
            profile_directory=profile_directory,
            timeout_seconds=timeout_seconds,
            poll_seconds=0.02,
        )
        self.supervisors.append(supervisor)
        return supervisor

    @staticmethod
    def config(max_exchanges: int = 0) -> ChatBridgeConfig:
        root = Path.cwd()
        return ChatBridgeConfig(root, (root,), "mock", "Instant", None, None, 5, max_exchanges)

    async def test_full_local_exchange_reuses_one_browser_page_and_context(self):
        web = self.make_web()
        supervisor = self.make_supervisor(web)
        developer = MockDeveloper()
        await supervisor.start()
        page_identity = id(supervisor._page)
        context_identity = id(supervisor._context)

        result = await SessionRunner(self.config(), supervisor, developer).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(result.completed_exchanges, 2)
        self.assertEqual(developer.received_prompts, ["Primer prompt", "Segundo prompt\ncon dos líneas"])
        self.assertEqual(len(web.sent_messages), 2)
        self.assertEqual(id(supervisor._page), page_identity)
        self.assertEqual(id(supervisor._context), context_identity)
        self.assertEqual(len(supervisor._context.pages), 1)
        self.assertFalse(supervisor._closed)
        await supervisor.close()
        self.assertTrue(supervisor._closed)

    async def test_wait_mode_ignores_a_complete_prompt_in_existing_browser_history(self):
        old_prompt = "BEGIN_CODEX_PROMPT\nPrompt antiguo del historial\nEND_CODEX_PROMPT"
        web = self.make_web(messages=("PROJECT_FINISHED",), mode="history-prompt")
        supervisor = self.make_supervisor(web, timeout_seconds=0.4)
        developer = MockDeveloper()
        await supervisor.start()

        result = await SessionRunner(replace(self.config(), startup_mode="wait"), supervisor, developer).run()

        self.assertEqual(result.state, SessionState.ERROR)
        self.assertIn("BrowserTimeoutError", result.reason)
        self.assertEqual(developer.received_prompts, [])
        self.assertEqual(web.sent_messages, ())
        self.assertNotIn(old_prompt, developer.received_prompts)

    async def test_wait_mode_waits_for_history_ready_before_registering_existing_messages(self):
        web = self.make_web(messages=("PROJECT_FINISHED",), mode="late-history")
        supervisor = self.make_supervisor(web, timeout_seconds=1.5)
        developer = MockDeveloper()
        started = time.monotonic()
        await supervisor.start()

        result = await SessionRunner(replace(self.config(), startup_mode="wait"), supervisor, developer).run()

        self.assertGreaterEqual(time.monotonic() - started, 0.3)
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertEqual(developer.received_prompts, [])
        self.assertEqual(web.sent_messages, ())

    async def test_missing_history_ready_signal_fails_closed(self):
        from dataclasses import replace as dataclass_replace

        web = self.make_web()
        supervisor = self.make_supervisor(web, timeout_seconds=0.25)
        supervisor.selectors = dataclass_replace(selectors(), history_ready="#missing-ready")

        with self.assertRaises(BrowserTimeoutError):
            await supervisor.start()

    async def test_selected_prompt_runs_once_while_existing_history_is_skipped(self):
        web = self.make_web(messages=("PROJECT_FINISHED",), mode="primed")
        supervisor = self.make_supervisor(web)
        developer = MockDeveloper()
        await supervisor.start()

        result = await SessionRunner(
            replace(self.config(), startup_mode="initial_prompt"),
            supervisor,
            developer,
            initial_prompt="Prompt local autorizado",
        ).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, ["Prompt local autorizado"])
        self.assertEqual(len(web.sent_messages), 1)
        self.assertNotIn("Prompt antiguo del historial", developer.received_prompts)

    async def test_initial_instruction_requests_one_fresh_supervisor_message(self):
        web = self.make_web(
            messages=("BEGIN_CODEX_PROMPT\nTarea nueva\nEND_CODEX_PROMPT", "PROJECT_FINISHED"),
            mode="primed",
        )
        supervisor = self.make_supervisor(web)
        developer = MockDeveloper()
        await supervisor.start()

        result = await SessionRunner(
            replace(self.config(), startup_mode="initial_instruction"), supervisor, developer
        ).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, ["Tarea nueva"])
        self.assertEqual(web.sent_messages.count(INITIAL_SUPERVISOR_INSTRUCTION), 1)
        self.assertEqual(len(web.sent_messages), 2)
        self.assertNotIn("Prompt antiguo del historial", developer.received_prompts)

    async def test_send_updates_the_page_without_focusing_a_form_control(self):
        web = self.make_web()
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        first_prompt = "".join([part async for part in supervisor.receive()])
        self.assertIn("Primer prompt", first_prompt)
        initial_active_element = await supervisor._page.evaluate(
            "document.activeElement?.id || document.activeElement?.tagName"
        )

        await supervisor.send("mensaje multilínea\nsegunda línea")
        final_active_element = await supervisor._page.evaluate(
            "document.activeElement?.id || document.activeElement?.tagName"
        )
        self.assertEqual(final_active_element, initial_active_element)
        self.assertNotEqual(final_active_element, "composer")
        response = "".join([part async for part in supervisor.receive()])
        self.assertIn("Segundo prompt", response)
        self.assertEqual(web.sent_messages, ("mensaje multilínea\nsegunda línea",))

    async def test_waits_for_explicit_completion_attribute_after_text_stops_changing(self):
        web = self.make_web(mode="delayed-completion")
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        initial = "".join([part async for part in supervisor.receive()])
        self.assertIn("Primer prompt", initial)
        await supervisor.send("respuesta")
        started = time.monotonic()

        response = "".join([part async for part in supervisor.receive()])

        self.assertIn("Segundo prompt", response)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)

    async def test_dom_reordering_does_not_replace_new_message_with_old_history(self):
        web = self.make_web(mode="reorder")
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        initial = "".join([part async for part in supervisor.receive()])
        self.assertIn("Primer prompt", initial)

        await supervisor.send("respuesta")
        try:
            second = "".join([part async for part in supervisor.receive()])
        except BrowserSelectorError as error:
            ids = await supervisor._page.locator(selectors().assistant_messages).evaluate_all(
                "items => items.map(item => item.getAttribute('data-message-id'))"
            )
            self.fail(f"{error}; IDs sintéticos actuales: {ids}")

        self.assertIn("Segundo prompt", second)
        self.assertNotIn("Mensaje anterior", second)

    async def test_ambiguous_multiple_new_responses_fail_closed(self):
        web = self.make_web(mode="ambiguous")
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        await supervisor.send("respuesta")
        with self.assertRaises(BrowserSelectorError):
            _ = [part async for part in supervisor.receive()]

    async def test_incomplete_response_does_not_finish_on_stable_text(self):
        web = self.make_web(mode="incomplete")
        supervisor = self.make_supervisor(web, timeout_seconds=0.45)
        await supervisor.start()
        await supervisor.send("respuesta")
        with self.assertRaises(BrowserTimeoutError):
            _ = [part async for part in supervisor.receive()]

    async def test_unexpected_same_origin_navigation_is_rejected(self):
        web = self.make_web(mode="navigate")
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        await supervisor.send("respuesta")
        with self.assertRaises(BrowserAuthorizationError):
            _ = [part async for part in supervisor.receive()]

    async def test_cross_origin_redirect_is_blocked(self):
        web = self.make_web()
        supervisor = self.make_supervisor(web, page_url=f"{web.origin}/redirect")
        with self.assertRaises(BrowserSupervisorError):
            await supervisor.start()

    async def test_error_human_timeout_and_duplicate_sends(self):
        for mode, expected in (
            ("error", BrowserSupervisorError),
            ("human", None),
            ("timeout", BrowserTimeoutError),
        ):
            with self.subTest(mode=mode):
                web = self.make_web(mode=mode)
                supervisor = self.make_supervisor(web, timeout_seconds=0.45)
                await supervisor.start()
                await supervisor.send("respuesta multilínea\nsegunda línea")
                with self.assertRaises(BrowserDuplicateSendError):
                    await supervisor.send("reenvío")
                if mode == "human":
                    response = "".join([part async for part in supervisor.receive()])
                    self.assertEqual(response, "REQUIRES_HUMAN")
                else:
                    with self.assertRaises(expected):
                        _ = [part async for part in supervisor.receive()]
                await supervisor.close()
                web.close()
                self.web = None

    async def test_disconnection_is_detected(self):
        web = self.make_web()
        supervisor = self.make_supervisor(web)
        await supervisor.start()
        await supervisor._browser.close()
        with self.assertRaises(BrowserConnectionError):
            _ = [part async for part in supervisor.receive()]

    async def test_persistent_profile_is_dedicated_reusable_and_explicitly_closed(self):
        web = self.make_web()
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root) / "chatbridge-profile"
            first = self.make_supervisor(web, profile_directory=profile)
            await first.start()
            self.assertEqual(len(first._context.pages), 1)
            context = first._context
            await first.close()
            self.assertTrue(context.is_closed())
            second = self.make_supervisor(web, profile_directory=profile)
            await second.start()
            self.assertEqual(len(second._context.pages), 1)
            self.assertNotEqual(id(second._context), id(context))
            await second.close()

    async def test_local_supervisor_recovers_after_a_full_python_process_interruption(self):
        prompt = "BEGIN_CODEX_PROMPT\nPrimera tarea local\nEND_CODEX_PROMPT"
        web = self.make_web(messages=(prompt, "PROJECT_FINISHED"), mode="durable")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            state = root / "state" / "chatbridge" / "sessions"
            profile = root / "dedicated-profile"
            session_id = "a" * 24
            child_code = textwrap.dedent(
                """
                import asyncio, sys
                from pathlib import Path
                from chatbridge.browser import BrowserPageSelectors, BrowserSupervisor
                from chatbridge.config import ChatBridgeConfig
                from chatbridge.persistence import SessionStore, configuration_fingerprint
                from chatbridge.session import SessionRunner

                state, project, url, profile, session_id, browser_executable, mode = sys.argv[1:]
                project, profile = Path(project), Path(profile)
                selectors = BrowserPageSelectors(
                    composer='#composer', send_button='#send',
                    assistant_messages='article[data-role="assistant"]',
                    message_id_attribute='data-message-id',
                    completion_attribute='data-complete', completion_value='true',
                    history_ready='#history-ready',
                )
                config = ChatBridgeConfig(
                    project, (project,), 'browser', 'Instant', 'local-sim', 'low', 5, 0,
                )
                store = SessionStore(Path(state), protected_paths=(project,))
                browser = BrowserSupervisor(
                    url, authorized_origin=url.rsplit('/', 1)[0], selectors=selectors,
                    executable_path=browser_executable, headless=True,
                    profile_directory=profile, timeout_seconds=10, poll_seconds=0.02,
                )

                class Developer:
                    session_id = 'synthetic-local-thread'
                    async def respond(self, _prompt):
                        if mode == 'first':
                            return 'respuesta local simulada'
                        raise AssertionError('la recuperación no debe repetir Codex')

                async def run_first():
                    await browser.start()
                    fingerprint = configuration_fingerprint(
                        config, effective_model='local-sim', effective_reasoning='low',
                    )
                    store.create({
                        'session_id': session_id,
                        'configuration_fingerprint': fingerprint,
                        'working_directory': str(project),
                        'authorized_repositories': [str(project)],
                        'supervisor_adapter': 'browser',
                        'supervisor_model': 'Instant',
                        'supervisor_conversation_mode': 'existing',
                        'startup_mode': 'wait',
                        'model': 'local-sim', 'reasoning': 'low',
                        'codex_conversation_id': 'synthetic-local-thread',
                        'supervisor_identity': {
                            'adapter': 'BrowserSupervisor',
                            'fingerprint': browser.recovery_identity,
                        },
                        'supervisor_recoverable': True,
                        'browser_profile_persistent': True,
                        'supervisor_history_hashes': await browser.recovery_history_hashes(),
                    })
                    with store.lease(session_id, 'synthetic-local-thread'):
                        runner = SessionRunner(
                            config, browser, Developer(), journal=store, session_id=session_id,
                        )
                        task = asyncio.create_task(runner.run())
                        while True:
                            record = store.load(session_id)
                            operation = record.get('pending_operation') or {}
                            if (
                                record.get('completed_exchanges') == 1
                                and record.get('phase') == 'waiting_supervisor'
                                and operation.get('status') == 'awaiting_supervisor_reply'
                            ):
                                print('INTERRUPT_READY', flush=True)
                                await asyncio.Event().wait()
                            if task.done():
                                raise AssertionError('la prueba terminó antes de la interrupción')
                            await asyncio.sleep(0.01)

                async def run_resume():
                    record = store.load(session_id)
                    pending = store.read_pending(session_id, 'response')
                    if pending is None:
                        raise AssertionError('falta la respuesta privada pendiente')
                    await browser.start()
                    import hashlib
                    current_ids = await browser._message_signature(
                        browser._page.locator(selectors.assistant_messages)
                    )
                    current_hashes = {hashlib.sha256(value.encode()).hexdigest() for value in current_ids}
                    expected_hashes = set(record['supervisor_history_hashes'])
                    if not expected_hashes.issubset(current_hashes):
                        raise AssertionError(
                            'límite de historial no presente tras reiniciar: '
                            f'missing={sorted(value[:12] for value in expected_hashes - current_hashes)}; '
                            f'current={sorted(value[:12] for value in current_hashes)}'
                        )
                    await browser.reconcile_recovery(
                        identity=record['supervisor_identity']['fingerprint'],
                        history_hashes=record['supervisor_history_hashes'],
                        allow_new_messages=True,
                    )
                    with store.lease(session_id, 'synthetic-local-thread'):
                        runner = SessionRunner(
                            config, browser, Developer(), journal=store,
                            resume_record=record, pending_artifact=pending,
                        )
                        result = await runner.run()
                    print(f'RESULT={result.state.value}:{result.reason}', flush=True)

                async def main():
                    try:
                        if mode == 'first':
                            await run_first()
                        else:
                            await run_resume()
                    finally:
                        await browser.close()

                asyncio.run(main())
                """
            )
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(Path.cwd())
            environment["PYTHONUNBUFFERED"] = "1"
            first = subprocess.Popen(
                [
                    sys.executable, "-c", child_code, str(state), str(project), web.url,
                    str(profile), session_id, str(_BROWSER_EXECUTABLE), "first",
                ],
                cwd=Path.cwd(),
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            store = SessionStore(state, protected_paths=(project,))
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if first.poll() is not None:
                    stdout, stderr = first.communicate(timeout=2)
                    self.fail(f"El primer proceso terminó antes de la interrupción: {stdout} {stderr}")
                if len(web.sent_messages) == 1 and len(web._server.durable_messages) == 2:
                    try:
                        record = store.load(session_id)
                    except Exception:
                        await asyncio.sleep(0.02)
                        continue
                    operation = record.get("pending_operation") or {}
                    if (
                        record.get("completed_exchanges") == 1
                        and record.get("phase") == "waiting_supervisor"
                        and operation.get("status") == "awaiting_supervisor_reply"
                    ):
                        break
                await asyncio.sleep(0.02)
            else:
                try:
                    os.killpg(first.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                stdout, stderr = first.communicate(timeout=5)
                self.fail(f"No se alcanzó el punto de interrupción local: {stdout} {stderr}")

            os.killpg(first.pid, signal.SIGKILL)
            first.communicate(timeout=5)
            pending = store.read_pending(session_id, "response")
            self.assertEqual(pending, ("response", "respuesta local simulada"))

            resumed = subprocess.run(
                [
                    sys.executable, "-c", child_code, str(state), str(project), web.url,
                    str(profile), session_id, str(_BROWSER_EXECUTABLE), "resume",
                ],
                cwd=Path.cwd(),
                env=environment,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(resumed.returncode, 0, f"{resumed.stderr}\n{resumed.stdout}")
            self.assertIn("RESULT=finalizado:PROJECT_FINISHED", resumed.stdout)
            self.assertEqual(web.sent_messages, ("respuesta local simulada",))
            self.assertEqual(store.load(session_id)["phase"], "finished")


if __name__ == "__main__":
    unittest.main()

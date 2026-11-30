import asyncio
from contextlib import redirect_stderr, redirect_stdout
import json
from pathlib import Path
import io
import os
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from chatbridge.codex import CodexAuthMode
from chatbridge.config import ChatBridgeConfig
from chatbridge.browser import BrowserPageSelectors, BrowserTimeoutError
from chatbridge.config import BrowserSupervisorConfig
from chatbridge.integration import run_read_only_web_test
from chatbridge.mock import MockDeveloper, MockSupervisor
from chatbridge.runtime import (
    _run_controlled,
    codex_thread_runtime_status,
    main_configured_session,
    main_resume_session,
    run_configured_session,
)
from chatbridge.persistence import SessionStore, configuration_fingerprint
from chatbridge.session import SessionRunner


def config() -> ChatBridgeConfig:
    root = Path.cwd()
    return ChatBridgeConfig(root, (root,), "mock", "Instant", "test-model", "high", 5, 0)


class RuntimeAuthorizationTests(unittest.TestCase):
    def test_controlled_run_reports_initial_and_final_states(self):
        output = io.StringIO()
        runner = SessionRunner(config(), MockSupervisor(["PROJECT_FINISHED"]), MockDeveloper())
        with redirect_stdout(output):
            result = asyncio.run(_run_controlled(runner, browser=None, keep_visible_window=False))
        self.assertEqual(result.state.value, "finalizado")
        self.assertIn("Estado actual: esperando al supervisor", output.getvalue())
        self.assertIn("Estado final: finalizado", output.getvalue())

    def test_codex_status_probe_uses_official_read_only_thread_list_without_turns(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fake = root / "codex"
            capture = root / "requests.json"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "initialize = json.loads(sys.stdin.readline())\n"
                "print(json.dumps({'id': 0, 'result': {}}), flush=True)\n"
                "initialized = json.loads(sys.stdin.readline())\n"
                "listing = json.loads(sys.stdin.readline())\n"
                "requests = [initialize, initialized, listing]\n"
                "with open(os.environ['STATUS_REQUEST_CAPTURE'], 'w') as stream: json.dump(requests, stream)\n"
                "print(json.dumps({'id': 1, 'result': {'data': [{'id': 'target-thread', 'status': {'type': 'active'}, 'preview': 'PRIVATE_THREAD_TEXT'}]}}), flush=True)\n",
                encoding="utf-8",
            )
            fake.chmod(0o700)
            with patch.dict(os.environ, {"STATUS_REQUEST_CAPTURE": str(capture)}):
                status = codex_thread_runtime_status(str(fake), "target-thread", Path.cwd())
            self.assertEqual(status, "active")
            requests = json.loads(capture.read_text(encoding="utf-8"))
            listing = next(request for request in requests if request.get("method") == "thread/list")
            self.assertEqual(listing["params"]["includedThreadIds"], ["target-thread"])
            self.assertTrue(listing["params"]["useStateDbOnly"])
            self.assertNotIn("includeTurns", listing["params"])
            self.assertNotIn("PRIVATE_THREAD_TEXT", status)

    def test_browser_start_failure_is_reported_without_a_traceback(self):
        from dataclasses import replace

        class FailedBrowser:
            headless = True

            def __init__(self):
                self.closed = False

            async def start(self):
                raise BrowserTimeoutError("history_ready missing")

            async def close(self):
                self.closed = True

        browser = FailedBrowser()
        error_output = io.StringIO()
        with (
            patch("chatbridge.runtime.configured_browser", return_value=browser),
            patch("chatbridge.codex.CodexDeveloper"),
            redirect_stderr(error_output),
        ):
            result = asyncio.run(
                run_configured_session(replace(config(), supervisor_adapter="browser"))
            )

        self.assertEqual(result, 1)
        self.assertTrue(browser.closed)
        self.assertIn("BrowserTimeoutError", error_output.getvalue())
        self.assertNotIn("Traceback", error_output.getvalue())

    def test_run_refuses_noninteractive_use_before_codex_lookup(self):
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: False)):
            with patch("chatbridge.runtime.shutil.which") as which:
                result = main_configured_session(config())

        self.assertEqual(result, 2)
        which.assert_not_called()

    def test_run_never_combines_the_mock_supervisor_with_real_codex(self):
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: True)):
            with patch("chatbridge.runtime.shutil.which") as which:
                result = main_configured_session(config())
        self.assertEqual(result, 2)
        which.assert_not_called()

    def test_run_requires_exact_model_confirmation_before_starting_session(self):
        from dataclasses import replace

        selectors = BrowserPageSelectors(
            composer="#composer", send_button="#send", assistant_messages="article.assistant",
            message_id_attribute="data-id", completion_attribute="data-complete",
            completion_value="true", history_ready="#ready",
        )
        browser_config = BrowserSupervisorConfig(
            "https://authorized.example/chat", "https://authorized.example", selectors,
            provider_automation_authorized=True,
        )
        browser_project_config = replace(config(), supervisor_adapter="browser", browser=browser_config)
        preview = io.StringIO()
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: True)):
            with patch("chatbridge.runtime.shutil.which", return_value="/usr/bin/codex"):
                with patch("chatbridge.runtime.validate_workspace", return_value=(Path.cwd(), (Path.cwd(),))):
                    with patch("chatbridge.runtime.detect_codex_auth_mode", return_value=CodexAuthMode.CHATGPT):
                        with patch("chatbridge.runtime.effective_cli_settings", return_value=("test-model", "high")):
                            with patch("chatbridge.runtime.asyncio.run") as run, redirect_stdout(preview):
                                result = main_configured_session(browser_project_config, confirmation_input=lambda _prompt: "no")

        self.assertEqual(result, 1)
        run.assert_not_called()
        self.assertIn("Directorio de trabajo:", preview.getvalue())
        self.assertIn("Repositorios autorizados:", preview.getvalue())
        self.assertIn("Codex: modelo test-model; razonamiento high", preview.getvalue())
        self.assertIn("Conversación Codex: iniciar un hilo nuevo", preview.getvalue())
        self.assertIn("Límite de intercambios: sin límite", preview.getvalue())

    def test_resume_refuses_unknown_codex_execution_without_retry_or_status_guess(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"XDG_STATE_HOME": temporary}):
                store = SessionStore()
                session_id = store.create({
                    "phase": "codex_running",
                    "working_directory": str(Path.cwd()),
                    "authorized_repositories": [str(Path.cwd())],
                    "codex_work_started": True,
                    "codex_conversation_id": "known-thread",
                })
                error = io.StringIO()
                with (
                    patch("chatbridge.runtime.shutil.which", return_value="/usr/bin/codex") as which,
                    patch("chatbridge.runtime.codex_thread_runtime_status", return_value="active") as status,
                    redirect_stderr(error),
                    redirect_stdout(io.StringIO()),
                ):
                    result = main_resume_session(config(), session_id)
        self.assertEqual(result, 2)
        which.assert_called_once_with("codex")
        status.assert_called_once_with("/usr/bin/codex", "known-thread", Path.cwd())
        self.assertIn("revisa Codex y el supervisor manualmente", error.getvalue())

    def test_resume_rejects_configuration_or_model_change_before_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"XDG_STATE_HOME": temporary}):
                store = SessionStore()
                test_config = config()
                fingerprint = configuration_fingerprint(
                    test_config,
                    effective_model="test-model",
                    effective_reasoning="high",
                )
                session_id = store.create({
                    "configuration_fingerprint": fingerprint,
                    "phase": "waiting_supervisor",
                    "working_directory": str(Path.cwd()),
                    "authorized_repositories": [str(Path.cwd())],
                })
                error = io.StringIO()
                with (
                    patch("chatbridge.runtime.effective_cli_settings", return_value=("different-model", "high")),
                    patch("chatbridge.runtime.shutil.which") as which,
                    redirect_stderr(error),
                ):
                    result = main_resume_session(test_config, session_id)
        self.assertEqual(result, 2)
        which.assert_not_called()
        self.assertIn("cambió el proyecto, la configuración, el modelo o el razonamiento", error.getvalue())

    def test_web_codex_refuses_noninteractive_use_before_codex_lookup(self):
        with patch("chatbridge.integration.sys.stdin", SimpleNamespace(isatty=lambda: False)):
            with patch("chatbridge.integration.shutil.which") as which:
                result = asyncio.run(run_read_only_web_test(config()))

        self.assertEqual(result, 2)
        which.assert_not_called()

    def test_web_codex_requires_exact_confirmation_before_creating_experiment(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            test_config = ChatBridgeConfig(
                workspace, (workspace,), "mock", "Instant", "test-model", "high", 5, 0
            )
            with patch("chatbridge.integration.sys.stdin", SimpleNamespace(isatty=lambda: True)):
                with patch("chatbridge.integration.shutil.which", return_value="/usr/bin/codex"):
                    with patch("chatbridge.integration.validate_workspace", return_value=(workspace, (workspace,))):
                        with patch("chatbridge.integration.detect_codex_auth_mode", return_value=CodexAuthMode.CHATGPT):
                            with patch("chatbridge.integration.effective_cli_settings", return_value=("test-model", "high")):
                                with patch("chatbridge.integration.tempfile.mkdtemp") as mkdtemp:
                                    result = asyncio.run(
                                        run_read_only_web_test(test_config, confirmation_input=lambda _prompt: "no")
                                    )

        self.assertEqual(result, 1)
        mkdtemp.assert_not_called()

    def test_web_codex_experiment_ignores_configured_conversation_and_starts_fresh(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            test_config = ChatBridgeConfig(
                workspace,
                (workspace,),
                "mock",
                "Instant",
                "test-model",
                "high",
                5,
                0,
                codex_conversation_id="professional-thread",
            )
            constructors = []

            class FakeBrowser(MockSupervisor):
                headless = True

                def __init__(self):
                    super().__init__((
                        "BEGIN_CODEX_PROMPT\nprimera tarea\nEND_CODEX_PROMPT",
                        "BEGIN_CODEX_PROMPT\nsegunda tarea\nEND_CODEX_PROMPT",
                        "PROJECT_FINISHED",
                    ))

                async def start(self):
                    return None

                async def close(self):
                    return None

            class FakeDeveloper:
                def __init__(self, config, **kwargs):
                    constructors.append((config.codex_conversation_id, kwargs.get("session_id")))
                    self.config = config
                    self.session_id = None

                async def respond(self, _prompt):
                    self.session_id = self.session_id or "fresh-experimental-thread"
                    return (self.config.working_directory / "reference.txt").read_text(encoding="utf-8")

            class FakeLocalWeb:
                url = "http://127.0.0.1:8765/chat"
                origin = "http://127.0.0.1:8765"

                def start(self):
                    return self

                def close(self):
                    return None

            with (
                patch("chatbridge.integration.sys.stdin", SimpleNamespace(isatty=lambda: True)),
                patch("chatbridge.integration.shutil.which", return_value="/usr/bin/codex"),
                patch("chatbridge.integration.detect_codex_auth_mode", return_value=CodexAuthMode.CHATGPT),
                patch("chatbridge.integration.effective_cli_settings", return_value=("test-model", "high")),
                patch("chatbridge.integration.LocalSupervisorWeb", side_effect=lambda _messages: FakeLocalWeb()),
                patch("chatbridge.integration.BrowserSupervisor", side_effect=lambda *args, **kwargs: FakeBrowser()),
                patch("chatbridge.integration.CodexDeveloper", FakeDeveloper),
            ):
                result = asyncio.run(
                    run_read_only_web_test(
                        test_config,
                        confirmation_input=lambda _prompt: "PROBAR INTEGRACIÓN test-model high",
                    )
                )

        self.assertEqual(result, 0)
        self.assertEqual(constructors, [(None, None)])


if __name__ == "__main__":
    unittest.main()

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import io
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from chatbridge.codex import CodexAuthMode
from chatbridge.config import ChatBridgeConfig
from chatbridge.browser import BrowserTimeoutError
from chatbridge.integration import run_read_only_web_test
from chatbridge.mock import MockSupervisor
from chatbridge.runtime import main_configured_session, run_configured_session


def config() -> ChatBridgeConfig:
    root = Path.cwd()
    return ChatBridgeConfig(root, (root,), "mock", "Instant", "test-model", "high", 5, 0)


class RuntimeAuthorizationTests(unittest.TestCase):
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

    def test_run_requires_exact_model_confirmation_before_starting_session(self):
        preview = io.StringIO()
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: True)):
            with patch("chatbridge.runtime.shutil.which", return_value="/usr/bin/codex"):
                with patch("chatbridge.runtime.validate_workspace", return_value=(Path.cwd(), (Path.cwd(),))):
                    with patch("chatbridge.runtime.detect_codex_auth_mode", return_value=CodexAuthMode.CHATGPT):
                        with patch("chatbridge.runtime.effective_cli_settings", return_value=("test-model", "high")):
                            with patch("chatbridge.runtime.asyncio.run") as run, redirect_stdout(preview):
                                result = main_configured_session(config(), confirmation_input=lambda _prompt: "no")

        self.assertEqual(result, 1)
        run.assert_not_called()
        self.assertIn("Directorio de trabajo:", preview.getvalue())
        self.assertIn("Repositorios autorizados:", preview.getvalue())
        self.assertIn("Codex: modelo test-model; razonamiento high", preview.getvalue())
        self.assertIn("Conversación Codex: iniciar un hilo nuevo", preview.getvalue())
        self.assertIn("Límite de intercambios: sin límite", preview.getvalue())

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

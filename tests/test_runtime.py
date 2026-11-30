import asyncio
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from chatbridge.codex import CodexAuthMode
from chatbridge.config import ChatBridgeConfig
from chatbridge.integration import run_read_only_web_test
from chatbridge.runtime import main_configured_session


def config() -> ChatBridgeConfig:
    root = Path.cwd()
    return ChatBridgeConfig(root, (root,), "mock", "Instant", "test-model", "high", 5, 0)


class RuntimeAuthorizationTests(unittest.TestCase):
    def test_run_refuses_noninteractive_use_before_codex_lookup(self):
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: False)):
            with patch("chatbridge.runtime.shutil.which") as which:
                result = main_configured_session(config())

        self.assertEqual(result, 2)
        which.assert_not_called()

    def test_run_requires_exact_model_confirmation_before_starting_session(self):
        with patch("chatbridge.runtime.sys.stdin", SimpleNamespace(isatty=lambda: True)):
            with patch("chatbridge.runtime.shutil.which", return_value="/usr/bin/codex"):
                with patch("chatbridge.runtime.validate_workspace", return_value=(Path.cwd(), (Path.cwd(),))):
                    with patch("chatbridge.runtime.detect_codex_auth_mode", return_value=CodexAuthMode.CHATGPT):
                        with patch("chatbridge.runtime.effective_cli_settings", return_value=("test-model", "high")):
                            with patch("chatbridge.runtime.asyncio.run") as run:
                                result = main_configured_session(config(), confirmation_input=lambda _prompt: "no")

        self.assertEqual(result, 1)
        run.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()

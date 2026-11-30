import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from chatbridge.__main__ import main
from chatbridge.persistence import SessionStore


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class DemoCliTests(unittest.TestCase):
    def test_bare_command_opens_interactive_menu_and_zero_exits(self):
        result = subprocess.run(
            [sys.executable, "-m", "chatbridge"],
            cwd=PROJECT_ROOT,
            input="0\n",
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1. Iniciar proyecto nuevo", result.stdout)
        self.assertIn("7. Diagnóstico del entorno", result.stdout)

    def test_version_reports_the_local_candidate(self):
        result = subprocess.run(
            [sys.executable, "-m", "chatbridge", "--version"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "ChatBridge 0.1.0")

    def test_menu_demo_needs_no_local_configuration(self):
        from chatbridge.menu import interactive_menu
        from chatbridge.config import ChatBridgeConfig

        with patch("chatbridge.menu.run_demo", return_value=0) as demo:
            self.assertEqual(
                interactive_menu(input_fn=lambda _prompt: "6", output=lambda _text: None),
                0,
            )
        config = demo.call_args.args[0]
        self.assertIsInstance(config, ChatBridgeConfig)
        self.assertEqual(config.supervisor_adapter, "mock")

    def test_menu_keeps_mock_configuration_out_of_real_codex_execution(self):
        from chatbridge.menu import interactive_menu

        output: list[str] = []
        with patch("chatbridge.menu.main_setup", return_value=0) as setup:
            with patch("chatbridge.menu.main_configured_session") as run:
                result = interactive_menu(
                    config_path=PROJECT_ROOT / "config.example.toml",
                    input_fn=lambda _prompt: "2",
                    output=output.append,
                )
        self.assertEqual(result, 0)
        setup.assert_called_once_with(PROJECT_ROOT / "config.example.toml", new_project=False)
        run.assert_not_called()
        self.assertTrue(any("no se combina con Codex real" in line for line in output))

    def test_diagnostics_flag_does_not_run_a_model(self):
        output = io.StringIO()
        with patch("sys.argv", ["chatbridge", "--diagnose"]):
            with patch("chatbridge.__main__.run_diagnostics") as diagnostics, redirect_stdout(output):
                self.assertEqual(main(), 0)
        diagnostics.assert_called_once_with(None)
        self.assertEqual(output.getvalue(), "")

    def test_setup_command_uses_the_private_configuration_path_without_loading_project_config(self):
        with patch("sys.argv", ["chatbridge", "--setup", "--config", "/tmp/private/chatbridge.toml"]):
            with patch("chatbridge.__main__.main_setup", return_value=0) as setup:
                self.assertEqual(main(), 0)
        setup.assert_called_once_with(Path("/tmp/private/chatbridge.toml"))

    def test_session_commands_list_and_show_only_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"XDG_STATE_HOME": temporary}):
                store = SessionStore()
                session_id = store.create({
                    "working_directory": "/tmp/workspace",
                    "authorized_repositories": ["/tmp/workspace"],
                    "phase": "waiting_supervisor",
                    "model": "gpt-test",
                    "reasoning": "high",
                    "completed_exchanges": 2,
                })
                store.write_pending(session_id, "prompt", "PRIVATE_PROMPT_CONTENT")
                listing = io.StringIO()
                with patch("sys.argv", ["chatbridge", "--sessions"]), redirect_stdout(listing):
                    self.assertEqual(main(), 0)
                self.assertIn(session_id, listing.getvalue())
                self.assertNotIn("PRIVATE_PROMPT_CONTENT", listing.getvalue())

                status = io.StringIO()
                with patch("sys.argv", ["chatbridge", "--status", session_id]), redirect_stdout(status):
                    self.assertEqual(main(), 0)
                self.assertIn("Fase: waiting_supervisor", status.getvalue())
                self.assertIn("Intercambios completos: 2", status.getvalue())
                self.assertNotIn("PRIVATE_PROMPT_CONTENT", status.getvalue())

    def test_demo_runs_without_network_and_reports_completion(self):
        result = subprocess.run(
            [sys.executable, "-m", "chatbridge", "--demo"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Intercambios completados: 3", result.stdout)
        self.assertIn("Estado final: finalizado", result.stdout)
        self.assertIn("Motivo: PROJECT_FINISHED", result.stdout)
        self.assertEqual(result.stderr, "")

    @unittest.skipUnless(
        importlib.util.find_spec("playwright") is not None
        and (shutil.which("brave") or shutil.which("chromium")),
        "requiere Playwright y Brave/Chromium para la integración local",
    )
    def test_local_web_demo_uses_progressive_simulation_and_finishes(self):
        result = subprocess.run(
            [sys.executable, "-m", "chatbridge", "--demo-web", "--headless"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[SIMULADO]", result.stdout)
        self.assertIn("fase simulada 1/3", result.stdout)
        self.assertIn("Respuesta final simulada:", result.stdout)
        self.assertIn("Intercambios completos: 2", result.stdout)
        self.assertIn("Motivo: PROJECT_FINISHED", result.stdout)
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main()

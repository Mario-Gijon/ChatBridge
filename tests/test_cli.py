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

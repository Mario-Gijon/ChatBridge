import importlib.util
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbridge.__main__ import main


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class DemoCliTests(unittest.TestCase):
    def test_setup_command_uses_the_private_configuration_path_without_loading_project_config(self):
        with patch("sys.argv", ["chatbridge", "--setup", "--config", "/tmp/private/chatbridge.toml"]):
            with patch("chatbridge.__main__.main_setup", return_value=0) as setup:
                self.assertEqual(main(), 0)
        setup.assert_called_once_with(Path("/tmp/private/chatbridge.toml"))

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

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbridge.environment import (
    auth_summary,
    configured_codex_defaults,
    first_line,
    private_config_status,
    recovery_status,
)


class EnvironmentTests(unittest.TestCase):
    def test_first_line_uses_command_output_without_exposing_other_lines(self):
        completed = type("Result", (), {"stdout": "Tool 1.2.3\nextra", "stderr": "", "returncode": 0})()
        with patch("chatbridge.environment.subprocess.run", return_value=completed):
            self.assertEqual(first_line(["tool", "--version"]), "Tool 1.2.3")

    def test_first_line_handles_missing_command(self):
        with patch("chatbridge.environment.subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(first_line(["missing"]), "no disponible")

    def test_auth_summary_reports_only_a_safe_status(self):
        completed = type(
            "Result",
            (),
            {"stdout": "Logged in using ChatGPT", "stderr": "secret-value-must-not-escape", "returncode": 0},
        )()
        with patch("chatbridge.environment.subprocess.run", return_value=completed):
            self.assertEqual(auth_summary(["codex", "login", "status"]), "autenticado")

    def test_auth_summary_detects_invalid_token_without_returning_output(self):
        completed = type(
            "Result",
            (),
            {"stdout": "The token in default is invalid", "stderr": "", "returncode": 1},
        )()
        with patch("chatbridge.environment.subprocess.run", return_value=completed):
            self.assertEqual(auth_summary(["gh", "auth", "status"]), "credencial inválida")

    def test_config_reader_returns_only_model_and_reasoning(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "config.toml"
            config.write_text(
                'model = "gpt-example"\nmodel_reasoning_effort = "high"\ndiagnostic_note = "ignored"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                self.assertEqual(configured_codex_defaults(), ("gpt-example", "high"))

    def test_private_configuration_check_reports_permissions_without_reading_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.toml"
            self.assertEqual(private_config_status(path), "no existe todavía")
            path.write_text('secret = "must-not-be-read-or-printed"', encoding="utf-8")
            path.chmod(0o600)
            self.assertEqual(private_config_status(path), "presente, propietario actual y permisos 0600")

    def test_recovery_diagnostic_counts_metadata_without_reading_session_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "sessions"
            self.assertIn("todavía no hay estado", recovery_status(directory))
            directory.mkdir(mode=0o700)
            (directory / "000000000000000000000000.json").write_text("private conversation data", encoding="utf-8")
            directory.chmod(0o700)
            self.assertEqual(recovery_status(directory), "disponible; 1 sesión(es) local(es)")


if __name__ == "__main__":
    unittest.main()

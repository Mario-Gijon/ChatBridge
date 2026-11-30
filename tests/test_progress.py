import io
import unittest
from contextlib import redirect_stdout

from chatbridge.codex import CodexProgressEvent
from chatbridge.progress import TerminalProgress, sanitize_terminal_text


class TerminalProgressTests(unittest.TestCase):
    def test_progress_and_final_response_are_readable_and_redact_credentials(self):
        output = io.StringIO()
        progress = TerminalProgress()
        with redirect_stdout(output):
            progress.session("Codex trabaja en el intercambio 1")
            progress.codex(CodexProgressEvent("comando", "python -m unittest"))
            progress.final_response(
                "resultado\napi_key=PRIVATE_VALUE\nBearer abcdefghijklmnopqrstuvwxyz\n"
                "-----BEGIN PRIVATE KEY-----\nPRIVATE KEY MATERIAL\n-----END PRIVATE KEY-----"
            )

        rendered = output.getvalue()
        self.assertIn("Codex trabaja en el intercambio 1", rendered)
        self.assertIn("comando: python -m unittest", rendered)
        self.assertIn("resultado", rendered)
        self.assertNotIn("PRIVATE_VALUE", rendered)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", rendered)
        self.assertNotIn("PRIVATE KEY MATERIAL", rendered)
        self.assertNotIn("%", rendered)

    def test_simulated_progress_is_marked_as_simulated(self):
        output = io.StringIO()
        with redirect_stdout(output):
            TerminalProgress(simulated=True).simulated_stage("fase simulada 1/3")
        self.assertIn("[SIMULADO] fase simulada 1/3", output.getvalue())

    def test_terminal_control_sequences_from_commands_paths_and_responses_are_removed(self):
        malicious = "ruta\x1b[2J\x1b]52;c;clipboard-secret\x07 resto\x9b31mrojo\x9b0m"
        sanitized = sanitize_terminal_text(malicious)
        self.assertNotIn("\x1b", sanitized)
        self.assertNotIn("\x9b", sanitized)
        self.assertNotIn("clipboard-secret", sanitized)
        self.assertIn("ruta", sanitized)
        self.assertIn("resto", sanitized)

        output = io.StringIO()
        with redirect_stdout(output):
            TerminalProgress().final_response("Respuesta\x1b[2J\nsegunda línea\x1b]0;title\x07")
        rendered = output.getvalue()
        self.assertNotIn("\x1b", rendered)
        self.assertIn("Respuesta", rendered)
        self.assertIn("segunda línea", rendered)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path

from chatbridge.config import ConfigurationError, load_config


BASE = '''
[project]
working_directory = "."
authorized_repositories = ["."]
'''


class ConfigTests(unittest.TestCase):
    def load_text(self, contents: str):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        (root / "config.toml").write_text(contents, encoding="utf-8")
        return root, load_config(root / "config.toml")

    def test_valid_config_resolves_paths_and_uses_declared_defaults(self):
        root, config = self.load_text(BASE)
        self.assertEqual(config.working_directory, root.resolve())
        self.assertEqual(config.authorized_repositories, (root.resolve(),))
        self.assertEqual(config.supervisor_adapter, "mock")
        self.assertEqual(config.supervisor_model, "Instant")
        self.assertIsNone(config.codex_model)
        self.assertIsNone(config.codex_reasoning_effort)
        self.assertEqual(config.preferred_workspace, 5)
        self.assertEqual(config.max_exchanges, 0)

    def test_valid_config_accepts_multiple_authorized_repositories_and_overrides(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        (root / "one").mkdir()
        (root / "two").mkdir()
        contents = '''
[project]
working_directory = "."
authorized_repositories = ["one", "two"]
[supervisor]
adapter = "mock"
model = "Instant"
[codex]
model = "chosen-by-user"
reasoning_effort = "custom-effort"
[desktop]
preferred_workspace = 7
[session]
max_exchanges = 3
'''
        config_path = root / "config.toml"
        config_path.write_text(contents, encoding="utf-8")
        config = load_config(config_path)
        self.assertEqual(config.authorized_repositories, (root / "one", root / "two"))
        self.assertEqual(config.codex_model, "chosen-by-user")
        self.assertEqual(config.codex_reasoning_effort, "custom-effort")
        self.assertEqual(config.preferred_workspace, 7)
        self.assertEqual(config.max_exchanges, 3)

    def test_malformed_toml_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_text("[project\nworking_directory = '.'")

    def test_missing_or_invalid_repository_paths_are_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_text(BASE.replace('authorized_repositories = ["."]', 'authorized_repositories = []'))
        with self.assertRaises(ConfigurationError):
            self.load_text(BASE.replace('authorized_repositories = ["."]', 'authorized_repositories = ["missing"]'))

    def test_unknown_keys_are_rejected_without_echoing_values(self):
        with self.assertRaisesRegex(ConfigurationError, "Clave no reconocida"):
            self.load_text(BASE + '\n[supervisor]\nunexpected_setting = "sample"\n')

    def test_invalid_limits_and_workspace_values_are_rejected(self):
        invalid_documents = [
            BASE + "\n[session]\nmax_exchanges = -1\n",
            BASE + "\n[session]\nmax_exchanges = true\n",
            BASE + "\n[desktop]\npreferred_workspace = 0\n",
        ]
        for document in invalid_documents:
            with self.subTest(document=document), self.assertRaises(ConfigurationError):
                self.load_text(document)

    def test_only_mock_supervisor_adapter_is_available(self):
        with self.assertRaisesRegex(ConfigurationError, "solo está disponible"):
            self.load_text(BASE + '\n[supervisor]\nadapter = "remote"\n')


if __name__ == "__main__":
    unittest.main()

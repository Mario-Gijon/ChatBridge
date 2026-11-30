import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbridge.config import ConfigurationError, default_config_path, load_config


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
        self.assertEqual(config.startup_mode, "wait")
        self.assertEqual(config.supervisor_conversation_mode, "existing")
        self.assertEqual(config.reference_documents, ())
        self.assertEqual(config.reference_images, ())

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

    def test_unknown_supervisor_adapter_is_rejected(self):
        with self.assertRaisesRegex(ConfigurationError, "'mock' o 'browser'"):
            self.load_text(BASE + '\n[supervisor]\nadapter = "remote"\n')

    def test_browser_supervisor_config_accepts_local_page_and_codex_conversation_id(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        repo = root / "repo"
        repo.mkdir()
        profile = root / "browser-profile"
        browser_config = "\n".join([
            "[project]",
            'working_directory = "repo"',
            'authorized_repositories = ["repo"]',
            "[supervisor]",
            'adapter = "browser"',
            "[supervisor.browser]",
            'url = "http://127.0.0.1:8123/chat"',
            'authorized_origin = "http://127.0.0.1:8123"',
            "timeout_seconds = 12.5",
            "headless = true",
            f'profile_directory = "{profile}"',
            "[supervisor.browser.selectors]",
            'composer = "#composer"',
            'send_button = "#send"',
            'assistant_messages = "article.answer"',
            'message_id_attribute = "data-message-id"',
            'completion_attribute = "data-complete"',
            'completion_value = "true"',
            'history_ready = "#history-ready"',
            "[codex]",
            'conversation_id = "existing-thread-id"',
        ])
        config_path = root / "config.toml"
        config_path.write_text(browser_config, encoding="utf-8")
        config = load_config(config_path)
        self.assertEqual(config.supervisor_adapter, "browser")
        self.assertEqual(config.codex_conversation_id, "existing-thread-id")
        self.assertEqual(config.browser.page_url, "http://127.0.0.1:8123/chat")
        self.assertEqual(config.browser.timeout_seconds, 12.5)
        self.assertTrue(config.browser.headless)
        self.assertEqual(config.browser.profile_directory, profile.resolve())

    def test_external_browser_requires_explicit_provider_authorization(self):
        browser_config = "\n".join([
            "[supervisor]",
            'adapter = "browser"',
            "[supervisor.browser]",
            'url = "https://chat.example/chat"',
            'authorized_origin = "https://chat.example"',
            "[supervisor.browser.selectors]",
            'composer = "#composer"',
            'send_button = "#send"',
            'assistant_messages = "article.answer"',
            'message_id_attribute = "data-id"',
            'completion_attribute = "data-state"',
            'completion_value = "complete"',
            'history_ready = "#history-ready"',
        ])
        with self.assertRaisesRegex(ConfigurationError, "autorización explícita"):
            self.load_text(BASE + "\n" + browser_config)

    def test_browser_profile_cannot_be_stored_inside_authorized_repository(self):
        with self.assertRaisesRegex(ConfigurationError, "fuera de los repositorios"):
            self.load_text(BASE + '\n[supervisor.browser]\nprofile_directory = "browser-profile"\n')
        with self.assertRaisesRegex(ConfigurationError, "fuera de los repositorios"):
            self.load_text(BASE + '\n[supervisor.browser]\nprofile_directory = ".."\n')

    def test_browser_adapter_requires_reliable_completion_attribute(self):
        incomplete = "\n".join([
            "[supervisor]",
            'adapter = "browser"',
            "[supervisor.browser]",
            'url = "http://127.0.0.1:8000/chat"',
            'authorized_origin = "http://127.0.0.1:8000"',
            "[supervisor.browser.selectors]",
            'composer = "#composer"',
            'send_button = "#send"',
            'assistant_messages = "article.answer"',
            'message_id_attribute = "data-id"',
            'history_ready = "#history-ready"',
        ])
        with self.assertRaises(ConfigurationError):
            self.load_text(BASE + "\n" + incomplete)

    def test_explicit_start_modes_and_reference_paths_are_loaded_without_copying(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            prompt = root / "task.txt"
            document = root / "design.md"
            image = root / "reference.png"
            for path in (prompt, document, image):
                path.write_bytes(b"local reference")
            config_path = root / "config.toml"
            config_path.write_text(
                "\n".join([
                    "[project]",
                    'working_directory = "repo"',
                    'authorized_repositories = ["repo"]',
                    'reference_documents = ["design.md"]',
                    'reference_images = ["reference.png"]',
                    "[supervisor]",
                    'conversation_mode = "new"',
                    "[session]",
                    'startup_mode = "initial_prompt"',
                    'initial_prompt_file = "task.txt"',
                ]),
                encoding="utf-8",
            )
            config = load_config(config_path)
            self.assertEqual(config.startup_mode, "initial_prompt")
            self.assertEqual(config.initial_prompt_file, prompt.resolve())
            self.assertEqual(config.reference_documents, (document.resolve(),))
            self.assertEqual(config.reference_images, (image.resolve(),))
            self.assertEqual(config.supervisor_conversation_mode, "new")

    def test_initial_prompt_mode_requires_an_explicit_file(self):
        with self.assertRaisesRegex(ConfigurationError, "requiere"):
            self.load_text(BASE + '\n[session]\nstartup_mode = "initial_prompt"\n')

    def test_default_config_prefers_existing_xdg_user_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            user_config = Path(temporary) / "chatbridge" / "config.toml"
            user_config.parent.mkdir()
            user_config.write_text(BASE, encoding="utf-8")
            with patch.dict("os.environ", {"XDG_CONFIG_HOME": temporary}):
                selected = default_config_path(Path(__file__).resolve().parents[1])
            self.assertEqual(selected, user_config)


if __name__ == "__main__":
    unittest.main()

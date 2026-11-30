from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import tempfile
import unittest

from chatbridge.config import ConfigurationError, load_config
from chatbridge.setup import main_setup


class SetupTests(unittest.TestCase):
    def make_input(self, answers: list[str]):
        remaining = deque(answers)
        prompts: list[str] = []

        def answer(prompt: str) -> str:
            prompts.append(prompt)
            if not remaining:
                self.fail(f"No se esperaba otra pregunta: {prompt}")
            return remaining.popleft()

        return answer, remaining, prompts

    def test_existing_project_setup_keeps_files_and_saves_private_multiple_repo_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "project-a"
            second = root / "project-b"
            working = first / "src"
            for repository in (first, second):
                git_metadata = repository / ".git"
                git_metadata.mkdir(parents=True)
                (git_metadata / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            working.mkdir()
            tracked_file = first / "work-in-progress.txt"
            tracked_file.write_text("existing uncommitted changes\n", encoding="utf-8")
            reference = second / "design.md"
            reference.write_text("reference", encoding="utf-8")
            before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            config_path = root / "private-config" / "config.toml"
            answers = [
                str(working),
                f"{first};{second}",
                "mock",
                "existing",
                "Instant",
                "gpt-test",
                "high",
                "continue",
                "explicit-thread-123",
                "3",
                "5",
                "a",
                str(reference),
                "",
            ]
            input_fn, remaining, _ = self.make_input(answers)
            output: list[str] = []

            result = main_setup(config_path, input_fn=input_fn, output=output.append)

            self.assertEqual(result, 0, output)
            self.assertFalse(remaining)
            self.assertEqual(load_config(config_path).authorized_repositories, (first, second))
            config = load_config(config_path)
            self.assertEqual(config.working_directory, working)
            self.assertEqual(config.codex_conversation_id, "explicit-thread-123")
            self.assertEqual(config.codex_model, "gpt-test")
            self.assertEqual(config.codex_reasoning_effort, "high")
            self.assertEqual(config.max_exchanges, 3)
            self.assertEqual(config.reference_documents, (reference,))
            self.assertEqual(tracked_file.read_text(encoding="utf-8"), "existing uncommitted changes\n")
            after = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            self.assertEqual(after, before | {Path("private-config/config.toml"): config_path.read_bytes()})
            self.assertEqual(os.stat(config_path).st_mode & 0o777, 0o600)
            self.assertFalse(config_path.is_relative_to(first))

            original_config = config_path.read_bytes()
            reuse_input, remaining, _ = self.make_input(["yes"])
            self.assertEqual(main_setup(config_path, input_fn=reuse_input, output=output.append), 0)
            self.assertFalse(remaining)
            self.assertEqual(config_path.read_bytes(), original_config)

    def test_new_empty_project_can_be_configured_without_creating_project_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "empty-project"
            project.mkdir()
            git_metadata = project / ".git"
            git_metadata.mkdir()
            (git_metadata / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            config_path = root / "user-config" / "config.toml"
            answers = [
                str(project), str(project), "mock", "new", "Instant", "", "", "new",
                "0", "5", "a", "", "",
            ]
            input_fn, remaining, _ = self.make_input(answers)

            result = main_setup(config_path, input_fn=input_fn, output=lambda _text: None)

            self.assertEqual(result, 0)
            self.assertFalse(remaining)
            self.assertEqual([path.name for path in project.iterdir()], [".git"])
            config = load_config(config_path)
            self.assertEqual(config.authorized_repositories, (project.resolve(),))
            self.assertIsNone(config.codex_conversation_id)
            self.assertEqual(config.max_exchanges, 0)

    def test_new_project_can_prepare_a_missing_empty_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "created-project"
            config_path = root / "user-config" / "config.toml"
            answers = [
                str(project), "", "", "mock", "new", "Instant", "", "", "new",
                "0", "5", "a", "", "",
            ]
            input_fn, remaining, _ = self.make_input(answers)

            result = main_setup(config_path, new_project=True, input_fn=input_fn, output=lambda _text: None)

            self.assertEqual(result, 0)
            self.assertFalse(remaining)
            self.assertTrue(project.is_dir())
            self.assertEqual(list(project.iterdir()), [])
            self.assertEqual(load_config(config_path).working_directory, project.resolve())

    def test_new_project_will_not_overwrite_existing_private_config_without_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "new-project"
            config_path = root / "user-config" / "config.toml"
            config_path.parent.mkdir()
            original = b"preserve this config"
            config_path.write_bytes(original)
            output: list[str] = []

            result = main_setup(
                config_path,
                new_project=True,
                input_fn=lambda _prompt: "no",
                output=output.append,
            )

            self.assertEqual(result, 1)
            self.assertEqual(config_path.read_bytes(), original)
            self.assertFalse(project.exists())

    def test_initial_prompt_is_stored_as_a_path_not_copied_into_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            prompt = root / "authorized-task.txt"
            prompt.write_text("PRIVATE PROMPT CONTENT", encoding="utf-8")
            config_path = root / "private" / "config.toml"
            answers = [
                str(repo), str(repo), "mock", "existing", "Instant", "", "", "new",
                "0", "5", "b", str(prompt), "", "",
            ]
            input_fn, remaining, _ = self.make_input(answers)

            result = main_setup(config_path, input_fn=input_fn, output=lambda _text: None)

            self.assertEqual(result, 0)
            self.assertFalse(remaining)
            config = load_config(config_path)
            self.assertEqual(config.startup_mode, "initial_prompt")
            self.assertEqual(config.initial_prompt_file, prompt)
            self.assertNotIn("PRIVATE PROMPT CONTENT", config_path.read_text(encoding="utf-8"))

    def test_browser_setup_exposes_visible_mode_and_local_authorized_interface(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            config_path = root / "user-config" / "config.toml"
            answers = [
                str(repo), str(repo), "browser", "existing", "Instant", "", "", "new",
                "0", "5", "a", "", "",
                "http://127.0.0.1:8765/chat", "http://127.0.0.1:8765", "45",
                "visible", "", "", "no", "#composer", "#send",
                'article[data-role="assistant"]', "data-message-id", "data-complete", "true",
                "#history-ready", "#human", "#error",
            ]
            input_fn, remaining, _ = self.make_input(answers)

            result = main_setup(config_path, input_fn=input_fn, output=lambda _text: None)

            self.assertEqual(result, 0)
            self.assertFalse(remaining)
            config = load_config(config_path)
            self.assertEqual(config.supervisor_adapter, "browser")
            self.assertFalse(config.browser.headless)
            self.assertEqual(config.browser.page_url, "http://127.0.0.1:8765/chat")

    def test_setup_refuses_to_store_configuration_inside_git_or_through_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            git_metadata = repo / ".git"
            git_metadata.mkdir(parents=True)
            (git_metadata / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            project = repo / "project"
            project.mkdir()
            output: list[str] = []

            result = main_setup(repo / "config.toml", input_fn=lambda _prompt: self.fail("no debe preguntar"), output=output.append)

            self.assertEqual(result, 2)
            self.assertFalse((repo / "config.toml").exists())
            self.assertTrue(any("fuera de Git" in line for line in output))

            bare = root / "bare-repo"
            (bare / "objects").mkdir(parents=True)
            (bare / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (bare / "config").write_text("[core]\n", encoding="utf-8")
            result = main_setup(bare / "settings.toml", input_fn=lambda _prompt: self.fail("no debe preguntar"), output=output.append)
            self.assertEqual(result, 2)
            self.assertFalse((bare / "settings.toml").exists())

            external_target = root / "outside.toml"
            external_target.write_text("no debe leerse", encoding="utf-8")
            link = root / "config-link.toml"
            link.symlink_to(external_target)
            output.clear()
            result = main_setup(link, input_fn=lambda _prompt: self.fail("no debe preguntar"), output=output.append)
            self.assertEqual(result, 2)
            self.assertEqual(external_target.read_text(encoding="utf-8"), "no debe leerse")

    def test_setup_can_be_cancelled_without_writing_a_partial_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            config_path = Path(temporary) / "user" / "config.toml"

            result = main_setup(
                config_path,
                input_fn=lambda _prompt: (_ for _ in ()).throw(KeyboardInterrupt()),
                output=lambda _text: None,
            )

            self.assertEqual(result, 1)
            self.assertFalse(config_path.exists())


if __name__ == "__main__":
    unittest.main()

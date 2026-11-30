import asyncio
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbridge.codex import (
    CodexAuthMode,
    CodexAuthenticationError,
    CodexConfigurationError,
    CodexDeveloper,
    CodexEventError,
    CodexExecutionError,
    CodexInterruptedError,
    CodexModelError,
    CodexNotInstalledError,
    CodexNetworkError,
    CodexPermissionError,
    CodexQuotaError,
    CodexResponseError,
    CodexSessionMismatchError,
    CodexWorkspaceError,
    build_command,
    detect_codex_auth_mode,
    effective_cli_settings,
    run_read_only_test,
)
from chatbridge.config import ChatBridgeConfig


FAKE_CLI = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
output = Path(args[args.index("--output-last-message") + 1])
prompt = sys.stdin.buffer.read()
Path(os.environ["CHATBRIDGE_FAKE_PROMPT"]).write_bytes(prompt)
with Path(os.environ["CHATBRIDGE_FAKE_CALLS"]).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\n")
mode = os.environ.get("CHATBRIDGE_FAKE_MODE", "success")
state_file = Path(os.environ["CHATBRIDGE_FAKE_STATE"])
resuming = "resume" in args
if resuming:
    previous = int(state_file.read_text(encoding="utf-8")) if state_file.exists() else 1
    state_file.write_text(str(previous + 1), encoding="utf-8")
else:
    state_file.write_text("1", encoding="utf-8")
if mode == "slow":
    Path(os.environ["CHATBRIDGE_FAKE_STARTED"]).touch()
    time.sleep(0.25)
if mode == "failure":
    print("TEST_SECRET_SENTINEL", file=sys.stderr)
    raise SystemExit(7)
if mode == "auth":
    print("authentication failed: private token", file=sys.stderr)
    raise SystemExit(1)
if mode == "quota":
    print("quota exceeded for private account", file=sys.stderr)
    raise SystemExit(1)
if mode == "model":
    print("model not found", file=sys.stderr)
    raise SystemExit(1)
if mode == "permission":
    print("approval required but unavailable", file=sys.stderr)
    raise SystemExit(1)
if mode == "network":
    print("network connection failed", file=sys.stderr)
    raise SystemExit(1)
if mode == "interrupted":
    raise SystemExit(130)
if mode == "invalid_json":
    print("{broken json")
    raise SystemExit(0)
if mode == "invalid_type":
    print(json.dumps({"type": 12}))
    raise SystemExit(0)
if mode == "invalid_after_thread":
    print(json.dumps({"type": "thread.started", "thread_id": "thread-123"}))
    print("{broken json")
    raise SystemExit(0)

thread_id = os.environ.get("CHATBRIDGE_FAKE_THREAD") or (args[-2] if resuming else "thread-123")
if mode == "progressive":
    def emit(event):
        print(json.dumps(event), flush=True)
        time.sleep(0.06)
    emit({"type": "thread.started", "thread_id": thread_id})
    emit({"type": "turn.started"})
    emit({"type": "item.started", "item": {"type": "command_execution", "command": "TOKEN=PRIVATE_TOKEN curl --data 'PRIVATE_COMMAND_PAYLOAD' /tmp/private.txt", "status": "in_progress"}})
    emit({"type": "item.updated", "item": {"type": "agent_message", "text": "PARTIAL_PRIVATE_TEXT"}})
    sys.stderr.write("x" * 300000)
    sys.stderr.flush()
    emit({"type": "item.completed", "item": {"type": "command_execution", "command": "TOKEN=PRIVATE_TOKEN curl --data 'PRIVATE_COMMAND_PAYLOAD' /tmp/private.txt", "status": "completed", "exit_code": 0, "aggregated_output": "PRIVATE_COMMAND_OUTPUT"}})
    emit({"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": "src/new.py", "kind": "add"}]}})
    emit({"type": "turn.completed"})
    output.write_text("respuesta final completa", encoding="utf-8")
    Path(os.environ["CHATBRIDGE_FAKE_EXITED"]).touch()
    time.sleep(0.2)
    raise SystemExit(0)
events = [] if mode == "no_thread" else [{"type": "thread.started", "thread_id": thread_id}]
events.extend((
    {"type": "turn.started"},
    {"type": "item.started", "item": {"type": "agent_message"}},
    {"type": "item.completed", "item": {"type": "agent_message"}},
))
if mode in ("turn_failed", "failure_after_thread"):
    events.append({"type": "turn.failed", "error": {"message": "quota reached"}})
else:
    events.append({"type": "turn.completed"})
for event in events:
    print(json.dumps(event))
if mode != "missing_response":
    response = "contexto conservado en segunda llamada" if int(state_file.read_text(encoding="utf-8")) > 1 else "respuesta completa 🌉\nsegunda línea"
    output.write_text(response, encoding="utf-8")
if mode == "empty_response":
    output.write_text("   \n", encoding="utf-8")
if mode == "failure_after_thread":
    print("synthetic post-event failure", file=sys.stderr)
    raise SystemExit(7)
Path(os.environ["CHATBRIDGE_FAKE_EXITED"]).touch()
'''


class CodexAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.fake = self.root / "codex-fake"
        self.fake.write_text(FAKE_CLI, encoding="utf-8")
        self.fake.chmod(0o700)
        self.prompt_file = self.root / "prompt.bin"
        self.calls_file = self.root / "calls.jsonl"
        self.started_file = self.root / "started"
        self.exited_file = self.root / "exited"
        self.environment = {
            "CHATBRIDGE_FAKE_PROMPT": str(self.prompt_file),
            "CHATBRIDGE_FAKE_CALLS": str(self.calls_file),
            "CHATBRIDGE_FAKE_STARTED": str(self.started_file),
            "CHATBRIDGE_FAKE_EXITED": str(self.exited_file),
            "CHATBRIDGE_FAKE_STATE": str(self.root / "state"),
            "CHATBRIDGE_FAKE_MODE": "success",
            "CHATBRIDGE_FAKE_THREAD": "thread-123",
        }
        self.env_patch = patch.dict(os.environ, self.environment)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.config = ChatBridgeConfig(
            self.repo,
            (self.repo,),
            "mock",
            "Instant",
            "test-model",
            "medium",
            5,
            0,
        )
        self.auth_patch = patch(
            "chatbridge.codex.detect_codex_auth_mode",
            return_value=CodexAuthMode.CHATGPT,
        )
        self.auth_patch.start()
        self.addCleanup(self.auth_patch.stop)

    def calls(self):
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text(encoding="utf-8").splitlines()]

    def test_command_inherits_model_and_reasoning_without_overrides(self):
        command = build_command(
            "codex",
            Path("/private/output"),
            working_directory=Path("/repo"),
            model=None,
            reasoning_effort=None,
        )
        self.assertEqual(command, ["codex", "exec", "--cd", "/repo", "--json", "--output-last-message", "/private/output", "-"])
        self.assertNotIn("--last", command)
        self.assertNotIn("--sandbox", command)

    def test_command_uses_explicit_model_reasoning_and_resume_id(self):
        command = build_command(
            "codex",
            Path("/private/output"),
            working_directory=Path("/repo"),
            model="chosen-model",
            reasoning_effort='effort "quoted"',
            session_id="thread-123",
        )
        self.assertEqual(command[0:5], ["codex", "exec", "--cd", "/repo", "resume"])
        self.assertIn("--model", command)
        self.assertIn("chosen-model", command)
        self.assertIn('model_reasoning_effort="effort \\\"quoted\\\""', command)
        self.assertEqual(command[-2:], ["thread-123", "-"])

    def test_read_only_test_command_does_not_disable_safety_controls(self):
        command = build_command(
            "codex",
            Path("/private/output"),
            working_directory=Path("/repo/experiment"),
            model="chosen-model",
            reasoning_effort=None,
            read_only_test=True,
        )
        self.assertIn("--sandbox", command)
        self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
        self.assertNotIn("--ephemeral", command)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)
        self.assertLess(command.index("--sandbox"), command.index("resume") if "resume" in command else len(command))

    def test_effective_model_and_reasoning_are_read_from_cli_or_explicit_config(self):
        with tempfile.TemporaryDirectory() as codex_home:
            (Path(codex_home) / "config.toml").write_text(
                'model = "cli-model"\nmodel_reasoning_effort = "medium"\n',
                encoding="utf-8",
            )
            inherited = ChatBridgeConfig(self.repo, (self.repo,), "mock", "Instant", None, None, 5, 0)
            with patch.dict(os.environ, {"CODEX_HOME": codex_home}):
                self.assertEqual(effective_cli_settings(inherited), ("cli-model", "medium"))
                explicit = ChatBridgeConfig(self.repo, (self.repo,), "mock", "Instant", "chosen", "high", 5, 0)
                self.assertEqual(effective_cli_settings(explicit), ("chosen", "high"))

    def test_auth_mode_distinguishes_chatgpt_and_api_key_status_without_echoing_output(self):
        from subprocess import CompletedProcess

        environment = {"CODEX_HOME": str(self.root / "empty-codex-home")}
        status = CompletedProcess(["codex", "login", "status"], 0, "Logged in using ChatGPT", "")
        with patch("chatbridge.codex.subprocess.run", return_value=status):
            mode = detect_codex_auth_mode(
                "codex",
                working_directory=self.repo,
                authorized_repositories=(self.repo,),
                environment=environment,
            )
        self.assertIs(mode, CodexAuthMode.CHATGPT)

        status = CompletedProcess(["codex", "login", "status"], 0, "Logged in using API key", "")
        with patch("chatbridge.codex.subprocess.run", return_value=status):
            mode = detect_codex_auth_mode(
                "codex",
                working_directory=self.repo,
                authorized_repositories=(self.repo,),
                environment=environment,
            )
        self.assertIs(mode, CodexAuthMode.API_KEY)

    def test_api_key_environment_and_alternate_provider_block_auth_probe(self):
        environment = {
            "CODEX_HOME": str(self.root / "empty-codex-home"),
            "CODEX_API_KEY": "TEST_SECRET_SENTINEL",
        }
        with patch("chatbridge.codex.subprocess.run") as run:
            mode = detect_codex_auth_mode(
                "codex",
                working_directory=self.repo,
                authorized_repositories=(self.repo,),
                environment=environment,
            )
        self.assertIs(mode, CodexAuthMode.API_KEY)
        run.assert_not_called()

        codex_home = self.root / "key-provider-home"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text(
            '[model_providers.openai]\nenv_key = "PRIVATE_ENV_NAME"\n',
            encoding="utf-8",
        )
        environment = {"CODEX_HOME": str(codex_home)}
        with patch("chatbridge.codex.subprocess.run") as run:
            mode = detect_codex_auth_mode(
                "codex",
                working_directory=self.repo,
                authorized_repositories=(self.repo,),
                environment=environment,
            )
        self.assertIs(mode, CodexAuthMode.API_KEY)
        run.assert_not_called()

        codex_home = self.root / "custom-home"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text('model_provider = "local-provider"\n', encoding="utf-8")
        environment = {"CODEX_HOME": str(codex_home)}
        with patch("chatbridge.codex.subprocess.run") as run:
            mode = detect_codex_auth_mode(
                "codex",
                working_directory=self.repo,
                authorized_repositories=(self.repo,),
                environment=environment,
            )
        self.assertIs(mode, CodexAuthMode.ALTERNATE_PROVIDER)
        run.assert_not_called()

    def test_active_cli_profile_is_unresolved_and_blocks_real_auth(self):
        with tempfile.TemporaryDirectory() as codex_home:
            (Path(codex_home) / "config.toml").write_text(
                'profile = "selected"\n[profiles.selected]\nmodel = "profile-model"\nmodel_reasoning_effort = "high"\n',
                encoding="utf-8",
            )
            environment = {"CODEX_HOME": codex_home}
            with patch("chatbridge.codex.subprocess.run") as run:
                mode = detect_codex_auth_mode(
                    "codex",
                    working_directory=self.repo,
                    authorized_repositories=(self.repo,),
                    environment=environment,
                )
            self.assertIs(mode, CodexAuthMode.UNKNOWN)
            run.assert_not_called()
            blank = ChatBridgeConfig(self.repo, (self.repo,), "mock", "Instant", None, None, 5, 0)
            with patch.dict(os.environ, environment, clear=True):
                self.assertEqual(effective_cli_settings(blank), (None, None))

    async def test_real_test_requires_exact_confirmation_before_any_query(self):
        class InteractiveInput(io.StringIO):
            def isatty(self):
                return True

        with (
            patch("sys.stdin", InteractiveInput("incorrecta\n")),
            patch("chatbridge.codex.shutil.which", return_value=str(self.fake)),
            patch("builtins.print"),
        ):
            result = run_read_only_test(
                self.config,
                confirmation_input=lambda _prompt: "incorrecta",
            )
        self.assertEqual(result, 1)
        self.assertEqual(self.calls(), [])

    def test_real_test_refuses_noninteractive_use_before_cli_lookup(self):
        with patch("sys.stdin") as stdin, patch("chatbridge.codex.shutil.which") as lookup, patch("builtins.print"):
            stdin.isatty.return_value = False
            self.assertEqual(run_read_only_test(self.config), 2)
            lookup.assert_not_called()

    async def test_multiline_unicode_prompt_is_sent_exactly_and_response_is_complete(self):
        prompt = 'Título 🌉\n"comillas"\n```python\nprint("hola")\n```\n'
        response = await CodexDeveloper(self.config, executable=str(self.fake)).respond(prompt)
        self.assertEqual(self.prompt_file.read_bytes(), prompt.encode("utf-8"))
        self.assertEqual(response, "respuesta completa 🌉\nsegunda línea")

    async def test_jsonl_progress_streams_safely_before_process_exit_and_final_response_after(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "progressive"
        progress = []
        progress_seen = asyncio.Event()
        final_responses = []

        def on_progress(event):
            progress.append(event)
            if event.category == "conversación":
                progress_seen.set()

        def on_final(response):
            self.assertTrue(self.exited_file.exists())
            final_responses.append(response)

        developer = CodexDeveloper(
            self.config,
            executable=str(self.fake),
            progress_callback=on_progress,
            final_response_callback=on_final,
        )
        prompt = "un prompt multilínea\ncon todos sus datos"
        task = asyncio.create_task(developer.respond(prompt))
        await asyncio.wait_for(progress_seen.wait(), timeout=2)
        self.assertFalse(task.done(), "los eventos deben llegar mientras Codex aún sigue activo")
        self.assertEqual(developer.session_id, "thread-123")
        response = await task

        self.assertEqual(response, "respuesta final completa")
        self.assertEqual(final_responses, [response])
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.prompt_file.read_bytes(), prompt.encode("utf-8"))
        rendered = "\n".join(f"{event.category}: {event.detail}" for event in progress)
        self.assertIn("Comando finalizado, código 0", rendered)
        self.assertIn("src/new.py", rendered)
        self.assertNotIn("PRIVATE_TOKEN", rendered)
        self.assertNotIn("PRIVATE_COMMAND_PAYLOAD", rendered)
        self.assertNotIn("PARTIAL_PRIVATE_TEXT", rendered)
        self.assertNotIn("PRIVATE_COMMAND_OUTPUT", rendered)

    async def test_captures_id_and_resumes_same_conversation_with_context(self):
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        first = await developer.respond("contexto inicial")
        self.assertEqual(developer.session_id, "thread-123")
        second = await developer.respond("continuación")
        self.assertTrue(first.startswith("respuesta completa"))
        self.assertEqual(second, "contexto conservado en segunda llamada")
        invocations = self.calls()
        self.assertEqual(len(invocations), 2)
        self.assertEqual(invocations[0][0:4], ["exec", "--cd", str(self.repo), "--json"])
        self.assertIn("resume", invocations[1])
        self.assertEqual(invocations[1][-2:], ["thread-123", "-"])

    async def test_accepts_explicit_existing_conversation_id(self):
        developer = CodexDeveloper(self.config, session_id="existing-thread", executable=str(self.fake))
        with patch.dict(os.environ, {"CHATBRIDGE_FAKE_THREAD": ""}):
            await developer.respond("continuar conversación")
        self.assertEqual(self.calls()[0][-2:], ["existing-thread", "-"])

    async def test_detects_process_failure_without_exposing_stderr_or_retrying(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "failure"
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        with self.assertRaises(CodexExecutionError) as raised:
            await developer.respond("prompt privado")
        self.assertNotIn("TEST_SECRET_SENTINEL", str(raised.exception))
        self.assertEqual(len(self.calls()), 1)

    async def test_blocks_api_key_auth_before_starting_codex(self):
        with patch("chatbridge.codex.detect_codex_auth_mode", return_value=CodexAuthMode.API_KEY):
            with self.assertRaises(CodexAuthenticationError):
                await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")
        self.assertEqual(self.calls(), [])

    async def test_blocks_execution_when_effective_model_or_reasoning_is_unknown(self):
        blank = ChatBridgeConfig(self.repo, (self.repo,), "mock", "Instant", None, None, 5, 0)
        with tempfile.TemporaryDirectory() as codex_home:
            with patch.dict(os.environ, {"CODEX_HOME": codex_home}):
                with self.assertRaises(CodexConfigurationError):
                    await CodexDeveloper(blank, executable=str(self.fake)).respond("prompt")
        self.assertEqual(self.calls(), [])

    async def test_classifies_authentication_and_quota_failures(self):
        for mode, error_type in (("auth", CodexAuthenticationError), ("quota", CodexQuotaError)):
            with self.subTest(mode=mode):
                os.environ["CHATBRIDGE_FAKE_MODE"] = mode
                with self.assertRaises(error_type) as raised:
                    await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")
                self.assertNotIn("private", str(raised.exception))

    async def test_classifies_model_permission_network_and_interruption(self):
        cases = (
            ("model", CodexModelError),
            ("permission", CodexPermissionError),
            ("network", CodexNetworkError),
            ("interrupted", CodexInterruptedError),
        )
        for mode, error_type in cases:
            with self.subTest(mode=mode):
                os.environ["CHATBRIDGE_FAKE_MODE"] = mode
                with self.assertRaises(error_type):
                    await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")

    async def test_turn_failure_event_is_not_returned_as_a_partial_response(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "turn_failed"
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        with self.assertRaises(CodexQuotaError):
            await developer.respond("prompt")
        self.assertEqual(developer.session_id, "thread-123")

    async def test_keeps_new_session_id_when_turn_fails_after_thread_started(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "failure_after_thread"
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        with self.assertRaises(CodexQuotaError):
            await developer.respond("prompt")
        self.assertEqual(developer.session_id, "thread-123")

    async def test_keeps_new_session_id_if_later_jsonl_event_is_invalid(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "invalid_after_thread"
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        with self.assertRaises(CodexEventError):
            await developer.respond("prompt")
        self.assertEqual(developer.session_id, "thread-123")

    async def test_new_thread_id_is_persisted_at_thread_started_before_later_failure(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "invalid_after_thread"
        persisted_ids = []
        developer = CodexDeveloper(
            self.config,
            executable=str(self.fake),
            session_id_callback=persisted_ids.append,
        )
        with self.assertRaises(CodexEventError):
            await developer.respond("prompt")
        self.assertEqual(persisted_ids, ["thread-123"])

    async def test_rejects_a_different_thread_id_on_explicit_resume(self):
        os.environ["CHATBRIDGE_FAKE_THREAD"] = "different-thread"
        developer = CodexDeveloper(self.config, session_id="requested-thread", executable=str(self.fake))
        with self.assertRaises(CodexSessionMismatchError):
            await developer.respond("prompt")
        self.assertEqual(developer.session_id, "requested-thread")

    async def test_rejects_invalid_jsonl_events_and_incomplete_sequence(self):
        for mode in ("invalid_json", "invalid_type", "no_thread"):
            with self.subTest(mode=mode):
                os.environ["CHATBRIDGE_FAKE_MODE"] = mode
                with self.assertRaises(CodexEventError):
                    await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")

    async def test_rejects_missing_and_empty_final_response(self):
        for mode in ("missing_response", "empty_response"):
            with self.subTest(mode=mode):
                os.environ["CHATBRIDGE_FAKE_MODE"] = mode
                with self.assertRaises(CodexResponseError):
                    await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")

    async def test_new_private_output_path_prevents_stale_response(self):
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        await developer.respond("first")
        os.environ["CHATBRIDGE_FAKE_MODE"] = "missing_response"
        with self.assertRaises(CodexResponseError):
            await developer.respond("second")

    async def test_prevents_concurrent_resumes_of_same_session_across_instances(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "slow"
        first = CodexDeveloper(self.config, session_id="same-thread", executable=str(self.fake))
        second = CodexDeveloper(self.config, session_id="same-thread", executable=str(self.fake))
        with patch.dict(os.environ, {"CHATBRIDGE_FAKE_THREAD": ""}):
            running = asyncio.create_task(first.respond("primera"))
            for _ in range(50):
                if self.started_file.exists():
                    break
                await asyncio.sleep(0.01)
            with self.assertRaises(CodexExecutionError):
                await second.respond("segunda")
            await running
        self.assertEqual(len(self.calls()), 1)

    async def test_validates_working_directory_against_authorized_repositories(self):
        outside = self.root / "outside"
        outside.mkdir()
        invalid = ChatBridgeConfig(outside, (self.repo,), "mock", "Instant", None, None, 5, 0)
        with self.assertRaises(CodexWorkspaceError):
            await CodexDeveloper(invalid, executable=str(self.fake)).respond("prompt")
        self.assertEqual(self.calls(), [])

    async def test_reports_missing_codex_cli_without_calling_any_process(self):
        with self.assertRaises(CodexNotInstalledError):
            await CodexDeveloper(self.config, executable="chatbridge-codex-does-not-exist").respond("prompt")
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbridge.codex import (
    CodexAuthenticationError,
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
    CodexWorkspaceError,
    build_command,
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
if "resume" in args:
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

thread_id = os.environ.get("CHATBRIDGE_FAKE_THREAD", "thread-123")
events = [] if mode == "no_thread" else [{"type": "thread.started", "thread_id": thread_id}]
events.extend((
    {"type": "turn.started"},
    {"type": "item.started", "item": {"type": "agent_message"}},
    {"type": "item.completed", "item": {"type": "agent_message"}},
))
if mode == "turn_failed":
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
        self.environment = {
            "CHATBRIDGE_FAKE_PROMPT": str(self.prompt_file),
            "CHATBRIDGE_FAKE_CALLS": str(self.calls_file),
            "CHATBRIDGE_FAKE_STARTED": str(self.started_file),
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
            None,
            None,
            5,
            0,
        )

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
        self.assertIn("--ephemeral", command)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)

    def test_effective_model_and_reasoning_are_read_from_cli_or_explicit_config(self):
        with tempfile.TemporaryDirectory() as codex_home:
            (Path(codex_home) / "config.toml").write_text(
                'model = "cli-model"\nmodel_reasoning_effort = "medium"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"CODEX_HOME": codex_home}):
                self.assertEqual(effective_cli_settings(self.config), ("cli-model", "medium"))
                explicit = ChatBridgeConfig(self.repo, (self.repo,), "mock", "Instant", "chosen", "high", 5, 0)
                self.assertEqual(effective_cli_settings(explicit), ("chosen", "high"))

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
        await developer.respond("continuar conversación")
        self.assertEqual(self.calls()[0][-2:], ["existing-thread", "-"])

    async def test_detects_process_failure_without_exposing_stderr_or_retrying(self):
        os.environ["CHATBRIDGE_FAKE_MODE"] = "failure"
        developer = CodexDeveloper(self.config, executable=str(self.fake))
        with self.assertRaises(CodexExecutionError) as raised:
            await developer.respond("prompt privado")
        self.assertNotIn("TEST_SECRET_SENTINEL", str(raised.exception))
        self.assertEqual(len(self.calls()), 1)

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
        with self.assertRaises(CodexQuotaError):
            await CodexDeveloper(self.config, executable=str(self.fake)).respond("prompt")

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

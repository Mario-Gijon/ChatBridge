from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from chatbridge.config import ChatBridgeConfig
from chatbridge.mock import MockSupervisor
from chatbridge.persistence import (
    SessionPersistenceError,
    SessionStore,
    configuration_fingerprint,
)
from chatbridge.session import SessionRunner, SessionState


def config(workspace: Path) -> ChatBridgeConfig:
    return ChatBridgeConfig(workspace, (workspace,), "browser", "Instant", "test-model", "high", 5, 0)


class SessionStoreTests(unittest.TestCase):
    def test_atomic_private_state_and_separate_pending_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            state_home = Path(temporary) / "state"
            state_home.mkdir(mode=0o755)
            os.chmod(state_home, 0o755)
            directory = state_home / "chatbridge" / "sessions"
            store = SessionStore(directory)
            session_id = store.create({"working_directory": "/tmp/project", "phase": "created"})
            store.write_pending(session_id, "prompt", "prompt privado de prueba")
            record_path = directory / f"{session_id}.json"
            pending_path = directory / f"{session_id}.prompt.pending.json"

            self.assertEqual(store.read_pending(session_id), None)
            self.assertEqual(store.read_pending(session_id, "prompt"), ("prompt", "prompt privado de prueba"))
            self.assertNotIn("prompt privado de prueba", record_path.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(directory.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(record_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(pending_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(state_home.stat().st_mode), 0o755)

            before = store.load(session_id)
            with patch("chatbridge.persistence.os.replace", side_effect=OSError("synthetic failure")):
                with self.assertRaises(SessionPersistenceError):
                    store.update(session_id, phase="overwritten")
            self.assertEqual(store.load(session_id)["phase"], before["phase"])
            self.assertEqual(list(directory.glob("*.tmp")), [])

    def test_rejects_corrupt_and_incompatible_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "chatbridge" / "sessions"
            store = SessionStore(directory)
            session_id = store.create({"phase": "waiting_supervisor"})
            path = directory / f"{session_id}.json"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(SessionPersistenceError):
                store.load(session_id)
            path.write_text(json.dumps({"format_version": 999, "session_id": session_id}), encoding="utf-8")
            with self.assertRaises(SessionPersistenceError):
                store.load(session_id)
            path.write_text(json.dumps({
                "format_version": 1,
                "session_id": session_id,
                "completed_exchanges": "not-a-counter",
            }), encoding="utf-8")
            with self.assertRaises(SessionPersistenceError):
                store.load(session_id)

    def test_pending_file_kind_must_match_requested_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary) / "chatbridge" / "sessions")
            session_id = store.create({})
            path = store.directory / f"{session_id}.response.pending.json"
            path.write_text(json.dumps({"kind": "prompt", "text": "synthetic"}), encoding="utf-8")

            with self.assertRaises(SessionPersistenceError):
                store.read_pending(session_id, "response")

    def test_refuses_state_inside_authorized_project_without_creating_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            project.mkdir()
            store = SessionStore(project / ".local" / "state" / "chatbridge" / "sessions", protected_paths=(project,))

            with self.assertRaises(SessionPersistenceError):
                store.create({})

            self.assertEqual(list(project.iterdir()), [])

    def test_configuration_fingerprint_changes_with_model_and_startup_prompt(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            prompt = workspace / "start.txt"
            prompt.write_text("tarea uno", encoding="utf-8")
            original = replace(config(workspace), startup_mode="initial_prompt", initial_prompt_file=prompt)
            fingerprint = configuration_fingerprint(
                original,
                effective_model="test-model",
                effective_reasoning="high",
            )
            self.assertNotEqual(
                fingerprint,
                configuration_fingerprint(
                    replace(original, codex_model="other-model"),
                    effective_model="other-model",
                    effective_reasoning="high",
                ),
            )
            prompt.write_text("tarea dos", encoding="utf-8")
            self.assertNotEqual(
                fingerprint,
                configuration_fingerprint(
                    original,
                    effective_model="test-model",
                    effective_reasoning="high",
                ),
            )

    def test_session_and_conversation_locks_exclude_another_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "chatbridge" / "sessions"
            store = SessionStore(directory)
            session_id = store.create({"phase": "waiting_supervisor"})
            script = textwrap.dedent(
                """
                import sys
                from pathlib import Path
                from chatbridge.persistence import SessionPersistenceError, SessionStore
                store = SessionStore(Path(sys.argv[1]))
                try:
                    with store.lease(sys.argv[2], sys.argv[3]):
                        print('acquired')
                except SessionPersistenceError:
                    print('busy')
                """
            )
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(Path.cwd())
            with store.lease(session_id, "codex-thread-1"):
                result = subprocess.run(
                    [sys.executable, "-c", script, str(directory), session_id, "codex-thread-1"],
                    capture_output=True,
                    text=True,
                    env=environment,
                    check=False,
                    timeout=10,
                )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "busy")

    def test_conversation_lock_blocks_different_chatbridge_sessions(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "chatbridge" / "sessions"
            store = SessionStore(directory)
            first = store.create({})
            second = store.create({})
            script = textwrap.dedent(
                """
                import sys
                from pathlib import Path
                from chatbridge.persistence import SessionPersistenceError, SessionStore
                store = SessionStore(Path(sys.argv[1]))
                try:
                    with store.lease(sys.argv[2], 'shared-codex-thread'):
                        print('acquired')
                except SessionPersistenceError:
                    print('busy')
                """
            )
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(Path.cwd())
            with store.lease(first, "shared-codex-thread"):
                result = subprocess.run(
                    [sys.executable, "-c", script, str(directory), second],
                    capture_output=True,
                    text=True,
                    env=environment,
                    check=False,
                    timeout=10,
                )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "busy")


class SessionRestartTests(unittest.TestCase):
    def test_persisted_safe_finish_request_before_first_turn_uses_no_quota_after_restart(self):
        class Developer:
            async def respond(self, _prompt):
                raise AssertionError("no Codex call is allowed before first work")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            store = SessionStore(root / "state" / "chatbridge" / "sessions")
            session_id = store.create({"phase": "created"})
            original = SessionRunner(
                config(project), MockSupervisor([]), Developer(),
                journal=store, session_id=session_id,
            )
            original.request_safe_finish()
            record = store.load(session_id)
            self.assertEqual(record["shutdown"], "requested")

            resumed = SessionRunner(
                config(project), MockSupervisor([]), Developer(),
                journal=store, resume_record=record,
            )
            result = asyncio.run(resumed.run())
            self.assertEqual(result.state, SessionState.FINISHED)
            self.assertIn("sin trabajo de Codex", result.reason)
            self.assertEqual(store.load(session_id)["shutdown"], "skipped_no_codex_work")

    def test_restart_after_pause_does_not_repeat_startup_prompt_or_codex_turn(self):
        class DurableSupervisor(MockSupervisor):
            recovery_identity = "b" * 64

            async def recovery_history_hashes(self):
                return []

        class SlowDeveloper:
            session_id = "paused-thread"

            def __init__(self):
                self.prompts = []
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def respond(self, prompt):
                self.prompts.append(prompt)
                self.started.set()
                await self.release.wait()
                return "respuesta persistida"

        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            project.mkdir()
            session_config = replace(
                config(project), startup_mode="initial_prompt", initial_prompt_file=project / "start.txt"
            )
            store = SessionStore(Path(temporary) / "state" / "chatbridge" / "sessions")
            session_id = store.create({"phase": "created"})
            supervisor = DurableSupervisor(["PROJECT_FINISHED"])
            developer = SlowDeveloper()
            runner = SessionRunner(
                session_config,
                supervisor,
                developer,
                initial_prompt="prompt inicial elegido",
                journal=store,
                session_id=session_id,
            )

            async def pause_during_call():
                task = asyncio.create_task(runner.run())
                await developer.started.wait()
                runner.request_pause()
                developer.release.set()
                return await task

            paused = asyncio.run(pause_during_call())
            self.assertEqual(paused.state, SessionState.PAUSED)
            record = store.load(session_id)
            self.assertTrue(record["startup_applied"])
            self.assertEqual(record["phase"], "paused")
            self.assertEqual(record["completed_exchanges"], 1)

            class ResumedDeveloper:
                session_id = record["codex_conversation_id"]

                async def respond(self, prompt):
                    raise AssertionError("la pausa no debe volver a ejecutar Codex")

            resumed = SessionRunner(
                session_config,
                supervisor,
                ResumedDeveloper(),
                initial_prompt="prompt inicial elegido",
                journal=store,
                resume_record=record,
            )
            finished = asyncio.run(resumed.run())
            self.assertEqual(finished.state, SessionState.FINISHED)
            self.assertEqual(finished.reason, "PROJECT_FINISHED")
            self.assertEqual(developer.prompts, ["prompt inicial elegido"])
            self.assertEqual(supervisor.sent_messages, ["respuesta persistida"])

    def test_process_restart_delivers_persisted_codex_response_without_repeating_codex(self):
        class SimulatedCrash(BaseException):
            pass

        class CrashAfterResponseStore(SessionStore):
            crashed = False

            def update(self, session_id, **changes):
                record = super().update(session_id, **changes)
                if changes.get("phase") == "codex_complete_pending_delivery" and not self.crashed:
                    self.crashed = True
                    raise SimulatedCrash()
                return record

        class DurableSupervisor(MockSupervisor):
            recovery_identity = "c" * 64

            async def recovery_history_hashes(self):
                return []

        class Developer:
            session_id = "codex-thread-42"

            def __init__(self):
                self.prompts = []

            async def respond(self, prompt):
                self.prompts.append(prompt)
                return "respuesta final privada"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            store = CrashAfterResponseStore(root / "state" / "chatbridge" / "sessions")
            fingerprint = configuration_fingerprint(
                config(project), effective_model="test-model", effective_reasoning="high"
            )
            session_id = store.create({
                "configuration_fingerprint": fingerprint,
                "working_directory": str(project),
                "authorized_repositories": [str(project)],
                "codex_conversation_id": None,
                "model": "test-model",
                "reasoning": "high",
                "supervisor_identity": {"adapter": "DurableSupervisor", "fingerprint": "c" * 64},
            })
            first_supervisor = DurableSupervisor(["BEGIN_CODEX_PROMPT\nlee\nEND_CODEX_PROMPT"])
            first_developer = Developer()
            runner = SessionRunner(
                config(project), first_supervisor, first_developer,
                journal=store, session_id=session_id,
            )
            with self.assertRaises(SimulatedCrash):
                asyncio.run(runner.run())

            saved = store.load(session_id)
            pending = store.read_pending(session_id, "response")
            self.assertEqual(saved["phase"], "codex_complete_pending_delivery")
            self.assertEqual(saved["codex_conversation_id"], "codex-thread-42")
            self.assertEqual(pending, ("response", "respuesta final privada"))

            script = textwrap.dedent(
                """
                import asyncio, sys
                from pathlib import Path
                from chatbridge.config import ChatBridgeConfig
                from chatbridge.mock import MockSupervisor
                from chatbridge.persistence import SessionStore
                from chatbridge.session import SessionRunner
                root = Path(sys.argv[2])
                store = SessionStore(Path(sys.argv[1]), protected_paths=(root,))
                record = store.load(sys.argv[3])
                pending = store.read_pending(sys.argv[3], 'response')
                class Developer:
                    session_id = record['codex_conversation_id']
                    async def respond(self, prompt):
                        raise AssertionError('Codex must not be called again')
                supervisor = MockSupervisor(['PROJECT_FINISHED'])
                config = ChatBridgeConfig(root, (root,), 'mock', 'Instant', 'test-model', 'high', 5, 0)
                runner = SessionRunner(config, supervisor, Developer(), journal=store,
                    resume_record=record, pending_artifact=pending)
                result = asyncio.run(runner.run())
                assert result.state.value == 'finalizado'
                assert result.completed_exchanges == 1
                assert supervisor.sent_messages == ['respuesta final privada']
                print('recovered-without-codex')
                """
            )
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(Path.cwd())
            result = subprocess.run(
                [sys.executable, "-c", script, str(store.directory), str(project), session_id],
                capture_output=True,
                text=True,
                env=environment,
                check=False,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "recovered-without-codex")
            self.assertIsNone(store.read_pending(session_id, "response"))

    def test_interruption_during_codex_is_left_for_human_review(self):
        class SimulatedCrash(BaseException):
            pass

        class CrashDeveloper:
            session_id = "thread-known-after-start"

            async def respond(self, prompt):
                raise SimulatedCrash()

        class DurableSupervisor(MockSupervisor):
            recovery_identity = "d" * 64

            async def recovery_history_hashes(self):
                return []

        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            project.mkdir()
            store = SessionStore(Path(temporary) / "state" / "chatbridge" / "sessions")
            session_id = store.create({"configuration_fingerprint": "f" * 64})
            runner = SessionRunner(
                config(project),
                DurableSupervisor(["BEGIN_CODEX_PROMPT\ntarea\nEND_CODEX_PROMPT"]),
                CrashDeveloper(),
                journal=store,
                session_id=session_id,
            )
            with self.assertRaises(SimulatedCrash):
                asyncio.run(runner.run())
            record = store.load(session_id)
            self.assertEqual(record["phase"], "codex_running")
            self.assertEqual(record["codex_conversation_id"], "thread-known-after-start")
            self.assertEqual(store.read_pending(session_id, "prompt"), ("prompt", "tarea"))
            self.assertEqual(record["completed_exchanges"], 0)

    def test_interruption_during_safe_shutdown_never_repeats_the_close_prompt(self):
        class SimulatedCrash(BaseException):
            pass

        class ClosingDeveloper:
            session_id = "shutdown-thread"

            def __init__(self):
                self.prompts = []

            async def respond(self, prompt):
                self.prompts.append(prompt)
                raise SimulatedCrash()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            store = SessionStore(root / "state" / "chatbridge" / "sessions")
            session_id = store.create({"phase": "waiting_supervisor"})
            developer = ClosingDeveloper()
            runner = SessionRunner(
                config(project), MockSupervisor([]), developer,
                journal=store, session_id=session_id,
            )
            runner._codex_work_started = True
            runner.request_safe_finish()
            with self.assertRaises(SimulatedCrash):
                asyncio.run(runner.run())
            record = store.load(session_id)
            self.assertEqual(record["phase"], "shutdown_codex_running")
            self.assertEqual(record["shutdown"], "codex_running")
            self.assertEqual(len(developer.prompts), 1)

            from chatbridge.runtime import main_resume_session

            with patch.dict(os.environ, {"XDG_STATE_HOME": str(root / "state")}):
                with (
                    patch("chatbridge.runtime.shutil.which", return_value="/usr/bin/codex") as which,
                    patch("chatbridge.runtime.codex_thread_runtime_status", return_value="active") as status,
                    patch("builtins.print"),
                ):
                    result = main_resume_session(config(project), session_id)
            self.assertEqual(result, 2)
            which.assert_called_once_with("codex")
            status.assert_called_once_with("/usr/bin/codex", "shutdown-thread", project)

    def test_uncertain_supervisor_send_is_kept_pending_and_never_resumed_automatically(self):
        class DurableSupervisor(MockSupervisor):
            recovery_identity = "e" * 64

            def __init__(self):
                super().__init__(["BEGIN_CODEX_PROMPT\ntarea\nEND_CODEX_PROMPT"])
                self.attempts = 0

            async def recovery_history_hashes(self):
                return []

            async def send(self, message):
                self.attempts += 1
                raise OSError("delivery outcome unknown")

        class Developer:
            session_id = "delivery-thread"

            async def respond(self, prompt):
                return "respuesta lista"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            store = SessionStore(root / "state" / "chatbridge" / "sessions")
            session_id = store.create({"phase": "created"})
            supervisor = DurableSupervisor()
            result = asyncio.run(
                SessionRunner(
                    config(project), supervisor, Developer(), journal=store, session_id=session_id
                ).run()
            )
            record = store.load(session_id)
            self.assertEqual(result.state, SessionState.ERROR)
            self.assertEqual(record["phase"], "error")
            self.assertEqual(record["previous_phase"], "supervisor_send_uncertain")
            self.assertEqual(
                record["pending_operation"],
                {"kind": "response", "status": "send_uncertain"},
            )
            self.assertEqual(store.read_pending(session_id, "response"), ("response", "respuesta lista"))
            self.assertEqual(supervisor.attempts, 1)

            from chatbridge.runtime import main_resume_session

            with patch.dict(os.environ, {"XDG_STATE_HOME": str(root / "state")}):
                with patch("chatbridge.runtime.shutil.which") as which:
                    resumed = main_resume_session(config(project), session_id)
            self.assertEqual(resumed, 2)
            which.assert_not_called()
            self.assertEqual(supervisor.attempts, 1)


if __name__ == "__main__":
    unittest.main()

import asyncio
import tempfile
import unittest
from pathlib import Path

from chatbridge.config import ChatBridgeConfig
from chatbridge.codex import CodexQuotaError
from chatbridge.demo import demo_messages
from chatbridge.mock import MockDeveloper, MockSupervisor
from chatbridge.session import INITIAL_SUPERVISOR_INSTRUCTION, SessionRunner, SessionState


def prompt_message(prompt: str) -> str:
    return f"BEGIN_CODEX_PROMPT\n{prompt}\nEND_CODEX_PROMPT"


def test_config(max_exchanges: int = 0) -> ChatBridgeConfig:
    from pathlib import Path

    root = Path.cwd()
    return ChatBridgeConfig(root, (root,), "mock", "Instant", None, None, 5, max_exchanges)


class SessionTests(unittest.TestCase):
    def run_session(self, incoming, *, max_exchanges=0, developer=None, supervisor=None):
        actual_supervisor = supervisor or MockSupervisor(incoming, chunk_size=7)
        actual_developer = developer or MockDeveloper()
        result = asyncio.run(
            SessionRunner(test_config(max_exchanges), actual_supervisor, actual_developer).run()
        )
        return result, actual_supervisor, actual_developer

    def test_progressive_input_is_assembled_before_developer_receives_it(self):
        prompt = "Mantén exactamente\nlas líneas 🐢\n```py\npass\n```"
        incoming = [prompt_message(prompt), "PROJECT_FINISHED"]

        class TrackingSupervisor(MockSupervisor):
            completed_receives = 0

            async def receive(self):
                async for fragment in super().receive():
                    yield fragment
                self.completed_receives += 1

        supervisor = TrackingSupervisor(incoming, chunk_size=5)
        received_after_completion = []

        class TrackingDeveloper(MockDeveloper):
            async def respond(self, full_prompt):
                received_after_completion.append(supervisor.completed_receives)
                return await super().respond(full_prompt)

        result, supervisor, developer = self.run_session(
            incoming,
            supervisor=supervisor,
            developer=TrackingDeveloper(),
        )
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, [prompt])
        self.assertEqual(received_after_completion, [1])
        self.assertEqual(len(supervisor.sent_messages), 1)

    def test_three_consecutive_exchanges_finish_on_project_control(self):
        incoming = [
            prompt_message("primer prompt"),
            prompt_message("segundo prompt"),
            prompt_message("tercer prompt"),
            "PROJECT_FINISHED",
        ]
        result, supervisor, developer = self.run_session(incoming)
        self.assertEqual(result.completed_exchanges, 3)
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(result.reason, "PROJECT_FINISHED")
        self.assertEqual(len(developer.received_prompts), 3)
        self.assertEqual(len(supervisor.sent_messages), 3)

    def test_exchange_limit_stops_before_reading_another_prompt(self):
        incoming = [
            prompt_message("uno"),
            prompt_message("dos"),
            prompt_message("no debe recibirse"),
            "PROJECT_FINISHED",
        ]
        result, supervisor, developer = self.run_session(incoming, max_exchanges=2)
        self.assertEqual(result.completed_exchanges, 2)
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertTrue(result.shutdown_complete)
        self.assertIn("Finalización segura completada", result.reason)
        self.assertEqual(developer.received_prompts[:2], ["uno", "dos"])
        shutdown_prompt = Path("prompts/safe_shutdown.md").read_text(encoding="utf-8").strip()
        self.assertEqual(developer.received_prompts.count(shutdown_prompt), 1)
        self.assertEqual(len(developer.received_prompts), 3)
        self.assertEqual(supervisor._incoming, ["PROJECT_FINISHED"])
        self.assertEqual(len(supervisor.sent_messages), 3)

    def test_zero_limit_runs_until_project_finished(self):
        incoming = demo_messages()
        result, supervisor, developer = self.run_session(incoming, max_exchanges=0)
        self.assertEqual(result.completed_exchanges, 3)
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(result.reason, "PROJECT_FINISHED")
        self.assertEqual(len(developer.received_prompts), 3)
        self.assertEqual(len(supervisor.sent_messages), 3)

    def test_requires_human_pauses_without_sending_a_response(self):
        result, supervisor, developer = self.run_session(["REQUIRES_HUMAN"])
        self.assertEqual(result.state, SessionState.PAUSED)
        self.assertEqual(result.completed_exchanges, 0)
        self.assertEqual(supervisor.sent_messages, [])
        self.assertEqual(developer.received_prompts, [])

    def test_incomplete_prompt_fails_without_partial_developer_call(self):
        incoming = ["BEGIN_CODEX_PROMPT\nno se ha cerrado"]
        result, supervisor, developer = self.run_session(incoming)
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertEqual(result.completed_exchanges, 0)
        self.assertEqual(developer.received_prompts, [])
        self.assertEqual(supervisor.sent_messages, [])

    def test_developer_error_does_not_send_or_count_exchange(self):
        class BrokenDeveloper:
            async def respond(self, prompt):
                raise RuntimeError("simulated failure")

        result, supervisor, _ = self.run_session(
            [prompt_message("prompt")], developer=BrokenDeveloper()
        )
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertEqual(result.completed_exchanges, 0)
        self.assertEqual(supervisor.sent_messages, [])
        self.assertIn("RuntimeError", result.reason)

    def test_supervisor_send_error_does_not_count_exchange_or_retry(self):
        class BrokenSendSupervisor(MockSupervisor):
            async def send(self, message):
                self.send_attempts = getattr(self, "send_attempts", 0) + 1
                raise OSError("simulated send failure")

        supervisor = BrokenSendSupervisor([prompt_message("prompt")])
        result, _, developer = self.run_session(
            [prompt_message("prompt")], supervisor=supervisor
        )
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertEqual(result.completed_exchanges, 0)
        self.assertEqual(supervisor.send_attempts, 1)
        self.assertEqual(len(developer.received_prompts), 1)

    def test_each_complete_prompt_produces_exactly_one_send(self):
        prompts = ["repeated", "repeated", "third"]
        incoming = [*(prompt_message(prompt) for prompt in prompts), "PROJECT_FINISHED"]
        result, supervisor, developer = self.run_session(incoming)
        expected = [f"Respuesta simulada {index}:\n{prompt}" for index, prompt in enumerate(prompts, 1)]
        self.assertEqual(result.completed_exchanges, 3)
        self.assertEqual(developer.received_prompts, prompts)
        self.assertEqual(supervisor.sent_messages, expected)

    def test_receive_error_sets_error_state(self):
        class BrokenReceiveSupervisor(MockSupervisor):
            async def receive(self):
                if False:
                    yield ""
                raise OSError("simulated receive failure")

        result, _, developer = self.run_session(
            [], supervisor=BrokenReceiveSupervisor([])
        )
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertEqual(result.completed_exchanges, 0)
        self.assertEqual(developer.received_prompts, [])


class SessionControlTests(unittest.IsolatedAsyncioTestCase):
    def make_config(self, max_exchanges=0):
        from pathlib import Path

        root = Path.cwd()
        return ChatBridgeConfig(root, (root,), "mock", "Instant", None, None, 5, max_exchanges)

    async def test_pause_during_codex_waits_for_exchange_then_resume_keeps_context(self):
        incoming = [prompt_message("uno"), prompt_message("dos"), "PROJECT_FINISHED"]
        supervisor = MockSupervisor(incoming)

        class SlowDeveloper(MockDeveloper):
            def __init__(self):
                super().__init__()
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def respond(self, prompt):
                self.received_prompts.append(prompt)
                if len(self.received_prompts) == 1:
                    self.started.set()
                    await self.release.wait()
                return f"respuesta:{prompt}"

        developer = SlowDeveloper()
        runner = SessionRunner(self.make_config(), supervisor, developer)
        supervisor_identity = id(runner.supervisor)
        developer_identity = id(runner.developer)
        task = asyncio.create_task(runner.run())
        await developer.started.wait()
        runner.request_pause()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        developer.release.set()
        paused = await task

        self.assertEqual(paused.state, SessionState.PAUSED)
        self.assertEqual(paused.completed_exchanges, 1)
        self.assertEqual(developer.received_prompts, ["uno"])
        self.assertEqual(supervisor.sent_messages, ["respuesta:uno"])

        runner.resume()
        finished = await runner.run()
        self.assertEqual(finished.state, SessionState.FINISHED)
        self.assertEqual(finished.completed_exchanges, 2)
        self.assertEqual(id(runner.supervisor), supervisor_identity)
        self.assertEqual(id(runner.developer), developer_identity)

    async def test_safe_finish_requested_during_exchange_uses_one_shutdown_prompt(self):
        incoming = [prompt_message("uno"), "PROJECT_FINISHED"]
        supervisor = MockSupervisor(incoming)

        class SlowDeveloper(MockDeveloper):
            def __init__(self):
                super().__init__()
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def respond(self, prompt):
                self.received_prompts.append(prompt)
                if len(self.received_prompts) == 1:
                    self.started.set()
                    await self.release.wait()
                return "informe final" if prompt == Path("prompts/safe_shutdown.md").read_text(encoding="utf-8").strip() else "respuesta no enviada"

        developer = SlowDeveloper()
        runner = SessionRunner(self.make_config(), supervisor, developer)
        task = asyncio.create_task(runner.run())
        await developer.started.wait()
        runner.request_safe_finish()
        developer.release.set()
        result = await task

        prompt = Path("prompts/safe_shutdown.md").read_text(encoding="utf-8").strip()
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertTrue(result.shutdown_complete)
        self.assertEqual(developer.received_prompts.count(prompt), 1)
        self.assertEqual(supervisor.sent_messages, ["respuesta no enviada", "informe final"])
        self.assertEqual(result.completed_exchanges, 1)

    async def test_safe_finish_before_any_codex_work_skips_quota(self):
        supervisor = MockSupervisor([])

        class QuotaDeveloper:
            def __init__(self):
                self.prompts = []

            async def respond(self, prompt):
                self.prompts.append(prompt)
                raise CodexQuotaError("synthetic quota exhausted")

        developer = QuotaDeveloper()
        runner = SessionRunner(self.make_config(), supervisor, developer)
        runner.request_safe_finish()
        result = await runner.run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertIsNone(result.shutdown_complete)
        self.assertIn("sin trabajo de Codex", result.reason)
        self.assertEqual(len(developer.prompts), 0)
        self.assertEqual(supervisor.sent_messages, [])

    async def test_safe_finish_before_any_codex_work_skips_empty_shutdown_call(self):
        supervisor = MockSupervisor([])

        class EmptyShutdownDeveloper:
            async def respond(self, prompt):
                return "   "

        runner = SessionRunner(self.make_config(), supervisor, EmptyShutdownDeveloper())
        runner.request_safe_finish()
        result = await runner.run()
        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertIsNone(result.shutdown_complete)
        self.assertIn("sin trabajo de Codex", result.reason)
        self.assertEqual(supervisor.sent_messages, [])

    async def test_safe_finish_after_codex_work_reports_quota_exhaustion_once(self):
        supervisor = MockSupervisor([])

        class QuotaDeveloper:
            def __init__(self):
                self.prompts = []

            async def respond(self, prompt):
                self.prompts.append(prompt)
                raise CodexQuotaError("synthetic quota exhausted")

        developer = QuotaDeveloper()
        runner = SessionRunner(self.make_config(), supervisor, developer)
        runner._codex_work_started = True
        runner.request_safe_finish()
        result = await runner.run()
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertFalse(result.shutdown_complete)
        self.assertIn("cuota", result.reason)
        self.assertEqual(len(developer.prompts), 1)
        self.assertEqual(supervisor.sent_messages, [])

    async def test_incomplete_shutdown_report_after_work_is_not_sent(self):
        supervisor = MockSupervisor([])

        class EmptyShutdownDeveloper:
            def __init__(self):
                self.prompts = []

            async def respond(self, prompt):
                self.prompts.append(prompt)
                return "   "

        developer = EmptyShutdownDeveloper()
        runner = SessionRunner(self.make_config(), supervisor, developer)
        runner._codex_work_started = True
        runner.request_safe_finish()
        result = await runner.run()
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertFalse(result.shutdown_complete)
        self.assertIn("informe final", result.reason)
        self.assertEqual(len(developer.prompts), 1)
        self.assertEqual(supervisor.sent_messages, [])

    async def test_shutdown_report_delivery_failure_is_not_retried(self):
        class BrokenSendSupervisor(MockSupervisor):
            def __init__(self):
                super().__init__([])
                self.attempts = 0

            async def send(self, message):
                self.attempts += 1
                raise OSError("synthetic delivery failure")

        class ClosingDeveloper:
            async def respond(self, prompt):
                return "informe final"

        supervisor = BrokenSendSupervisor()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        recovery_directory = Path(temporary.name) / "pending-shutdown"
        runner = SessionRunner(
            self.make_config(),
            supervisor,
            ClosingDeveloper(),
            shutdown_report_directory=recovery_directory,
        )
        runner._codex_work_started = True
        runner.request_safe_finish()
        result = await runner.run()
        self.assertEqual(result.state, SessionState.ERROR)
        self.assertFalse(result.shutdown_complete)
        self.assertTrue(result.shutdown_codex_complete)
        self.assertFalse(result.shutdown_report_delivered)
        self.assertIsNotNone(result.shutdown_report_path)
        self.assertEqual(result.shutdown_report_path.read_text(encoding="utf-8"), "informe final")
        self.assertEqual(result.shutdown_report_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(recovery_directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(supervisor.attempts, 1)

    async def test_shutdown_recovery_refuses_to_store_private_report_inside_repository(self):
        class BrokenSendSupervisor(MockSupervisor):
            async def send(self, message):
                raise OSError("synthetic delivery failure")

        class ClosingDeveloper:
            async def respond(self, prompt):
                return "informe final privado"

        repository_state = Path.cwd() / "state" / "pending-shutdown-test"
        runner = SessionRunner(
            self.make_config(),
            BrokenSendSupervisor([]),
            ClosingDeveloper(),
            shutdown_report_directory=repository_state,
        )
        runner._codex_work_started = True
        runner.request_safe_finish()
        result = await runner.run()

        self.assertTrue(result.shutdown_codex_complete)
        self.assertFalse(result.shutdown_report_delivered)
        self.assertIsNone(result.shutdown_report_path)
        self.assertFalse(repository_state.exists())
        self.assertIn("ni guardar una copia", result.reason)

    async def test_same_developer_session_is_used_for_turns_and_shutdown(self):
        incoming = [prompt_message("uno"), "PROJECT_FINISHED"]
        supervisor = MockSupervisor(incoming)

        class ThreadAwareDeveloper:
            def __init__(self):
                self.session_id = None
                self.seen_ids = []
                self.prompts = []

            async def respond(self, prompt):
                if self.session_id is None:
                    self.session_id = "simulated-thread"
                self.seen_ids.append(self.session_id)
                self.prompts.append(prompt)
                return "informe final" if prompt == Path("prompts/safe_shutdown.md").read_text(encoding="utf-8").strip() else "respuesta"

        developer = ThreadAwareDeveloper()
        runner = SessionRunner(self.make_config(max_exchanges=1), supervisor, developer)
        result = await runner.run()
        self.assertTrue(result.shutdown_complete)
        self.assertEqual(developer.seen_ids, ["simulated-thread", "simulated-thread"])

    async def test_pause_requested_while_waiting_for_supervisor_can_resume(self):
        supervisor = MockSupervisor(["PROJECT_FINISHED"])
        runner = SessionRunner(self.make_config(), supervisor, MockDeveloper())
        runner.request_pause()
        paused = await runner.run()
        self.assertEqual(paused.state, SessionState.PAUSED)
        runner.resume()
        finished = await runner.run()
        self.assertEqual(finished.state, SessionState.FINISHED)


class SessionStartupTests(unittest.IsolatedAsyncioTestCase):
    def make_config(self, startup_mode: str) -> ChatBridgeConfig:
        root = Path.cwd()
        return ChatBridgeConfig(
            root, (root,), "mock", "Instant", None, None, 5, 0,
            startup_mode=startup_mode,
        )

    async def test_selected_initial_prompt_is_processed_once(self):
        supervisor = MockSupervisor(["PROJECT_FINISHED"])
        developer = MockDeveloper()

        result = await SessionRunner(
            self.make_config("initial_prompt"),
            supervisor,
            developer,
            initial_prompt="Tarea elegida por el usuario",
        ).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, ["Tarea elegida por el usuario"])
        self.assertEqual(len(supervisor.sent_messages), 1)

    async def test_initial_instruction_is_sent_once_before_waiting_for_new_message(self):
        supervisor = MockSupervisor([prompt_message("nueva tarea"), "PROJECT_FINISHED"])
        developer = MockDeveloper()

        result = await SessionRunner(
            self.make_config("initial_instruction"), supervisor, developer
        ).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, ["nueva tarea"])
        self.assertEqual(supervisor.sent_messages[0], INITIAL_SUPERVISOR_INSTRUCTION)
        self.assertEqual(supervisor.sent_messages.count(INITIAL_SUPERVISOR_INSTRUCTION), 1)
        self.assertEqual(len(supervisor.sent_messages), 2)

    async def test_selected_prompt_is_not_replayed_after_pause_and_resume(self):
        supervisor = MockSupervisor(["PROJECT_FINISHED"])

        class SlowDeveloper(MockDeveloper):
            def __init__(self):
                super().__init__()
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def respond(self, prompt):
                self.received_prompts.append(prompt)
                self.started.set()
                await self.release.wait()
                return "respuesta única"

        developer = SlowDeveloper()
        runner = SessionRunner(
            self.make_config("initial_prompt"),
            supervisor,
            developer,
            initial_prompt="Tarea una sola vez",
        )
        task = asyncio.create_task(runner.run())
        await developer.started.wait()
        runner.request_pause()
        developer.release.set()
        paused = await task
        self.assertEqual(paused.state, SessionState.PAUSED)
        self.assertEqual(developer.received_prompts, ["Tarea una sola vez"])
        runner.resume()

        result = await runner.run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(developer.received_prompts, ["Tarea una sola vez"])
        self.assertEqual(supervisor.sent_messages, ["respuesta única"])

    async def test_safe_finish_after_selected_prompt_preserves_the_configured_cycle(self):
        from dataclasses import replace

        supervisor = MockSupervisor(["PROJECT_FINISHED"])
        shutdown_prompt = Path("prompts/safe_shutdown.md").read_text(encoding="utf-8").strip()

        class ClosingDeveloper(MockDeveloper):
            async def respond(self, prompt):
                self.received_prompts.append(prompt)
                if prompt == shutdown_prompt:
                    return "informe final simulado"
                return "respuesta de implementación"

        developer = ClosingDeveloper()
        config = replace(
            self.make_config("initial_prompt"),
            max_exchanges=1,
            codex_conversation_id="declared-existing-thread",
        )

        result = await SessionRunner(
            config,
            supervisor,
            developer,
            initial_prompt="Tarea inicial seleccionada",
        ).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertTrue(result.shutdown_complete)
        self.assertEqual(developer.received_prompts, ["Tarea inicial seleccionada", shutdown_prompt])
        self.assertEqual(supervisor.sent_messages, ["respuesta de implementación", "informe final simulado"])


if __name__ == "__main__":
    unittest.main()

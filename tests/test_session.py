import asyncio
import unittest

from chatbridge.config import ChatBridgeConfig
from chatbridge.demo import demo_messages
from chatbridge.mock import MockDeveloper, MockSupervisor
from chatbridge.session import SessionRunner, SessionState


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
        self.assertIn("Límite máximo", result.reason)
        self.assertEqual(len(developer.received_prompts), 2)
        self.assertEqual(len(supervisor.sent_messages), 2)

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


if __name__ == "__main__":
    unittest.main()

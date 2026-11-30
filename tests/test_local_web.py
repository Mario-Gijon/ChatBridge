import unittest

from chatbridge.local_web import LONG_DEMO_EXCHANGES, long_demo_messages
from chatbridge.mock import ProgressiveMockDeveloper
from chatbridge.runtime import HyprlandEventMonitor


class LongDemoTests(unittest.TestCase):
    def test_long_demo_has_ten_complete_prompts_and_a_terminal_message(self):
        messages = long_demo_messages()

        self.assertEqual(len(messages), LONG_DEMO_EXCHANGES + 1)
        self.assertTrue(all(message.startswith("BEGIN_CODEX_PROMPT\n") for message in messages[:-1]))
        self.assertTrue(all(message.endswith("\nEND_CODEX_PROMPT") for message in messages[:-1]))
        self.assertEqual(messages[-1], "PROJECT_FINISHED")

    def test_event_observer_drops_titles_and_unsafe_workspace_names(self):
        focus_event = HyprlandEventMonitor._describe_event(
            "activewindow>>brave-browser,dummy title"
        )
        workspace_event = HyprlandEventMonitor._describe_event("workspace>>name:private-project")

        self.assertEqual(focus_event, "ventana activa: clase brave-browser")
        self.assertNotIn("dummy title", focus_event)
        self.assertEqual(workspace_event, "workspace activo: <workspace con nombre>")

    def test_event_observer_reports_numeric_workspaces(self):
        self.assertEqual(
            HyprlandEventMonitor._describe_event("workspacev2>>2,2"),
            "workspace activo: 2",
        )


class ProgressiveLongDemoTests(unittest.IsolatedAsyncioTestCase):
    async def test_long_demo_developer_emits_five_simulated_stages_per_exchange(self):
        stages = []
        developer = ProgressiveMockDeveloper(stages.append, stage_count=5, delay_seconds=0)

        answer = await developer.respond("simulación local")

        self.assertEqual(len(stages), 5)
        self.assertEqual(stages[0], "fase simulada 1/5: inicio del intercambio")
        self.assertEqual(stages[-1], "fase simulada 5/5: respuesta completa preparada")
        self.assertIn("Respuesta simulada 1", answer)
        self.assertNotIn("texto completo", answer)


if __name__ == "__main__":
    unittest.main()

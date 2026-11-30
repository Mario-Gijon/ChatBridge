import asyncio
import os
import pty
import termios
import unittest

from chatbridge.terminal_controls import TerminalKeyControls


class TerminalKeyControlTests(unittest.TestCase):
    def test_only_local_pause_resume_and_finish_keys_are_dispatched(self):
        calls: list[str] = []
        controls = TerminalKeyControls(
            lambda: calls.append("pause"),
            lambda: calls.append("resume"),
            lambda: calls.append("finish"),
            input_stream=object(),
            output=lambda _text: None,
        )

        self.assertTrue(controls.dispatch_key("P"))
        self.assertTrue(controls.dispatch_key("r"))
        self.assertTrue(controls.dispatch_key("F"))
        self.assertFalse(controls.dispatch_key("x"))
        self.assertFalse(controls.dispatch_key("PR"))
        self.assertEqual(calls, ["pause", "resume", "finish"])

    def test_controls_do_not_activate_without_the_current_terminal_tty(self):
        class NonInteractiveInput:
            def isatty(self) -> bool:
                return False

        controls = TerminalKeyControls(
            lambda: None,
            lambda: None,
            lambda: None,
            input_stream=NonInteractiveInput(),
            output=lambda _text: None,
        )
        self.assertFalse(controls.start())
        self.assertFalse(controls.active)

    def test_tty_controls_read_only_the_current_terminal_and_restore_its_mode(self):
        master, slave = pty.openpty()
        input_stream = os.fdopen(os.dup(slave), "rb", buffering=0)
        original_mode = termios.tcgetattr(input_stream.fileno())
        calls: list[str] = []
        received = asyncio.Event()
        controls = TerminalKeyControls(
            lambda: calls.append("pause"),
            lambda: calls.append("resume"),
            lambda: calls.append("finish"),
            input_stream=input_stream,
            output=lambda _text: None,
        )

        async def exercise() -> None:
            self.assertTrue(controls.start())
            current_mode = termios.tcgetattr(input_stream.fileno())
            self.assertEqual(current_mode[3] & termios.ICANON, 0)
            self.assertEqual(current_mode[3] & termios.ECHO, 0)
            asyncio.get_running_loop().call_later(0.02, os.write, master, b"P?Rf\n")
            asyncio.get_running_loop().call_later(0.05, received.set)
            await asyncio.wait_for(received.wait(), timeout=1)
            controls.close()

        try:
            asyncio.run(exercise())
            self.assertEqual(calls, ["pause", "resume", "finish"])
            self.assertEqual(termios.tcgetattr(input_stream.fileno()), original_mode)
        finally:
            controls.close()
            input_stream.close()
            os.close(master)
            os.close(slave)


if __name__ == "__main__":
    unittest.main()

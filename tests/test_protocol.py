import unittest

from chatbridge.protocol import (
    MessageKind,
    ProtocolError,
    parse_supervisor_message,
)


class SupervisorProtocolTests(unittest.TestCase):
    def test_multiline_unicode_and_code_are_preserved_exactly(self):
        prompt = "¿Qué tal? 🐦\n```python\nprint('mañana')\n```\nPROJECT_FINISHED"
        message = f"BEGIN_CODEX_PROMPT\n{prompt}\nEND_CODEX_PROMPT"
        parsed = parse_supervisor_message(message)
        self.assertEqual(parsed.kind, MessageKind.PROMPT)
        self.assertEqual(parsed.content, prompt)

    def test_crlf_envelope_preserves_prompt_newlines(self):
        prompt = "línea uno\r\nlínea dos"
        message = f"BEGIN_CODEX_PROMPT\r\n{prompt}\r\nEND_CODEX_PROMPT"
        self.assertEqual(parse_supervisor_message(message).content, prompt)

    def test_controls_are_recognized_only_as_complete_messages(self):
        self.assertEqual(
            parse_supervisor_message("PROJECT_FINISHED").kind,
            MessageKind.PROJECT_FINISHED,
        )
        self.assertEqual(
            parse_supervisor_message("REQUIRES_HUMAN").kind,
            MessageKind.REQUIRES_HUMAN,
        )
        prompt = "PROJECT_FINISHED\nREQUIRES_HUMAN"
        message = f"BEGIN_CODEX_PROMPT\n{prompt}\nEND_CODEX_PROMPT"
        parsed = parse_supervisor_message(message)
        self.assertEqual(parsed.kind, MessageKind.PROMPT)
        self.assertEqual(parsed.content, prompt)

    def test_empty_prompt_is_rejected(self):
        with self.assertRaises(ProtocolError):
            parse_supervisor_message("BEGIN_CODEX_PROMPT\n\nEND_CODEX_PROMPT")

    def test_incomplete_or_ambiguous_messages_are_rejected(self):
        messages = (
            "BEGIN_CODEX_PROMPT\nprompt without closing marker",
            "BEGIN_CODEX_PROMPT\nprompt\nEND_CODEX_PROMPT\ntrailing text",
            "prompt\nEND_CODEX_PROMPT",
            " PROJECT_FINISHED ",
            "unrecognized response",
        )
        for message in messages:
            with self.subTest(message=message), self.assertRaises(ProtocolError):
                parse_supervisor_message(message)


if __name__ == "__main__":
    unittest.main()

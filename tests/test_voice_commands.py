import unittest

from backend.voice_engine import extract_wake_command, is_sleep_command


class VoiceCommandTests(unittest.TestCase):
    def test_wake_word_extracts_inline_command(self):
        self.assertEqual(extract_wake_command("y jarvis abre el navegador"), (True, "abre el navegador"))

    def test_wake_word_without_command_starts_listening(self):
        self.assertEqual(extract_wake_command("Jarvis"), (True, ""))

    def test_sleep_phrase_with_wake_word(self):
        self.assertTrue(is_sleep_command("y jarvis duerme"))
        self.assertTrue(is_sleep_command("Jarvis, duérmete"))

    def test_sleep_phrase_without_wake_word(self):
        self.assertTrue(is_sleep_command("modo sueño"))
        self.assertFalse(is_sleep_command("Jarvis, abre el navegador"))


if __name__ == "__main__":
    unittest.main()

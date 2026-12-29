import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kokoro_speech as speech
from companion_performance import split_first_sentence


class ColdSpeechTests(unittest.TestCase):
    def test_prewarm_skips_missing_or_corrupt_assets_without_writing(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(speech, '_engine', None), \
                patch.object(speech, '_status', speech.status()), patch('requests.get') as get:
            root = Path(folder) / 'voices'
            with patch.object(speech, 'ASSETS_DIR', root), patch.object(speech, 'ASSETS', {'test':(3, 'invalid')}):
                self.assertFalse(speech.prepare_cached())
                self.assertFalse(root.exists())
                root.mkdir()
                (root / 'test').write_bytes(b'bad')
                self.assertFalse(speech.prepare_cached())
                self.assertEqual((root / 'test').read_bytes(), b'bad')
                self.assertEqual(speech.status()['phase'], 'idle')
                get.assert_not_called()

    def test_cached_engine_does_not_load_twice(self):
        with patch.object(speech, '_engine', object()), patch.object(speech, '_status', {'phase':'ready'}), \
                patch.object(speech, 'ensure_assets') as assets:
            self.assertTrue(speech.prepare_cached())
            assets.assert_not_called()

    def test_prewarm_does_not_raise_or_download_after_file_error(self):
        with patch.object(speech, '_engine', None), patch.object(speech, '_status', speech.status()), \
                patch.object(speech, 'ensure_assets', side_effect=OSError) as assets:
            self.assertFalse(speech.prepare_cached())
            assets.assert_called_once_with(allow_download=False)

    def test_short_interjection_does_not_queue_entire_reply(self):
        self.assertEqual(split_first_sentence('Oh! You got it. Next try adding two.'),
                         ('Oh! You got it.', 'Next try adding two.'))

    def test_stream_at_natural_break_without_altering_spoken_text(self):
        text = 'Start with the smallest example and then change just one variable at a time.'
        first, rest = split_first_sentence(text)
        self.assertEqual(first, 'Start with the smallest example')
        self.assertEqual(first + ' ' + rest, text)
        self.assertEqual(split_first_sentence('No, thank you.'), ('No, thank you.', None))

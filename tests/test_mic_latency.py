import unittest, threading, sys, types
from unittest.mock import Mock, patch

class SpeechFallbackTests(unittest.TestCase):
    def setUp(self):
        try:
            from stt import SpeechToText
        except ImportError as exc:
            self.skipTest(str(exc))
        self.speech = object.__new__(SpeechToText)
        self.speech._transcribe_lock = threading.RLock()

    def test_gpu_failure_retries_on_cached_cpu_once(self):
        factory = Mock()
        self.speech._gpu_handles = [object()]
        self.speech._transcribe = Mock(side_effect=[RuntimeError('GPU unavailable'), 'Hello'])
        samples = [0.1]
        with patch.dict(sys.modules, {'faster_whisper': types.SimpleNamespace(WhisperModel=factory)}):
            self.assertEqual(self.speech.transcribe(samples, 'en'), 'Hello')
        self.assertEqual(factory.call_args.kwargs['device'], 'cpu')
        self.assertTrue(factory.call_args.kwargs['local_files_only'])
        self.assertEqual(self.speech._transcribe.call_count, 2)
        self.assertIsNone(self.speech._gpu_handles)

    def test_cpu_failure_does_not_loop(self):
        self.speech._gpu_handles = None
        self.speech._transcribe = Mock(side_effect=RuntimeError('decoder unavailable'))
        with self.assertRaises(RuntimeError):
            self.speech.transcribe([0.1], 'en')
        self.speech._transcribe.assert_called_once()

    def test_no_audio_does_not_call_whisper(self):
        import numpy as np
        self.speech.model = Mock()
        self.assertEqual(self.speech.transcribe(np.zeros(16000), 'en'), '')
        self.speech.model.transcribe.assert_not_called()

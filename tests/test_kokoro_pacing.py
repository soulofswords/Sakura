import unittest
import numpy as np
from kokoro_speech import _speech_edges


class SpeechPacingTests(unittest.TestCase):
    def test_trim_padding_without_cutting_quiet_speech_or_internal_pause(self):
        spoken = np.r_[.0006, .1, np.zeros(250), -.2, -.0006]
        padded = np.r_[np.zeros(400), spoken, np.zeros(500)]
        trimmed = _speech_edges(padded, 1000)
        np.testing.assert_allclose(trimmed, np.r_[np.zeros(25), spoken, np.zeros(70)])

    def test_preserve_short_padding_and_invalid_samples_for_validation(self):
        for audio in ([0., .2, 0.], [], [0.] * 400, [float('nan')] + [0.] * 400 + [.2]):
            np.testing.assert_allclose(_speech_edges(audio, 24000), audio, equal_nan=True)

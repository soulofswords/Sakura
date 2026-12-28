"""Gemini image fallback: key handling and saving the returned image."""
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gemini_images


class FakeResponse:
    status_code = 200
    text = ''

    def json(self):
        return {'candidates': [{'content': {'parts': [{'inlineData':
            {'data': base64.b64encode(b'png-bytes').decode()}}]}}]}


class GeminiImageTests(unittest.TestCase):
    def test_missing_key_is_an_error_that_names_the_key(self):
        with patch.object(gemini_images, 'get_gemini_key', return_value=''):
            with self.assertRaises(ValueError) as caught:
                gemini_images.generate('a cat')
        self.assertIn('Gemini API key', str(caught.exception))

    def test_inline_image_is_saved(self):
        with patch.object(gemini_images, 'get_gemini_key', return_value='key'), \
             patch.object(gemini_images.requests, 'post', return_value=FakeResponse()):
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / 'out.png'
                saved = gemini_images.generate('a cat', target=target)
                self.assertEqual(saved, [str(target)])
                self.assertEqual(target.read_bytes(), b'png-bytes')

    def test_api_rejection_is_reported_with_its_reason(self):
        class Rejected(FakeResponse):
            status_code = 400
            text = 'API key not valid'

        with patch.object(gemini_images, 'get_gemini_key', return_value='key'), \
             patch.object(gemini_images.requests, 'post', return_value=Rejected()):
            with self.assertRaises(ValueError) as caught:
                gemini_images.generate('a cat')
        self.assertIn('API key not valid', str(caught.exception))

    def test_no_image_in_reply_is_an_error(self):
        class Empty(FakeResponse):
            def json(self):
                return {'candidates': [{'content': {'parts': [{'text': 'sorry'}]}}]}

        with patch.object(gemini_images, 'get_gemini_key', return_value='key'), \
             patch.object(gemini_images.requests, 'post', return_value=Empty()):
            with self.assertRaises(ValueError) as caught:
                gemini_images.generate('a cat')
        self.assertIn('no image', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
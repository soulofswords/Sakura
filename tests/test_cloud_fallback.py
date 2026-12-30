"""Cloud provider fallback: a dead Strata (or other cloud) call walks saved API keys, never local."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from cloud_api import CloudLimit
from llm import LLM


def _cloud_llm(folder, provider='strata', model='qwen4-35b-a3b-compact',
               key='local-key', endpoint='http://127.0.0.1:18500/v1', vision=True):
    llm = LLM(Path(folder) / 'memory.json')
    llm.configure_cloud(provider, model, key, endpoint, vision)
    return llm


class CloudFallbackTests(unittest.TestCase):
    def test_dead_strata_falls_back_to_gemini_saved_key(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            with patch('cloud_api.request', side_effect=requests.ConnectionError('strata down')), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key'), ('openai', 'openai-key')]), \
                 patch.object(llm, '_request_gemini', return_value='Blue.') as gemini:
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(reply, 'Blue.')
            gemini.assert_called_once()
            self.assertEqual(llm.last_backend, 'gemini-fallback')
            self.assertEqual(llm.provider, 'strata')
            self.assertIn('gemini', llm.switch_notice)

    def test_dead_strata_falls_back_to_another_saved_provider_key(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            seen = []

            def request(provider, model, key, messages, endpoint='', vision=False,
                        summarizing=False, planning=False, **options):
                seen.append((provider, key))
                if provider == 'strata':
                    raise requests.ConnectionError('strata down')
                return 'Answered by ' + provider

            # saved_cloud_keys lists strata itself too; the provider that just failed must be skipped.
            with patch('cloud_api.request', side_effect=request), \
                 patch('credentials.saved_cloud_keys', return_value=[('strata', 'local-key'), ('openai', 'openai-key')]):
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(reply, 'Answered by openai')
            self.assertEqual(seen, [('strata', 'local-key'), ('openai', 'openai-key')])
            self.assertEqual(llm.last_backend, 'openai-fallback')

    def test_dead_strata_skips_a_failing_gemini_key_and_continues(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            seen = []

            def request(provider, model, key, messages, endpoint='', vision=False,
                        summarizing=False, planning=False, **options):
                seen.append(provider)
                if provider == 'strata':
                    raise requests.Timeout('strata timed out')
                return 'Answered by ' + provider

            with patch('cloud_api.request', side_effect=request), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'bad-key'), ('deepseek', 'ds-key')]), \
                 patch.object(llm, '_request_gemini', side_effect=ValueError('bad gemini key')):
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(reply, 'Answered by deepseek')
            self.assertEqual(seen, ['strata', 'deepseek'])
            self.assertEqual(llm.last_backend, 'deepseek-fallback')

    def test_dead_strata_without_saved_keys_raises_the_original_error(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            with patch('cloud_api.request', side_effect=requests.ConnectionError('strata down')), \
                 patch('credentials.saved_cloud_keys', return_value=[]):
                with self.assertRaises(requests.ConnectionError):
                    llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(llm.provider, 'strata')

    def test_cloud_fallback_never_reloads_a_local_model_even_on_quota_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            llm.fallback_enabled = True
            with patch('cloud_api.request', side_effect=CloudLimit('quota')), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key')]), \
                 patch.object(llm, '_request_gemini', side_effect=CloudLimit('quota')), \
                 patch('agent_local_ai.local_ai.request_model') as colibri, \
                 patch('llm.requests.post') as post:
                with self.assertRaises(CloudLimit):
                    llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            colibri.assert_not_called()
            post.assert_not_called()

    def test_custom_compatible_endpoint_failure_is_not_rerouted_to_cloud(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder, provider='compatible', model='local-model', key='proxy-key',
                             endpoint='http://127.0.0.1:1234/v1', vision=False)
            with patch('cloud_api.request', side_effect=requests.ConnectionError('proxy down')), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key')]), \
                 patch.object(llm, '_request_gemini') as gemini:
                with self.assertRaises(requests.ConnectionError):
                    llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            gemini.assert_not_called()

    def test_fallback_passes_the_saved_model_for_providers_without_a_default(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            seen = []

            def request(provider, model, key, messages, endpoint='', vision=False,
                        summarizing=False, planning=False, **options):
                seen.append((provider, model))
                if provider == 'strata':
                    raise requests.ConnectionError('strata down')
                return 'ok'

            with patch('cloud_api.request', side_effect=request), \
                 patch('credentials.saved_cloud_keys', return_value=[('openrouter', 'or-key')]), \
                 patch('llm._fallback_model', return_value='meta-llama/llama-3.1-8b-instruct'):
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(reply, 'ok')
            self.assertEqual(seen, [('strata', 'qwen4-35b-a3b-compact'),
                                    ('openrouter', 'meta-llama/llama-3.1-8b-instruct')])

    def test_fallback_model_reads_the_model_saved_in_settings(self):
        from llm import _fallback_model
        with patch('app.get_settings', return_value={'cloud_models': {'openrouter': 'x/y'}}):
            self.assertEqual(_fallback_model('openrouter'), 'x/y')
            self.assertEqual(_fallback_model('openai'), '')
        with patch('app.get_settings', return_value={}):
            self.assertEqual(_fallback_model('groq'), '')

    def test_chat_uses_the_fallback_end_to_end(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = _cloud_llm(folder)
            with patch('cloud_api.request', side_effect=requests.ConnectionError('strata down')), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key')]), \
                 patch.object(llm, '_request_gemini', return_value='Blue.') as gemini:
                reply = llm.chat('What colour do I like?')
            self.assertEqual(reply, 'Blue.')
            gemini.assert_called_once()
            self.assertEqual(llm.last_backend, 'gemini-fallback')
            self.assertEqual(llm.provider, 'strata')


if __name__ == '__main__':
    unittest.main()

"""Regression tests for the Strata/ComfyUI workflow audit fixes (P5, P6, P7, P10)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import app
import cloud_api
from agent_connections import Connections
from agent_runtime import AgentRuntime
from llm import LLM


class CloudErrorClassificationTests(unittest.TestCase):
    def _response(self, status, body=None):
        response = Mock()
        response.status_code = status
        response.ok = 200 <= status < 300
        response.json.return_value = body if body is not None else {'choices': [{'message': {'content': 'hi'}}]}
        return response

    def test_local_strata_gets_the_long_read_budget_and_cloud_keeps_45s(self):
        seen = []

        def post(url, **kwargs):
            seen.append(kwargs['timeout'])
            return self._response(200)

        with patch('cloud_api.requests.post', side_effect=post), patch('agent_usage.record_usage'):
            cloud_api.request('strata', 'qwen4', 'k', [{'role': 'user', 'content': 'hi'}],
                              'http://127.0.0.1:18500/v1', True)
            cloud_api.request('openai', 'gpt-4.1-mini', 'k', [{'role': 'user', 'content': 'hi'}])
            cloud_api.request('strata', 'qwen4', 'k', [{'role': 'user', 'content': 'hi'}],
                              'http://127.0.0.1:18500/v1', True, timeout_seconds=30)
        self.assertEqual(seen, [(5, 180.0), (5, 45.0), (5, 30.0)])

    def test_transport_failure_is_unreachable(self):
        with patch('cloud_api.requests.post', side_effect=requests.ConnectionError):
            with self.assertRaises(cloud_api.CloudUnreachable):
                cloud_api.request('openai', 'gpt-4.1-mini', 'k', [{'role': 'user', 'content': 'hi'}])

    def test_status_codes_map_to_fallback_errors_and_400_stays_plain(self):
        for status, kind in ((401, cloud_api.CloudAuthError), (403, cloud_api.CloudAuthError),
                             (402, cloud_api.CloudLimit), (429, cloud_api.CloudLimit),
                             (500, cloud_api.CloudServerError), (503, cloud_api.CloudServerError)):
            with patch('cloud_api.requests.post', return_value=self._response(status)), \
                 patch('cloud_diagnostics.provider_error', return_value='detail'):
                with self.assertRaises(kind):
                    cloud_api.request('openai', 'gpt-4.1-mini', 'k', [{'role': 'user', 'content': 'hi'}])
        with patch('cloud_api.requests.post', return_value=self._response(400)), \
             patch('cloud_diagnostics.provider_error', return_value='policy refusal'):
            with self.assertRaises(ValueError) as caught:
                cloud_api.request('openai', 'gpt-4.1-mini', 'k', [{'role': 'user', 'content': 'hi'}])
        self.assertNotIsInstance(caught.exception, cloud_api.FALLBACK_ERRORS)

    def test_unusable_body_is_a_server_error(self):
        with patch('cloud_api.requests.post', return_value=self._response(200, {'unexpected': True})), \
             patch('agent_usage.record_usage'):
            with self.assertRaises(cloud_api.CloudServerError):
                cloud_api.request('openai', 'gpt-4.1-mini', 'k', [{'role': 'user', 'content': 'hi'}])


class CloudFallbackScopeTests(unittest.TestCase):
    def test_plain_provider_refusal_is_not_replayed_on_another_key(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_cloud('strata', 'qwen4', 'local-key', 'http://127.0.0.1:18500/v1', True)
            with patch('cloud_api.request', side_effect=ValueError('content policy refusal')), \
                 patch('credentials.saved_cloud_keys') as keys, \
                 patch.object(llm, '_request_gemini') as gemini:
                with self.assertRaises(ValueError):
                    llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            gemini.assert_not_called()
            keys.assert_not_called()

    def test_a_revoked_key_falls_back_to_the_next_saved_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_cloud('strata', 'qwen4', 'local-key', 'http://127.0.0.1:18500/v1', True)

            def request(provider, model, key, messages, endpoint='', vision=False,
                        summarizing=False, planning=False, **options):
                if provider == 'strata':
                    raise cloud_api.CloudAuthError('key revoked')
                return 'Answered by ' + provider

            with patch('cloud_api.request', side_effect=request), \
                 patch('credentials.saved_cloud_keys', return_value=[('openai', 'sk-openai')]):
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
        self.assertEqual(reply, 'Answered by openai')
        self.assertEqual(llm.last_backend, 'openai-fallback')


class SettingsMemoryTests(unittest.TestCase):
    def test_save_settings_remembers_the_model_for_defaultless_providers(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'SETTINGS_FILE', Path(folder) / 'settings.json'):
            app.save_settings({'llm_provider': 'openrouter', 'cloud_model': 'meta-llama/llama-3.1-8b-instruct',
                               'cloud_endpoint': 'https://openrouter.ai/api/v1', 'cloud_vision': False})
            stored = app.get_settings()
        self.assertEqual(stored['cloud_models']['openrouter'], 'meta-llama/llama-3.1-8b-instruct')

    def test_public_settings_reports_live_strata_state(self):
        with patch('strata_bridge.connected', return_value=True), \
             patch.object(app, 'get_gemini_key', return_value=''), \
             patch('credentials.get_cloud_key', return_value=''):
            self.assertTrue(app.public_settings({'llm_provider': 'ollama'})['strata_connected'])
        with patch('strata_bridge.connected', return_value=False), \
             patch.object(app, 'get_gemini_key', return_value=''), \
             patch('credentials.get_cloud_key', return_value=''):
            self.assertFalse(app.public_settings({'llm_provider': 'ollama'})['strata_connected'])


class _Planner:
    def __init__(self, provider, cloud_model='', cloud_endpoint=''):
        self.provider = provider
        self.model = 'qwen3-vl:4b-instruct'
        self.base_url = 'http://127.0.0.1:11434'
        self.cloud_model = cloud_model
        self.cloud_endpoint = cloud_endpoint


class PlannerRefreshTests(unittest.TestCase):
    def test_refresh_planners_moves_stored_tasks_to_the_live_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = AgentRuntime(Connections(root / 'connections.json'), store_path=root / 'runs.json')
            run = runtime.new_run('Read notes', str(root))
            runtime.planners[run['id']] = _Planner('ollama')
            live = _Planner('strata', 'qwen4-35b-a3b-compact', 'http://127.0.0.1:18500/v1')
            runtime.refresh_planners(live)
            self.assertEqual(runtime.planners[run['id']].provider, 'strata')
            self.assertEqual(runtime.runs[run['id']]['planner_selection']['provider'], 'strata')
            self.assertEqual(runtime.runs[run['id']]['planner_selection']['model'], 'qwen4-35b-a3b-compact')

    def test_refresh_planners_leaves_matching_providers_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = AgentRuntime(Connections(root / 'connections.json'), store_path=root / 'runs.json')
            run = runtime.new_run('Read notes', str(root))
            same = _Planner('ollama')
            runtime.planners[run['id']] = same
            runtime.refresh_planners(_Planner('ollama'))
            self.assertIs(runtime.planners[run['id']], same)


if __name__ == '__main__':
    unittest.main()

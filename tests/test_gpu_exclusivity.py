"""ComfyUI and Strata are mutually exclusive GPU owners, and both fall back to saved cloud keys."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import comfy_tools as cf
import credentials
import strata_bridge
from agent_connections import Connections
from agent_runtime import AgentRuntime
from llm import LLM


def _ok_health():
    return type('R', (), {'json': lambda self: {'status': 'ok'}})()


def _connect(llm, info=None):
    info = info or {'endpoint': 'http://127.0.0.1:18500/v1', 'model': 'qwen4-35b-a3b-compact',
                    'key': 'local-key', 'source': ''}
    return patch.object(strata_bridge, 'discover', return_value=info), \
        patch.object(strata_bridge, '_candidates', return_value=[]), \
        patch.object(strata_bridge, '_current_llm', return_value=llm), \
        patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
        patch.object(strata_bridge.requests, 'get', return_value=_ok_health()), \
        patch.object(strata_bridge, '_save_flag'), \
        patch.object(strata_bridge, '_refresh_agent_planners'), \
        patch('comfy_tools.busy', return_value=False), \
        patch('comfy_tools.release_local_models', return_value=['ollama released demo']), \
        patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
        patch('comfy_tools.release', return_value={'ok': True, 'message': 'cache freed'}), \
        patch.object(credentials, 'set_cloud_key')


class StrataComfyExclusivityTests(unittest.TestCase):
    def setUp(self):
        self._saved = (strata_bridge._connected, strata_bridge._previous, strata_bridge._info)
        strata_bridge._connected = False
        strata_bridge._previous = None
        strata_bridge._info = {}

    def tearDown(self):
        strata_bridge._connected, strata_bridge._previous, strata_bridge._info = self._saved

    def test_connect_refuses_while_comfyui_is_rendering(self):
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=True), \
             patch('comfy_tools.release_local_models') as release, \
             patch.object(strata_bridge, 'discover') as discover:
            result = strata_bridge.connect()
        self.assertFalse(result['ok'])
        self.assertFalse(result['chat_handoff'])
        self.assertIn('ComfyUI', result['message'])
        release.assert_not_called()
        discover.assert_not_called()

    def test_connect_proceeds_once_comfyui_is_idle(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_provider('gemini', 'gemini-flash-latest', 'gemini-key')
            patches = _connect(llm)
            for item in patches:
                item.start()
                self.addCleanup(item.stop)
            result = strata_bridge.connect()
        self.assertTrue(result['ok'])
        self.assertTrue(result['chat_handoff'])
        self.assertEqual(llm.provider, 'strata')

    def test_connected_is_true_only_while_chat_runs_on_strata(self):
        llm = Mock(provider='strata')
        with patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_connected', True), \
             patch.object(strata_bridge, '_info', {'chat': True}):
            self.assertTrue(strata_bridge.connected())
            llm.provider = 'ollama'
            self.assertFalse(strata_bridge.connected())
        with patch.object(strata_bridge, '_current_llm', return_value=Mock(provider='strata')), \
             patch.object(strata_bridge, '_connected', False), \
             patch.object(strata_bridge, '_info', {'chat': True}):
            self.assertFalse(strata_bridge.connected())

    def test_comfy_queue_refuses_while_strata_is_connected(self):
        with patch.object(strata_bridge, 'connected', return_value=True), \
             patch.object(cf.requests, 'post') as post:
            with self.assertRaises(cf.ComfyError) as caught:
                cf.queue('http://127.0.0.1:8188', {'1': {'class_type': 'KSampler'}})
            post.assert_not_called()
        self.assertIn('Strata', str(caught.exception))

    def test_disconnect_restores_a_cloud_provider_model_and_key(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_cloud('openai', 'gpt-4.1-mini', 'sk-openai', 'https://api.openai.com/v1', True)
            llm.gemini_api_key = 'AIza-gemini-key'
            patches = _connect(llm)
            for item in patches:
                item.start()
                self.addCleanup(item.stop)
            self.assertTrue(strata_bridge.connect()['chat_handoff'])
            self.assertEqual(llm.provider, 'strata')
            strata_bridge.disconnect()
        self.assertEqual(llm.provider, 'openai')
        self.assertEqual(llm.cloud_model, 'gpt-4.1-mini')
        self.assertEqual(llm.cloud_api_key, 'sk-openai')

    def test_second_connect_keeps_the_original_restore_point(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_provider('gemini', 'gemini-flash-latest', 'gemini-key')
            patches = _connect(llm)
            for item in patches:
                item.start()
                self.addCleanup(item.stop)
            self.assertTrue(strata_bridge.connect()['chat_handoff'])
            self.assertTrue(strata_bridge.connect()['chat_handoff'])
            strata_bridge.disconnect()
        self.assertEqual(llm.provider, 'gemini')
        self.assertEqual(llm.gemini_model, 'gemini-flash-latest')

    def test_image_generate_uses_gemini_fallback_while_strata_is_connected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = AgentRuntime(Connections(root / 'connections.json'))
            run = runtime.new_run('Draw a fox', str(root))
            with patch.object(cf, 'status', return_value={'reachable': True}), \
                 patch.object(cf, 'checkpoints', return_value=['Illustrious-XL-v2.0.safetensors']), \
                 patch.object(strata_bridge, 'connected', return_value=True):
                action = runtime._prepare(run, 'image.generate', {'prompt': 'a fox'})
        self.assertEqual(action['bindings']['kind'], 'gemini')

    def test_comfy_start_is_refused_while_strata_is_connected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = AgentRuntime(Connections(root / 'connections.json'))
            run = runtime.new_run('Start ComfyUI', str(root))
            with patch.object(strata_bridge, 'connected', return_value=True):
                with self.assertRaises(ValueError) as caught:
                    runtime._prepare(run, 'comfy.start', {})
        self.assertIn('Strata', str(caught.exception))


class ComfyBusyFallbackTests(unittest.TestCase):
    def test_comfyui_busy_chat_answers_on_saved_cloud_keys_without_local(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_provider('ollama', api_key='gemini-key')
            llm.configure_local('llama3.2:3b', fallback=False)
            with patch('comfy_tools.busy', return_value=True), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key')]), \
                 patch.object(llm, '_request_gemini', return_value='Cloud answer.') as gemini, \
                 patch('llm.requests.post') as post:
                reply = llm._request_raw([{'role': 'user', 'content': 'What colour do I like?'}])
            self.assertEqual(reply, 'Cloud answer.')
            gemini.assert_called_once()
            self.assertEqual(llm.last_backend, 'gemini-fallback')
            post.assert_not_called()

    def test_comfyui_busy_agent_planning_also_answers_on_saved_cloud_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            llm.configure_provider('ollama', api_key='gemini-key')
            llm.configure_local('llama3.2:3b', fallback=False)
            with patch('comfy_tools.busy', return_value=True), \
                 patch('credentials.saved_cloud_keys', return_value=[('gemini', 'gemini-key')]), \
                 patch.object(llm, '_request_gemini', return_value='{"action":"finish"}') as gemini, \
                 patch('llm.requests.post') as post:
                reply = llm._request_raw([{'role': 'user', 'content': 'Plan the next step.'}], planning=True)
            self.assertEqual(reply, '{"action":"finish"}')
            gemini.assert_called_once()
            self.assertEqual(gemini.call_args.args[3], True)
            self.assertEqual(llm.last_backend, 'gemini-fallback')
            post.assert_not_called()


if __name__ == '__main__':
    unittest.main()

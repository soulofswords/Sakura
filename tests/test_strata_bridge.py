"""Strata bridge: status detection, GPU hand-off and the chat hand-off."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud_api
import credentials
import strata_bridge


class FakeLLM:
    provider = 'gemini'
    gemini_model = 'gemini-flash-latest'
    gemini_api_key = 'gemini-key'
    cloud_model = ''
    cloud_api_key = ''
    cloud_endpoint = ''
    cloud_vision = False

    def __init__(self):
        self.calls = []

    def configure_cloud(self, provider, model, key, endpoint, vision=None):
        self.calls.append(('cloud', provider, model, key, endpoint, vision))
        self.provider = provider
        self.cloud_model = model
        self.cloud_api_key = key
        self.cloud_endpoint = endpoint
        self.cloud_vision = vision

    def configure_provider(self, provider, model, key):
        self.calls.append(('provider', provider, model, key))
        self.provider = provider
        self.gemini_model = model
        self.gemini_api_key = key


INFO = {'endpoint': 'http://127.0.0.1:18500/v1', 'model': 'qwen4-35b-a3b-compact',
        'key': 'local-key', 'source': ''}


def healthy():
    return type('R', (), {'json': lambda self: {'status': 'ok'}})()


class StrataBridgeTests(unittest.TestCase):
    def test_status_reports_running_processes(self):
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop', 'strata-vision']):
            state = strata_bridge.status()
        self.assertTrue(state['running'])
        self.assertEqual(state['processes'], ['strata-desktop'])
        self.assertFalse(state['connected'])

    def test_status_when_strata_absent(self):
        with patch.object(strata_bridge, '_process_names', return_value=['chrome', 'python']):
            state = strata_bridge.status()
        self.assertFalse(state['running'])

    def test_connect_releases_local_models_before_reporting(self):
        llm = FakeLLM()
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag') as save, \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch.object(credentials, 'set_cloud_key'), \
             patch.object(strata_bridge.requests, 'get', return_value=healthy()), \
             patch('comfy_tools.release_local_models', return_value=['ollama released demo']), \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True, 'message': 'cache freed'}):
            result = strata_bridge.connect()
        self.assertTrue(result['ok'])
        self.assertTrue(result['strata_running'])
        self.assertTrue(result['chat_handoff'])
        self.assertIn('ollama released demo', result['released'])
        self.assertIn('comfy released its cache', ' '.join(result['released']))
        save.assert_called_once_with(True)

    def test_connect_survives_a_broken_comfy(self):
        llm = FakeLLM()
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag'), \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch.object(credentials, 'set_cloud_key'), \
             patch.object(strata_bridge.requests, 'get', return_value=healthy()), \
             patch('comfy_tools.release_local_models', return_value=['ollama is not running']), \
             patch('comfy_tools.base_url', side_effect=ValueError('ComfyUI is not installed.')):
            result = strata_bridge.connect()
        self.assertTrue(result['ok'])
        self.assertIn('skipped', ' '.join(result['released']))

    def test_connect_without_a_reachable_strata_leaves_local_models_alone(self):
        empty = {'endpoint': '', 'model': '', 'key': '', 'source': ''}
        with patch.object(strata_bridge, 'discover', return_value=empty), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_process_names', return_value=['chrome']), \
             patch('comfy_tools.busy', return_value=False), \
             patch('comfy_tools.release_local_models') as release, \
             patch.object(strata_bridge, '_save_flag') as save:
            result = strata_bridge.connect()
        self.assertTrue(result['ok'])
        self.assertFalse(result['strata_running'])
        self.assertFalse(result['chat_handoff'])
        self.assertEqual(result['released'], [])
        self.assertIn('left alone', result['message'])
        release.assert_not_called()
        save.assert_not_called()

    def test_connect_with_a_dead_health_check_leaves_local_models_alone(self):
        with patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge.requests, 'get', side_effect=OSError('refused')), \
             patch('comfy_tools.release_local_models') as release:
            result = strata_bridge.connect()
        self.assertFalse(result['chat_handoff'])
        self.assertTrue(result['strata_running'])
        self.assertEqual(result['released'], [])
        self.assertIn('left alone', result['message'])
        release.assert_not_called()

    def test_connect_tries_the_next_record_when_the_newest_one_is_stale(self):
        stale = dict(INFO, endpoint='http://127.0.0.1:18501/v1', source='new')
        live = dict(INFO, endpoint='http://127.0.0.1:18500/v1', source='old')

        def probe(url, timeout=None):
            if '18501' in url:
                raise OSError('stale port')
            return healthy()

        llm = FakeLLM()
        with patch.object(strata_bridge, 'discover', return_value=stale), \
             patch.object(strata_bridge, '_candidates', return_value=[stale, live]), \
             patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag'), \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch.object(credentials, 'set_cloud_key'), \
             patch.object(strata_bridge.requests, 'get', side_effect=probe), \
             patch('comfy_tools.release_local_models', return_value=[]), \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True}):
            result = strata_bridge.connect()
        self.assertTrue(result['chat_handoff'])
        self.assertEqual(result['endpoint'], 'http://127.0.0.1:18500/v1')

    def test_connect_survives_a_locked_credential_store(self):
        llm = FakeLLM()
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag'), \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch.object(strata_bridge.requests, 'get', return_value=healthy()), \
             patch('comfy_tools.release_local_models', return_value=[]), \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True}), \
             patch.object(credentials, 'set_cloud_key', side_effect=OSError('dpapi locked')):
            result = strata_bridge.connect()
        self.assertTrue(result['chat_handoff'])
        self.assertEqual(llm.provider, 'strata')
        self.assertEqual(strata_bridge._connected, True)

    def test_reconnect_after_strata_dies_restores_the_previous_provider(self):
        llm = FakeLLM()
        with patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag'), \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch.object(strata_bridge.requests, 'get', return_value=healthy()), \
             patch('comfy_tools.release_local_models', return_value=[]), \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True}), \
             patch.object(credentials, 'set_cloud_key'):
            strata_bridge.connect()
        self.assertEqual(llm.provider, 'strata')
        empty = {'endpoint': '', 'model': '', 'key': '', 'source': ''}
        with patch.object(strata_bridge, '_process_names', return_value=['chrome']), \
             patch('comfy_tools.busy', return_value=False), \
             patch.object(strata_bridge, 'discover', return_value=empty), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_save_flag') as save, \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch('comfy_tools.release_local_models') as release:
            result = strata_bridge.connect()
        self.assertFalse(result['chat_handoff'])
        self.assertEqual(llm.provider, 'gemini')
        self.assertIn('restored', result['message'])
        release.assert_not_called()
        save.assert_called_once_with(False)

    def test_disconnect_clears_the_flag(self):
        strata_bridge._previous = None
        strata_bridge.connect.__globals__['_connected'] = True
        with patch.object(strata_bridge, '_save_flag') as save, \
             patch.object(strata_bridge, '_refresh_agent_planners'):
            self.assertTrue(strata_bridge.disconnect()['connected'] is False)
        save.assert_called_once_with(False)

    def test_discover_reads_the_server_record(self):
        with tempfile.TemporaryDirectory() as folder:
            procs = Path(folder) / 'procs'
            procs.mkdir()
            ready = Path(folder) / 'ready.json'
            ready.write_text(json.dumps({'api_url': 'http://127.0.0.1:18500',
                                         'model_id': 'qwen4-35b-a3b-compact'}), encoding='utf-8')
            config = Path(folder) / 'instance.json'
            config.write_text(json.dumps({'api_key': 'local-key',
                                          'model_name': 'qwen4-35b-a3b-compact'}), encoding='utf-8')
            (procs / '1.json').write_text(json.dumps({'role': 'server', 'pid': 1, 'cmd': [
                'python.exe', '-m', 'serve.server', '--host', '127.0.0.1', '--port', '18500',
                '--ready-file', str(ready), '--config', str(config)]}), encoding='utf-8')
            with patch.object(strata_bridge, 'PROCS_DIR', procs):
                info = strata_bridge.discover()
        self.assertEqual(info['endpoint'], 'http://127.0.0.1:18500/v1')
        self.assertEqual(info['model'], 'qwen4-35b-a3b-compact')
        self.assertEqual(info['key'], 'local-key')

    def test_discover_prefers_the_newest_record_over_an_older_name(self):
        with tempfile.TemporaryDirectory() as folder:
            procs = Path(folder) / 'procs'
            procs.mkdir()
            for name, port, age in (('1.json', 18500, 60), ('2.json', 18600, 0)):
                ready = Path(folder) / f'ready-{port}.json'
                ready.write_text(json.dumps({'api_url': f'http://127.0.0.1:{port}',
                                             'model_id': f'model-{port}'}), encoding='utf-8')
                record = procs / name
                record.write_text(json.dumps({'role': 'server', 'pid': port, 'cmd': [
                    'python.exe', '--port', str(port), '--ready-file', str(ready)]}), encoding='utf-8')
                stamp = time.time() - age
                os.utime(record, (stamp, stamp))
            with patch.object(strata_bridge, 'PROCS_DIR', procs):
                info = strata_bridge.discover()
        self.assertEqual(info['endpoint'], 'http://127.0.0.1:18600/v1')
        self.assertEqual(info['model'], 'model-18600')

    def test_connect_routes_chat_onto_strata_and_disconnect_restores(self):
        llm = FakeLLM()
        with patch.object(strata_bridge, 'discover', return_value=INFO), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_current_llm', return_value=llm), \
             patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch.object(strata_bridge.requests, 'get', return_value=healthy()), \
             patch.object(strata_bridge, '_save_flag'), \
             patch.object(strata_bridge, '_refresh_agent_planners'), \
             patch('comfy_tools.busy', return_value=False), \
             patch('comfy_tools.release_local_models', return_value=['ollama released demo']), \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True, 'message': 'cache freed'}), \
             patch.object(credentials, 'set_cloud_key'):
            result = strata_bridge.connect()
            self.assertTrue(result['chat_handoff'])
            self.assertIn(('cloud', 'strata', 'qwen4-35b-a3b-compact', 'local-key',
                           'http://127.0.0.1:18500/v1', True), llm.calls)
            result2 = strata_bridge.disconnect()
            self.assertIn(('provider', 'gemini', 'gemini-flash-latest', 'gemini-key'), llm.calls)

    def test_connect_without_a_key_does_not_hijack_chat(self):
        info = {'endpoint': '', 'model': '', 'key': '', 'source': ''}
        with patch.object(strata_bridge, 'discover', return_value=info), \
             patch.object(strata_bridge, '_candidates', return_value=[]), \
             patch.object(strata_bridge, '_process_names', return_value=['strata-desktop']), \
             patch.object(strata_bridge.requests, 'get', side_effect=AssertionError('no probe')), \
             patch('comfy_tools.busy', return_value=False), \
             patch('comfy_tools.release_local_models') as release, \
             patch('comfy_tools.base_url', return_value='http://127.0.0.1:8188/'), \
             patch('comfy_tools.release', return_value={'ok': True, 'message': 'cache freed'}):
            result = strata_bridge.connect()
        self.assertFalse(result['chat_handoff'])
        self.assertTrue(result['strata_running'])
        self.assertEqual(result['released'], [])
        release.assert_not_called()

    def test_strata_provider_accepts_a_loopback_endpoint(self):
        base, model, vision = cloud_api.validate('strata', 'qwen4-35b-a3b-compact',
                                                 'http://127.0.0.1:18500/v1')
        self.assertEqual(base, 'http://127.0.0.1:18500/v1')
        self.assertEqual(model, 'qwen4-35b-a3b-compact')
        self.assertFalse(vision)


if __name__ == '__main__':
    unittest.main()

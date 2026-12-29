import os
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch
from local_client import TestClient
import app


class StartupModeTests(unittest.TestCase):
    def check_mode(self, mode, provider, tracking):
        config = app.get_settings()
        config.update(llm_provider=provider, vtuber_tracking_only=tracking,
                      selected_voice='sakura_ava', rvc_model='', ollama_model='qwen3-vl:4b-instruct',
                      ollama_models_folder='synthetic-model-folder')
        model = Mock()
        model.warmup.return_value = None
        model.configure_local.return_value = None
        with patch.dict(os.environ, {'SAKURA_DESKTOP':'1', 'SAKURA_START_MODE':mode,
                                    'SAKURA_START_API_PROVIDER':'gemini',
                                    'SAKURA_START_GEMINI_KEY':'synthetic-test-key' if mode=='gemini' else ''}), \
             patch.object(app, 'get_settings', return_value=config), \
             patch.object(app, 'save_settings', return_value=config) as save, \
             patch.object(app, 'get_gemini_key', return_value='synthetic-test-key'), \
             patch.object(app, 'set_gemini_key') as protect, \
             patch('llm.LLM', return_value=model), patch('tts.TextToSpeech'), \
             patch.object(app, 'sync_selected_rvc_service', new_callable=AsyncMock), \
             patch('rvc_manager.stop_rvc_service'), patch('youtube_chat.chat.stop'), \
             patch('ollama_runtime.server_for_folder') as start_server, patch('ollama_runtime.stop'):
            from local_api_security import DESKTOP_TOKEN
            with TestClient(app.app,client=('127.0.0.1',4000),headers={'x-sakura-desktop':DESKTOP_TOKEN}) as client:
                self.assertEqual(client.get('/api/tracking/mode').json()['tracking_only'], tracking)
                self.assertEqual(client.get('/api/tracking/mode').json()['startup_mode'], mode)
                if mode == 'local':
                    async def wait_for_setup():
                        await asyncio.wait_for(app.app.state.local_setup, 10)
                    client.portal.call(wait_for_setup)
                self.assertEqual(model.configure_local.call_count, 1 if mode=='local' else 0)
                if mode == 'local':
                    start_server.assert_called_once_with('synthetic-model-folder')
                else:
                    start_server.assert_not_called()
                model.warmup.assert_not_called()
                self.assertIsNone(app.app.state.llm_warmup,
                                  'Desktop startup waits for the first avatar frame')
                if tracking:
                    self.assertIsNone(app.app.state.llm_warmup)
                    self.assertEqual(client.post('/api/chat', json={'text':'hello'}).status_code, 409)
                self.assertEqual(save.call_args.args[0]['vtuber_tracking_only'], tracking)
                if mode=='local':
                    self.assertIs(save.call_args.args[0]['gemini_fallback_enabled'],False)
                if mode=='gemini':
                    protect.assert_called_once_with('synthetic-test-key')
                    model.configure_provider.assert_called_once_with('gemini', config['gemini_model'], 'synthetic-test-key')

    def test_local_starts_local_runtime(self):
        self.check_mode('local', 'ollama', False)

    def test_gemini_protects_key_and_does_not_start_local_runtime(self):
        self.check_mode('gemini', 'gemini', False)

    def test_vtuber_never_warms_local_model_and_blocks_ai(self):
        self.check_mode('vtuber', 'ollama', True)


class RendererReadyTests(unittest.IsolatedAsyncioTestCase):
    async def test_warmup_is_deferred_and_idempotent(self):
        # Exercise the actual setup barrier without sampling this PC's live VRAM.
        model = Mock(provider='ollama', game_resource_hold='')
        setup = asyncio.get_running_loop().create_future()
        with patch.object(app, 'llm', model), \
             patch.object(app.app.state, 'renderer_ready', False, create=True), \
             patch.object(app.app.state, 'tracking_only', False, create=True), \
             patch.object(app.app.state, 'llm_warmup', None, create=True), \
             patch.object(app.app.state, 'local_setup', setup, create=True):
            await app.renderer_ready()
            task = app.app.state.llm_warmup
            await app.renderer_ready()
            self.assertIs(task, app.app.state.llm_warmup)
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            model.warmup.assert_not_called()
            setup.set_result(None)
            await task
            model.warmup.assert_called_once_with()

    async def test_tracking_and_cloud_do_not_load_qwen(self):
        for provider, tracking in [('ollama', True), ('gemini', False)]:
            model = Mock(provider=provider)
            with patch.object(app, 'llm', model), \
                 patch.object(app.app.state, 'renderer_ready', False, create=True), \
                 patch.object(app.app.state, 'tracking_only', tracking, create=True), \
                 patch.object(app.app.state, 'llm_warmup', None, create=True):
                await app.renderer_ready()
                self.assertIsNone(app.app.state.llm_warmup)
                model.warmup.assert_not_called()


    async def test_parallel_warmup_requires_headroom_and_shares_renderer_task(self):
        from types import SimpleNamespace
        setup = asyncio.get_running_loop().create_future()
        setup.set_result(None)
        state = SimpleNamespace(local_setup=setup, llm_warmup=None, game_model_active=False,
                                tracking_only=False, ai_unloaded=False)
        model = Mock(provider='ollama', model='qwen3-vl:4b-instruct', context_length=4096, game_resource_hold='')
        gpu = dict(vram_total_bytes=12<<30, vram_used_bytes=6<<30)
        with patch.object(app, 'llm', model), patch.object(app.app, 'state', state), patch('hardware_metrics.sample_windows', return_value={'gpus':[gpu]}):
            await app.try_parallel_warmup(setup)
            self.assertIsNone(state.llm_warmup)
            gpu['vram_used_bytes'] = 1<<30
            state.game_model_active=True
            await app.try_parallel_warmup(setup)
            self.assertIsNone(state.llm_warmup)
            state.game_model_active=False
            await app.try_parallel_warmup(setup)
            await app.try_parallel_warmup(setup)
            await state.llm_warmup
            model.warmup.assert_called_once_with()

    async def test_missing_game_model_does_not_send_local_chat_to_cloud(self):
        from types import SimpleNamespace
        state = SimpleNamespace(tracking_only=False, game_ai_lock=asyncio.Lock())
        model = Mock(provider='ollama')
        model.configure_local.side_effect = ValueError('Missing local model')
        cfg = {'llm_provider':'ollama', 'ollama_model':'qwen3-vl:4b-instruct'}
        game = {'detected':True,'gpus':[dict(vram_total_bytes=12<<30, vram_used_bytes=1<<30, vram_percent=8)]}
        with patch.object(app,'llm',model), patch.object(app.app,'state',state), patch('game_startup.snapshot',return_value=game), patch.object(app,'game_mode_cloud_fallback',new_callable=AsyncMock) as cloud:
            plan = await app.prepare_game_local(cfg)
            self.assertTrue(plan['blocked'])
            self.assertIn('Missing local model', model.game_resource_hold)
            cloud.assert_not_awaited()

    async def test_only_implicit_missing_game_profile_can_use_main_vision_model(self):
        from types import SimpleNamespace
        from llm import MissingLocalModel
        for explicit, used, expected in [('',1,2),('',8.5,1),('qwen3-vl:2b-instruct',1,1)]:
            state = SimpleNamespace(tracking_only=False, game_ai_lock=asyncio.Lock())
            model = Mock(provider='ollama')
            model.configure_local.side_effect = [MissingLocalModel('missing'),None]
            cfg = {'llm_provider':'ollama', 'ollama_model':'qwen3-vl:4b-instruct','game_ollama_model':explicit}
            game = {'detected':True,'gpus':[dict(vram_total_bytes=12<<30, vram_used_bytes=used*2**30, vram_percent=used*100/12)]}
            with patch.object(app,'llm',model), patch.object(app.app,'state',state), patch('game_startup.snapshot',return_value=game), patch.object(app,'game_mode_cloud_fallback',new_callable=AsyncMock) as cloud:
                plan = await app.prepare_game_local(cfg)
                self.assertEqual(model.configure_local.call_count,expected)
                self.assertEqual(plan['blocked'],expected==1)
                if expected==2:
                    self.assertEqual(plan['model'],cfg['ollama_model'])
                    self.assertTrue(model.configure_local.call_args.kwargs['validate'])
                cloud.assert_not_awaited()

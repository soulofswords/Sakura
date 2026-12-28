import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, AsyncMock, patch
from local_client import TestClient
import app
from llm import LLM

# The evidence layer answers greetings locally, so these tests must ask
# something that actually reaches the patched provider call.
QUESTION = 'Describe the difference between a retry and a rollback.'

class ResponseTests(unittest.TestCase):
    def test_status_reports_provider_without_blocking_event_loop(self):
        with patch.object(app, 'llm') as llm:
            llm.is_available.return_value = True
            llm.provider = 'gemini'
            llm.gemini_model = 'test-model'
            response = TestClient(app.app).get('/api/status')
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['ok'])
            self.assertEqual(response.json()['model'], 'test-model')
    def test_provider_switch_does_not_wait_for_inflight_reply(self):
        with tempfile.TemporaryDirectory() as folder:
            llm = LLM(Path(folder) / 'memory.json')
            entered = threading.Event()
            release = threading.Event()
            def request(*args, **kwargs):
                entered.set()
                release.wait(3)
                return 'Hello'
            with patch.object(llm, '_request', side_effect=request):
                reply = threading.Thread(target=llm.chat, args=(QUESTION,))
                reply.start()
                self.assertTrue(entered.wait(1))
                switched = threading.Event()
                switch = threading.Thread(target=lambda: (llm.configure_provider('gemini', api_key='synthetic-key'), switched.set()))
                switch.start()
                try:
                    self.assertTrue(switched.wait(0.5), 'Settings must not wait for the reply network call')
                finally:
                    release.set()
                    reply.join(3)
                    switch.join(3)

    def test_deferred_reply_never_waits_for_speech(self):
        with patch.object(app,'llm') as llm, patch.object(app,'tts') as tts:
            llm.chat.return_value='Hello'
            tts.speak_to_file_async=AsyncMock(return_value='sample.mp3')
            r=TestClient(app.app).post('/api/chat',json={'text':'hello','defer_audio':True})
            self.assertEqual(r.json()['reply'],'Hello')
            self.assertIsNone(r.json()['audio'])
            tts.speak_to_file_async.assert_not_awaited()
            speech=TestClient(app.app).post('/api/tts/speak',json={'text':'Hello'})
            self.assertEqual(speech.json()['audio'],'/audio/sample.mp3')
            tts.speak_to_file_async.assert_awaited_once_with('Hello', emotion='casual_neutral')

    def test_clear_cannot_be_undone_by_background_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            llm=LLM(Path(folder)/'memory.json')
            llm.history=[{'role':'user' if i%2==0 else 'assistant','content':str(i)} for i in range(40)]
            llm.trusted_memory=[{'text':'Prefers short answers.','classification':'User-provided',
                                 'sources':[],'confidence':1.0,'observed_at':'','method':'stated'}]
            entered=threading.Event();release=threading.Event()
            real_save=llm._save_memory
            pending={'slow':True}
            def slow_save():
                # Hold the lock mid-write, so a clear arriving during the
                # background save has to queue instead of being overwritten.
                if pending['slow']:
                    pending['slow']=False
                    entered.set();release.wait(2)
                real_save()
            with patch.object(llm,'_save_memory',side_effect=slow_save):
                thread=threading.Thread(target=llm._refresh_summary);thread.start()
                self.assertTrue(entered.wait(1),'The background summary never started.')
                cleared=threading.Thread(target=llm.clear_history);cleared.start()
                release.set()
                thread.join(4);cleared.join(4)
            self.assertFalse(thread.is_alive())
            self.assertEqual(llm.summary,'')
            self.assertEqual(LLM(llm.memory_path).trusted_memory,[])

    def test_summary_work_runs_outside_reply_thread(self):
        with tempfile.TemporaryDirectory() as folder:
            llm=LLM(Path(folder)/'memory.json')
            llm.history=[{'role':'user' if i%2==0 else 'assistant','content':str(i)} for i in range(40)]
            entered=threading.Event();release=threading.Event()
            def refresh(): entered.set();release.wait(2)
            with patch.object(llm,'_request',return_value='Immediate reply'),patch.object(llm,'_refresh_summary',side_effect=refresh):
                self.assertEqual(llm.chat(QUESTION),'Immediate reply')
                self.assertTrue(entered.wait(1))
                release.set()

    def test_clear_memory_does_not_wait_for_inflight_reply_and_discards_it(self):
        with tempfile.TemporaryDirectory() as folder:
            llm=LLM(Path(folder)/'memory.json')
            entered=threading.Event();release=threading.Event()
            def request(*args,**kwargs):
                entered.set();release.wait(5)
                return 'Stale reply from before clear'
            with patch.object(llm,'_request',side_effect=request):
                reply=threading.Thread(target=llm.chat,args=(QUESTION,))
                reply.start()
                self.assertTrue(entered.wait(2))
                cleared=threading.Event()
                def clear():
                    llm.clear_history();cleared.set()
                threading.Thread(target=clear,daemon=True).start()
                # The model call is still blocked; clear must finish without waiting for it.
                self.assertTrue(cleared.wait(1),'Clear memory waited for the in-flight model reply')
                self.assertEqual(llm.history,[])
                self.assertEqual(llm.trusted_memory,[])
                release.set();reply.join(5)
            self.assertFalse(reply.is_alive())
            self.assertEqual(llm.history,[])
            self.assertEqual(LLM(llm.memory_path).history,[])
            self.assertEqual(LLM(llm.memory_path).trusted_memory,[])

    def test_late_local_reply_cannot_restore_cleared_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            llm=LLM(Path(folder)/'memory.json')
            from llm import bind_turn_epoch, release_turn_epoch
            token=bind_turn_epoch(llm)
            try:
                llm.clear_history()
                self.assertFalse(llm.remember_exchange('old question','late local reply'))
            finally:
                release_turn_epoch(token)
            self.assertEqual(llm.history,[])
            self.assertEqual(LLM(llm.memory_path).history,[])

if __name__=='__main__': unittest.main()

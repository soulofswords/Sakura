import unittest
from unittest.mock import patch, Mock
from response_evidence import web_context, web_retrieve, _routine_advice
from kokoro_speech import _AcceleratedVoice

class LocalSpeedTests(unittest.TestCase):
    def test_routine_suggestions_do_not_send_two_network_queries(self):
        question = 'What is a simple way to keep cables tidy? One short sentence.'
        creds = Mock()
        with patch('response_evidence.requests.get') as wiki, patch('response_evidence._lookup') as lookup:
            self.assertIsNone(web_retrieve(question))
            self.assertEqual(web_context(question, creds), '')
            wiki.assert_not_called()
            lookup.assert_not_called()
            creds.assert_not_called()

    def test_spoken_greetings_skip_web_but_keep_factual_followups(self):
        from response_evidence import conversational_request
        with patch('response_evidence._lookup') as lookup:
            for text in ('Good morning, sir. How are you?', 'Hey Sakura, how are you doing today?',
                         'Hello! How’s your day going?', 'How are you, Sakura?'):
                self.assertTrue(conversational_request(text))
                self.assertEqual(web_context(text), '')
            lookup.assert_not_called()
        self.assertFalse(conversational_request('Good morning. What is the current price of gold?'))

    def test_optional_lookups_are_bounded_but_explicit_search_is_preserved(self):
        with patch('response_evidence._lookup', return_value=None) as lookup:
            web_context("How can I make a cup of tea?")
            self.assertEqual(lookup.call_args.kwargs, {"budget": .25})
            web_context("How can I check current prices of tea online?")
            self.assertEqual(lookup.call_args.kwargs, {})

    def test_explicit_reference_still_eligible(self):
        self.assertFalse(_routine_advice('What are some easy ways to organize cables? Cite sources.'))
        self.assertFalse(_routine_advice('What is a simple way to compare current prices?'))

    def test_failed_worker_retries_same_phrase_on_cpu(self):
        engine = object.__new__(_AcceleratedVoice)
        engine.worker = proc = Mock()
        proc.stdout.read.return_value = b''
        engine.cpu = Mock()
        self.assertEqual(engine.create('Hi there', voice='af_heart'), engine.cpu.create.return_value)
        engine.cpu.create.assert_called_once_with('Hi there', voice='af_heart')
        proc.kill.assert_called_once()
        self.assertIsNone(engine.worker)

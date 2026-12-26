import unittest
from conversation_modes import FRIEND
from native_chat_prompt import compact_chat_messages
from llm import LLM

class FriendReplyTests(unittest.TestCase):
    def test_local_friend_template(self):
        text = 'Friend is ON; Teacher is OFF. ' + FRIEND + ' Profile and controls.'
        source = [{'role':'system','content':text},{'role':'user','content':text}]
        compact = compact_chat_messages(source)
        self.assertNotIn('One tag per sentence', compact[0]['content'])
        self.assertTrue(compact[0]['content'].endswith(' Profile and controls.'))
        self.assertEqual(compact[1],source[1])
        self.assertEqual(source[0]['content'],text)
        self.assertEqual(compact_chat_messages(compact),compact)

    def test_prompt_echo(self):
        bot = LLM(persist_memory=False)
        self.assertTrue(bot._unhelpful_reply('One tag per sentence, no strength numbers How can I help','What is 19 plus 23?'))
        self.assertFalse(bot._unhelpful_reply('The answer is 42.', 'What is 19 plus 23?'))

    def test_qwen3_speech_only(self):
        from unittest.mock import patch
        bot = LLM(persist_memory=False)
        bot.model='qwen3:4b'
        turns=[{'role':'user','content':'A short reply please'}]
        with patch('llm.requests.post') as post, patch('agent_usage.record_usage'):
            response=post.return_value
            response.status_code=200
            response.json.return_value={'message':{'content':'{"answer":"Good morning."}'}}
            self.assertEqual(bot._request(turns),'Good morning.')
            self.assertEqual(post.call_args.kwargs['json']['format']['required'],['answer'])
            response.json.return_value={'message':{'content':'Summary.'}}
            self.assertEqual(bot._request(turns,summarizing=True),'Summary.')
            self.assertNotIn('format',post.call_args.kwargs['json'])
            bot.model='qwen3-vl:4b-instruct'
            bot._request(turns)
            self.assertNotIn('format',post.call_args.kwargs['json'])

    def test_no_warmup_during_tracking(self):
        from unittest.mock import patch
        bot = LLM(persist_memory=False)
        with patch('llm.requests.post') as post, patch('ollama_runtime.ensure_default_server',return_value=True):
            bot.tracking_only=True
            bot.warmup()
            post.assert_not_called()
            bot.tracking_only=False
            bot.warmup()
            self.assertEqual(post.call_args.kwargs['json']['options']['num_predict'],1)

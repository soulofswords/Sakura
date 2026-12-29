import tempfile
import unittest
from desktop_transcript import DesktopTranscript


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.db = DesktopTranscript(self.folder)

    def test_restarts_and_pages(self):
        for i in range(63):
            self.db.append(str(i), '文\n' + ('x' * 4500) + str(i), 0)
        self.assertEqual(self.db.page()['messages'], [])
        restored = DesktopTranscript(self.folder)
        restored.append('new', 'live', 0)
        messages = []
        before = 0
        while True:
            page = restored.page(before)
            messages = page['messages'] + messages
            before = page['before']
            if not before: break
        self.assertEqual([m['text'] for m in messages[::2]], list(map(str, range(63))))
        self.assertEqual(messages[1]['text'], '文\n' + ('x' * 4500) + '0')
        self.assertEqual(DesktopTranscript(self.folder).page()['messages'][-1]['text'], 'live')

    def test_clear_rejects_late_replies(self):
        self.db.append('one', 'two', 0)
        self.db.clear()
        self.db.append('old', 'late', 0)
        self.assertEqual(DesktopTranscript(self.folder).page()['messages'], [])
        self.db.append('next', 'answer', self.db.epoch)
        self.assertEqual(len(DesktopTranscript(self.folder).page()['messages']), 2)

    def test_forget_both_sides_and_redact(self):
        self.db.append('apples', 'pears', 0)
        self.db.append('safe', 'Bearer sensitiveValue98765', 0)
        self.db.forget('pears', lambda s: set(s.split()))
        messages = DesktopTranscript(self.folder).page()['messages']
        self.assertEqual(len(messages), 2)
        self.assertNotIn('sensitiveValue98765', messages[1]['text'])


def test_live_journal_durable_and_clear(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    db = DesktopTranscript(tmp_path, live=True)
    try:
        db.page()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda i: db.append('question '+str(i),'answer',0),range(10)))
        assert len(DesktopTranscript(tmp_path).page()['messages']) == 20
        db.forget('question',lambda text:set(text.split()))
        assert not DesktopTranscript(tmp_path).page()['messages']
        db.append('again','speech',db.epoch)
        db.clear()
        db.append('stale','late',0)
        assert not DesktopTranscript(tmp_path).page()['messages']
        db.append('new','current',db.epoch)
    finally:
        db.close()
    assert DesktopTranscript(tmp_path).page()['messages'][-1]['text']=='current'

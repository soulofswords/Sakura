import unittest
from companion_performance import split_first_sentence as split

class FirstSentenceTests(unittest.TestCase):
    def test_single(self):
        self.assertEqual(split("Hello, Ringo!"), ("Hello, Ringo!", None))
    def test_multiple(self):
        self.assertEqual(split("Hello, Ringo! First. Second."), ("Hello, Ringo!", "First. Second."))
    def test_no_fake_break(self):
        self.assertEqual(split("Dr. Rao measured 3.2 seconds. Nice!"), ("Dr. Rao measured 3.2 seconds.", "Nice!"))
    def test_multilingual(self):
        self.assertEqual(split("こんにちは。次です。"), ("こんにちは。", "次です。"))
        self.assertEqual(split("नमस्ते। कैसे हो?"), ("नमस्ते।", "कैसे हो?"))
    def test_clause(self):
        original = 'Good afternoon, Sir — hope your day is going well.'
        self.assertEqual(split(original), ('Good afternoon, Sir', '— hope your day is going well.'))
        self.assertEqual(split('The count is 10,000 today and increasing.'), ('The count is 10,000 today and increasing.', None))

    def test_unspaced_dash(self):
        self.assertEqual(split('Clear the desktop—put everything in a drawer.'), ('Clear the desktop', '—put everything in a drawer.'))

    def test_tiny(self):
        self.assertEqual(split("Hi! Good day."), ("Hi! Good day.", None))
if __name__ == '__main__':
    unittest.main()

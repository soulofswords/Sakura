import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import response_evidence as evidence
import comfy_tools
from relationship_state import Relationship

class LatencyTests(unittest.TestCase):
    def test_no_online_math(self):
        with patch.object(evidence.requests,'get') as get, patch.object(evidence,'_lookup') as lookup:
            for text in ('What is 17 plus 8? Reply only with the number.', 'Calculate -5.3 * 2', '2+3'):
                self.assertTrue(evidence.local_arithmetic(text))
                self.assertIsNone(evidence.web_retrieve(text))
                self.assertEqual(evidence.web_context(text),'')
            get.assert_not_called()
            lookup.assert_not_called()
    def test_preserve_questions(self):
        for text in ('What is 5 plus 2 dollars in euros today?', 'Who is Ada Lovelace?', 'Explain 2+3'):
            self.assertFalse(evidence.local_arithmetic(text))
    def test_busy(self):
        with patch.object(comfy_tools,'_get') as get:
            get.return_value.json.return_value={'queue_running':[1]}
            self.assertTrue(comfy_tools.busy())
            self.assertLess(get.call_args.kwargs['timeout'][0],0.2)
            get.return_value.json.return_value={'queue_pending':[1]}
            self.assertTrue(comfy_tools.busy())
    def test_counter(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'counters.json'
            with patch('atomic_state.os.fsync') as sync:
                r=Relationship(path)
                r.configure(True)
                sync.assert_called()
                sync.reset_mock()
                self.assertEqual(r.observe('hello')['turns'],1)
                self.assertEqual(Relationship(path).observe('hey')['turns'],2)
                sync.assert_not_called()

if __name__ == '__main__':
    unittest.main()

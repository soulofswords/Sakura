import unittest
from game_detection import classify_game
from game_startup import decision

class GameProfileTests(unittest.TestCase):
    def test_launcher_and_its_helpers_do_not_downgrade_companion(self):
        folder = 'E:/Games/Punishing Gray Raven/3.2.0.2/'
        cfg = {'ollama_model': 'qwen3-vl:4b-instruct'}
        for name in ('KRWebViewRuntime/msedgewebview2.exe', 'KRInstallExternal.exe', 'launcher_main.exe'):
            self.assertFalse(classify_game(folder + name, fullscreen=True))
            self.assertEqual(decision(cfg, {'detected':classify_game(folder + name)})['model'], cfg['ollama_model'])
        self.assertTrue(classify_game(folder + 'PGR.exe'))
        self.assertTrue(decision(cfg, {'detected':True, 'gpus':[]})['blocked'])

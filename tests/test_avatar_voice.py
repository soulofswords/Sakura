"""Regression checks for avatar gender voice detection and manual voice selection."""
import asyncio
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _run_node(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("Node is required for front-end helper checks.")
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return json.loads(result.stdout)


class AvatarVoiceHelperTests(unittest.TestCase):
    def test_detects_breast_bones_only_for_vrm_and_pmx(self):
        detected = _run_node("""
import { detectAvatarVoiceGender } from './static/js/avatar-voice.js';
console.log(JSON.stringify({
  vrmFemale: detectAvatarVoiceGender(['J_Bip_C_Hips', 'J_Bip_C_Chest', 'J_Bip_C_Breast_L'], 'vrm'),
  vrmMale: detectAvatarVoiceGender(['J_Bip_C_Hips', 'J_Bip_C_Spine', 'J_Bip_C_Chest'], 'vrm'),
  pmxFemale: detectAvatarVoiceGender(['上半身', '左胸', '右胸'], 'pmx'),
  pmxMale: detectAvatarVoiceGender(['上半身', '胸', '首'], 'pmx'),
  pmxEnglishFemale: detectAvatarVoiceGender(['Bust_L'], 'pmx'),
  live2d: detectAvatarVoiceGender(['Breast_L'], 'live2d'),
}));
""")
        self.assertEqual(detected, {
            "vrmFemale": "female",
            "vrmMale": "male",
            "pmxFemale": "female",
            "pmxMale": "male",
            "pmxEnglishFemale": "female",
            "live2d": None,
        })

    def test_speech_request_carries_detected_gender_and_extra_fields(self):
        requests = _run_node("""
import { avatarVoiceRequest } from './static/js/avatar-voice.js';
console.log(JSON.stringify({
  female: avatarVoiceRequest('hello', 'female'),
  male: avatarVoiceRequest('hello', 'male'),
  unknown: avatarVoiceRequest('hello', null),
  flagged: avatarVoiceRequest('hello', 'female', { pronunciation_applied: true }),
}));
""")
        self.assertEqual(requests["female"], {"text": "hello", "avatar_gender": "female"})
        self.assertEqual(requests["male"], {"text": "hello", "avatar_gender": "male"})
        self.assertEqual(requests["unknown"], {"text": "hello"})
        self.assertEqual(requests["flagged"], {
            "text": "hello",
            "avatar_gender": "female",
            "pronunciation_applied": True,
        })

    def test_frontend_wires_detection_mode_selector_and_all_speech_calls(self):
        app = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
        viewer = (ROOT / "static" / "js" / "model-viewer.js").read_text(encoding="utf-8")
        index = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="avatar-voice-mode"', index)
        self.assertIn("avatar_voice_mode: avatarVoiceMode", app)
        self.assertIn("setAvatarVoiceMode('preset')", app)
        self.assertEqual(app.count("'/api/tts/speak'"), app.count("avatarVoiceRequest("))
        self.assertIn("from './avatar-voice.js", viewer)
        self.assertIn("avatarVoiceGender", viewer)
        self.assertIn("avatarVoiceGender", app)


class AvatarVoiceBackendTests(unittest.TestCase):
    def _speak(self, mode, preset, gender):
        import tts
        voice = tts.TextToSpeech()
        voice.set_voice_preset(preset)
        voice.avatar_voice_mode = mode
        seen = []

        async def fake_kokoro(self, text):
            seen.append((self.selected_preset_id, self.current_voice))
            return None

        with patch.object(tts, "polish_spoken_text", side_effect=lambda text: text), \
                patch.object(tts.TextToSpeech, "_generate_kokoro_async", fake_kokoro):
            asyncio.run(voice.speak_to_file_async("hello", avatar_gender=gender))
        return seen[-1]

    def test_automatic_mode_matches_avatar_gender(self):
        self.assertEqual(self._speak("automatic", "kokoro_am_michael", "female"),
                         ("kokoro_af_heart", "af_heart"))
        self.assertEqual(self._speak("automatic", "kokoro_af_heart", "male"),
                         ("kokoro_am_michael", "am_michael"))

    def test_selected_voice_mode_keeps_manual_choice(self):
        self.assertEqual(self._speak("preset", "kokoro_am_michael", "female"),
                         ("kokoro_am_michael", "am_michael"))
        self.assertEqual(self._speak("preset", "kokoro_af_heart", "male"),
                         ("kokoro_af_heart", "af_heart"))


if __name__ == "__main__":
    unittest.main()

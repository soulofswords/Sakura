import asyncio
import json
from unittest.mock import Mock, patch

import app


def test_models_require_complete_weights_and_legacy_preferences_use_real_tags(tmp_path, monkeypatch):
    manifest = tmp_path / 'manifests/registry.ollama.ai/library/example/small'
    manifest.parent.mkdir(parents=True)
    part = {'digest': 'sha256:' + 'a' * 64, 'size': 4}
    manifest.write_text(json.dumps({'config': part, 'layers': [part]}))
    cfg = {'ollama_models_folder': str(tmp_path), 'ollama_model': 'sakura-native:old'}
    settings = tmp_path / 'settings.json'
    settings.write_text(json.dumps(cfg))
    monkeypatch.setattr(app, 'SETTINGS_FILE', settings)
    assert app.selectable_models(cfg) == []
    blob = tmp_path / 'blobs' / part['digest'].replace(':', '-')
    blob.parent.mkdir()
    blob.write_bytes(b'abc')
    assert app.selectable_models(cfg) == []
    blob.write_bytes(b'abcd')
    assert [row['name'] for row in app.selectable_models(cfg)] == ['example:small']
    assert app.get_settings()['ollama_model'] == 'example:small'
    assert json.loads(settings.read_text()) == cfg


def test_only_ollama_tags_exposed():
    with patch('ollama_runtime.list_models', return_value=[{'name': 'a:b'}]):
        assert asyncio.run(app.local_models({'folder': 'folder'})) == {'models': [{'name': 'a:b'}]}


def test_cloud_provider_does_not_unload_local_models(monkeypatch):
    monkeypatch.setattr(app, 'llm', Mock(provider='gemini'))
    with patch('requests.get') as get, patch('requests.post') as post:
        app._unload_game_local_models()
        get.assert_not_called()
        post.assert_not_called()

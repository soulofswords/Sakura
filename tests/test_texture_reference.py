import json
import unittest
from pathlib import Path
from local_client import TestClient
from app import app

class TextureReferenceTests(unittest.TestCase):
    def test_missing_texture_requires_reference_comparison(self):
        client = TestClient(app)
        response = client.post('/api/models/texture-check', json={'paths': ['pmx/not-present/absent.png']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['missing'], ['pmx/not-present/absent.png'])
        self.assertIn('PMX Editor', response.json()['reference'])

    def test_invalid_input(self):
        client = TestClient(app)
        self.assertEqual(client.post('/api/models/texture-check', json={'paths': 'file.png'}).status_code, 400)

    def test_optional_sphere_map_does_not_require_editor(self):
        client = TestClient(app)
        path = 'pmx/not-present/shine.bmp'
        result = client.post('/api/models/texture-check', json={'paths': [path], 'optional_paths': [path]}).json()
        self.assertEqual(result['required_missing'], [])
        self.assertEqual(result['optional_missing'], [path])
        self.assertEqual(result['reference'], '')

    def test_optional_paths_must_be_checked(self):
        client = TestClient(app)
        self.assertEqual(client.post('/api/models/texture-check', json={'paths': [], 'optional_paths': ['other.png']}).status_code, 400)

    def test_package_root_can_remap_a_nested_texture(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch('app.MODELS_DIR', Path(folder)):
            root = Path(folder)
            (root / 'avatar.pmx').touch()
            (root / 'replacement.bmp').write_bytes(b'BM')
            (root / 'textures.json').write_text(json.dumps({
                'textures': {'tex/old.bmp': 'replacement.bmp'}}), encoding='utf-8')
            response = TestClient(app).post('/api/models/texture-check', json={'paths': ['tex/old.bmp']})
            self.assertEqual(response.json()['missing'], [])

    def test_texture_root_is_not_a_model_file(self):
        client = TestClient(app)
        result = client.post('/api/models/texture-check', json={'paths': ['pmx/..', '']})
        self.assertEqual(result.json()['missing'], ['pmx/..', ''])

    def test_haku_texture_references(self):
        import os
        import subprocess
        from unittest.mock import patch
        import app as backend

        root = backend.MODELS_DIR
        source = Path('audit-results/haku-2026-10-09/source.json')
        if os.getenv('SAKURA_HAKU_TEST_ROOT'):
            root = Path(os.environ['SAKURA_HAKU_TEST_ROOT']).resolve(strict=True)
            script = Path(__file__).with_name('haku_references.cjs')
            items = json.loads(subprocess.check_output(
                ['node', str(script), str(root)], cwd=script.parents[1]))
        elif source.exists():
            items = json.loads(source.read_text(encoding='utf-8'))
        else:
            self.skipTest('Set SAKURA_HAKU_TEST_ROOT or supply a Haku audit source')
        self.assertTrue(items)
        client = TestClient(app)
        with patch.object(backend, 'MODELS_DIR', root):
            for item in items:
                model = Path(item['file']).relative_to('models')
                with self.subTest(model=model.as_posix()):
                    self.assertTrue((root / model).is_file())
                    self.assertFalse(item.get('badVertices'))
                    self.assertFalse(item.get('badFaces'))
                    mapping = root / model.parent / 'textures.json'
                    overrides = {}
                    if mapping.is_file():
                        meta = json.loads(mapping.read_text(encoding='utf-8-sig'))
                        overrides = next((v for k,v in meta.get('materials', {}).items()
                                          if k.casefold() == model.name.casefold()), {})
                    paths = set()
                    for index, material in enumerate(item['materials']):
                        for slot, field in [('diffuse','texture'), ('sphere','sphere'), ('toon','toon')]:
                            if slot == 'sphere' and not material.get('sphereMode'):
                                continue
                            number = material.get(field, -1)
                            rel = overrides.get(str(index), {}).get(slot)
                            if rel is None and number >= 0:
                                rel = item['textures'][number]
                            if rel:
                                paths.add((model.parent / rel.replace('\\', '/')).as_posix())
                    if not paths:
                        continue
                    response = client.post('/api/models/texture-check', json={'paths': sorted(paths)})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['checked'], len(paths))
                    self.assertEqual(response.json()['missing'], [])

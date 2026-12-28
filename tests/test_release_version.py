import json
from pathlib import Path
import re
import runpy
import shutil

from fastapi.testclient import TestClient
import app
from product import DEFAULT_VERSION, VERSION

def test_installed_version_endpoint_is_local_and_consistent():
    client=TestClient(app.app,base_url='http://127.0.0.1:8766')
    response=client.get('/api/version')
    assert response.status_code==200
    assert response.json()['version'] == VERSION
    # A stale local product.json must not silently downgrade a checkout.
    def numeric(value):
        parts = tuple(map(int, value.split('.')))
        return parts + (0,) * (3 - len(parts))
    assert numeric(VERSION) >= numeric(DEFAULT_VERSION)
    assert re.fullmatch(r'\d+\.\d+(?:\.\d+)?', VERSION)
    assert client.get('/api/version',headers={'host':'attacker.example'}).status_code==403


def test_packaged_release_reads_the_installer_version(tmp_path):
    module = tmp_path / 'product.py'
    shutil.copyfile(Path(__file__).resolve().parents[1] / 'product.py', module)
    metadata = tmp_path / 'product.json'
    defaults = runpy.run_path(str(module))
    for edition, version in [('companion', '3.2.1'), ('vtuber', '3.2.2')]:
        metadata.write_text(json.dumps({'edition': edition, 'version': version}), encoding='utf-8')
        installed = runpy.run_path(str(module))
        assert installed['VERSION'] == version
        assert installed['EDITION'] == edition
    metadata.write_text('{"version":"invalid"}', encoding='utf-8')
    assert runpy.run_path(str(module))['VERSION'] == defaults['VERSION']

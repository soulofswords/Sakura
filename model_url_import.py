"""Import a reviewed public model package through the normal local validator."""
import time
from urllib.parse import urljoin, urlsplit

import requests

from agent_web import _pinned, _vetted
from model_import import MAX_BYTES, import_package


def import_url(root, url, approve):
    if not isinstance(url, str) or not url or len(url) > 2000:
        raise ValueError('Provide a model package URL up to 2000 characters.')
    _vetted(url)
    if not approve(url):
        raise ValueError('Model download was declined.')
    deadline = time.monotonic() + 120
    for _ in range(5):
        host = _vetted(url)
        with _pinned(host):
            response = requests.get(url, stream=True, timeout=(5, 15), allow_redirects=False,
                                    proxies={'http': '', 'https': '', 'all': ''})
        with response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get('Location', ''))
                continue
            response.raise_for_status()
            name = urlsplit(url).path.rsplit('/', 1)[-1]
            if not name.lower().endswith(('.zip', '.vrm')):
                raise ValueError('Use a complete ZIP model package or a VRM file.')
            body = bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                if len(body) > MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError('Model download exceeded its size or time limit.')
            return import_package(root, [(name, bytes(body))])
    raise ValueError('Too many model download redirects.')

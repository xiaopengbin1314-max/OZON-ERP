from __future__ import annotations

import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError

import pytest

from erp.modules.ai import model_catalog
from erp.shared import ai_config

DISCOVER = '/api/ai/models/catalog/discover'
IMPORT = '/api/ai/models/catalog/import'
KEY = 'example-test-key-catalog'


@pytest.fixture
def upstream(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get('Authorization'), self.headers.get('Accept')))
            if self.path == '/redirect/models':
                self.send_response(302)
                self.send_header('Location', '/unexpected/models')
                self.end_headers()
                return
            status = 200 if self.path == '/v1/models' else 404
            payload = json.dumps({'data': [
                {'id': 'vendor/vision', 'owned_by': 'Vendor'},
                {'id': 'chat-fast', 'owned_by': 'Team'},
                {'id': 'chat-fast'}, {'id': 'existing'},
                {'id': 'invalid\nmodel'}, {'id': KEY}, {'id': 'no-owner', 'owned_by': KEY},
                {}, 'invalid',
            ]}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', seen
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()


def test_discover_and_import_selected_model_ids(api_client, upstream, tmp_path, monkeypatch):
    base, seen = upstream
    config_file = tmp_path / 'catalog-ai-models.json'
    monkeypatch.setattr(ai_config, 'CONFIG_PATH', config_file)
    monkeypatch.setenv('GEEKOZON_SECRET_KEY', 'catalog-fixture-encryption-only-for-tests')
    ai_config.update_provider('existing-relay', {'base_url': base+'/v1/', 'model': 'existing', 'name':'My original name', 'api_key':'original-test-key', 'enabled': False})
    ai_config.set_active_provider('qwen', 'text')
    initial = config_file.read_bytes()
    response = api_client.post(DISCOVER, json={'base_url': base, 'api_key': KEY})
    assert response.status_code == 200
    assert KEY not in response.text
    assert response.json() == {'base_url': base+'/v1', 'import_limit': 500, 'models': [
        {'id': 'chat-fast', 'owned_by': 'Team', 'already_imported': False},
        {'id': 'existing', 'owned_by': '', 'already_imported': True},
        {'id': 'no-owner', 'owned_by': '', 'already_imported': False},
        {'id': 'vendor/vision', 'owned_by': 'Vendor', 'already_imported': False},
    ]}
    assert config_file.read_bytes() == initial
    assert seen == [(path, f'Bearer {KEY}', 'application/json') for path in ('/models', '/v1/models')]

    body = {'base_url': base+'/v1/models/', 'api_key': KEY, 'model_ids': ['vendor/vision', 'chat-fast', 'existing', 'chat-fast']}
    response = api_client.post(IMPORT, json=body)
    assert response.status_code == 200 and response.json() == {'added': 2, 'skipped': 1}
    assert len(seen) == 2  # The import is just a config save, never a model call.
    stored = json.loads(config_file.read_text(encoding='utf-8'))
    original = json.loads(initial)
    assert stored['active_provider'] == original['active_provider']
    assert stored['purposes'] == original['purposes']
    assert all(stored['providers'][k] == v for k, v in original['providers'].items())
    imported = [v for k, v in stored['providers'].items() if k not in original['providers']]
    assert {r['model'] for r in imported} == {'chat-fast', 'vendor/vision'}
    assert all(r['base_url'] == base+'/v1' and ai_config.decrypt_secret(r['api_key']) == KEY for r in imported)
    assert KEY not in config_file.read_text(encoding='utf-8')
    assert KEY not in api_client.get('/api/ai/models').text
    second_before = config_file.read_bytes()
    assert api_client.post(IMPORT, json=body).json() == {'added': 0, 'skipped': 3}
    assert config_file.read_bytes() == second_before
    again = api_client.post(DISCOVER, json={'base_url': base+'/v1/chat/completions/', 'api_key': KEY}).json()
    assert [m['id'] for m in again['models'] if m['already_imported']] == ['chat-fast', 'existing', 'vendor/vision']
    response = api_client.post(IMPORT, json=dict(body, base_url=base+'/other/v1', model_ids=['chat-fast']))
    assert response.json() == {'added': 1, 'skipped': 0}


def test_discover_never_follows_redirect(api_client, upstream):
    base, seen = upstream
    response = api_client.post(DISCOVER, json={'base_url': base+'/redirect', 'api_key': KEY})
    assert response.status_code == 502
    assert '302' in response.json()['detail']
    assert [path for path, _, _ in seen] == ['/redirect/models']
    assert KEY not in response.text


@pytest.mark.parametrize('base', ['', 'ftp://example.invalid/v1', 'https://user:secret@example.invalid/v1', 'https://example.invalid/v1?token=secret', 'http://127.0.0.1:99999/v1'])
def test_reject_invalid_base_before_request(api_client, monkeypatch, base):
    monkeypatch.setattr(model_catalog, '_fetch', lambda *a: pytest.fail('unexpected request'))
    response = api_client.post(DISCOVER, json={'base_url': base, 'api_key': KEY})
    assert response.status_code == 400
    assert KEY not in response.text


def test_upstream_errors_keep_credentials_out_of_responses(api_client, monkeypatch):
    body = {'base_url': 'https://relay.example/v1', 'api_key': KEY}
    def unauthorized(*args):
        raise HTTPError(body['base_url'], 401, KEY, {}, io.BytesIO(KEY.encode()))
    monkeypatch.setattr(model_catalog, '_fetch', unauthorized)
    response = api_client.post(DISCOVER, json=body)
    assert response.status_code == 502 and '401' in response.json()['detail'] and KEY not in response.text
    monkeypatch.setattr(model_catalog, '_fetch', lambda *a: b'{"unexpected":[]}')
    assert api_client.post(DISCOVER, json=body).status_code == 502
    monkeypatch.setattr(model_catalog, '_fetch', lambda *a: b'{"data":[]}')
    assert api_client.post(DISCOVER, json=body).json()['models'] == []


def test_invalid_selection_is_not_partially_saved(api_client, tmp_path, monkeypatch):
    config_file = tmp_path / 'catalog-empty.json'
    monkeypatch.setattr(ai_config, 'CONFIG_PATH', config_file)
    body = {'base_url': 'http://192.168.1.10:8000/v1', 'api_key': KEY}
    for ids in ([], ['ok', ''], ['ok', KEY], [f'model-{i}' for i in range(501)]):
        response = api_client.post(IMPORT, json=dict(body, model_ids=ids))
        assert response.status_code == 400
        assert KEY not in response.text
        assert not config_file.exists()
    monkeypatch.setattr(model_catalog, '_fetch', lambda *a: b'{"data":[{"id":"ok"}]}')
    assert api_client.post(DISCOVER, json=body).status_code == 200
    assert not config_file.exists()


@pytest.mark.parametrize('route', [DISCOVER, IMPORT])
def test_cross_origin_browser_cannot_use_catalog_routes(api_client, monkeypatch, route):
    monkeypatch.setattr(model_catalog, '_fetch', lambda *a: pytest.fail('unexpected request'))
    body = {'base_url': 'https://relay.example/v1', 'api_key': KEY, 'model_ids': ['chat-fast']}
    assert api_client.post(route, json=body, headers={'Origin':'https://elsewhere.example'}).status_code == 403
    assert api_client.post(route, json=body, headers={'Sec-Fetch-Site':'cross-site'}).status_code == 403

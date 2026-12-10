"""Model-management regressions: durable bindings, independent tags and failed reads."""
import json

import pytest

from erp.shared import ai_config

BASE = '/api/ai/models'
KEY = 'integration-model-credential-only'


@pytest.fixture
def model_file(tmp_path, monkeypatch):
    path = tmp_path / 'models.json'
    monkeypatch.setattr(ai_config, 'CONFIG_PATH', path)
    monkeypatch.setenv('GEEKOZON_SECRET_KEY', 'integration-test-only')
    for key in ['text-test', 'image-test', 'vision-test', 'another-model']:
        ai_config.update_provider(key, {'base_url': 'https://models.example/v1', 'model': key, 'api_key': KEY})
    ai_config.set_active_provider('text-test')
    return path


def test_purpose_write_returns_persisted_snapshot_and_uses_no_cache(api_client, model_file):
    assignments = {'text': 'text-test', 'image': 'image-test', 'vision': 'vision-test'}
    for purpose, provider in assignments.items():
        response = api_client.put(BASE + '/active', json={'purpose': purpose, 'provider': provider})
        assert response.status_code == 200
        assert KEY not in response.text
        assert response.headers['cache-control'] == 'no-store'
        current = response.json()['config']
        assert current['purposes'][purpose]['provider'] == provider
        assert current['purposes'][purpose]['configured'] is True
        assert current['providers'][provider]['capabilities'] == []
        assert ai_config.get_ai_config(purpose)['provider'] == provider
    unchanged = model_file.read_bytes()
    for _ in range(2):
        response = api_client.get(BASE)
        assert response.headers['cache-control'] == 'no-store'
        assert response.json() == current
    assert model_file.read_bytes() == unchanged
    assert current['purposes']['video']['provider'] == 'default'
    assert current['purposes']['video']['resolved_provider'] == 'text-test'
    assert api_client.get(BASE + '/purposes').json() == current['purposes']
    assert api_client.put(BASE + '/active', json={'purpose': 'vision', 'provider': 'default'}).status_code == 400
    for purpose, provider in [('text', 'default'), ('vision', 'off')]:
        r = api_client.put(BASE + '/active', json={'purpose': purpose, 'provider': provider})
        assert r.json()['config']['purposes'][purpose]['provider'] == provider
    assert ai_config.get_ai_config('text')['provider'] == 'text-test'
    assert ai_config.get_ai_config('vision')['provider'] == 'off'


def test_capability_tags_are_independent_and_persist_after_reassign(api_client, model_file):
    r = api_client.put(BASE + '/vision-test', json={'capabilities': ['text', 'vision', 'text']})
    assert r.json()['config']['providers']['vision-test']['capabilities'] == ['text', 'vision']
    assert r.json()['config']['purposes']['vision']['provider'] == 'off'
    for provider in ('vision-test', 'another-model'):
        assert api_client.put(BASE + '/active', json={'purpose': 'vision', 'provider': provider}).status_code == 200
    assert api_client.put(BASE + '/another-model', json={'enabled': False}).status_code == 200
    body = api_client.get(BASE).json()
    assert body['purposes']['vision']['provider'] == 'another-model'
    assert body['purposes']['vision']['configured'] is False
    assert body['providers']['vision-test']['capabilities'] == ['text', 'vision']
    r = api_client.put(BASE + '/vision-test', json={'name': 'Renamed'})
    assert r.json()['config']['providers']['vision-test']['capabilities'] == ['text', 'vision']
    before = model_file.read_bytes()
    assert api_client.put(BASE + '/vision-test', json={'capabilities': ['invented']}).status_code == 400
    assert model_file.read_bytes() == before
    assert json.loads(before)['providers']['vision-test']['api_key'] != KEY


def test_unreadable_model_config_neither_looks_empty_nor_gets_overwritten(api_client, model_file):
    model_file.write_bytes(b'{broken-existing-config')
    for r in (
        api_client.get(BASE),
        api_client.get(BASE + '/purposes'),
        api_client.put(BASE + '/active', json={'provider': 'deepseek', 'purpose': 'text'}),
        api_client.put(BASE + '/deepseek', json={'description': 'new'}),
        api_client.delete(BASE + '/image-test'),
        api_client.post(BASE + '/catalog/import', json={
            'base_url': 'https://models.example/v1', 'api_key': KEY, 'model_ids': ['new'],
        }),
    ):
        assert r.status_code == 503
        assert r.headers['cache-control'] == 'no-store'
        assert 'providers' not in r.json()
    assert model_file.read_bytes() == b'{broken-existing-config'


def test_models_list_shares_one_read_for_provider_and_purposes(api_client, model_file, monkeypatch):
    calls = []
    load = ai_config._load_config

    def counted(**kwargs):
        calls.append(kwargs)
        return load(**kwargs)

    monkeypatch.setattr(ai_config, '_load_config', counted)
    assert api_client.get(BASE).status_code == 200
    assert calls == [{'persist_repairs': False, 'strict': True}]
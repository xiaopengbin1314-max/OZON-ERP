"""收尾模块测试：认证、AI 配置、公告、SKU 缓存、工作台聚合。"""
from __future__ import annotations
import json
from erp.shared import ai_config


def test_auth_guest_and_login(api_client):
    guest = api_client.get('/api/user/info')
    assert guest.status_code == 200
    assert guest.json()['isLoggedIn'] is False
    logged = api_client.post('/api/auth/login', json={'username':'admin-test','password':'secret'})
    assert logged.status_code == 200
    token = logged.json()['token']
    assert logged.json()['user']['username'] == 'admin-test'
    current = api_client.get('/api/user/info', headers={'Authorization': f'Bearer {token}'})
    assert current.status_code == 200 and current.json()['isLoggedIn'] is True
    bad = api_client.post('/api/auth/login', json={'username':'admin-test','password':'wrong'})
    assert bad.status_code == 401


def test_ai_config_crud_and_disabled_generation(api_client, monkeypatch):
    """AI 配置 CRUD + Key 加密存储 + 失败转 4xx 的契约。

    注意：不能靠「调用真实 AI 失败」来断言错误分支——本机配好可用 provider 后
    （且中转站需要 UA，见 test_ai_api.py）generate 会真的成功，用例就随环境漂移。
    这里把 generate 打桩，只验证「配置/上游异常 → 接口返回 4xx 且透出原因」。
    """
    from erp.shared import ai_service

    original = ai_config.CONFIG_PATH.read_text(encoding='utf-8') if ai_config.CONFIG_PATH.exists() else None
    try:
        models = api_client.get('/api/ai/models')
        assert models.status_code == 200
        assert 'deepseek' in models.json()['providers']
        updated = api_client.put('/api/ai/models/custom', json={'name':'测试模型','base_url':'https://example.invalid/v1','model':'test-model','api_key':'secret-key','enabled':True})
        assert updated.status_code == 200
        saved = ai_config._load_config()['providers']['custom']
        assert saved['api_key'].startswith('enc$v1$')
        assert api_config_key('custom') == 'secret-key'
        active = api_client.put('/api/ai/models/active', json={'provider':'custom'})
        assert active.status_code == 200

        def no_key(*a, **k):
            raise RuntimeError('AI API Key 未配置')
        monkeypatch.setattr(ai_service, 'generate', no_key)
        missing_key = api_client.post('/api/ai/generate', json={'type':'title','content':'商品'})
        assert missing_key.status_code in (400, 502)

        def upstream_fail(*a, **k):
            raise RuntimeError('AI API HTTP 500: upstream error')
        monkeypatch.setattr(ai_service, 'generate', upstream_fail)
        failed = api_client.post('/api/ai/generate', json={'type':'title','content':'商品'})
        assert failed.status_code in (400, 502)
        assert 'upstream' in failed.json()['detail'] or 'AI' in failed.json()['detail']
    finally:
        if original is not None:
            ai_config.CONFIG_PATH.write_text(original, encoding='utf-8')
        ai_config._load_config()


def api_config_key(provider):
    return ai_config.get_ai_config()['api_key'] if ai_config._load_config().get('active_provider') == provider else ai_config._plain_key(ai_config._load_config()['providers'][provider]['api_key'])


def test_notice_and_sku_cache(api_client):
    notice = api_client.post('/api/notices', json={'title':'系统通知','content':'测试内容','level':'info'})
    assert notice.status_code == 200
    assert api_client.get('/api/notices').json()['total'] == 1
    sku = api_client.post('/api/ozon/sku_data', json={'sku':'SKU-1','title':'商品','data':{'sales':12}})
    assert sku.status_code == 200
    one = api_client.get('/api/ozon/sku_data/SKU-1').json()
    assert one['data']['sales'] == 12
    many = api_client.post('/api/ozon/sku_data/batch_get', json={'skus':['SKU-1','MISS']}).json()
    assert many['found'] == 1 and many['requested'] == 2
    listed = api_client.get('/api/ozon/sku_data').json()
    assert listed['total'] == 1
    assert api_client.delete('/api/ozon/sku_data/SKU-1').status_code == 200


def test_dashboard_stats(api_client):
    response = api_client.get('/api/dashboard/stats')
    assert response.status_code == 200
    data = response.json()
    assert len(data['metrics']) == 4
    assert {item['key'] for item in data['systemStatus']} >= {'backend','ai','database','collector'}

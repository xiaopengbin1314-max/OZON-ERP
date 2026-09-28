"""OpenAI-compatible AI text generation shared service."""
from __future__ import annotations
import json, urllib.error, urllib.request
from .ai_config import get_ai_config, ai_request_headers

LANGS={'ru':'俄语','en':'英语','de':'德语','zh':'中文'}
def prompts(content_type,text,platform='ozon',language='ru'):
    lang=LANGS.get(language,language)
    if content_type=='title': return (f'你是跨境电商标题专家，为 {platform} 生成不超过 200 字符的商品标题。请用{lang}输出，仅返回标题。',f'商品信息：\n{text}')
    if content_type=='keywords': return (f'你是跨境电商 SEO 专家，为 {platform} 提取 10-15 个搜索关键词。请用{lang}输出，逗号分隔。',f'商品信息：\n{text}')
    if content_type=='translate': return (f'你是专业电商翻译，请将文本翻译为{lang}，保留营销语气和格式，仅返回译文。',text)
    return (f'你是跨境电商文案专家，为 {platform} 撰写突出卖点、规格、场景和保障的商品描述。请用{lang}输出，仅返回描述。',f'商品信息：\n{text}')
def generate(content_type,text,params=None):
    params=params or {};cfg=get_ai_config()
    if not cfg.get('api_key'): raise RuntimeError('AI API Key 未配置')
    if not cfg.get('base_url') or not cfg.get('model'): raise RuntimeError('AI base_url 或 model 未配置')
    system,user=prompts(content_type,text,params.get('platform','ozon'),params.get('language','ru'))
    req=urllib.request.Request(cfg['base_url'].rstrip('/')+'/chat/completions',data=json.dumps({'model':cfg['model'],'messages':[{'role':'system','content':system},{'role':'user','content':user}],'max_tokens':2000,'temperature':0.7}).encode('utf-8'),headers=ai_request_headers(cfg['api_key']))
    try:
        with urllib.request.urlopen(req,timeout=30) as resp:
            data=json.loads(resp.read().decode('utf-8'))
        result=data.get('choices',[{}])[0].get('message',{}).get('content','').strip()
        if not result: raise RuntimeError('AI 未返回有效内容')
        return result
    except urllib.error.HTTPError as exc:
        body=exc.read().decode('utf-8',errors='replace')[:300]
        if exc.code == 403 and '1010' in body:
            raise RuntimeError(f'AI API HTTP 403: 被中转站/网关的安全策略拦截（Cloudflare error 1010）。该站点要求请求带浏览器标识，请确认后端版本已更新') from exc
        raise RuntimeError(f'AI API HTTP {exc.code}: {body or exc.reason}') from exc
    except urllib.error.URLError as exc: raise RuntimeError(f'AI API 连接失败: {exc.reason}') from exc

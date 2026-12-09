"""Optional OpenAI-compatible model explanations for verified screen results."""
from http.client import HTTPException
import json
import logging
import os
import re
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 131_072
DEEPSEEK_BASE_URL = 'https://api.deepseek.com'
DEEPSEEK_MODEL = 'deepseek-flash'
INSTRUCTIONS = (
    '你负责解释股票筛选的历史样本。候选和排名已经由程序计算，保持原有顺序。'
    '每只股票用一句简短中文说明如何一起理解给出的两个指标。'
    '仅使用给出的证据。禁止引入股价、基本面、新闻、未来预测、买卖建议或重复数字。'
    '只输出 JSON 对象，格式为 {"insights":{"股票代码":"一句解读"}}，保留代码前导零。'
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A configured endpoint must never forward its authorization header.
        return None


def model_settings():
    base = os.getenv('STOCKLENS_AI_BASE_URL', '').strip()
    model = os.getenv('STOCKLENS_AI_MODEL', '').strip()
    if base or model:
        if base and model:
            return base, model, os.getenv('STOCKLENS_AI_API_KEY', '').strip()
        return None
    key = os.getenv('DEEPSEEK_API_KEY', '').strip()
    if key:
        return DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, key
    return None


def model_configured():
    return model_settings() is not None


def model_endpoint(base_url):
    base = base_url.strip().rstrip('/')
    parts = urlsplit(base)
    local_http = parts.scheme == 'http' and parts.hostname in {'127.0.0.1', 'localhost', '::1'}
    if (not (parts.scheme == 'https' or local_http) or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment):
        raise ValueError('Invalid model endpoint')
    if parts.path.endswith('/chat/completions'):
        return base
    return base + '/chat/completions'


def read_insights(content, candidates):
    text = content.strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1)
    insights = json.loads(text)['insights']
    if not isinstance(insights, dict):
        raise ValueError('Invalid insights')
    requested = {candidate['symbol'] for candidate in candidates}
    return {
        symbol: note.strip()
        for symbol, note in insights.items()
        if symbol in requested and isinstance(note, str) and 0 < len(note.strip()) <= 180
        and not re.search(r'\d|[%％]', note)
    }


def explain_screen(strategy, candidates):
    if not candidates:
        return {'status': 'not_needed', 'insights': {}}
    settings = model_settings()
    if settings is None:
        return {'status': 'not_configured', 'insights': {}}

    try:
        base, model, key = settings
        endpoint = model_endpoint(base)
        deepseek = urlsplit(endpoint).hostname == 'api.deepseek.com'
        evidence = [{field: candidate[field] for field in ('symbol', 'name', 'metrics')}
                    for candidate in candidates]
        params = {
            'model': model,
            'messages': [
                {'role': 'system', 'content': INSTRUCTIONS},
                {'role': 'user', 'content': json.dumps(
                    {'strategy': strategy, 'candidates': evidence}, ensure_ascii=False
                )},
            ],
        }
        if deepseek:
            params.update(response_format={'type': 'json_object'},
                          thinking={'type': 'disabled'}, max_tokens=512)
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if key:
            headers['Authorization'] = 'Bearer ' + key
        request = Request(endpoint, data=json.dumps(params).encode('utf-8'), headers=headers)
        with build_opener(NoRedirect).open(request, timeout=10) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError('Oversized model response')
        content = json.loads(raw)['choices'][0]['message']['content']
        if not isinstance(content, str):
            raise ValueError('Invalid model content')
        insights = read_insights(content, candidates)
        if not insights:
            raise ValueError('Model returned no usable insights')
        result = {'status': 'generated', 'insights': insights}
        if deepseek:
            result['provider'] = 'DeepSeek'
        return result
    except HTTPError as exc:
        logger.warning('选股模型解读暂不可用 (HTTP %s)', exc.code)
        return {'status': 'unavailable', 'insights': {}}
    except (OSError, HTTPException, LookupError, ValueError, TypeError, RecursionError) as exc:
        logger.warning('选股模型解读暂不可用 (%s)', type(exc).__name__)
        return {'status': 'unavailable', 'insights': {}}

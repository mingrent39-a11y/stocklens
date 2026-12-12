"""Stocklens HTTP API and static frontend.

Run locally with::

    uvicorn app.main:app --reload --port 8766

The FastAPI instance is also the Vercel entrypoint (``app/main.py``).
"""
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os
import sqlite3
from threading import Lock
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import accounts
from .accounts import AccountError, COOKIE_NAME, SESSION_SECONDS
from .ai import explain_screen, model_configured
from .announcements import SourceUnavailable, normalize_query, search_announcements
from .catalog import default_code, public_catalog, stocks
from .config import PUBLIC_DIR, auth_enabled, cors_origins, flag
from .market import market
from .quotes import QuoteUnavailable, quote, resolve_code
from .screen import MARKETS, STRATEGIES, WINDOW, screen_quotes, strategy_catalog

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app):
    if auth_enabled():
        try:
            accounts.init_db()
        except Exception:
            logger.exception('初始化账户数据库失败')
    yield


app = FastAPI(
    lifespan=lifespan,
    title='Stocklens API',
    version='1.0.0',
    description='股票代码查询、日线走势与规则选股接口。前端位于同一域名的静态目录 `public/`。',
)

if cors_origins():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

_attempts = deque()
_attempt_lock = Lock()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


@app.exception_handler(ApiError)
async def api_error_handler(request, exc):
    return JSONResponse(status_code=exc.status, content={'error': exc.message})


@app.exception_handler(RequestValidationError)
async def validation_handler(request, exc):
    return JSONResponse(status_code=400, content={'error': '请求参数无效。'})


@app.exception_handler(AccountError)
async def account_error_handler(request, exc):
    return JSONResponse(status_code=exc.status, content={'error': str(exc)})


def verify_origin(request):
    origin = request.headers.get('origin')
    if not origin:
        return
    if urlsplit(origin).netloc != request.headers.get('host', ''):
        raise ApiError(403, '请求来源无效。')


async def read_json(request):
    try:
        return await request.json()
    except Exception as exc:
        raise ApiError(400, '请求体不是有效的 JSON。') from exc


def enforce_auth_rate():
    with _attempt_lock:
        now = time.monotonic()
        while _attempts and now - _attempts[0] >= 60:
            _attempts.popleft()
        if len(_attempts) >= 12:
            raise ApiError(429, '操作太频繁，请稍后再试。')
        _attempts.append(now)


def is_https(request):
    return request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https'


def current_user(request):
    if not auth_enabled():
        return None
    token = request.cookies.get(COOKIE_NAME)
    return accounts.session_user(token)


def require_user(request):
    user = current_user(request)
    if not user:
        raise ApiError(401, '请先登录。')
    return user


def set_session_cookie(response, request, token):
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite='lax',
        secure=is_https(request),
        path='/',
    )


def clear_session_cookie(response):
    response.delete_cookie(COOKIE_NAME, path='/')


def generate_screen(strategy, market):
    symbols = [
        code for code, stock in stocks().items()
        if stock.get('asset_type') == 'stock' and stock['kind'] == 'historical'
        and (market == 'all' or stock['market'] == market)
    ]
    quotes = []
    for symbol in symbols:
        try:
            quotes.append(quote(symbol))
        except QuoteUnavailable:
            continue
    result = screen_quotes(quotes, strategy)
    return {
        'strategy': strategy,
        'market': market,
        'window': WINDOW,
        'universe': len(symbols),
        **result,
        'ai': explain_screen(STRATEGIES[strategy]['name'], result['candidates']),
    }


def screen_selection(payload):
    if not isinstance(payload, dict):
        raise ApiError(400, '请提交筛选策略和市场。')
    strategy = payload.get('strategy')
    market = payload.get('market', 'all')
    if not isinstance(strategy, str) or strategy not in STRATEGIES:
        raise ApiError(400, '筛选策略无效。')
    if not isinstance(market, str) or market not in MARKETS:
        raise ApiError(400, '市场范围无效。')
    return strategy, market


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/api/health')
def api_health():
    return {'status': 'ok', 'auth_enabled': auth_enabled()}


@app.post('/echo')
async def echo(request: Request):
    body = await request.body()
    content_type = request.headers.get('content-type', 'application/octet-stream')
    return Response(content=body, headers={'Content-Type': content_type})


@app.get('/api/catalog')
def get_catalog():
    payload = public_catalog()
    payload['defaultCode'] = default_code()
    payload['auth_enabled'] = auth_enabled()
    payload['screening'] = {
        'markets': MARKETS,
        'strategies': strategy_catalog(),
        'model_configured': model_configured(),
    }
    return payload


@app.get('/api/stocks/{code}')
def get_stock(code: str):
    resolved = resolve_code(code)
    if resolved is None:
        raise ApiError(400, '请输入六位数字或 1–5 位字母的标的代码')
    if resolved.startswith('NOT_FOUND:'):
        raise ApiError(404, f'未收录股票 {resolved.split(":", 1)[1]}')
    try:
        return quote(resolved)
    except QuoteUnavailable as exc:
        raise ApiError(503, str(exc)) from exc


@app.get('/api/auth/me')
def auth_me(request: Request):
    return {'user': current_user(request), 'auth_enabled': auth_enabled()}


@app.get('/api/announcements')
def get_announcements(q: str):
    try:
        query = normalize_query(q)
    except ValueError as exc:
        raise ApiError(400, str(exc)) from exc
    try:
        return search_announcements(query)
    except SourceUnavailable as exc:
        raise ApiError(503, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        logger.exception('公告存储失败')
        raise ApiError(503, '公告暂时无法保存，请稍后再试。') from exc


@app.post('/api/auth/register')
async def register(request: Request):
    verify_origin(request)
    enforce_auth_rate()
    if not auth_enabled():
        raise ApiError(403, '公开演示模式已关闭账户功能。')
    payload = await read_json(request)
    user, token = accounts.start_session(payload, request.cookies.get(COOKIE_NAME), register=True)
    response = JSONResponse(status_code=201, content={'user': user})
    set_session_cookie(response, request, token)
    return response


@app.post('/api/auth/login')
async def login(request: Request):
    verify_origin(request)
    enforce_auth_rate()
    if not auth_enabled():
        raise ApiError(403, '公开演示模式已关闭账户功能。')
    payload = await read_json(request)
    user, token = accounts.start_session(payload, request.cookies.get(COOKIE_NAME), register=False)
    response = JSONResponse(status_code=200, content={'user': user})
    set_session_cookie(response, request, token)
    return response


@app.post('/api/auth/logout')
async def logout(request: Request):
    verify_origin(request)
    accounts.end_session(request.cookies.get(COOKIE_NAME))
    response = JSONResponse(status_code=200, content={'user': None})
    clear_session_cookie(response)
    return response


@app.get('/api/screen/latest')
def latest(request: Request):
    if not auth_enabled():
        return {'result': None, 'auth_enabled': False}
    user = require_user(request)
    return {'result': accounts.latest_screen(user['id']), 'auth_enabled': True}


@app.post('/api/screen')
async def screen(request: Request):
    verify_origin(request)
    payload = await read_json(request)
    strategy, market = screen_selection(payload)
    if auth_enabled():
        user = require_user(request)
        return accounts.saved_screen(
            user['id'], strategy, market, lambda: generate_screen(strategy, market)
        )
    result = generate_screen(strategy, market)
    result['saved_at'] = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    result['cached'] = False
    return result


@app.get('/api/market/{code}')
def chart_data(code: str, period: str = 'day'):
    try:
        return market(code, period)
    except ValueError:
        raise ApiError(400, '请输入沪深 A 股六位代码，周期支持 day 或 m1。')
    except LookupError:
        raise ApiError(404, '未取得有效行情，请核对股票代码或稍后重试。')
    except OSError:
        raise ApiError(502, '腾讯证券暂时无法连接，请稍后刷新。')


if PUBLIC_DIR.is_dir() and not flag('VERCEL'):
    app.mount('/', StaticFiles(directory=str(PUBLIC_DIR), html=True), name='static')

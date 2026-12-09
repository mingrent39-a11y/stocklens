"""Load daily closes for a listed symbol.

The deployed demo is read-only: it serves the checked snapshots bundled in
``app/data``.  Locally, ``STOCKLENS_ONLINE=1`` additionally refreshes those
snapshots from the configured upstream source when the network allows it.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import math
from pathlib import Path
import re
import tempfile
from threading import Lock
import time
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .catalog import HISTORY_LIMIT, stocks
from .config import DATA_DIR, flag, online_enabled
from .sources import fetch_closes

logger = logging.getLogger(__name__)

EAST_ASIA = timezone(timedelta(hours=8))
try:
    NEW_YORK = ZoneInfo('America/New_York')
except ZoneInfoNotFoundError:  # pragma: no cover - minimal containers
    NEW_YORK = timezone(timedelta(hours=-5))
MARKET_CLOSES = {'CN': (15, 0), 'HK': (16, 10), 'US': (16, 0)}
INDEX_ALIASES = {'^HSI': 'HSI', '^IXIC': 'IXIC'}
_refresh_locks = {code: Lock() for code in stocks()}
_recent = {}


class QuoteUnavailable(Exception):
    """A listed symbol has no usable history in the selected mode."""


def completed_through(market, now=None):
    zone = NEW_YORK if market == 'US' else EAST_ASIA
    local_now = now.astimezone(zone) if now is not None else datetime.now(zone)
    if (local_now.hour, local_now.minute) >= MARKET_CLOSES[market]:
        return local_now.date()
    return local_now.date() - timedelta(days=1)


def normalize_history(rows, cutoff):
    if not isinstance(rows, list):
        raise ValueError('日线必须是数组')
    by_date = {}
    for row in rows:
        day = date.fromisoformat(row['date'])
        if day.isoformat() != row['date']:
            raise ValueError('交易日期格式无效')
        if day > cutoff:
            continue
        close = row['close']
        if type(close) not in (int, float) or not math.isfinite(close) or close <= 0:
            raise ValueError('收盘价无效')
        by_date[day.isoformat()] = {'date': day.isoformat(), 'close': close}
    return [by_date[day] for day in sorted(by_date)[-HISTORY_LIMIT:]]


def history_digest(history):
    serialized = json.dumps(history, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return sha256(serialized.encode('utf-8')).hexdigest()


def _save_snapshot(path, snapshot):
    temp = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    name = Path(temp.name)
    try:
        with temp:
            json.dump(snapshot, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write('\n')
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def read_snapshot(code, cutoff):
    path = DATA_DIR / (code + '.json')
    try:
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        stock = stocks().get(code, {})
        source_url = stock.get('source', {}).get('url')
        if snapshot.get('symbol') != code:
            raise ValueError('快照的股票代码不匹配')
        if source_url and snapshot.get('source_url') != source_url:
            raise ValueError('快照的行情来源不匹配')
        history = normalize_history(snapshot['history'], cutoff)
        quality = 'unverified'
        if snapshot.get('data_quality') == 'source_checked' and snapshot.get('history_sha256') == history_digest(snapshot['history']):
            quality = 'source_checked'
        return history, quality
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        logger.warning('读取 %s 快照失败: %s', code, exc)
        return [], 'unverified'


def refresh_history(code, cutoff):
    """Fetch fresh closes, then fall back to the bundled snapshot."""
    cached, _ = read_snapshot(code, cutoff)
    stock = stocks()[code]
    try:
        fresh = normalize_history(fetch_closes(stock['source'], cutoff), cutoff)
    except Exception as exc:  # network and parsing failures are expected offline
        logger.warning('股票 %s 行情来源请求失败: %s', code, exc)
        if cached:
            return cached, 'cached', 'source_checked', 'source_unavailable'
        raise QuoteUnavailable(f'暂时无法取得 {code} 的历史收盘数据')

    merged = normalize_history(cached + fresh, cutoff)
    if not flag('VERCEL'):
        try:
            _save_snapshot(DATA_DIR / (code + '.json'), {
                'symbol': code,
                'source_url': stock['source']['url'],
                'data_quality': 'source_checked',
                'history_sha256': history_digest(merged),
                'history': merged,
            })
        except OSError as exc:
            logger.warning('股票 %s 行情快照保存失败: %s', code, exc)
    return merged, 'source', 'source_checked', None


def load_history(code, stock):
    cutoff = completed_through(stock['market'])
    if not online_enabled():
        history, quality = read_snapshot(code, cutoff)
        if history:
            return history, 'local', quality, None
        raise QuoteUnavailable(f'暂时无法取得 {code} 的本地历史收盘数据')

    with _refresh_locks[code]:
        hit = _recent.get(code)
        if hit and hit[0] > time.monotonic() and hit[1] == cutoff:
            return hit[2]
        result = refresh_history(code, cutoff)
        ttl = 300 if result[1] == 'source' else 30
        _recent[code] = (time.monotonic() + ttl, cutoff, result)
        return result


STOCK_CODE = re.compile(r'(?:[0-9]{6}|[A-Za-z]{1,5})')


def resolve_code(raw_code):
    code = INDEX_ALIASES.get(unquote(raw_code).upper(), unquote(raw_code))
    if not STOCK_CODE.fullmatch(code):
        return None
    code = code.upper()
    return code if code in stocks() else 'NOT_FOUND:' + code


def quote(code):
    stock = stocks()[code]
    if stock['kind'] == 'demo':
        return dict(stock, symbol=code, close=stock['closes'][-1], trade_date=None,
                    closes=stock['closes'], status='demo', data_quality='simulated')
    history, status, quality, fallback_reason = load_history(code, stock)
    payload = dict(
        stock,
        symbol=code,
        close=history[-1]['close'],
        trade_date=history[-1]['date'],
        closes=[row['close'] for row in history],
        history=history,
        status=status,
        data_quality=quality,
    )
    if fallback_reason:
        payload['fallback_reason'] = fallback_reason
    return payload

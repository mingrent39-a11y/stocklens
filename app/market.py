"""Tencent Securities OHLCV bars and trailing indicators."""
from collections import OrderedDict
from datetime import datetime
import json
import math
import re
from statistics import pstdev
from threading import Lock
from time import monotonic
from urllib.request import Request, urlopen

_cache = OrderedDict()
_lock = Lock()


def indicators(rows):
    closes, volumes = [], []
    ema12 = ema26 = rows[0]['close']
    dea = 0.0
    for bar in rows:
        price = bar['close']
        closes.append(price)
        for period in (5, 10, 20):
            if len(closes) >= period:
                bar[f'ma{period}'] = round(sum(closes[-period:]) / period, 4)
        if len(closes) >= 20:
            window = closes[-20:]
            mid, width = sum(window) / 20, 2 * pstdev(window)
            bar.update(upper=round(mid + width, 4), lower=round(mid - width, 4))
        ema12 += (price - ema12) * 2 / 13
        ema26 += (price - ema26) * 2 / 27
        dif = ema12 - ema26
        dea += (dif - dea) * 2 / 10
        bar.update(dif=round(dif, 4), dea=round(dea, 4), macd=round(2 * (dif - dea), 4))
        prior = sum(volumes[-5:]) / 5
        bar['spike'] = len(volumes) >= 5 and prior > 0 and bar['volume'] >= 2 * prior
        volumes.append(bar['volume'])


def parse(data, symbol, period):
    quotes = data[symbol]
    meta = quotes['qt'][symbol]
    if meta[2] != symbol[2:] or not meta[1]:
        raise ValueError('Unexpected symbol')
    minute = period == 'm1'
    rows = []
    for raw in quotes[period]:
        stamp = datetime.strptime(raw[0], '%Y%m%d%H%M' if minute else '%Y-%m-%d')
        label = stamp.strftime('%Y-%m-%d %H:%M' if minute else '%Y-%m-%d')
        o, c, h, low, vol = map(float, raw[1:6])
        if not (0 < low <= min(o, c) <= max(o, c) <= h < math.inf and 0 <= vol < math.inf):
            raise ValueError('Invalid bar')
        if rows and label <= rows[-1]['time']:
            raise ValueError('Unordered bars')
        rows.append(dict(time=label, open=o, close=c, high=h, low=low, volume=vol))
    if minute:
        rows = [r for r in rows if r['time'][:10] == rows[-1]['time'][:10]]
    if not rows:
        raise LookupError
    indicators(rows)
    return dict(code=meta[2], name=meta[1], period=period, bars=rows, source='腾讯证券')


def market(code, period):
    if not re.fullmatch(r'(?:60[0135]|68[89]|00[0123]|30[01])[0-9]{3}', code) or period not in ('day', 'm1'):
        raise ValueError
    symbol = ('sh' if code.startswith('6') else 'sz') + code
    key = (symbol, period)
    with _lock:
        cached = _cache.get(key)
        if cached and monotonic() - cached[0] < 30:
            return cached[1]
    url = (f'https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={symbol},m1,,240'
           if period == 'm1' else
           f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,240,')
    try:
        with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=8) as response:
            data = json.load(response)['data']
        result = parse(data, symbol, period)
    except (LookupError, TypeError, ValueError, OverflowError) as exc:
        raise LookupError from exc
    with _lock:
        _cache[key] = (monotonic(), result)
        _cache.move_to_end(key)
        if len(_cache) > 128:
            _cache.popitem(last=False)
    return result

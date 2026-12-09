"""Rank a small universe of stocks using source-checked daily closes."""
from statistics import pstdev

WINDOW = 20
RESULT_LIMIT = 3
MARKETS = {'all': '全部市场', 'CN': 'A 股', 'US': '美股'}
METRIC_LABELS = {
    'return_pct': '区间涨跌',
    'volatility_pct': '日涨跌波动率',
    'drawdown_pct': '区间最大回撤',
}
STRATEGIES = {
    'momentum': {
        'name': '趋势强度',
        'description': '找出样本区间上涨的股票',
        'rule': '用最近 20 条收盘价，保留区间涨跌大于零的股票，按涨幅从高到低取前三。',
        'score': 'return_pct',
        'secondary': 'drawdown_pct',
        'risk': '短期上涨可能反转。最大回撤反映这段区间里曾出现的峰值到低点跌幅。',
    },
    'low_volatility': {
        'name': '低波动',
        'description': '比较最近的日涨跌幅有多分散',
        'rule': '用最近 20 条收盘价计算 19 个日涨跌幅，按这些涨跌幅的总体标准差从低到高取前三。',
        'score': 'volatility_pct',
        'secondary': 'return_pct',
        'risk': '区间波动率低的股票仍可能缓慢下跌，可以结合区间涨跌一起看。',
    },
    'small_drawdown': {
        'name': '小回撤',
        'description': '比较从区间峰值下跌的幅度',
        'rule': '用最近 20 条收盘价计算从此前峰值到随后低点的最大跌幅，按回撤从小到大取前三。',
        'score': 'drawdown_pct',
        'secondary': 'return_pct',
        'risk': '最大回撤取决于观察起点和样本长度。换一个区间，排序可能改变。',
    },
}


def strategy_catalog():
    return {
        key: {field: strategy[field] for field in ('name', 'description', 'rule')}
        for key, strategy in STRATEGIES.items()
    }


def price_metrics(history):
    closes = [row['close'] for row in history]
    changes = [100 * (current / previous - 1) for previous, current in zip(closes, closes[1:])]
    peak = closes[0]
    drawdown = 0.0
    for close in closes:
        peak = max(peak, close)
        drawdown = max(drawdown, 100 * (1 - close / peak))
    return {
        'return_pct': 100 * (closes[-1] / closes[0] - 1),
        'volatility_pct': pstdev(changes),
        'drawdown_pct': drawdown,
    }


def screen_quotes(quotes, strategy_key):
    strategy = STRATEGIES[strategy_key]
    primary = strategy['score']
    ranked = []
    evaluated = 0
    for quote in quotes:
        if quote.get('asset_type') != 'stock' or quote.get('data_quality') != 'source_checked':
            continue
        history = quote['history'][-WINDOW:]
        if len(history) < WINDOW:
            continue
        evaluated += 1
        metrics = price_metrics(history)
        if strategy_key == 'momentum' and metrics[primary] <= 0:
            continue
        ranked.append((quote, history, metrics))

    direction = -1 if strategy_key == 'momentum' else 1
    ranked.sort(key=lambda item: (direction * item[2][primary], item[0]['symbol']))
    candidates = []
    for rank, (quote, history, metrics) in enumerate(ranked[:RESULT_LIMIT], start=1):
        metric_fields = (primary, strategy['secondary'])
        primary_value = metrics[primary]
        result = f'{METRIC_LABELS[primary]}为 {primary_value:.2f}%，在 {len(ranked)} 只符合条件的股票中排第 {rank}。'
        candidates.append({
            'symbol': quote['symbol'],
            'name': quote['name'],
            'market': quote['market'],
            'from_date': history[0]['date'],
            'trade_date': history[-1]['date'],
            'source': {field: quote['source'][field] for field in ('name', 'url')},
            'quote_status': quote['status'],
            'metrics': [
                {'key': key, 'label': METRIC_LABELS[key], 'value_pct': round(metrics[key], 4)}
                for key in metric_fields
            ],
            'reason': result,
            'risk': strategy['risk'],
        })
    return {'evaluated': evaluated, 'matched': len(ranked), 'candidates': candidates}

"""Access to the bundled stock catalog and quote snapshots."""
import json
from functools import lru_cache

from .config import DATA_DIR

HISTORY_LIMIT = 20


@lru_cache(maxsize=1)
def catalog():
    return json.loads((DATA_DIR / 'catalog.json').read_text(encoding='utf-8'))


def stocks():
    return catalog()['stocks']


def default_code():
    return catalog().get('defaultCode', next(iter(stocks())))


def public_catalog():
    """The catalog without the simulated close arrays."""
    data = catalog()
    return {
        **{key: value for key, value in data.items() if key != 'stocks'},
        'stocks': {
            code: {key: value for key, value in stock.items() if key != 'closes'}
            for code, stock in data['stocks'].items()
        },
    }

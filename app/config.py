"""Runtime configuration for Stocklens.

Everything is read from the environment at call time so the same code can run
locally, in Docker and on a serverless platform without branches.
"""
import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parent
DATA_DIR = PACKAGE_DIR / 'data'
PUBLIC_DIR = ROOT / 'public'

TRUTHY = {'1', 'true', 'yes', 'on'}


def flag(name, default=False):
    raw = os.getenv(name)
    if raw is None or raw.strip() == '':
        return default
    return raw.strip().lower() in TRUTHY


def auth_enabled():
    """Accounts are on locally, off on the public demo deployment.

    Set ``STOCKLENS_AUTH=on`` to force them on, ``off`` to force them off.
    Vercel sets ``VERCEL=1`` automatically, so the demo never depends on a
    writable database.
    """
    raw = os.getenv('STOCKLENS_AUTH')
    if raw is not None and raw.strip() != '':
        return flag('STOCKLENS_AUTH', True)
    return not flag('VERCEL')


def db_path():
    explicit = os.getenv('STOCKLENS_DB')
    if explicit:
        return Path(explicit).expanduser()
    if flag('VERCEL'):
        return Path('/tmp/stocklens.db')
    return ROOT / 'stocklens.db'


def online_enabled():
    """Refresh quotes from the upstream sources instead of bundled snapshots."""
    return flag('STOCKLENS_ONLINE')


def cors_origins():
    raw = os.getenv('STOCKLENS_CORS_ORIGINS', '')
    return [origin.strip() for origin in raw.split(',') if origin.strip()]


def model_configured():
    return bool(os.getenv('DEEPSEEK_API_KEY') or os.getenv('STOCKLENS_AI_BASE_URL'))

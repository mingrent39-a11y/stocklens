"""End-to-end API tests for the Stocklens backend."""
import json
import sqlite3
from urllib.error import URLError
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('STOCKLENS_AUTH', 'off')
    monkeypatch.setenv('STOCKLENS_DB', str(tmp_path / 'demo.db'))
    monkeypatch.delenv('VERCEL', raising=False)
    monkeypatch.delenv('STOCKLENS_ONLINE', raising=False)
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    monkeypatch.setenv('STOCKLENS_AUTH', 'on')
    monkeypatch.setenv('STOCKLENS_DB', str(tmp_path / 'auth.db'))
    monkeypatch.delenv('VERCEL', raising=False)
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def test_health(client):
    response = client.get('/health')
    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}


def test_catalog_lists_symbols(client):
    payload = client.get('/api/catalog').json()
    assert payload['defaultCode'] == '600519'
    assert '600519' in payload['stocks']
    assert payload['auth_enabled'] is False
    assert set(payload['screening']['strategies']) == {'momentum', 'low_volatility', 'small_drawdown'}


def test_quote_returns_twenty_closes(client):
    payload = client.get('/api/stocks/600519').json()
    assert payload['symbol'] == '600519'
    assert payload['name'] == '贵州茅台'
    assert len(payload['closes']) == 20
    assert len(payload['history']) == 20
    assert payload['close'] == payload['closes'][-1]
    assert payload['data_quality'] == 'source_checked'


def test_index_alias(client):
    payload = client.get('/api/stocks/%5EHSI').json()
    assert payload['symbol'] == 'HSI'


def test_invalid_and_unknown_codes(client):
    assert client.get('/api/stocks/abc$').status_code == 400
    assert client.get('/api/stocks/ZZZZ').status_code == 404


def test_announcement_collection_deduplicates_and_persists(client, monkeypatch, tmp_path):
    from app import announcements
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 45), 'Board   resolution')
        pdf = doc.tobytes()

    record = {
        'secCode': '600519', 'secName': '贵州茅台',
        'announcementTitle': '贵州茅台：<em>董事会</em>&nbsp;决议公告',
        'adjunctUrl': 'finalpage/2026-11-28/123.PDF',
    }
    duplicate = dict(record, adjunctUrl='finalpage/2026-11-28/124.PDF',
                     announcementTitle='贵州茅台：董事会决议公告')
    other = dict(record, secCode='000858', adjunctUrl='finalpage/2026-11-28/125.PDF')
    forwarded = []

    def read_test_source(request, byte_limit, timeout):
        if request.full_url == announcements.SEARCH_URL:
            keyword = parse_qs(request.data.decode())['searchkey'][0]
            forwarded.append(keyword)
            return json.dumps({'announcements': [record, duplicate, other]}).encode()
        assert request.full_url in {announcements.PDF_ROOT + row['adjunctUrl'] for row in (record, other)}
        return pdf

    monkeypatch.setattr(announcements, 'read_source', read_test_source)
    result = client.get('/api/announcements', params={'q': '６００５１９'}).json()
    assert result['mode'] == 'live'
    assert result['stats'] == {'received': 3, 'duplicates': 1, 'discarded': 1, 'limited': 0}
    item, = result['items']
    assert item['raw'] == record
    assert item['title'] == '董事会 决议公告'
    assert item['raw_text'] != item['text']
    assert item['text'] == 'Board resolution'
    assert item['text_source'] == 'pdf_first_page'

    cached = client.get('/api/announcements?q=600519').json()
    assert cached['mode'] == 'cache'
    assert cached['items'] == result['items']
    keyword = client.get('/api/announcements', params={'q': '董事会'}).json()
    assert len(keyword['items']) == 2
    assert forwarded == ['600519', '董事会']
    with sqlite3.connect(tmp_path / 'demo.db') as db:
        assert db.execute('SELECT COUNT(*) FROM announcements').fetchone()[0] == 2
        db.execute("UPDATE announcement_searches SET collected_at='2000-01-01T00:00:00+00:00'")

    def unavailable(*args):
        raise URLError('simulated outage')

    monkeypatch.setattr(announcements, 'read_source', unavailable)
    stale = client.get('/api/announcements?q=600519').json()
    assert stale['mode'] == 'stale'
    assert stale['items'] == result['items']


def test_announcement_source_unavailable(client, monkeypatch):
    from app import announcements

    def unavailable(*args):
        raise URLError('simulated outage')

    monkeypatch.setattr(announcements, 'read_source', unavailable)
    assert client.get('/api/announcements?q=600').status_code == 400
    assert client.get('/api/announcements', params={'q': '中期分红'}).status_code == 503
    snapshot = client.get('/api/announcements', params={'q': '贵州茅台'}).json()
    assert snapshot['mode'] == 'snapshot'
    assert len(snapshot['items']) == 4
    assert all(item['source_url'].startswith(announcements.PDF_ROOT) for item in snapshot['items'])
    assert all(item['raw_text'] != item['text'] for item in snapshot['items'])


def test_public_screening_without_login(client):
    response = client.post('/api/screen', json={'strategy': 'low_volatility', 'market': 'all'})
    assert response.status_code == 200
    payload = response.json()
    assert payload['strategy'] == 'low_volatility'
    assert payload['evaluated'] > 0
    assert payload['candidates']
    assert payload['ai']['status'] in {'not_configured', 'unavailable', 'generated'}
    assert payload['cached'] is False


def test_bad_screen_selection(client):
    assert client.post('/api/screen', json={'strategy': 'nope', 'market': 'all'}).status_code == 400
    assert client.post('/api/screen', json={'strategy': 'momentum', 'market': 'moon'}).status_code == 400


def test_echo_roundtrip(client):
    body = '{"hello": "股票"}'
    response = client.post('/echo', content=body.encode('utf-8'),
                           headers={'Content-Type': 'application/json'})
    assert response.status_code == 200
    assert response.text == body
    assert response.headers['content-type'].startswith('application/json')


def test_auth_flow_and_saved_screen(auth_client):
    assert auth_client.get('/api/auth/me').json()['user'] is None
    assert auth_client.post('/api/screen', json={'strategy': 'low_volatility'}).status_code == 401

    registered = auth_client.post('/api/auth/register',
                                  json={'username': 'student', 'password': 'a-long-password'})
    assert registered.status_code == 201
    assert auth_client.get('/api/auth/me').json()['user']['username'] == 'student'

    first = auth_client.post('/api/screen', json={'strategy': 'low_volatility', 'market': 'all'})
    assert first.status_code == 200
    assert first.json()['cached'] is False

    latest = auth_client.get('/api/screen/latest').json()['result']
    assert latest['strategy'] == 'low_volatility'
    assert latest['cached'] is True

    auth_client.post('/api/auth/logout')
    assert auth_client.get('/api/auth/me').json()['user'] is None

    login = auth_client.post('/api/auth/login',
                             json={'username': 'student', 'password': 'a-long-password'})
    assert login.status_code == 200
    assert auth_client.get('/api/auth/me').json()['user']['username'] == 'student'


def test_market_features(client, monkeypatch):
    from io import BytesIO
    from app import market

    rows = [[f'2026-01-{i:02}', i, i, i, i, 100] for i in range(1, 21)]
    rows[-1][-1] = 200
    payload = {'data': {'sh600519': {'qt': {'sh600519': ['1', '贵州茅台', '600519']}, 'day': rows}}}
    monkeypatch.setattr(market, '_cache', market.OrderedDict())
    monkeypatch.setattr(market, 'urlopen', lambda *a, **kw: BytesIO(json.dumps(payload).encode()))
    bars = client.get('/api/market/600519').json()['bars']
    assert 'ma5' not in bars[3] and 'upper' not in bars[18]
    assert bars[-1]['ma5'] == 18 and bars[-1]['ma20'] == 10.5
    assert bars[-1]['upper'] == 22.0326 and bars[-1]['lower'] == -1.0326
    assert bars[1]['macd'] == 0.1276
    assert bars[-1]['spike'] and not bars[-2]['spike']


def test_minute_sessions_and_validation(client):
    from app.market import parse

    data = {'sz000001': {'qt': {'sz000001': ['1', '平安银行', '000001']},
                         'm1': [[t, 12, 13, 14, 11, 50] for t in ('202612101500', '202612110931')]}}
    bars = parse(data, 'sz000001', 'm1')['bars']
    assert len(bars) == 1 and bars[0]['time'] == '2026-12-11 09:31'
    assert bars[0]['high'] == 14 and bars[0]['low'] == 11
    assert client.get('/api/market/600519?period=bad').status_code == 400
    assert client.get('/api/market/abc').status_code == 400

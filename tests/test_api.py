"""End-to-end API tests for the Stocklens backend."""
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

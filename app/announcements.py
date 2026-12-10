"""Fetch A-share disclosures from CNINFO and keep the source text beside the cleaned text."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import unescape
from http.client import HTTPException
import json
import re
import unicodedata
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import pymupdf

from .accounts import connection
from .config import DATA_DIR

SEARCH_URL = 'https://www.cninfo.com.cn/new/fulltextSearch/full'
PDF_ROOT = 'https://static.cninfo.com.cn/'
SOURCE = '巨潮资讯网'
CHINA_TIME = timezone(timedelta(hours=8))
A_SHARE = re.compile(r'(?:00[0-3]|30[01]|60[0135]|688|43[0-9]|8[0-9]{2}|92[0-9])[0-9]{3}')
PDF_PATH = re.compile(r'finalpage/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]+\.pdf', re.I)
RESULT_LIMIT = 8
CACHE_TIME = timedelta(minutes=3)
TEXT_QUALITY = {'title': 0, 'snapshot_excerpt': 1, 'search_excerpt': 2, 'pdf_first_page': 3}
# Keep all PyMuPDF operations on one thread while PDF downloads run concurrently.
PDF_PARSER = ThreadPoolExecutor(max_workers=1, thread_name_prefix='announcement-pdf')
SCHEMA = """
CREATE TABLE IF NOT EXISTS announcements (
    source_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS announcement_searches (
    query TEXT PRIMARY KEY,
    collected_at TEXT NOT NULL,
    announcement_ids TEXT NOT NULL,
    stats TEXT NOT NULL
);
"""


class SourceUnavailable(Exception):
    pass


def clean_text(value):
    value = unescape(value)
    value = re.sub(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)\s*>', '', value, flags=re.I | re.S)
    value = re.sub(r'<\s*(?:br\b[^>]*|/p|/div)\s*>', '\n', value, flags=re.I)
    value = re.sub(r'</?[a-z][^<>]*>', '', value, flags=re.I)
    value = unicodedata.normalize('NFKC', value)
    value = re.sub(r'[\u200b-\u200f\u202a-\u202e\u2060\ufeff]', '', value)
    value = value.replace('\r\n', '\n').replace('\r', '\n')
    lines = [' '.join(line.split()) for line in value.split('\n')]
    return '\n'.join(line for line in lines if line)


def normalize_query(value):
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    if not 1 <= len(value) <= 60 or any(unicodedata.category(char) == 'Cc' for char in value):
        raise ValueError('请输入 1 到 60 个字符的 A 股代码或关键词。')
    if value.isdecimal() and not A_SHARE.fullmatch(value):
        raise ValueError('请输入有效的六位 A 股代码，或使用公司名称、公告关键词。')
    return value


def read_source(request, byte_limit, timeout):
    with urlopen(request, timeout=timeout) as response:
        body = response.read(byte_limit + 1)
    if len(body) > byte_limit:
        raise ValueError('巨潮资讯响应超出大小限制')
    return body


def fetch_rows(query):
    today = datetime.now(CHINA_TIME).date()
    parameters = {
        'searchkey': query,
        'pageNum': '1',
        'pageSize': '30',
        'seDate': f'{today - timedelta(days=180)}~{today}',
    }
    request = Request(SEARCH_URL, data=urlencode(parameters).encode(), headers={
        'Accept': 'application/json',
        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Origin': 'https://www.cninfo.com.cn',
        'Referer': 'https://www.cninfo.com.cn/new/fulltextSearch',
        'User-Agent': 'Mozilla/5.0',
        'X-Requested-With': 'XMLHttpRequest',
    })
    try:
        result = json.loads(read_source(request, 2 * 1024 * 1024, 6))
        if not isinstance(result, dict) or 'announcements' not in result:
            raise ValueError('无公告列表')
        rows = result['announcements']
        if rows is None and result.get('totalRecordNum') in (0, '0'):
            return []
        if not isinstance(rows, list):
            raise ValueError('公告列表格式无效')
        return rows
    except (URLError, OSError, HTTPException, ValueError) as exc:
        raise SourceUnavailable('巨潮资讯暂时无法访问，请稍后再试。') from exc


def pdf_path(value):
    if not isinstance(value, str):
        return ''
    try:
        parts = urlsplit(value)
    except ValueError:
        return ''
    if parts.netloc and parts.netloc != 'static.cninfo.com.cn':
        return ''
    path = parts.path.lstrip('/')
    return path if PDF_PATH.fullmatch(path) else ''


def published_date(value, path):
    if path:
        return path.split('/')[1]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value / 1000, CHINA_TIME).date().isoformat()
        except (ValueError, OverflowError, OSError):
            return ''
    if isinstance(value, str) and re.match(r'^\d{4}-\d{2}-\d{2}', value):
        return value[:10]
    return ''


def prepare_row(row, query):
    code = str(row.get('secCode') or '').strip()
    if not A_SHARE.fullmatch(code) or (A_SHARE.fullmatch(query) and code != query):
        return None
    raw_title = row.get('announcementTitle')
    if not isinstance(raw_title, str):
        return None
    title = ' '.join(clean_text(raw_title).split())
    if not title:
        return None
    path = pdf_path(row.get('adjunctUrl'))
    published = published_date(row.get('announcementTime'), path)
    if not published:
        return None
    company = clean_text(str(row.get('secName') or ''))
    title = re.sub(r'^' + re.escape(company) + r'\s*:\s*', '', title) if company else title
    if not title:
        return None
    fingerprint_title = re.sub(r'\s+', '', title).casefold()
    fingerprint = sha256(f'{code}\n{published}\n{fingerprint_title}'.encode()).hexdigest()
    raw_id = row.get('announcementId') or ''
    source_id = path.rsplit('/', 1)[-1].split('.', 1)[0] if path else str(raw_id)
    source_url = PDF_ROOT + path if path else (
        'https://www.cninfo.com.cn/new/fulltextSearch?' + urlencode({'keyWord': code})
    )
    return {
        'id': source_id or fingerprint, 'fingerprint': fingerprint, 'source': SOURCE,
        'code': code, 'company': company, 'published_date': published,
        'source_url': source_url, 'title': title, 'text': '', 'text_source': 'title',
        'raw': {key: value for key, value in row.items() if key != 'pdf_extracted_text'},
        'raw_text': row.get('pdf_extracted_text', ''),
    }


def pdf_first_page(data):
    with pymupdf.open(stream=data, filetype='pdf') as doc:
        return doc[0].get_text(sort=True) if doc.page_count and not doc.needs_pass else ''


def excerpt(item, captured=False):
    raw = item['raw']
    text = item['raw_text'] if captured else ''
    text_source = 'snapshot_excerpt' if text else 'search_excerpt'
    if not text and not captured and item['source_url'].startswith(PDF_ROOT):
        try:
            request = Request(item['source_url'], headers={'User-Agent': 'Mozilla/5.0'})
            data = read_source(request, 5 * 1024 * 1024, 4)
            text = PDF_PARSER.submit(pdf_first_page, data).result()
            if text and clean_text(text):
                text_source = 'pdf_first_page'
        except (URLError, OSError, HTTPException, ValueError, RuntimeError):
            pass
    if not isinstance(text, str) or not clean_text(text):
        text = next((raw[key] for key in ('announcementContent', 'announcementAbstract', 'content', 'abstract')
                     if isinstance(raw.get(key), str) and clean_text(raw[key])), '')
        text_source = 'search_excerpt' if text else 'title'
    if text:
        item['raw_text'] = text[:6000]
        item['text'] = clean_text(item['raw_text'])
        item['text_source'] = text_source
    return item


def process_rows(rows, query, captured=False):
    items = []
    source_ids, fingerprints = set(), set()
    duplicates = discarded = 0
    for row in rows:
        item = prepare_row(row, query) if isinstance(row, dict) else None
        if item is None:
            discarded += 1
            continue
        if item['id'] in source_ids or item['fingerprint'] in fingerprints:
            duplicates += 1
            continue
        source_ids.add(item['id'])
        fingerprints.add(item['fingerprint'])
        items.append(item)
    items.sort(key=lambda item: (item['published_date'], item['id']), reverse=True)
    shown = items[:RESULT_LIMIT]
    if captured:
        for item in shown:
            excerpt(item, captured=True)
    elif shown:
        with ThreadPoolExecutor(max_workers=len(shown)) as pool:
            shown = list(pool.map(excerpt, shown))
    return shown, {'received': len(rows), 'duplicates': duplicates, 'discarded': discarded,
                   'limited': len(items) - len(shown)}


def read_saved(query):
    with connection() as conn:
        conn.executescript(SCHEMA)
        search = conn.execute('SELECT * FROM announcement_searches WHERE query=?', (query,)).fetchone()
        if search is None:
            return None
        ids = json.loads(search['announcement_ids'])
        records = conn.execute(
            'SELECT source_id, payload FROM announcements WHERE source_id IN (%s)' %
            ','.join('?' for _ in ids), ids,
        ).fetchall() if ids else []
    by_id = {row['source_id']: json.loads(row['payload']) for row in records}
    return {
        'items': [by_id[item_id] for item_id in ids if item_id in by_id],
        'collected_at': search['collected_at'], 'stats': json.loads(search['stats']),
    }


def save_result(query, items, stats, collected_at):
    ids = []
    with connection() as conn:
        for item in items:
            conn.execute('INSERT OR IGNORE INTO announcements VALUES (?, ?, ?)', (
                item['id'], item['fingerprint'], json.dumps(item, ensure_ascii=False),
            ))
            row = conn.execute(
                'SELECT source_id, payload FROM announcements WHERE source_id=? OR fingerprint=? '
                'ORDER BY source_id=? DESC LIMIT 1',
                (item['id'], item['fingerprint'], item['id']),
            ).fetchone()
            previous = json.loads(row['payload'])
            if TEXT_QUALITY[item['text_source']] > TEXT_QUALITY[previous['text_source']]:
                updated = dict(item, id=row['source_id'], fingerprint=previous['fingerprint'])
                conn.execute('UPDATE announcements SET payload=? WHERE source_id=?',
                             (json.dumps(updated, ensure_ascii=False), row['source_id']))
            if row['source_id'] not in ids:
                ids.append(row['source_id'])
        conn.execute(
            'INSERT INTO announcement_searches VALUES (?, ?, ?, ?) ON CONFLICT(query) DO UPDATE SET '
            'collected_at=excluded.collected_at, announcement_ids=excluded.announcement_ids, stats=excluded.stats '
            'WHERE excluded.collected_at >= announcement_searches.collected_at',
            (query, collected_at, json.dumps(ids), json.dumps(stats)),
        )
    return read_saved(query)


def search_announcements(query):
    key = query.casefold()
    saved = read_saved(key)
    now = datetime.now(timezone.utc)
    meta = {'query': query, 'source': SOURCE}
    if saved and now - datetime.fromisoformat(saved['collected_at']) < CACHE_TIME:
        return {**meta, **saved, 'mode': 'cache'}
    try:
        rows = fetch_rows(query)
    except SourceUnavailable:
        if saved and saved['items']:
            return {**meta, **saved, 'mode': 'stale'}
        if query in {'600519', '贵州茅台', '茅台'}:
            snapshot_key = '\0snapshot:600519'
            snapshot = read_saved(snapshot_key)
            if snapshot is None:
                sample = json.loads((DATA_DIR / 'announcements_600519.json').read_text(encoding='utf-8'))
                items, stats = process_rows(sample['rows'], query, captured=True)
                snapshot = save_result(snapshot_key, items, stats, sample['collected_at'])
            return {**meta, **snapshot, 'mode': 'snapshot'}
        raise
    items, stats = process_rows(rows, query)
    saved = save_result(key, items, stats, now.isoformat(timespec='milliseconds'))
    return {**meta, **saved, 'mode': 'live'}

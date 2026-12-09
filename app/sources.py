"""Read daily closes from the market-data sources configured in the catalog."""
from csv import DictReader
from datetime import date, datetime
from html.parser import HTMLParser
from io import StringIO
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class DailyTable(HTMLParser):
    def __init__(self, date_heading, close_heading):
        super().__init__()
        self.date_heading = date_heading
        self.close_heading = close_heading
        self.columns = None
        self.row = []
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.columns = None
        elif tag == 'tr':
            self.row = []
        elif tag in ('td', 'th'):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr':
            self.finish_row()
        elif tag == 'table':
            self.columns = None

    def finish_row(self):
        if self.close_heading in self.row:
            for index, cell in enumerate(self.row):
                if cell.split('(', 1)[0].strip() == self.date_heading:
                    self.columns = index, self.row.index(self.close_heading)
                    return
        if self.columns and len(self.row) > max(self.columns):
            day, close = self.columns
            self.rows.append((self.row[day], self.row[close]))


def read_text(url):
    request = Request(url, headers={'User-Agent': 'Stocklens-Course/1.0'})
    with urlopen(request, timeout=4) as response:
        encoding = response.headers.get_content_charset() or 'utf-8'
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError('行情来源响应过大')
    return body.decode(encoding).lstrip('\ufeff')


def html_closes(source):
    if source['format'] == 'zhunshangshi':
        table = DailyTable('交易日', '收盘')
    else:
        table = DailyTable('Date', 'Close')
    table.feed(read_text(source['url']))
    table.close()
    return table.rows


def fred_closes(series):
    url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?' + urlencode({'id': series})
    reader = DictReader(StringIO(read_text(url)))
    fields = reader.fieldnames or []
    date_field = 'observation_date' if 'observation_date' in fields else 'DATE'
    if date_field not in fields or series not in fields:
        raise ValueError('FRED 行情列无效')
    return [(row[date_field], row[series]) for row in reader]


def fetch_closes(source, cutoff):
    source_format = source['format']
    if source_format == 'fred':
        raw_rows = fred_closes(source['series'])
    elif source_format in {'zhunshangshi', 'chart_exchange', 'stockquote'}:
        raw_rows = html_closes(source)
    else:
        raise ValueError('行情来源格式未配置')

    history = []
    for raw_day, raw_close in raw_rows:
        if raw_close in (None, '', '.', '-', '—'):
            continue
        if source_format == 'stockquote':
            day = datetime.strptime(raw_day, '%b %d, %Y').date()
        else:
            day = date.fromisoformat(raw_day)
        if day <= cutoff:
            history.append({'date': day.isoformat(), 'close': float(raw_close.replace(',', ''))})
    if not history:
        raise ValueError('来源缺少有效日线')
    return history

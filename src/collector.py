import time
import random
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import requests
import exchange_calendars as xcals

TZ = ZoneInfo('Asia/Shanghai')
SESSION = requests.Session()
SESSION.headers.update({
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36',
    'Accept': 'application/json,text/plain,*/*',
    'Referer': 'https://quote.eastmoney.com/'
})

class FetchError(Exception):
    pass

def get_json(url, params=None):
    last = None
    for attempt in range(3):
        try:
            response = SESSION.get(url, params=params, timeout=(10, 25), allow_redirects=True)
            response.raise_for_status()
            try:
                obj = response.json()
            except ValueError as exc:
                raise ValueError(f'HTTP {response.status_code}; Content-Type={response.headers.get("Content-Type", "")}; 响应摘要={response.text[:300]!r}') from exc
            if not isinstance(obj, dict):
                raise ValueError('返回内容不是JSON对象')
            return obj
        except (requests.RequestException, ValueError) as exc:
            last = exc
            if attempt < 2:
                time.sleep(2 ** (attempt + 1) + random.uniform(0, 1.5))
    raise FetchError(f'{urlparse(url).netloc}: 3次请求均失败，最后错误：{last}')

def market_date():
    """返回最近一个已开市的上交所交易日。"""
    today = datetime.now(TZ).date()
    calendar = xcals.get_calendar('XSHG')
    return calendar.date_to_session(today.isoformat(), direction='previous').date()

# =========================
# 东方财富板块数据
# =========================

EASTMONEY_LIST = 'https://push2.eastmoney.com/api/qt/clist/get'
EASTMONEY_HEADERS = {
    'Referer': 'https://quote.eastmoney.com/',
    'User-Agent': 'Mozilla/5.0'
}

def eastmoney_list(params):
    params = {
        'pn': '1', 'pz': '10', 'po': '1', 'np': '1',
        'fltt': '2', 'invt': '2', 'fid': 'f3',
        'fields': 'f12,f13,f14,f2,f3',
        'ut': 'bd1d9ddb04089700cf9c27f6f7426281',
        **params
    }
    obj = get_json(EASTMONEY_LIST, params)
    if obj.get('rc') != 0:
        raise FetchError(f'Eastmoney返回异常rc={obj.get("rc")}, rt={obj.get("rt")}')
    data = obj.get('data') or {}
    rows = data.get('diff') or []
    if not isinstance(rows, list):
        raise FetchError('Eastmoney diff字段不是列表')
    return data, rows

def rank_plates(fs):
    data, rows = eastmoney_list({'fs': fs, 'pz': '10'})
    result = []
    for row in rows:
        try:
            code = str(row['f12'])
            name = str(row['f14'])
            change = float(row['f3'])
            if not code or not name:
                continue
            result.append({
                'plate_id': code,
                'plate_name': name,
                # 报告层沿用旧版小数比例口径，例如0.0823表示+8.23%
                'core_avg_pcp': change / 100.0,
                'constituent_count': int(data.get('total') or 0),
                'top10_stocks': [],
                'skipped_no_data': 0
            })
        except (KeyError, TypeError, ValueError):
            continue
    if len(result) < 10:
        raise FetchError(f'板块排名有效记录不足10条，实际{len(result)}条')
    return result[:10]

def plate_stocks(plate_id):
    # 请求可能先返回302，requests会自动跟随到push2delay.eastmoney.com
    data, rows = eastmoney_list({
        'fs': f'b:{plate_id}+f:!50',
        'pz': '10'
    })
    stocks = []
    for row in rows:
        try:
            code = str(row['f12']).zfill(6)
            name = str(row['f14'])
            change = float(row['f3'])
            if not code or not name:
                continue
            stocks.append({
                'symbol': code,
                'name': name,
                'change_percent': change / 100.0
            })
        except (KeyError, TypeError, ValueError):
            continue
    stocks.sort(key=lambda x: x['change_percent'], reverse=True)
    return int(data.get('total') or len(stocks)), stocks[:10]

def collect_plates():
    """采集行业、概念各前10板块；仅为各分类前三板块采集成分股前10。"""
    tabs = {'行业板块': [], '概念板块': []}
    errors = []
    categories = (
        ('行业板块', 'm:90+t:2+f:!50'),
        ('概念板块', 'm:90+t:3+f:!50'),
    )
    for tab, fs in categories:
        try:
            plates = rank_plates(fs)
            tabs[tab] = plates
        except Exception as exc:
            errors.append(f'{tab}排名获取失败：{exc}')
            continue
        for plate in plates[:3]:
            try:
                total, stocks = plate_stocks(plate['plate_id'])
                plate['constituent_count'] = total
                plate['top10_stocks'] = stocks
                plate['skipped_no_data'] = max(0, min(total, 10) - len(stocks))
                if not stocks:
                    errors.append(f'{tab}/{plate["plate_name"]}：成分股列表为空或无法解析')
            except Exception as exc:
                errors.append(f'{tab}/{plate["plate_name"]}({plate["plate_id"]})成分股获取失败：{exc}')
    return tabs, errors

# =========================
# ETF日K数据
# =========================

def fetch_kline(code):
    code = str(code).strip().zfill(6)

    if code == '000688':
        symbol = 'sh000688'
    elif code.startswith(('5', '6', '9')):
        symbol = 'sh' + code
    elif code.startswith(('1', '2', '3')):
        symbol = 'sz' + code
    else:
        raise FetchError(
            f'{code}: 无法识别证券市场'
        )

    url = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'

    params = {
        'param': f'{symbol},day,,,80,qfq'
    }

    try:
        obj = get_json(url, params)

        data = (
            (obj.get('data') or {}).get(symbol) or {}
        )

        lines = data.get('qfqday') or data.get('day')

        if not isinstance(lines, list) or len(lines) < 21:
            raise FetchError(
                f'{code}: 腾讯K线不足21根或无数据'
            )

        out = []

        for row in lines:
            if not isinstance(row, list) or len(row) < 6:
                raise FetchError(
                    f'{code}: K线字段异常'
                )

            out.append({
                'date': str(row[0]),
                'close': float(row[2]),
                'volume': float(row[5])
            })

        out.sort(key=lambda x: x['date'])

        dates = [x['date'] for x in out]

        if len(dates) != len(set(dates)):
            raise FetchError(
                f'{code}: 存在重复K线日期'
            )

        if any(
            x['close'] <= 0 or x['volume'] < 0
            for x in out
        ):
            raise FetchError(
                f'{code}: K线价格或成交量异常'
            )

        return out

    except FetchError:
        raise

    except (
        requests.RequestException,
        ValueError,
        TypeError,
        KeyError
    ) as exc:
        raise FetchError(
            f'{code}: 腾讯行情获取失败: {exc}'
        ) from exc


# =========================
# 均线计算
# =========================

def ma(lines, n, offset=0):
    end = len(lines) - offset

    if end < n:
        raise FetchError(
            f'计算MA{n}时有效K线不足'
        )

    values = [
        float(x['close'])
        for x in lines[end - n:end]
    ]

    return sum(values) / n


# =========================
# ETF信号计算
# =========================

def collect_etfs(etfs, expected_date):
    result = []
    errors = []

    for item in etfs:
        code = str(item['code'])

        try:
            lines = fetch_kline(code)

            if len(lines) < 21:
                raise FetchError('有效K线不足21根')

            if lines[-1]['date'] != expected_date:
                raise FetchError(
                    f'最新K线日期{lines[-1]["date"]}'
                    f'非{expected_date}'
                )

            close_today = lines[-1]['close']
            close_previous = lines[-2]['close']

            volume_today = lines[-1]['volume']
            volume_previous = lines[-2]['volume']

            if close_previous <= 0:
                raise FetchError('前一日收盘价无效')

            if volume_previous <= 0:
                raise FetchError('前一日成交量为0，无法计算量比')

            now = {
                str(n): ma(lines, n)
                for n in (5, 10, 20)
            }

            prev = {
                str(n): ma(lines, n, 1)
                for n in (5, 10, 20)
            }

            ma5 = now['5']
            ma10 = now['10']
            ma20 = now['20']

            bull_today = ma5 > ma10 > ma20
            bull_previous = (
                prev['5'] > prev['10'] > prev['20']
            )

            ratio = volume_today / volume_previous

            daily_change_pct = (
                close_today / close_previous - 1
            ) * 100

            signals = []

            # 信号A：新转多头排列
            if bull_today and not bull_previous:
                signals.append('新转多头排列')

            # 信号B：放量，要求量比至少1.5倍
            if ratio >= 1.5:

                if close_today > close_previous:
                    direction = '上涨'
                elif close_today < close_previous:
                    direction = '下跌'
                else:
                    direction = '平盘'

                if ma5 > ma10:
                    trend = '多头'
                elif ma5 < ma10:
                    trend = '空头排列'
                else:
                    trend = '均线持平'

                if direction == '上涨':
                    if trend == '多头':
                        signals.append('放量上涨·多头')
                    elif trend == '空头排列':
                        signals.append('放量反弹·空头排列')
                    else:
                        signals.append('放量上涨·均线持平')

                elif direction == '下跌':
                    if trend == '多头':
                        signals.append('放量回调·多头排列')
                    elif trend == '空头排列':
                        signals.append('放量下跌·空头')
                    else:
                        signals.append('放量下跌·均线持平')

                else:
                    signals.append(
                        f'放量平盘·{trend}'
                    )

            result.append({
                **item,
                'close': close_today,
                'previous_close': close_previous,
                'daily_change_pct': daily_change_pct,
                'volume_ratio': ratio,
                'ma_today': now,
                'ma_previous': prev,
                'signals': signals
            })

        except Exception as exc:
            errors.append(
                f'{code} {item.get("name", "")}: '
                f'{type(exc).__name__}: {exc}\n'
                f'{traceback.format_exc()}'
            )

    return result, errors

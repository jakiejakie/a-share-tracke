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
    'User-Agent': (
        'Mozilla/5.0 (X11; Linux x86_64) '
        'AppleWebKit/537.36 Chrome/131.0 Safari/537.36'
    ),
    'Accept': 'application/json,text/plain,*/*',
    'Referer': 'https://xuangutong.com.cn/'
})


class FetchError(Exception):
    pass


# =========================
# 通用请求
# =========================

def get_json(url, params=None):
    last = None

    for attempt in range(3):
        try:
            with requests.Session() as session:
                session.headers.update({
                    'User-Agent': (
                        'Mozilla/5.0 (X11; Linux x86_64) '
                        'AppleWebKit/537.36 Chrome/131.0 Safari/537.36'
                    ),
                    'Accept': 'application/json,text/plain,*/*',
                    'Connection': 'close'
                })

                response = session.get(
                    url,
                    params=params,
                    timeout=(8, 18)
                )

                response.raise_for_status()
                try:
                    obj = response.json()
                except ValueError as exc:
                    raise ValueError(
                        f'HTTP {response.status_code}; '
                        f'Content-Type={response.headers.get("Content-Type", "")}; '
                        f'响应摘要={response.text[:200]!r}; JSON解析失败'
                    ) from exc

                if not isinstance(obj, dict):
                    raise ValueError('返回内容不是JSON对象')

                return obj

        except (requests.RequestException, ValueError) as exc:
            last = exc

            if attempt < 2:
                time.sleep(
                    2 ** (attempt + 1) + random.uniform(0, 2)
                )

    raise FetchError(
        f'{urlparse(url).netloc}: '
        f'3次请求均失败，最后错误：{last}'
    )


# =========================
# 交易日判断
# =========================

def market_date():
    today = datetime.now(TZ).date()
    calendar = xcals.get_calendar('XSHG')
    return calendar.date_to_session(
        today.isoformat(), direction='previous'
    ).date()


def plate_market_date():

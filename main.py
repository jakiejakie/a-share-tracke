import json
import os
import smtplib
import sys
import markdown
from html import escape
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from src.collector import (
    market_date,
    plate_market_date,
    collect_plates,
    collect_etfs,
    FetchError
)
import exchange_calendars as xcals

from src.report import compare,render

ROOT=Path(__file__).resolve().parent
TODAY=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()


def mail(subject, body):
    host = os.environ.get('SMTP_HOST')
    user = os.environ.get('SMTP_USER')
    password = os.environ.get('SMTP_PASSWORD')
    sender = os.environ.get('MAIL_FROM') or user
    to = os.environ.get('MAIL_TO')

    if not all((host, user, password, sender, to)):
        raise RuntimeError(
            '缺少SMTP_HOST/SMTP_USER/SMTP_PASSWORD/MAIL_TO'
        )

    # Markdown转换为HTML，支持真正的表格
    html_content = markdown.markdown(
        body,
        extensions=['tables', 'fenced_code']
    )

    # 邮件客户端对CSS支持有限，使用内联样式
    import re

    html_content = re.sub(
        r'<table>',
        '<table style="border-collapse:collapse;'
        'width:100%;font-size:13px;margin:12px 0 20px;">',
        html_content
    )

    html_content = re.sub(
        r'<th>',
        '<th style="background:#eaf0f8;'
        'border:1px solid #cbd5e1;'
        'padding:9px 10px;text-align:left;'
        'font-weight:bold;">',
        html_content
    )

    html_content = re.sub(
        r'<td>',
        '<td style="border:1px solid #dbe2ea;'
        'padding:8px 10px;text-align:left;">',
        html_content
    )

    html_content = re.sub(
        r'<h1>',
        '<h1 style="font-size:22px;color:#17365d;">',
        html_content
    )

    html_content = re.sub(
        r'<h2>',
        '<h2 style="font-size:18px;color:#17365d;'
        'margin-top:28px;border-bottom:1px solid #ddd;'
        'padding-bottom:6px;">',
        html_content
    )

    html_content = re.sub(
        r'<h3>',
        '<h3 style="font-size:15px;margin-top:20px;">',
        html_content
    )

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8">
    </head>
    <body style="
        font-family:Arial,'Microsoft YaHei',sans-serif;
        color:#263238;
        font-size:14px;
        line-height:1.6;
        margin:16px;
    ">
      <div style="max-width:1000px;margin:auto;">
        {html_content}
      </div>
    </body>
    </html>
    """

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = sender
    msg['To'] = to

    # 同时提供纯文本与HTML版本
    msg.set_content(body)
    msg.add_alternative(html_body, subtype='html')

    port = int(os.environ.get('SMTP_PORT', '465'))

    if port == 465:
        with smtplib.SMTP_SSL(
            host, port, timeout=30
        ) as s:
            s.login(user, password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(
            host, port, timeout=30
        ) as s:
            s.starttls()
            s.login(user, password)
            s.send_message(msg)



def main():
    errors = []

    # 1. 使用本地交易日历判断交易日
    try:
        latest = market_date().isoformat()
    except Exception as e:
        msg = f'交易日历判断失败：{e}'
        print(msg)
        mail(f'【A股监控异常】{TODAY}', msg)
        return 1

    if latest != TODAY:
        print('今日非交易日，跳过本次执行')
        return 0

    # 2. 核实选股宝行情日期
    # 即使失败，也继续执行后续采集
    plate_date_ok = False

    try:
        plate_date = plate_market_date().isoformat()
        plate_date_ok = plate_date == TODAY

        if not plate_date_ok:
            errors.append(
                f'选股宝行情日期为{plate_date}，'
                f'不是今日{TODAY}'
            )

    except Exception as e:
        errors.append(
            f'选股宝行情日期无法核实：{e}'
        )

    # 3. 独立采集板块数据
    tabs = {
        '行业板块': [],
        '概念板块': [],
        '风格板块': []
    }

    plate_errors = []
    plate_success = False

    try:
        tabs, plate_errors = collect_plates()
        errors.extend(plate_errors)
        plate_success = True

    except Exception as e:
        errors.append(f'板块数据采集失败：{e}')

    # 4. 独立采集ETF数据
    etfs = []

    try:
        etf_config = json.loads(
            (ROOT / 'config/etfs.json').read_text(
                encoding='utf-8'
            )
        )

        etfs, etf_errors = collect_etfs(
            etf_config, TODAY
        )

        errors.extend(etf_errors)

    except Exception as e:
        errors.append(f'ETF数据采集失败：{e}')

    # 5. 判断板块快照是否完整
    snapshot = {
        'date': TODAY,
        'tabs': tabs
    }

    complete = (
        plate_date_ok
        and plate_success
        and not plate_errors
        and all(
            len(tabs.get(t, [])) == 3
            for t in (
                '行业板块',
                '概念板块',
                '风格板块'
            )
        )
    )

    days = [snapshot]
    hits = []
    stocks = []

    # 6. 保存快照并进行连续三日判断
    if complete:
        folder = ROOT / 'snapshots'
        folder.mkdir(exist_ok=True)

        path = folder / f'{TODAY}.json'

        path.write_text(
            json.dumps(
                snapshot,
                ensure_ascii=False,
                indent=2
            ) + '\n',
            encoding='utf-8'
        )

        try:
            calendar = xcals.get_calendar('XSHG')

            session = calendar.date_to_session(
                TODAY
            )

            previous1 = calendar.previous_session(
                session
            )

            previous2 = calendar.previous_session(
                previous1
            )

            required_dates = [
                previous2.date().isoformat(),
                previous1.date().isoformat(),
                TODAY
            ]

            missing = [
                d for d in required_dates
                if not (folder / f'{d}.json').exists()
            ]

            if missing:
                errors.append(
                    '连续三日历史数据不足，'
                    '缺少交易日快照：'
                    + '、'.join(missing)
                    + '；暂不生成三日信号'
                )
            else:
                days, hits, stocks = compare(
                    snapshot, folder
                )

        except Exception as e:
            errors.append(f'历史数据比较失败：{e}')

    else:
        errors.append(
            '板块数据不完整或日期无法核实：'
            '未写入正式历史快照，'
            '不进行连续三日判断。'
            '板块数据仅供参考，ETF独立计算。'
        )

    # 7. 生成报告
    report = render(
        snapshot,
        etfs,
        errors,
        days,
        hits,
        stocks
    )

    out = ROOT / 'reports'
    out.mkdir(exist_ok=True)

    (out / f'{TODAY}.md').write_text(
        report,
        encoding='utf-8'
    )

    print(report)

    # 8. 发送邮件
    subject = f'【A股板块+ETF日报】{TODAY}'

    if errors:
        subject += '（部分数据异常）'

    mail(subject, report)

    return 0 if not errors else 2


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as e:
        print(f'任务失败：{type(e).__name__}: {e}',file=sys.stderr)
        sys.exit(1)

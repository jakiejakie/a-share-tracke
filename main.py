import json
import os
import smtplib
import sys
import markdown
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
from src.collector import market_date, collect_plates, collect_etfs
from src.report import compare, render

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo('Asia/Shanghai')
TODAY = datetime.now(TZ).date().isoformat()


def mail(subject, body):
    host = os.environ.get('SMTP_HOST')
    user = os.environ.get('SMTP_USER')
    password = os.environ.get('SMTP_PASSWORD')
    sender = os.environ.get('MAIL_FROM') or user
    to = os.environ.get('MAIL_TO')
    if not all((host, user, password, sender, to)):
        raise RuntimeError('缺少SMTP_HOST/SMTP_USER/SMTP_PASSWORD/MAIL_TO')

    html_content = markdown.markdown(body, extensions=['tables', 'fenced_code'])
    import re
    html_content = re.sub(r'<table>', '<table style="border-collapse:collapse;width:100%;font-size:13px;margin:12px 0 20px;">', html_content)
    html_content = re.sub(r'<th>', '<th style="background:#eaf0f8;border:1px solid #cbd5e1;padding:9px 10px;text-align:left;font-weight:bold;">', html_content)
    html_content = re.sub(r'<td>', '<td style="border:1px solid #dbe2ea;padding:8px 10px;text-align:left;">', html_content)
    html_content = re.sub(r'<h1>', '<h1 style="font-size:22px;color:#17365d;">', html_content)
    html_content = re.sub(r'<h2>', '<h2 style="font-size:18px;color:#17365d;margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:6px;">', html_content)
    html_content = re.sub(r'<h3>', '<h3 style="font-size:15px;margin-top:20px;">', html_content)
    html_body = f'''<!DOCTYPE html><html><head><meta charset="utf-8"></head><body style="font-family:Arial,'Microsoft YaHei',sans-serif;color:#263238;font-size:14px;line-height:1.6;margin:16px;"><div style="max-width:1000px;margin:auto;">{html_content}</div></body></html>'''

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = sender
    msg['To'] = to
    msg.set_content(body)
    msg.add_alternative(html_body, subtype='html')

    port = int(os.environ.get('SMTP_PORT', '465'))
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.send_message(msg)


def main():
    errors = []

    # 交易日判断完全使用本地上交所日历，不再请求选股宝。
    try:
        latest_session = market_date().isoformat()
    except Exception as exc:
        message = f'本地交易日历判断失败：{type(exc).__name__}: {exc}'
        print(message)
        mail(f'【A股监控异常】{TODAY}', message)
        return 1

    if latest_session != TODAY:
        print(f'今日不是A股交易日（最近交易日：{latest_session}），跳过。')
        return 0

    # 板块和ETF分开采集，互不阻断。
    tabs = {'行业板块': [], '概念板块': []}
    plate_errors = []
    try:
        tabs, plate_errors = collect_plates()
        errors.extend(plate_errors)
    except Exception as exc:
        plate_errors.append(f'板块采集异常：{type(exc).__name__}: {exc}')
        errors.extend(plate_errors)

    etfs = []
    try:
        config = json.loads((ROOT / 'config/etfs.json').read_text(encoding='utf-8'))
        etfs, etf_errors = collect_etfs(config, TODAY)
        errors.extend(etf_errors)
    except Exception as exc:
        errors.append(f'ETF采集异常：{type(exc).__name__}: {exc}')

    snapshot = {'date': TODAY, 'tabs': tabs}
    required_tabs = ('行业板块', '概念板块')
    board_complete = (
        not plate_errors
        and all(len(tabs.get(tab, [])) == 10 for tab in required_tabs)
        and all(
            bool(plate.get('top10_stocks'))
            for tab in required_tabs
            for plate in tabs[tab][:3]
        )
    )

    folder = ROOT / 'snapshots'
    folder.mkdir(exist_ok=True)
    days, plate_hits, stock_hits = [snapshot], [], []

    if board_complete:
        # 必须有前两个实际交易日快照，才允许执行三日比较。
        calendar = xcals.get_calendar('XSHG')
        session = calendar.date_to_session(TODAY)
        prev1 = calendar.previous_session(session).date().isoformat()
        prev2 = calendar.previous_session(calendar.previous_session(session)).date().isoformat()
        required_history = [folder / f'{prev2}.json', folder / f'{prev1}.json']
        missing = [p.stem for p in required_history if not p.exists()]

        path = folder / f'{TODAY}.json'
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

        if missing:
            errors.append('历史快照不足，缺少前两个交易日：' + '、'.join(missing) + '；今日快照已保存，连续三日信号暂不判断。')
        else:
            days, plate_hits, stock_hits = compare(snapshot, folder)
            expected_dates = [prev2, prev1, TODAY]
            actual_dates = [item.get('date') for item in days]
            if actual_dates != expected_dates:
                days, plate_hits, stock_hits = [snapshot], [], []
                errors.append('历史快照日期不连续或内容不完整；连续三日信号暂不判断。')
    else:
        errors.append('行业/概念板块排名或前三板块成分股数据不完整；未保存正式板块快照，不能进行可靠的连续三日判断。')

    report = render(snapshot, etfs, errors, days, plate_hits, stock_hits)
    out = ROOT / 'reports'
    out.mkdir(exist_ok=True)
    (out / f'{TODAY}.md').write_text(report, encoding='utf-8')
    print(report)
    mail(f'【A股板块+ETF日报】{TODAY}' + ('（部分数据异常）' if errors else ''), report)
    return 0 if not errors else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print(f'任务失败：{type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)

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

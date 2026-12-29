#!/usr/bin/env python3
"""One-image daily summary (1080x1350, for sharing): builds summary/summary_<date>.html
from the day's data and Claude's analysis; scripts/summary_png.js turns it into a PNG.

Reads data/data.json, data/greeks.json, data/iv_timeseries.json,
data/study_base.json and data/manual_assessment_<date>.md (結論 and the
押し目買い・戻り売りの水準 table), plus the 答え合わせ tally (render_checks).

Usage: python scripts/render_summary.py [--data-dir data] [--out-dir summary] [--expiry 202701]

With --expiry (a month other than the front one) the image is for that month
(summary/summary_<date>_<YYMM>.html): its OI, IV, MaxPain, SQ and 大口, and the
left column is generated from the data instead of Claude's analysis, which is
written for the front month.
"""
import argparse
import html
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import render_checks
except Exception:
    render_checks = None


def _load(p):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _md_parts(path):
    """(conclusion headlines, levels rows) from the manual analysis."""
    if not os.path.exists(path):
        return [], []
    lines = open(path, encoding='utf-8').read().splitlines()
    concl, levels, mode = [], [], None
    for ln in lines:
        t = ln.strip()
        if t.startswith('結論'):
            mode = 'c'
            continue
        if t.startswith('押し目買い・戻り売りの水準'):
            mode = 'l'
            continue
        if mode == 'c':
            if t.startswith('・'):
                # the bold lead-in if the bullet starts with one, else its first sentence
                b = re.match(r'・\s*\*\*(.+?)\*\*', t)
                s = b.group(1) if b else re.split(r'(?<=。)', t[1:])[0]
                concl.append(re.sub(r'\*\*', '', s).strip())
            elif t:
                mode = None
        elif mode == 'l':
            if t.startswith('|') and not set(t) <= set('|-: '):
                cells = [c.strip().replace('**', '') for c in t.strip('|').split('|')]
                if cells[0] != '水準' and len(cells) >= 2:
                    levels.append(cells[:3])
            elif t and not t.startswith('|'):
                mode = None
    return concl[:4], levels[:5]


def _pending(path, date):
    """Deadline predictions still open on `date`: today's new 注目点 (except the
    next-day range ①) and those on the （継続中：…） line. [(origin, text, deadline)]"""
    if not os.path.exists(path):
        return []
    y = int(date[:4])
    lines = open(path, encoding='utf-8').read().splitlines()
    md = '%d/%d' % (int(date[4:6]), int(date[6:]))
    out, on = [], False
    clean = lambda t: re.sub(r'（[^（）]*）', '', t).replace('**', '').rstrip('。').strip()
    for ln in lines:
        t = ln.strip()
        if t.startswith('注目点'):
            on = True
            continue
        if not on:
            continue
        if not t.startswith('・'):
            break
        m = re.match(r'・\s*([①-⑩])\s*(.+)$', t)
        if m and '想定値幅' not in m.group(2):
            out.append((md + m.group(1), clean(m.group(2))))
            continue
        c = re.match(r'・\s*（継続中：(.+)）\s*$', t)
        if c:
            last = None
            for d, n, txt in re.findall(r'(?:(\d{1,2}/\d{1,2})の)?([①-⑩])「(.+?)」', c.group(1)):
                last = d or last
                if '想定値幅' not in txt:
                    out.append(((last or '') + n, clean(txt)))

    def deadline(txt):
        ds = re.findall(r'(\d{1,2})/(\d{1,2})', txt)
        if not ds:
            return None, (9999, 0, 0)
        mo, dy = int(ds[-1][0]), int(ds[-1][1])
        yy = y + 1 if mo < int(date[4:6]) else y
        return '%d/%d' % (mo, dy), (yy, mo, dy)
    res = [(o, t) + deadline(t) for o, t in out]
    res.sort(key=lambda r: r[3])
    return [(o, t, d) for o, t, d, _ in res]


def _bdays(d1, d2):
    """Business days after d1 up to d2 (JPX calendar, shared with extract.py)."""
    from extract import business_days_between
    return business_days_between(d1, d2)


def _next_bday(d):
    """The next JPX business day after d (a datetime)."""
    from extract import next_business_day
    return next_business_day(d)


def _range_label(date):
    """「明日」 when the next business day is the next calendar day, else 「12/28（月）」."""
    from datetime import datetime
    try:
        d = datetime.strptime(date, '%Y%m%d')
    except Exception:
        return '明日'
    n = _next_bday(d)
    if (n - d).days == 1:
        return '明日（%d/%d）' % (n.month, n.day)
    return '%d/%d（%s）' % (n.month, n.day, '月火水木金土日'[n.weekday()])

# Conditions the analysis rules do not use for direction (manual_assessment_TEMPLATE.md).
NOT_FOR_DIRECTION = {'iv_cheap'}


def _features(data_dir, date):
    """Today's option volume split and the study conditions that apply today,
    with what happened the next day in the past (data/study.json)."""
    base = (_load(os.path.join(data_dir, 'study_base.json')) or {}).get(date) or {}
    pv, cv = base.get('put_vol'), base.get('call_vol')
    st = _load(os.path.join(data_dir, 'study.json')) or {}
    conds, call_n = [], None
    for c in st.get('conds') or []:
        s1 = (c.get('stats') or {}).get('1') or {}
        if c.get('key') == 'call_day':
            call_n = s1.get('n')
        if c.get('last') != date or c.get('key') == 'call_day':
            continue
        n, p = s1.get('n') or 0, s1.get('p_dir')
        sig = n >= 20 and p is not None and p < 0.10 and c.get('key') not in NOT_FOR_DIRECTION
        name = re.sub(r'（[^）]*）', '', c['name']).replace('先物：', '先物 ')
        conds.append(dict(name=name, n=n, up=s1.get('up') or 0, dn=s1.get('dn') or 0, p=p, sig=sig,
                          off=c.get('key') in NOT_FOR_DIRECTION))
    conds.sort(key=lambda x: (not x['sig'], x['p'] if x['p'] is not None else 1))
    # 総取引代金 (yen) for Nikkei 225 options, large + mini, from data.json s03
    s03 = (_load(os.path.join(data_dir, 'data.json')) or {}).get('s03') or {}
    val = lambda k: sum(float((s03.get(t) or {}).get(k) or 0) for t in ('large', 'mini'))
    pval, cval, jv = val('put_value'), val('call_value'), val('jnet_value')
    tot = pval + cval
    return dict(put=pv, call=cv, pval=pval, cval=cval, jshare=(jv / tot * 100) if tot else None,
                val_call_gt=bool(pval and cval and cval > pval), call_n=call_n, conds=conds)


def _max_pain(oi):
    ks = sorted(oi)
    best = None
    for s in ks:
        pain = sum(v['call_oi'] * max(0, s - k) + v['put_oi'] * max(0, k - s) for k, v in oi.items())
        if best is None or pain < best[0]:
            best = (pain, s)
    return best[1] if best else None


def _raw_oi(data_dir, date, exp4):
    """{'P': {strike: (oi, chg)}, 'C': {...}} for one month from the JPX OI file, every strike
    (greeks_history only keeps a window around the index)."""
    path = os.path.join(data_dir, '%sopen_interest.xlsx' % date)
    out = {'P': {}, 'C': {}}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True)
    except Exception:
        return out
    pat = re.compile(r'([PC])%s-(\d+)' % exp4)
    for ws in wb:
        for r in ws.iter_rows(values_only=True):
            for i, c in enumerate(r):
                if isinstance(c, str):
                    m = pat.search(c.replace(' ', ''))
                    if m:
                        n = [x for x in r[i + 1:i + 6] if isinstance(x, (int, float))]
                        if len(n) >= 3:
                            out[m.group(1)][int(m.group(2))] = (int(n[1]), int(n[2]))
    return out


def build(data_dir, expiry=None):
    d = _load(os.path.join(data_dir, 'data.json')) or {}
    meta = d.get('metadata') or {}
    date = meta.get('date')
    if not date:
        return None, None
    close = meta.get('nikkei_close') or (d.get('s01') or {}).get('nikkei_close')
    vi = meta.get('vi') or (d.get('s01') or {}).get('vi')
    base = _load(os.path.join(data_dir, 'study_base.json')) or {}
    ks = sorted(k for k in base if base[k].get('close') and k < date)
    prev = base[ks[-1]]['close'] if ks else None
    chg = (close - prev) if (close and prev) else None

    g = _load(os.path.join(data_dir, 'greeks.json')) or {}
    exps = g.get('expiries') or [{}]
    front = exps[0]
    fe = front
    if expiry:
        fe = next((x for x in exps if x.get('expiry') == expiry), None)
        if not fe:
            return None, None
    ivts = _load(os.path.join(data_dir, 'iv_timeseries.json')) or {}
    exp6 = fe.get('expiry') or ''
    iv = (ivts.get('atm_iv') or {}).get(exp6, [None])[-1]
    skew = (ivts.get('skew') or {}).get(exp6, [None])[-1]
    if skew is None:
        skew = ((((ivts.get('_snapshots') or {}).get(date) or {}).get('expiries') or {}).get(exp6) or {}).get('skew_10pct')
    ind = d.get('indicators') or {}
    alt = bool(expiry) and fe is not front
    s01 = d.get('s01') or {}
    r1 = s01.get('range_1d') or {}
    # 1σ to SQ from the front month's ATM IV
    sq_lo = sq_hi = None
    # same basis as the analysis text: the IV of the strike nearest the close
    ps = fe.get('per_strike') or []
    k_iv = min(ps, key=lambda p: abs(p['strike'] - close))['iv'] if (ps and close) else None
    if k_iv and close and fe.get('T'):
        sd = close * k_iv * math.sqrt(fe['T'])
        sq_lo, sq_hi = close - sd, close + sd

    # OI around the index, front month
    rows = []
    for p in fe.get('per_strike') or []:
        k = p['strike']
        if close and abs(k - close) <= 4700 and k % 500 == 0:
            rows.append((k, p.get('put_oi') or 0, p.get('put_oi_chg') or 0,
                         p.get('call_oi') or 0, p.get('call_oi_chg') or 0))
    if alt:
        # the full strike list and day-on-day change from the OI history
        gh = _load(os.path.join(data_dir, 'greeks_history.json')) or {}
        hd = sorted(k for k in gh if k <= date)
        cur = ((gh.get(date) or {}).get('oi') or {}).get(exp6[2:]) or {}
        prv = ((gh.get(hd[-2]) or {}).get('oi') or {}).get(exp6[2:]) or {} if len(hd) > 1 else {}
        oi_all = {int(k): v for k, v in cur.items()}
        if oi_all:
            rows = []
            for k, v in oi_all.items():
                if close and abs(k - close) <= 4700 and k % 500 == 0:
                    pv = prv.get(str(k)) or {}
                    rows.append((k, v['put_oi'], v['put_oi'] - (pv.get('put_oi') or 0) if pv else 0,
                                 v['call_oi'], v['call_oi'] - (pv.get('call_oi') or 0) if pv else 0))
    rows.sort(reverse=True)

    concl, levels = _md_parts(os.path.join(data_dir, 'manual_assessment_%s.md' % date))
    max_pain = ind.get('max_pain')
    sq_label, days_to_sq = meta.get('sq_label', ''), meta.get('days_to_sq')
    if alt:
        from datetime import datetime
        y, m = int(exp6[:4]), int(exp6[4:])
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from extract import sq_date
        sq = sq_date(y, m)
        sq_label = '%d月SQ（%d/%d）' % (m, sq.month, sq.day)
        days_to_sq = _bdays(datetime.strptime(date, '%Y%m%d'), sq)
        concl, levels = [], []
        if oi_all:
            max_pain = _max_pain(oi_all)
            tot = sum(v['call_oi'] + v['put_oi'] for v in oi_all.values())
            fo = ((gh.get(date) or {}).get('oi') or {}).get((front.get('expiry') or '')[2:]) or {}
            ftot = sum(v['call_oi'] + v['put_oi'] for v in fo.values())
            tp = sorted(((v['put_oi'], k) for k, v in oi_all.items() if k <= close), reverse=True)[:2]
            tc = sorted(((v['call_oi'], k) for k, v in oi_all.items() if k >= close), reverse=True)[:3]
            lab = fe.get('label', '')
            concl.append('%sの建玉は計%s枚%s。' % (lab, format(tot, ','),
                         ('（%sの約%d%%）' % (front.get('label', ''), round(tot / ftot * 100))) if ftot else ''))
            if False and tp:
                concl.append('プットの壁は%s。' % '・'.join('P%s（%s）' % (format(k, ','), format(v, ',')) for v, k in tp))
            if False and tc:
                concl.append('コールの壁は%s。' % '・'.join('C%s（%s）' % (format(k, ','), format(v, ',')) for v, k in tc))
            fiv = (ivts.get('atm_iv') or {}).get(front.get('expiry') or '', [None])[-1]
            if iv and fiv:
                concl.append('ATM IVは%.1f%%で、%s（%.1f%%）より%.1fpt%s。' % (iv, front.get('label', ''), fiv, abs(iv - fiv), '低い' if iv < fiv else '高い'))
            nc = max((r for r in rows if r[0] >= close), key=lambda r: r[3], default=None)
            npt = max((r for r in rows if r[0] <= close), key=lambda r: r[1], default=None)
            if nc:
                levels.append(['上の壁（近く）', 'C%s（%s）' % (format(nc[0], ','), format(nc[3], ','))])
            if npt:
                levels.append(['下の壁（近く）', 'P%s（%s）' % (format(npt[0], ','), format(npt[1], ','))])
            levels.append(['MaxPain', format(max_pain, ',')])
            ups = sorted(((max(v['put_oi'] - ((prv.get(str(k)) or {}).get('put_oi') or 0), v['call_oi'] - ((prv.get(str(k)) or {}).get('call_oi') or 0)), k)
                          for k, v in oi_all.items() if prv.get(str(k))), reverse=True)[:1]
            if ups and ups[0][0] > 0:
                k = ups[0][1]; v = oi_all[k]; pv = prv[str(k)]
                pc, cc = v['put_oi'] - pv['put_oi'], v['call_oi'] - pv['call_oi']
                levels.append(['前日比で最も増えた', ('C%s %+d' % (format(k, ','), cc)) if cc >= pc else ('P%s %+d' % (format(k, ','), pc))])
    ck = render_checks.build(data_dir) if render_checks else None
    blocks = []
    ob = _load(os.path.join(data_dir, 'opt_blocks.json')) or {}
    if date in (ob.get('days') or {}):
        RET = ('ＳＢＩ', 'SBI', '楽天', 'ｅスマート', 'マネックス', '松井', 'カブコム')
        _tot = lambda b: sum(int(x.get('vol') or 0) for x in (b.get('a') or []) + (b.get('b') or []) if not any(r in x['broker'] for r in RET))
        bl = [b for b in ob['days'][date].get('blocks') or [] if b.get('exp') == exp6[2:]]
        for b in sorted(bl, key=lambda b: -_tot(b))[:3]:
            def _leg(side):
                return sorted((x for x in (b.get(side) or []) if not any(r in x['broker'] for r in RET)),
                              key=lambda x: -(x.get('vol') or 0))
            def _names(ls, n=2):
                t = '・'.join('%s %s' % (x['broker'].replace('証券', '').replace('クリアリン', '').replace('グループ', '').replace('・ホンコン', ''),
                                         format(int(x.get('vol') or 0), ',')) for x in ls[:n])
                return t + (' 他%d社' % (len(ls) - n) if len(ls) > n else '')
            la, lb = _leg('a'), _leg('b')
            if b.get('kind') == 'pair' and la and lb:
                who = '%s ⇔ %s' % (_names(la, 1), _names(lb, 2))
            else:
                who = _names(la + lb, 2)
            oi_chg = b.get('chg')
            blocks.append((b['side'], b['k'], _tot(b), who, ('建玉 %+d' % oi_chg) if oi_chg is not None else ''))
    shown = {r[0] for r in rows}
    outside = []
    for m in d.get('s05') or []:
        if not isinstance(m, dict) or not m.get('change'):
            continue
        same = ('20' + str(m.get('expiry'))) == fe.get('expiry')
        if not (same and m.get('strike') in shown):
            outside.append((m['type'], str(m['expiry']), m['strike'], m['change'], m.get('oi')))
    # grouped by month: the image's month first, then the others in order; two per month, six in all
    me = fe.get('expiry', '')[2:]
    grp = []
    for ex in sorted({o[1] for o in outside}, key=lambda x: (x != me, x)):
        grp += sorted((o for o in outside if o[1] == ex), key=lambda x: -abs(x[3]))[:2]
    outside = grp[:6] if alt else grp[:4]
    top3 = None
    raw = _raw_oi(data_dir, date, exp6[2:])
    if raw['P'] and raw['C']:
        top3 = (sorted(((v[0], k, v[1]) for k, v in raw['P'].items()), reverse=True)[:3],
                sorted(((v[0], k, v[1]) for k, v in raw['C'].items()), reverse=True)[:3])
    info = dict(pending=_pending(os.path.join(data_dir, 'manual_assessment_%s.md' % date), date) if not alt else [], feat=_features(data_dir, date) if not alt else None, top3=top3, outside=outside, blocks=blocks, date=date, label=meta.get('date_formatted', date), close=close, chg=chg,
                pct=(chg / prev * 100) if chg is not None else None, vi=vi, iv=iv, skew=skew,
                days_to_sq=days_to_sq, sq_label=sq_label, alt=alt,
                exp_label=fe.get('label', ''), max_pain=max_pain,
                r1=r1, sq_lo=sq_lo, sq_hi=sq_hi, rows=rows, concl=concl, levels=levels, ck=ck)
    return date, _html(info)


def _n(x, d=0):
    return '—' if x is None else format(round(x, d) if d else int(round(x)), ',')


def _html(i):
    e = html.escape
    up = (i['chg'] or 0) >= 0
    col = '#c2410c' if up else '#1d4ed8'
    chg = ('%s%s（%+.2f%%）' % ('+' if i['chg'] >= 0 else '−', format(abs(int(round(i['chg']))), ','), i['pct'])) if i['chg'] is not None else ''
    mx = max([max(r[1], r[3]) for r in i['rows']] or [1])
    spot = i['close'] or 0
    bars, spot_done = '', False
    k_of = lambda v: ('%.1fk' % (v / 1000)) if v >= 1000 else str(v)
    # scale to the 3rd-largest bar so one huge strike (P/C 60,000) does not
    # flatten the other walls; bars past the scale are clipped, with the number shown
    vals = sorted([v for r in i['rows'] for v in (r[1], r[3]) if v], reverse=True)
    mx = (vals[2] if len(vals) > 2 else (vals[0] if vals else 1)) * 1.15
    top_p = set(r[0] for r in sorted(i['rows'], key=lambda r: -r[1])[:3])
    top_c = set(r[0] for r in sorted(i['rows'], key=lambda r: -r[3])[:3])
    for k, p, pc, c, cc in i['rows']:
        if not spot_done and spot and k < spot:
            bars += '<div class="sp"><span>日経平均 %s</span></div>' % format(int(round(spot)), ',')
            spot_done = True
        big_p, big_c = k in top_p and p > 0, k in top_c and c > 0
        bars += ('<div class="br"><div class="pl"><span class="dv">%s</span><i style="width:%.1f%%">%s</i></div>'
                 '<div class="k">%s</div><div class="cl"><i style="width:%.1f%%">%s</i><span class="dv">%s</span></div></div>'
                 % (('%+d' % pc) if abs(pc) >= 200 else '', min(100, p / mx * 100), ('<b>%s</b>' % k_of(p)) if big_p else '',
                    format(k, ','), min(100, c / mx * 100), ('<b>%s</b>' % k_of(c)) if big_c else '',
                    ('%+d' % cc) if abs(cc) >= 200 else ''))
    concl = ''.join('<li>%s</li>' % e(s) for s in i['concl']) or '<li>Claudeの分析はまだありません</li>'
    ttl = ('日経225オプション 日次サマリー（%s）' % i['exp_label']) if i['alt'] else '日経225オプション 日次サマリー'
    h3l = ('%sの要点（データから自動作成）' % i['exp_label']) if i['alt'] else 'Claudeの分析（結論）'
    lv = ''.join('<tr><td class="n">%s</td><td class="p">%s</td></tr>' % (e(r[0]), e(r[1])) for r in i['levels'])
    bk = ''.join('<tr><td class="n"><span style="color:%s;font-weight:700">%s%s</span> 大口計%s枚%s<br><small>%s</small></td></tr>'
                 % ('#b91c1c' if sd == 'P' else '#1d4ed8', sd, format(k, ','), format(lots, ','),
                    ('<small>　%s</small>' % e(vd)) if vd else '', e(who)) for sd, k, lots, who, vd in i['blocks'])
    oh, last = '', None
    for t, ex, k, c, oi in i['outside']:
        oh += ('<div class="ox"><span class="om">%s</span><b style="color:%s">%s%s</b> <b>%s</b><span> 建玉 %s</span></div>'
               % (('%d月限' % int(ex[2:])) if ex != last else '', '#b91c1c' if t == 'P' else '#1d4ed8', t, format(k, ','),
                  format(c, '+,'), format(int(oi or 0), ',')))
        last = ex
    t3, t3r = '', ''
    if i.get('top3') and not i['alt']:
        P, C = i['top3']
        f = lambda xs, sd: '・'.join('<b class="%s">%s</b><span>（%s）</span>' % (sd.lower(), format(k, ','), format(v, ',')) for v, k, _ in xs)
        t3r = ('<div class="oxh">建玉の多い行使価格 top3（%s・全行使価格）</div><div class="t3r"><i class="p">P</i> %s</div><div class="t3r"><i class="c">C</i> %s</div>'
               % (e(i['exp_label']), f(P, 'P'), f(C, 'C')))
    if i.get('top3') and i['alt']:
        P, C = i['top3']
        t3 = ('<h3 style="margin-top:20px">建玉の多い行使価格 top3（%s）</h3><table class="t3"><tr><th>プット</th><th>コール</th></tr>%s</table>'
              % (e(i['exp_label']), ''.join('<tr><td><b class="p">P%s</b> %s枚</td><td><b class="c">C%s</b> %s枚</td></tr>'
                                             % (format(P[j][1], ','), format(P[j][0], ','), format(C[j][1], ','), format(C[j][0], ','))
                                             for j in range(min(len(P), len(C))))))
    if i['alt']:
        pass
    ck = i['ck']
    ft_h = ''
    fe = i.get('feat')
    if fe and fe['pval'] and fe['cval']:
        oku = lambda v: format(int(round(v / 1e8)), ',') + '億円'
        hl = '<b class="cg">コール＞プット</b>' if fe['val_call_gt'] else ''
        js = ('<small>（うちJ-NET %d%%）</small>' % round(fe['jshare'])) if fe['jshare'] is not None else ''
        rows = ''.join('<div class="fr%s"><span class="fn">%s%s</span><span class="fs">翌日 上げ%d・下げ%d<small>（%d日）</small></span></div>'
                       % (' sg' if c['sig'] else '', '★' if c['sig'] else '', e(c['name']) + ('<small>※方向に使わない</small>' if c['off'] else ''),
                          c['up'], c['dn'], c['n']) for c in fe['conds'][:4])
        ft_h = ('<div class="oxh">今日の特徴（上げ・下げ＝過去の翌日に大きく動いた回数）</div>'
                '<div class="fv">取引代金 <b class="p">P %s</b> / <b class="c">C %s</b>%s%s</div>%s'
                % (oku(fe['pval']), oku(fe['cval']), js, hl, rows))
    pd_h = ''
    pend = i.get('pending') or []
    if pend:
        pd_h = ('<div class="oxh">判定待ちの予想（期限の近い順・左は出した日）</div>'
                + ''.join('<div class="pd"><span class="po">%s</span><span class="pt">%s</span></div>'
                          % (e(o), e(t)) for o, t, d in pend)
                + '<div class="pd pm" data-total="%d"></div>' % len(pend))
    cks = ('答え合わせ（これまで）　<b class="h">○%d</b> <b class="pt">△%d</b> <b class="m">×%d</b>　的中率 <b>%s%%</b>'
           % (ck['count']['hit'], ck['count']['part'], ck['count']['miss'], ck['score'])) if ck else ''
    r1 = i['r1']
    return """<!doctype html><html lang="ja"><head><meta charset="utf-8"><title>JPX summary %(date)s</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1350px;background:#f6f3ee;color:#1c1917;font-family:'IPAPGothic','IPAGothic','Noto Sans CJK JP',sans-serif;padding:44px 52px}
.hd{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid #1c1917;padding-bottom:16px}
.hd .t{font-size:26px;color:#57534e}.hd .d{font-size:40px;font-weight:700}
.px{display:flex;align-items:baseline;gap:22px;margin:22px 0 6px}
.px .v{font-size:84px;font-weight:700;letter-spacing:-1px}.px .c{font-size:36px;font-weight:700;color:%(col)s}
.sub{font-size:24px;color:#57534e}
.kp{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:22px 0}
.kp div{background:#fff;border:1px solid #e7e5e4;border-radius:12px;padding:12px 14px}
.kp span{display:block;font-size:19px;color:#78716c}.kp b{font-size:32px}
.rg{display:flex;gap:12px;margin-bottom:22px}.rg div{flex:1;background:#1c1917;color:#fafaf9;border-radius:12px;padding:14px 18px;font-size:22px}
.rg b{font-size:32px;display:block;margin-top:2px}
.cols{display:grid;grid-template-columns:1.25fr 1fr;gap:26px;align-items:start}
h3{font-size:24px;margin-bottom:10px;border-left:8px solid #1c1917;padding-left:10px}
ul{list-style:none}li{font-size:25px;line-height:1.45;padding:6px 0 6px 26px;position:relative;border-bottom:1px dashed #d6d3d1}
li:before{content:'●';position:absolute;left:0;top:10px;font-size:16px;color:%(col)s}
table{width:100%%;border-collapse:collapse;margin-top:14px}td{font-size:23px;padding:6px 4px;border-bottom:1px solid #e7e5e4}
td.n{color:#57534e;white-space:nowrap}td.p{font-weight:700;text-align:right;white-space:nowrap}
.br{display:grid;grid-template-columns:1fr 96px 1fr;align-items:center;height:27px}
.br .k{text-align:center;font-size:20px;color:#57534e}.br.at .k{background:#fbbf24;color:#1c1917;font-weight:700;border-radius:6px}
.pl,.cl{position:relative;height:20px;display:flex;align-items:center}.pl{justify-content:flex-end}
.pl i{display:flex;align-items:center;justify-content:flex-start;height:20px;background:#dc6b6b;border-radius:3px 0 0 3px;font-style:normal}.cl i{display:flex;align-items:center;justify-content:flex-end;height:20px;background:#5b8fd9;border-radius:0 3px 3px 0;font-style:normal}
.pl i b,.cl i b{font-size:16px;color:#fff;padding:0 5px;white-space:nowrap}
.sp{position:relative;height:22px;display:flex;align-items:center;justify-content:center}.sp:before{content:'';position:absolute;left:0;right:0;top:50%%;border-top:2px dashed #d97706}.sp span{position:relative;background:#f6f3ee;color:#b45309;font-size:17px;font-weight:700;padding:0 8px}

.oxh{font-size:17px;color:#57534e;margin:10px 0 2px;border-top:1px solid #d6d3d1;padding-top:6px}.ox{font-size:19px;padding:1px 0;display:flex;align-items:baseline;gap:6px}.ox span{font-size:16px;color:#57534e}.ox .om{width:62px;flex:none;font-weight:700;color:#1c1917}
.t3r{font-size:19px;padding:1px 0;white-space:nowrap}.t3r span{font-size:15px;color:#57534e}.t3r b.p,.t3r i.p{color:#b91c1c}.t3r b.c,.t3r i.c{color:#1d4ed8}.t3r i{font-style:normal;font-weight:700;margin-right:4px}
table.t3{margin-top:4px}table.t3 th{font-size:18px;color:#57534e;font-weight:400;text-align:left;padding:2px 4px;border-bottom:1px solid #d6d3d1}table.t3 td{font-size:22px;padding:5px 4px}table.t3 b.p{color:#b91c1c}table.t3 b.c{color:#1d4ed8}
table.bk td{border-bottom:1px solid #e7e5e4;font-size:22px;padding:6px 4px;line-height:1.35}table.bk small{font-size:17px;color:#57534e}
.dv{font-size:16px;color:#44403c;padding:0 5px;white-space:nowrap}
.lg{display:flex;justify-content:space-between;font-size:15px;color:#78716c;margin:4px 0;white-space:nowrap;gap:6px}
.fv{font-size:19px;padding:2px 0;white-space:nowrap}.fv small{font-size:14px;color:#78716c}.fv b.p{color:#b91c1c}.fv b.c{color:#1d4ed8}.fv b.cg{display:inline-block;margin-left:6px;background:#1d4ed8;color:#fff;border-radius:5px;padding:0 6px;font-size:16px}
.fr{display:flex;justify-content:space-between;gap:6px;font-size:17px;padding:1px 0;color:#44403c}.fr .fs{white-space:nowrap}.fr small{font-size:13px;color:#78716c;margin-left:3px}.fr.sg{color:#1c1917;font-weight:700}
.pd{display:flex;gap:6px;font-size:16px;padding:1px 0;align-items:baseline}.pd .po{flex:none;width:56px;color:#78716c;font-size:14px}.pd .pt{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.3}.pd .pl2{flex:none;font-weight:700;white-space:nowrap}.pd.pm{color:#78716c;font-size:14px;padding-left:62px}
.ft{position:absolute;left:52px;right:52px;bottom:36px;display:flex;justify-content:space-between;font-size:20px;color:#57534e;border-top:2px solid #1c1917;padding-top:12px}
.ft b.h{color:#16a34a}.ft b.pt{color:#d97706}.ft b.m{color:#dc2626}
</style></head><body>
<div class="hd"><div><div class="t">%(ttl)s</div><div class="d">%(label)s</div></div>
<div class="t">%(sq_label)s まで%(dsq)s営業日</div></div>
<div class="px"><div class="v">%(close)s</div><div class="c">%(chg)s</div></div>
<div class="sub">日経平均 終値</div>
<div class="kp"><div><span>日経VI</span><b>%(vi)s</b></div><div><span>ATM IV（%(exp)s）</span><b>%(iv)s</b></div>
<div><span>スキュー</span><b>%(skew)s</b></div><div><span>MaxPain</span><b>%(mp)s</b></div>
<div><span>建玉の壁</span><b style="font-size:22px;line-height:1.25;display:block">P %(pw)s<br>C %(cw)s</b></div></div>
<div class="rg"><div>%(r1lbl)sの想定値幅（日経VIから）<b>%(r1lo)s 〜 %(r1hi)s</b></div><div>SQまでの想定レンジ（1σ）<b>%(sqlo)s 〜 %(sqhi)s</b></div></div>
<div class="cols"><div id="lc"><h3>%(h3l)s</h3><ul>%(concl)s</ul>%(t3)s<table>%(lv)s</table>%(bkh)s%(t3r)s<div id="ftr">%(feat)s</div></div>
<div><h3>建玉の分布（%(exp)s）</h3><div class="lg"><span>◀ プット</span><span>白字＝建玉 上位3（k＝千枚）／外＝前日比</span><span>コール ▶</span></div>%(bars)s%(ohh)s<div id="pdr">%(pend)s</div></div></div>
<div class="ft"><span>データ：日本取引所グループ（建玉残高・J-NET手口・理論価格）、日経VI：日本経済新聞社</span><span>投資助言ではありません</span></div>
<script>
// Fit both columns above the footer without dropping 今日の特徴 or 判定待ち:
// the left column tightens its text step by step; the right column trims the
// farthest strikes from the OI chart.
(function(){var ft=document.querySelector('.ft');if(!ft)return;var lim=function(){return ft.getBoundingClientRect().top-6;};
 var lc=document.getElementById('lc');
 if(lc){var over=function(){return lc.getBoundingClientRect().bottom>lim();};
  var css=function(sel,st){lc.querySelectorAll(sel).forEach(function(x){for(var k in st)x.style[k]=st[k];});};
  var steps=[
   function(){css('li',{fontSize:'23px',paddingTop:'4px',paddingBottom:'4px'});},
   function(){css('table:not(.bk) td',{fontSize:'21px',paddingTop:'4px',paddingBottom:'4px'});css('table',{marginTop:'8px'});},
   function(){css('table.bk td',{fontSize:'19px',paddingTop:'3px',paddingBottom:'3px',lineHeight:'1.25'});css('table.bk small',{fontSize:'15px'});css('h3',{marginTop:'',marginBottom:'6px'});lc.querySelectorAll('h3').forEach(function(h,i){if(i)h.style.marginTop='12px';});},
   function(){css('li',{fontSize:'21px',lineHeight:'1.35',paddingTop:'3px',paddingBottom:'3px'});},
   function(){css('table:not(.bk) td',{fontSize:'19px',paddingTop:'3px',paddingBottom:'3px'});css('.oxh',{marginTop:'6px',paddingTop:'4px'});},
   function(){css('li',{fontSize:'19px'});css('.fr',{fontSize:'15px'});css('.t3r',{fontSize:'17px'});}];
  for(var i=0;i<steps.length&&over();i++)steps[i]();
  // last resort: fewer conclusion lines, then fewer feature rows
  while(over()){var l=lc.querySelectorAll('li');if(l.length<=3)break;l[l.length-1].remove();}
  while(over()){var fr=lc.querySelectorAll('.fr');if(!fr.length)break;fr[fr.length-1].remove();}}
 var r=document.getElementById('pdr');
 if(r){var rc=r.parentNode,ov=function(){return rc.getBoundingClientRect().bottom>lim();},top=true;
  while(ov()){var br=rc.querySelectorAll('.br');if(br.length<=11)break;(top?br[0]:br[br.length-1]).remove();top=!top;}
  var pm=r.querySelector('.pm');
  if(pm){var tot=+pm.dataset.total,fit=function(){var k=r.querySelectorAll('.pd:not(.pm)').length;pm.textContent=tot>k?('ほか'+(tot-k)+'件'):'';pm.style.display=tot>k?'':'none';};
   fit();while(ov()){var p=r.querySelectorAll('.pd:not(.pm)');if(p.length<=1)break;p[p.length-1].remove();fit();}}}
})();
</script>
</body></html>""" % dict(
        ttl=e(ttl), h3l=e(h3l), date=e(i['date']), label=e(i['label']), sq_label=e(i['sq_label']), dsq=i['days_to_sq'] or '—',
        close=_n(i['close']), chg=chg, col=col, vi=('%.1f' % i['vi']) if i['vi'] else '—',
        iv=('%.1f%%' % i['iv']) if i['iv'] else '—', skew=('%.1fpt' % i['skew']) if i['skew'] is not None else '—',
        exp=e(i['exp_label']), mp=_n(i['max_pain']),
        pw=_n(max(i['rows'], key=lambda r: r[1])[0]) if i['rows'] else '—',
        cw=_n(max(i['rows'], key=lambda r: r[3])[0]) if i['rows'] else '—',
        r1lbl=e(_range_label(i['date'])), r1lo=_n(r1.get('low')), r1hi=_n(r1.get('high')), sqlo=_n(i['sq_lo']), sqhi=_n(i['sq_hi']),
        pend=pd_h, feat=ft_h, concl=concl, lv=lv, bars=bars, ck=cks, t3=t3, t3r=t3r,
        ohh=('<div class="oxh">グラフの外の大きな動き（前日比±300枚以上・限月別）</div>%s' % oh) if oh else '',
        bkh=('<h3 style="margin-top:22px">今日の大口（J-NET）<span style="font-size:14px;font-weight:400;color:#6b6b6b;margin-left:10px">⇔＝売りと買いの相手どうし</span></h3><table class="bk">%s</table>' % bk) if bk else '')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data-dir', default='data')
    ap.add_argument('--out-dir', default='summary')
    ap.add_argument('--expiry', help='YYYYMM of a non-front month, e.g. 202701')
    a = ap.parse_args()
    date, h = build(a.data_dir, a.expiry)
    if not h:
        print('[summary] no data')
        return 1
    os.makedirs(a.out_dir, exist_ok=True)
    out = os.path.join(a.out_dir, ('summary_%s_%s.html' % (date, a.expiry[2:])) if a.expiry else ('summary_%s.html' % date))
    with open(out, 'w', encoding='utf-8') as f:
        f.write(h)
    print(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())

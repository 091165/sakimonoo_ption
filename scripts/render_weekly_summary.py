#!/usr/bin/env python3
"""Weekly one-image summary (1080x1350): who holds what, from JPX's weekly
participant OI reports (参加者別建玉), compared with the week before.

Sources:
  data/YYYYMMDD_indexfut_oi_by_tp.xlsx  futures, net long/short by participant
  data/YYYYMMDD_nk225op_oi_by_tp.xlsx   Nikkei 225 options (front month), the
                                        few strikes around that week's ATM
The previous week's files are read from git history (the data dir keeps only
the newest week). Online retail brokers (SBI, 楽天, ...) are left out.

Usage: python scripts/render_weekly_summary.py [--data-dir data] [--out-dir summary]
then:  node scripts/summary_png.js summary/weekly_YYYYMMDD.html
"""
import argparse
import glob
import html
import os
import re
import subprocess
import sys
import tempfile

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract as _ex            # noqa: E402  extract_s09_futures
import extract_opt_weekly as _ow  # noqa: E402  parse_opt_weekly

RETAIL = ('ＳＢＩ', 'SBI', '楽天', 'ｅスマート', 'マネックス', '松井', 'カブコム')
FUT = (('nk225_large', 'ラージ'), ('nk225_mini', 'mini'), ('topix', 'TOPIX'))


def _short(n):
    for a, b in (('証券', ''), ('クリアリン', ''), ('グループ', ''), ('・ホンコン', ''), ('ＭＵＦＧ', 'MUFG')):
        n = n.replace(a, b)
    return n


def _retail(n):
    return any(r in n for r in RETAIL)


def _latest(data_dir, suffix):
    fs = sorted(glob.glob(os.path.join(data_dir, '*' + suffix)))
    return fs[-1] if fs else None


def _prev_from_git(repo, date, suffix, data_dir='data'):
    """The newest weekly file dated before `date`: from the data dir when it
    is still there, else from git history (written to a temp file)."""
    local = sorted(f for f in glob.glob(os.path.join(data_dir, '*' + suffix))
                   if re.search(r'(\d{8})', os.path.basename(f)).group(1) < date)
    if local:
        return re.search(r'(\d{8})', os.path.basename(local[-1])).group(1), local[-1]
    try:
        names = subprocess.check_output(['git', '-C', repo, 'log', '--all', '--name-only', '--format=',
                                         '--', 'data/*' + suffix], text=True).split()
    except Exception:
        return None
    dates = sorted({re.search(r'(\d{8})', n).group(1) for n in names if re.search(r'(\d{8})', n)})
    older = [d for d in dates if d < date]
    if not older:
        return None
    path = 'data/%s%s' % (older[-1], suffix)
    c = subprocess.check_output(['git', '-C', repo, 'log', '--all', '-1', '--format=%H', '--', path], text=True).strip()
    for rev in (c, c + '^'):
        try:
            blob = subprocess.check_output(['git', '-C', repo, 'show', '%s:%s' % (rev, path)], stderr=subprocess.DEVNULL)
            break
        except subprocess.CalledProcessError:
            blob = None
    if not blob:
        return None
    f = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    f.write(blob)
    f.close()
    return older[-1], f.name


def _fut(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    return _ex.extract_s09_futures(wb)


def _pos(fut, key):
    """{broker: net} (+ long / − short) for one product."""
    d = (fut or {}).get(key) or {}
    out = {}
    for x in d.get('buyers') or []:
        out[x['name']] = out.get(x['name'], 0) + x['volume']
    for x in d.get('sellers') or []:
        out[x['name']] = out.get(x['name'], 0) - x['volume']
    return out


def _stance(p, c):
    if p > 0 and c < 0:
        return '下向き', 'プット買い越し＋コール売り越し'
    if p < 0 and c > 0:
        return '上向き', 'プット売り越し＋コール買い越し'
    if p > 0 and c > 0:
        return '大きな変動待ち', 'プット・コールとも買い越し'
    if p < 0 and c < 0:
        return 'レンジ待ち', 'プット・コールとも売り越し'
    return '—', ''


def build(data_dir, repo):
    fpath = _latest(data_dir, '_indexfut_oi_by_tp.xlsx')
    opath = _latest(data_dir, '_nk225op_oi_by_tp.xlsx')
    if not fpath or not opath:
        return None, None
    date = re.search(r'(\d{8})', os.path.basename(opath)).group(1)
    fut = _fut(fpath)
    opt = _ow.parse_opt_weekly(opath)
    pf = _prev_from_git(repo, date, '_indexfut_oi_by_tp.xlsx', data_dir)
    po = _prev_from_git(repo, date, '_nk225op_oi_by_tp.xlsx', data_dir)
    pfut = _fut(pf[1]) if pf else None
    popt = _ow.parse_opt_weekly(po[1]) if po else None
    prev_date = (pf or po or (None,))[0]

    futs = []
    for key, label in FUT:
        d = fut.get(key) or {}
        pd = (pfut or {}).get(key) or {}
        cur, prv = _pos(fut, key), _pos(pfut, key)
        rows = sorted(((n, v) for n, v in cur.items() if not _retail(n)), key=lambda x: x[1])
        sell = [(n, v, v - prv.get(n, 0) if pfut else None) for n, v in rows[:3] if v < 0]
        buy = [(n, v, v - prv.get(n, 0) if pfut else None) for n, v in rows[::-1][:3] if v > 0]
        on, pon = d.get('overseas_net'), pd.get('overseas_net')
        futs.append({'label': label, 'net': on, 'chg': (on - pon) if (on is not None and pon is not None) else None,
                     'sell': sell, 'buy': buy})

    parts = []
    pp = (popt or {}).get('participants') or {}
    for n, v in (opt.get('participants') or {}).items():
        if _retail(n) or v.get('cat') == 'domestic' and abs(v['put']) + abs(v['call']) < 1500:
            continue
        p, c = v['put'], v['call']
        if abs(p) + abs(c) < 800:
            continue
        st = _stance(p, c)
        q = pp.get(n)
        parts.append({'name': n, 'put': p, 'call': c, 'stance': st,
                      'prev': _stance(q['put'], q['call'])[0] if q else None})
    parts.sort(key=lambda x: -(abs(x['put']) + abs(x['call'])))
    parts = parts[:6]

    notable = [x for x in (opt.get('notable') or []) if not _retail(x['broker'])][:6]
    strikes = sorted(int(k) for k in (opt.get('strikes') or {}))
    pstrikes = sorted(int(k) for k in ((popt or {}).get('strikes') or {}))
    return date, _html(dict(date=date, as_of=opt.get('as_of', date), prev_date=prev_date, futs=futs,
                            parts=parts, notable=notable, strikes=strikes, pstrikes=pstrikes))


def _n(v):
    return '—' if v is None else format(int(round(v)), ',')


def _s(v):
    return '' if v is None else format(int(round(v)), '+,').replace('-', '−')


def _html(i):
    e = html.escape
    md = lambda d: '%d/%d' % (int(d[4:6]), int(d[6:])) if d else '—'
    kp = ''
    for f in i['futs']:
        col = '#b91c1c' if (f['net'] or 0) < 0 else '#15803d'
        kp += ('<div><span>%s 海外勢のネット</span><b style="color:%s">%s</b><em>前週比 %s</em></div>'
               % (f['label'], col, ('+' if (f['net'] or 0) > 0 else '') + _n(f['net']).replace('-', '−'), _s(f['chg']) or '—'))
    ft = ''
    for f in i['futs'][:2]:
        rows = ''.join('<tr><td>%s</td><td class="r neg">%s</td><td class="r c">%s</td></tr>'
                       % (e(_short(n)), _n(v).replace('-', '−'), _s(c)) for n, v, c in f['sell'])
        rows += ''.join('<tr><td>%s</td><td class="r pos">+%s</td><td class="r c">%s</td></tr>'
                        % (e(_short(n)), _n(v), _s(c)) for n, v, c in f['buy'])
        ft += ('<div><h4>%s（売り越し上位・買い越し上位）</h4><table><tr><th>参加者</th><th class="r">ネット</th><th class="r">前週比</th></tr>%s</table></div>'
               % (f['label'], rows))
    pr = ''
    for x in i['parts']:
        col = '#b91c1c' if x['stance'][0] == '下向き' else '#15803d' if x['stance'][0] == '上向き' else '#57534e'
        pr += ('<tr><td>%s</td><td class="r">%s</td><td class="r">%s</td><td><b style="color:%s">%s</b><br><small>%s</small></td><td><small>%s</small></td></tr>'
               % (e(_short(x['name'])), ('+' if x['put'] > 0 else '') + _n(x['put']).replace('-', '−'),
                  ('+' if x['call'] > 0 else '') + _n(x['call']).replace('-', '−'), col, x['stance'][0], e(x['stance'][1]),
                  e(x['prev'] or '—')))
    nt = ''.join('<li><b class="%s">%s%s</b>　%s %s %s</li>'
                 % ('p' if x['side'] == 'put' else 'c', 'P' if x['side'] == 'put' else 'C', format(int(x['strike']), ','),
                    e(_short(x['broker'])), '買い越し' if x['dir'] == 'long' else '売り越し', format(int(x['qty']), ','))
                 for x in i['notable'])
    rng = lambda ks: ('%s〜%s' % (format(ks[0], ','), format(ks[-1], ','))) if ks else '—'
    return """<!doctype html><html lang="ja"><head><meta charset="utf-8"><title>JPX weekly %(date)s</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1350px;background:#f3f1ec;color:#1c1917;font-family:'IPAPGothic','IPAGothic','Noto Sans CJK JP',sans-serif;padding:44px 52px;position:relative}
.hd{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid #1c1917;padding-bottom:14px}
.hd .t{font-size:26px;color:#57534e}.hd .d{font-size:40px;font-weight:700}
.kp{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:20px 0 18px}
.kp div{background:#fff;border:1px solid #e7e5e4;border-radius:12px;padding:12px 14px}
.kp span{display:block;font-size:19px;color:#78716c}.kp b{font-size:36px;display:block}.kp em{font-style:normal;font-size:19px;color:#57534e}
h3{font-size:25px;margin:6px 0 10px;border-left:8px solid #1c1917;padding-left:10px}
h3 small{font-size:18px;color:#78716c;font-weight:400;margin-left:8px}
h4{font-size:19px;color:#57534e;margin-bottom:4px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:22px;margin-bottom:18px}
table{width:100%%;border-collapse:collapse}td,th{font-size:21px;padding:5px 4px;border-bottom:1px solid #e7e5e4;text-align:left}
th{font-size:17px;color:#78716c;font-weight:400}.r{text-align:right}.neg{color:#b91c1c;font-weight:700}.pos{color:#15803d;font-weight:700}.c{color:#57534e;font-size:18px}
small{font-size:16px;color:#57534e}
.op td{font-size:22px;padding:7px 4px}
ul{list-style:none;display:grid;grid-template-columns:1fr 1fr;gap:2px 22px;margin-top:4px}li{font-size:21px;padding:5px 0;border-bottom:1px dashed #d6d3d1}
b.p{color:#b91c1c}b.c{color:#1d4ed8}
.ft{position:absolute;left:52px;right:52px;bottom:30px;font-size:16px;color:#57534e;border-top:2px solid #1c1917;padding-top:10px;line-height:1.5}
</style></head><body>
<div class="hd"><div><div class="t">日経225 週次サマリー（参加者別建玉）</div><div class="d">%(asof)s時点</div></div>
<div class="t">前週：%(pd)s時点と比較</div></div>
<div class="kp">%(kp)s</div>
<h3>先物：大きく張っている参加者<small>ネット＝買い建て−売り建て（枚）</small></h3>
<div class="two">%(ft)s</div>
<h3>オプション（期近）：社ごとの向き<small>%(rng)s の合計／前週は %(prng)s</small></h3>
<table class="op"><tr><th>参加者</th><th class="r">プット</th><th class="r">コール</th><th>向き</th><th>前週</th></tr>%(pr)s</table>
<h3 style="margin-top:16px">行使価格ごとの大きなポジション</h3>
<ul>%(nt)s</ul>
<div class="ft">データ：日本取引所グループ「取引参加者別建玉残高」（週次）。オプションは各週のATM付近の数本の行使価格だけが公表されます。SBI・楽天などのネット証券は除外。
向きは建玉の差し引きから機械的に分類したもので、ヘッジや他の取引との組み合わせは分かりません。投資助言ではありません。</div>
</body></html>""" % dict(date=i['date'], asof=md(i['date']),
                       pd=md(i['prev_date']), kp=kp, ft=ft, pr=pr, nt=nt, rng=rng(i['strikes']), prng=rng(i['pstrikes']))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data-dir', default='data')
    ap.add_argument('--out-dir', default='summary')
    a = ap.parse_args()
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    date, h = build(a.data_dir, repo)
    if not h:
        print('[weekly] no weekly files')
        return 1
    os.makedirs(a.out_dir, exist_ok=True)
    out = os.path.join(a.out_dir, 'weekly_%s.html' % date)
    open(out, 'w', encoding='utf-8').write(h)
    print(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())

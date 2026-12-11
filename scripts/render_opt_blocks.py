#!/usr/bin/env python3
"""Card: オプションの大口（J-NET） — who crossed option blocks, with whom, and
whether the block stayed in open interest.

Replaces the strike card (建玉×手口×相対IV): that card mixed every venue and an
inferred IV direction, which made the one thing that matters for a seller —
"which blocks went through, between whom, and did they open or close" —
hard to see. Data comes from data/opt_blocks.json (extract_opt_blocks.py);
the day's option volume summary comes from data.json (s03).
"""

import json

KIND = {'pair': '相対', 'single': '単独クロス', 'multi': '複数'}
CAT_JA = {'domestic': '国内', 'us': '米系', 'eu': '欧系', 'hf': 'HF代理', 'other': ''}
LOG_DAYS = 10
LOG_MIN_LOTS = 300   # older days in the 10-day log keep only the large blocks;
                     # the latest day lists every block (50+ lots)


def _name(b):
    return b.replace('証券', '').replace('クリアリン', '').replace('グループ', '')


def build(store, s03=None):
    if not store or not store.get('dates'):
        return None
    dates = store['dates']
    today = dates[-1]
    day = store['days'][today]
    log, seen = [], {}
    for d in dates[-LOG_DAYS:]:
        for b in store['days'][d]['blocks']:
            if d != today and b['lots'] < LOG_MIN_LOTS:
                continue
            key = '%s%s-%d' % (b['side'], b['exp'], b['k'])
            seen[key] = seen.get(key, 0) + 1
            log.append(dict(b, date=d, key=key))
    for x in log:
        x['repeat'] = seen[x['key']] >= 2
    large = (s03 or {}).get('large') or {}
    # Puts normally out-trade calls in large options; a call-heavy day is the
    # exception worth flagging (2 of 26 sessions from mid-Sep to end-Oct).
    pcs = [{'date': d, 'put': store['days'][d]['pc']['put'], 'call': store['days'][d]['pc']['call']}
           for d in dates if (store['days'][d].get('pc') or {}).get('put')]
    for x in pcs:
        x['special'] = x['call'] > x['put']
    return {
        'pc_hist': pcs[-20:], 'pc_n': len(pcs), 'pc_special': [x['date'] for x in pcs if x['special']],
        'today_special': bool(pcs and pcs[-1]['date'] == today and pcs[-1]['special']),
        'date': today, 'blocks': day['blocks'], 'top_volume': day.get('top_volume', []),
        # Put/call from the same store as the special-day flag, so the two
        # can never disagree; the J-NET share comes from data.json.
        'summary': ({'put_volume': day['pc']['put'], 'call_volume': day['pc']['call'],
                     'jnet_ratio': large.get('jnet_ratio')} if day.get('pc') else
                    {k: large.get(k) for k in ('put_volume', 'call_volume', 'jnet_ratio')} if large else None),
        'log': list(reversed(log)), 'log_days': min(LOG_DAYS, len(dates)),
        'kind': KIND, 'cat': CAT_JA,
    }


def flow(store, oi_ts, n=20):
    """Last n days of large-option put/call volume (from the 手口 store) with
    the day's put/call OI change summed over the contract months present on
    both days (so a month expiring at SQ does not show as a huge drop), and
    the Nikkei close."""
    if not store or not store.get('dates') or not oi_ts:
        return None
    snaps = oi_ts.get('_snapshots') or {}
    sd = sorted(snaps)
    out = {'dates': [], 'put_vol': [], 'call_vol': [], 'put_chg': [], 'call_chg': [], 'close': []}
    for d in store['dates']:
        pc = (store['days'][d].get('pc') or {})
        if not pc.get('put') or d not in snaps:
            continue
        i = sd.index(d)
        agg = (snaps[d].get('options') or {}).get('aggregate') or {}
        pchg = cchg = None
        if i > 0:
            prev = (snaps[sd[i - 1]].get('options') or {}).get('aggregate') or {}
            both = [e for e in agg if e in prev]
            if both:
                pchg = sum(agg[e]['put_total'] - prev[e]['put_total'] for e in both)
                cchg = sum(agg[e]['call_total'] - prev[e]['call_total'] for e in both)
        out['dates'].append(d)
        out['put_vol'].append(pc['put'])
        out['call_vol'].append(pc['call'])
        out['put_chg'].append(round(pchg) if pchg is not None else None)
        out['call_chg'].append(round(cchg) if cchg is not None else None)
        out['close'].append(snaps[d].get('nikkei'))
    for k in out:
        out[k] = out[k][-n:]
    return out if out['dates'] else None


def data_script(store, s03=None, s05=None, oi_ts=None, s06=None):
    d = build(store, s03)
    if not d:
        return ''
    # ±300 OI changes for the volume card (data.json s05, all expiries)
    d['moves'] = sorted((m for m in (s05 or []) if isinstance(m, dict) and m.get('change')),
                        key=lambda m: -abs(m['change']))
    d['flow'] = flow(store, oi_ts)
    # wall ladder: the front month's 3 biggest call strikes at/above the index
    # and 3 biggest put strikes at/below it (ATM±5,000), as one price-sorted list
    dist = (s06 or {}).get('distribution') or []
    spot = (d['flow'] or {}).get('close', [None])[-1] if d.get('flow') else None
    spot = spot or (s06 or {}).get('atm')
    rows = []
    wa = (s06 or {}).get('walls_all') or []
    if wa:
        # every strike of the front month: the 3 biggest puts and 3 biggest calls
        rows = [{'k': r['strike'], 'p': r['put_oi'], 'pc': r['put_change'], 'c': r['call_oi'], 'cc': r['call_change']} for r in wa]
    elif dist and spot:
        calls = sorted((r for r in dist if r['strike'] >= spot - 250 and r.get('call_oi')), key=lambda r: -r['call_oi'])[:3]
        puts = sorted((r for r in dist if r['strike'] <= spot + 250 and r.get('put_oi')), key=lambda r: -r['put_oi'])[:3]
        ks = sorted({r['strike'] for r in calls + puts}, reverse=True)
        by = {r['strike']: r for r in dist}
        rows = [{'k': k, 'p': by[k]['put_oi'], 'pc': by[k]['put_change'], 'c': by[k]['call_oi'], 'cc': by[k]['call_change']} for k in ks]
    d['walls'] = {'label': (s06 or {}).get('distribution_label'), 'spot': spot, 'rows': rows}

    return 'window.OB_DATA = %s;\n' % json.dumps(d, ensure_ascii=False, separators=(',', ':'))


def preview_volume(store, s03=None):
    """Card: オプションの取引高 — today's put/call volume, flagged when calls lead."""
    d = build(store, s03)
    if not d or not d.get('summary') or not d['summary'].get('call_volume'):
        return None
    sm = d['summary']
    flag = ('<div class="ob-flag" style="margin-bottom:6px">特異日：コールの取引高がプットを上回った</div>'
            if d['today_special'] else '')
    return (flag + '<div class="mini-metrics">'
            '<div class="mini-metric"><div class="mm-label">プット / コール（ラージ）</div>'
            '<div class="mm-value" style="font-size:14px">%s / %s</div></div>'
            '<div class="mini-metric"><div class="mm-label">PCR（出来高）</div>'
            '<div class="mm-value" style="font-size:14px">%.2f</div></div></div>'
            % (format(sm['put_volume'], ','), format(sm['call_volume'], ','),
               sm['put_volume'] / sm['call_volume']))


def preview(store, s03=None):
    d = build(store, s03)
    if not d:
        return None
    if not d['blocks']:
        return '<span class="mm-label">本日の大口（50枚以上）なし</span>'
    RET = ('ＳＢＩ', 'SBI', '楽天', 'ｅスマート', 'マネックス', '松井', 'カブコム')
    tot = lambda x: sum(int(l.get('vol') or 0) for l in (x.get('a') or []) + (x.get('b') or []) if not any(r in l['broker'] for r in RET))
    b = max(d['blocks'], key=tot)
    return ('<div class="mini-metrics">'
            '<div class="mini-metric"><div class="mm-label">本日最大の大口</div>'
            '<div class="mm-value" style="font-size:14px;color:%s">%s%s 大口計%s枚</div></div>'
            '<div class="mini-metric"><div class="mm-label">大口の件数</div>'
            '<div class="mm-value" style="font-size:14px">%d件</div></div></div>'
            % ('var(--put)' if b['side'] == 'P' else 'var(--call)', b['side'], format(b['k'], ','),
               format(tot(b), ','), len(d['blocks'])))

OB_CARD_CSS = r"""
.ob-sec{font-family:Outfit;font-weight:600;color:var(--sub);font-size:13px;margin:14px 2px 6px}
.ob-sec:first-child{margin-top:0}
.ob-sum{font-size:13px;color:var(--text);line-height:1.7;margin:0 2px}
.ob-flag{font-size:13px;font-weight:600;color:#fbbf24;background:rgba(251,191,36,.12);border:1px solid rgba(251,191,36,.45);border-radius:8px;padding:6px 10px;margin:6px 0}
.ob-kp{margin:12px 0 4px;border:1px solid var(--border);border-radius:9px;padding:6px 10px}
.ob-kr{padding:6px 0}.ob-kr+.ob-kr{border-top:1px dashed var(--border)}
.ob-kh{display:flex;justify-content:space-between;align-items:center;font-size:12px;font-weight:600;color:var(--sub);margin-bottom:4px}
.ob-more{font-weight:500;color:var(--accent);cursor:pointer;white-space:nowrap}
.ob-kl{font-size:13px;line-height:1.7;font-family:'DM Mono',monospace}
.ob-kc{color:var(--sub);font-size:11px}
.ob-lad{width:100%;border-collapse:collapse;font-family:'DM Mono',monospace;font-size:13px}
.ob-lad th{font-size:11px;color:var(--sub);font-weight:500;padding:2px 4px;border-bottom:1px solid var(--border)}
.ob-lad td{padding:4px;text-align:center;border-bottom:1px solid rgba(38,44,58,.35)}
.ob-lad td.ob-k{font-weight:600}
.ob-lad tr.ob-spot td{color:#fbbf24;font-size:11px;padding:2px;border-bottom:0}
.ob-big{font-weight:700}
.ob-who2{font-size:11px;color:var(--sub);font-family:inherit}.ob-sep{color:var(--sub);margin:0 4px}
.ob-svg{width:100%;height:auto;display:block;border:1px solid var(--border);border-radius:9px;background:#0f1220;margin-top:4px}
.ob-pcs{display:flex;align-items:flex-end;gap:2px;height:34px;margin:8px 0 2px}
.ob-pcs i{flex:1;background:#5b647a;border-radius:2px 2px 0 0;min-height:2px}
.ob-pcs i.sp{background:#fbbf24}
.ob-pcl{display:flex;justify-content:space-between;font-size:11px;color:var(--sub)}
.ob-tv{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 0}
.ob-tvi{font-family:'DM Mono',monospace;font-size:12px;padding:3px 8px;border-radius:6px;background:rgba(255,255,255,.04);border:1px solid var(--border)}
.ob-blk{border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin:8px 0;background:#141822}
.ob-hd{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 8px;margin-bottom:6px}
.ob-k{font-family:'DM Mono',monospace;font-weight:700;font-size:15px}
.ob-p{color:#fca5a5}.ob-c{color:#93c5fd}
.ob-lots{font-size:14px;color:var(--text);font-weight:600}
.ob-chip{font-size:12px;padding:1px 7px;border-radius:6px;white-space:nowrap}
.ob-pair{background:rgba(129,140,248,.15);color:#c7d2fe}
.ob-single{background:rgba(251,191,36,.15);color:#fbbf24}
.ob-multi{background:rgba(255,255,255,.06);color:var(--sub)}
.ob-new{background:rgba(74,222,128,.14);color:#86efac}
.ob-close{background:rgba(248,113,113,.14);color:#fca5a5}
.ob-move,.ob-mix{background:rgba(255,255,255,.06);color:var(--sub)}
.ob-who{font-size:13px;color:var(--text);line-height:1.8}
.ob-b{display:inline-block;padding:0 6px;border-radius:5px;background:rgba(147,197,253,.10);margin:1px 0}
.ob-b.dom{background:rgba(248,113,113,.10)}
.ob-x{color:var(--sub);margin:0 4px}
.ob-oi{font-size:12px;color:var(--sub);margin-top:4px;line-height:1.6}
.ob-up{color:#86efac}.ob-dn{color:#fca5a5}
.ob-log{width:100%;border-collapse:collapse;font-size:12px}
.ob-log th{color:var(--sub);font-weight:500;text-align:left;padding:5px 4px;border-bottom:1px solid var(--border);white-space:nowrap}
.ob-log td{padding:6px 4px;border-bottom:1px solid rgba(38,44,58,.5);vertical-align:top}
.ob-log td.n{font-family:'DM Mono',monospace;white-space:nowrap;text-align:right}
.ob-rep{color:#fbbf24}
.ob-note{font-size:11px;color:var(--sub);line-height:1.6;margin:10px 2px 0}
"""

OB_CARD_JS = r"""
function obN(n){return (n===null||n===undefined)?'—':Math.round(n).toLocaleString();}
function obS(n){return (n===null||n===undefined)?'—':((n>0?'+':'')+Math.round(n).toLocaleString());}
function obNm(b){return String(b).replace('証券','').replace('クリアリン','').replace('グループ','');}
function obLeg(x){return '<span class="ob-b'+(x.cat==='domestic'?' dom':'')+'">'+obNm(x.broker)+' '+obN(x.vol)+'</span>';}
function obVcls(v){return v==='新規建て'?'ob-new':v==='決済'?'ob-close':v==='付け替え'?'ob-move':'ob-mix';}

// online retail brokers are not 大口 (older stored days may still list them)
var OB_RETAIL=['ＳＢＩ','SBI','楽天','ｅスマート','マネックス','松井','カブコム'];
function obRet(n){return OB_RETAIL.some(function(r){return String(n).indexOf(r)>=0;});}
function obLegs(b){return (b.a||[]).concat(b.b||[]).filter(function(x){return !obRet(x.broker);}).sort(function(x,y){return y.vol-x.vol;});}
function obTot(b){return obLegs(b).reduce(function(t,x){return t+(x.vol||0);},0);}
function obSide(b,k){return (b[k]||[]).filter(function(x){return !obRet(x.broker);}).sort(function(x,y){return y.vol-x.vol;});}
function obShort(L,n){return L.slice(0,n).map(function(x){return obNm(x.broker).replace('・ホンコン','')+' '+obN(x.vol);}).join('・')+(L.length>n?' 他'+(L.length-n)+'社':'');}
function obWhoShort(b){var A=obSide(b,'a'),B=obSide(b,'b');
  if(b.kind==='pair'&&A.length&&B.length)return obShort(A,1)+' ⇔ '+obShort(B,2);
  return obShort(obLegs(b),2);}
function obChg(b){return b.chg===null||b.chg===undefined?'':'建玉 <span class="'+(b.chg>0?'ob-up':b.chg<0?'ob-dn':'')+'">'+obS(b.chg)+'</span>';}
function obWho(b){
  var L=obLegs(b);if(!L.length)return '';
  if(b.kind==='single') return obLeg(L[0])+'<span class="ob-x">（1社で売りと買いの両方）</span>';
  var A=obSide(b,'a'),B=obSide(b,'b');
  if(b.kind==='pair'&&A.length&&B.length)
    return A.map(obLeg).join('<span class="ob-x">・</span>')+'<span class="ob-x"> ⇔ </span>'+B.map(obLeg).join('<span class="ob-x">・</span>');
  return L.map(obLeg).join('<span class="ob-x">・</span>');
}
function obBlock(b){
  var h='<div class="ob-blk"><div class="ob-hd"><span class="ob-k '+(b.side==='P'?'ob-p':'ob-c')+'">'+b.side+obN(b.k)+'</span>'
    +'<span class="ob-chip" style="color:var(--sub)">'+(+b.exp.slice(2))+'月限</span>'
    +'<span class="ob-lots">大口計 '+obN(obTot(b))+'枚</span></div>';
  h+='<div class="ob-who">'+obWho(b)+'</div>';
  h+='<div class="ob-oi">建玉 '+obN(b.oi)+'（前日比 <span class="'+((b.chg||0)>0?'ob-up':(b.chg||0)<0?'ob-dn':'')+'">'+obS(b.chg)+'</span>）'
    +(b.vol?' ／ この日の取引高 '+obN(b.vol)+'枚':'')
    +' ／ '+b.sessions.map(function(s){return s==='day'?'日中':'夜間';}).join('・')+'</div></div>';
  return h;
}
// price ticks at round levels (節目) for the Nikkei line
function obTicks(lo,hi){var st=[250,500,1000,2000,2500,5000,10000],s=st[st.length-1];
  for(var i=0;i<st.length;i++){if((hi-lo)/st[i]<=4){s=st[i];break;}}
  var t=[];for(var v=Math.ceil(lo/s)*s;v<=hi;v+=s)t.push(v);return t;}

// open another card (accordion: the current one closes) and scroll to it
function obJump(ev,id){ev.stopPropagation();var c=document.querySelector('[data-card="'+id+'"]');
  if(c&&!c.classList.contains('open')){var h=c.querySelector('.card-hdr');if(h)h.click();}else if(c)c.scrollIntoView({behavior:'smooth',block:'start'});}
function obKeyPoints(){
  var D=window.OB_DATA,W=D.walls||{},h='<div class="ob-kp">';
  if((W.rows||[]).length){
    var mx=1;W.rows.forEach(function(r){mx=Math.max(mx,r.p,r.c);});
    var tp=W.rows.slice().sort(function(a,b){return b.p-a.p;}).slice(0,3).map(function(r){return r.k;}),
        tc=W.rows.slice().sort(function(a,b){return b.c-a.c;}).slice(0,3).map(function(r){return r.k;});
    var cell=function(v,c,side,k){var big=v>0&&(side==='P'?tp:tc).indexOf(k)>=0;return '<span class="'+(big?'ob-big ':'')+(side==='P'?'ob-p':'ob-c')+'">'+(v?obN(v):'—')+'</span><span class="ob-kc"> '+(c?obS(c):'')+'</span>';};
    h+='<div class="ob-kr"><div class="ob-kh">建玉の壁'+(W.label?'（'+W.label.replace(/^20\d\d年/,'')+'）':'')
      +'<a class="ob-more" onclick="obJump(event,\'dist\')">分布を見る ›</a></div>'
      +'<table class="ob-lad"><thead><tr><th>プット建玉</th><th>行使価格</th><th>コール建玉</th></tr></thead><tbody>';
    var put=false;
    W.rows.forEach(function(r){
      if(!put&&W.spot&&r.k<W.spot){h+='<tr class="ob-spot"><td colspan="3">― 日経平均 '+obN(W.spot)+' ―</td></tr>';put=true;}
      h+='<tr><td>'+cell(r.p,r.pc,'P',r.k)+'</td><td class="ob-k">'+obN(r.k)+'</td><td>'+cell(r.c,r.cc,'C',r.k)+'</td></tr>';});
    if(!put&&W.spot)h+='<tr class="ob-spot"><td colspan="3">― 日経平均 '+obN(W.spot)+' ―</td></tr>';
    h+='</tbody></table><div class="ob-kc" style="margin-top:2px">全行使価格のうち、プット・コールそれぞれ建玉が多い3つ（太字）。小さい数字＝前日比</div></div>';}
  var bl=(D.blocks||[]).slice().sort(function(a,b){return obTot(b)-obTot(a);}).slice(0,3);
  h+='<div class="ob-kr"><div class="ob-kh">今日の大口（J-NET）<a class="ob-more" onclick="obJump(event,\'opt_blocks\')">大口を見る ›</a></div><div class="ob-kc" style="margin:-2px 0 4px">⇔＝売りと買いの相手どうし。大口計＝大口各社の手口の合計</div>';
  if(!bl.length)h+='<div class="ob-kl">該当なし</div>';
  bl.forEach(function(b){var who=obWhoShort(b);
    h+='<div class="ob-kl"><span class="'+(b.side==='P'?'ob-p':'ob-c')+'">'+b.side+obN(b.k)+'</span> 大口計 <b>'+obN(obTot(b))+'</b>枚'
      +'<span class="ob-kc">　'+obChg(b)+'</span><br><span class="ob-who2">'+who+'</span></div>';});
  return h+'</div></div>';
}
function obFlowChart(){
  var F=window.OB_DATA.flow;if(!F||F.dates.length<3)return '';
  var n=F.dates.length,W=360,H=262,L=8,R=44,T=14,PB=176,VT=190,VB=236,cw=(W-L-R)/n;
  var mx=1;for(var i=0;i<n;i++){if(F.put_chg[i]!==null)mx=Math.max(mx,Math.abs(F.put_chg[i]),Math.abs(F.call_chg[i]));}
  var mid=T+(PB-T)/2,half=(PB-T)/2-2,bw=cw*0.34;
  var s='<svg class="ob-svg" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none">';
  var cl=F.close,lo=1e12,hi=0;for(var i=0;i<n;i++){if(cl[i]){lo=Math.min(lo,cl[i]);hi=Math.max(hi,cl[i]);}}
  var py=function(v){return T+(1-(v-lo)/(hi-lo))*(PB-T);};
  if(hi>lo){obTicks(lo,hi).forEach(function(v){var y=py(v).toFixed(1);
    s+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+y+'" y2="'+y+'" stroke="#2a3142" stroke-dasharray="2 3" stroke-width="0.7"/>';
    s+='<text x="'+(W-2)+'" y="'+(+y+3)+'" text-anchor="end" font-size="9" fill="#8888aa">'+v.toLocaleString()+'</text>';});}
  s+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+mid+'" y2="'+mid+'" stroke="#3a4256"/>';
  for(var i=0;i<n;i++){var x0=L+i*cw+cw*0.14;
    [[F.put_chg[i],'#f87171',0],[F.call_chg[i],'#60a5fa',1]].forEach(function(a){var c=a[0];if(c===null||c===undefined)return;
      var h=Math.max(1,Math.abs(c)/mx*half),y=c>0?mid-h:mid;
      s+='<rect x="'+(x0+a[2]*bw).toFixed(1)+'" y="'+y.toFixed(1)+'" width="'+(bw*0.95).toFixed(1)+'" height="'+h.toFixed(1)+'" fill="'+a[1]+'" rx="1"/>';});}
  if(hi>lo){var pts=[];for(var i=0;i<n;i++){if(cl[i])pts.push((L+i*cw+cw/2).toFixed(1)+','+py(cl[i]).toFixed(1));}
    s+='<polyline points="'+pts.join(' ')+'" fill="none" stroke="#c7d2fe" stroke-width="1.6"/>';}
  s+='<text x="'+L+'" y="11" font-size="9" fill="#8888aa">建玉の前日比（全限月、目盛り ±'+obN(mx)+'）</text>';
  s+='<text x="'+(W-2)+'" y="11" text-anchor="end" font-size="9" fill="#8888aa">日経平均</text>';
  var vm=0,vs=0;for(var i=0;i<n;i++){var t=F.put_vol[i]+F.call_vol[i];vm=Math.max(vm,t);vs+=t;}
  var avg=vs/n,vh=VB-VT-12;
  s+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+VB+'" y2="'+VB+'" stroke="#2a3142"/>';
  for(var i=0;i<n;i++){var x=L+i*cw+cw*0.18,pv=F.put_vol[i],cv=F.call_vol[i],t=pv+cv;
    var hp=pv/vm*vh,hc=cv/vm*vh;
    s+='<rect x="'+x.toFixed(1)+'" y="'+(VB-hp).toFixed(1)+'" width="'+(cw*0.64).toFixed(1)+'" height="'+hp.toFixed(1)+'" fill="#f87171"/>';
    s+='<rect x="'+x.toFixed(1)+'" y="'+(VB-hp-hc).toFixed(1)+'" width="'+(cw*0.64).toFixed(1)+'" height="'+hc.toFixed(1)+'" fill="#60a5fa"/>';
    if(t>=avg*1.5)s+='<path d="M'+(x+cw*0.32).toFixed(1)+' '+(VB-hp-hc-2).toFixed(1)+' l-3 -5 h6 z" fill="#fbbf24"/>';}
  var ay=VB-avg/vm*vh;
  s+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+ay.toFixed(1)+'" y2="'+ay.toFixed(1)+'" stroke="#8888aa" stroke-dasharray="3 3" stroke-width="0.8"/>';
  s+='<text x="'+L+'" y="'+(VT-3)+'" font-size="9" fill="#8888aa">取引高（プット＋コール、最大 '+obN(vm)+'、点線＝平均、▼＝平均の1.5倍以上）</text>';
  for(var i=0;i<n;i+=Math.ceil(n/5)){var d=F.dates[i];s+='<text x="'+(L+i*cw+cw/2).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle" font-size="9" fill="#8888aa">'+(+d.slice(4,6))+'/'+(+d.slice(6,8))+'</text>';}
  return '<div class="ob-sec">直近'+n+'日のプット・コールの建玉の増減（棒）と日経平均（線）、取引高（下段）</div>'+s+'</svg>'
    +'<div class="ob-pcl" style="justify-content:flex-start;flex-wrap:wrap;gap:4px 12px;margin-top:4px"><span style="white-space:nowrap"><i style="display:inline-block;width:10px;height:10px;background:#f87171;vertical-align:middle"></i> プット</span><span style="white-space:nowrap"><i style="display:inline-block;width:10px;height:10px;background:#60a5fa;vertical-align:middle"></i> コール</span><span>ラージ。建玉は前日にもあった限月だけで比べた増減（SQで消えた限月は除く）</span></div>';
}
function obVolBuild(){
  var D=window.OB_DATA;if(!D)return '<div class="insight">データなし</div>';
  var h='<div class="ob-sec">今日のオプション取引高（ラージ）</div>';
  if(D.summary&&D.summary.put_volume!==undefined){
    var s=D.summary;
    h+='<div class="ob-sum">プット <b>'+obN(s.put_volume)+'</b>枚 ／ コール <b>'+obN(s.call_volume)+'</b>枚'
      +(s.call_volume?'（PCR '+(s.put_volume/s.call_volume).toFixed(2)+'）':'')+' ／ J-NET比率 '+(s.jnet_ratio===null||s.jnet_ratio===undefined?'—':s.jnet_ratio+'%')+'</div>';
  }
  if(D.today_special) h+='<div class="ob-flag">特異日：コールの取引高がプットを上回った（普段はプットの方が多い）</div>';
  h+=obFlowChart();
  h+=obKeyPoints();
  if(D.pc_hist&&D.pc_hist.length>2){
    var mx=0;for(var i=0;i<D.pc_hist.length;i++)mx=Math.max(mx,D.pc_hist[i].put/D.pc_hist[i].call);
    h+='<div class="ob-pcs">';
    for(var i=0;i<D.pc_hist.length;i++){var x=D.pc_hist[i],r=x.put/x.call;
      h+='<i class="'+(x.special?'sp':'')+'" style="height:'+(r/mx*100).toFixed(0)+'%" title="'+x.date+' PCR '+r.toFixed(2)+'"></i>';}
    var f=D.pc_hist[0].date,l=D.pc_hist[D.pc_hist.length-1].date;
    h+='</div><div class="ob-pcl"><span>'+(+f.slice(4,6))+'/'+(+f.slice(6))+'</span><span>プット÷コール（PCR）の推移・黄＝コールが多かった日</span><span>'+(+l.slice(4,6))+'/'+(+l.slice(6))+'</span></div>';
    h+='<div class="ob-sum" style="margin-top:4px;color:var(--sub)">直近'+D.pc_n+'営業日でコールが多かった日は<b style="color:var(--text)">'+D.pc_special.length+'日</b>'
      +(D.pc_special.length?'（'+D.pc_special.map(function(d){return (+d.slice(4,6))+'/'+(+d.slice(6));}).join('、')+'）':'')+'。</div>';
  }
  h+='<div class="ob-sec">建玉が前日比±300枚以上動いた銘柄</div>';
  if(!D.moves||!D.moves.length) h+='<div class="ob-sum">該当なし</div>';
  else{h+='<div class="ob-tv">';
    for(var i=0;i<D.moves.length;i++){var m=D.moves[i];
      h+='<span class="ob-tvi"><span class="'+(m.type==='P'?'ob-p':'ob-c')+'">'+m.type+obN(m.strike)+'</span> '+(+String(m.expiry).slice(2))+'月限 <span class="'+(m.change>0?'ob-up':'ob-dn')+'">'+obS(m.change)+'</span>（建玉 '+obN(m.oi)+'）</span>';}
    h+='</div>';}
  return h;
}
function obBuild(){
  var D=window.OB_DATA;if(!D)return '<div class="insight">データなし</div>';
  var h='';
  h+='<div class="ob-sec" style="margin-top:0">今日の大口（J-NET・50枚以上）</div>';
  if(!D.blocks.length) h+='<div class="ob-sum">該当なし</div>';
  var BS=D.blocks.slice().sort(function(a,b){return obTot(b)-obTot(a);});
  for(var i=0;i<BS.length;i++) h+=obBlock(BS[i]);
  h+='<div class="ob-sec">直近'+D.log_days+'営業日の大口</div><div class="ob-sum" style="color:var(--sub);margin-bottom:4px">最新日（'+(+D.date.slice(4,6))+'/'+(+D.date.slice(6))+'）は50枚以上すべて、それより前は300枚以上</div>';
  if(!D.log.length) h+='<div class="ob-sum">該当なし</div>';
  else{
  h+='<table class="ob-log"><thead><tr><th>日付</th><th>銘柄</th><th style="text-align:right">大口計</th><th>主な参加者</th><th>建玉の増減</th></tr></thead><tbody>';
  for(var i=0;i<D.log.length;i++){var x=D.log[i];
    h+='<tr><td class="n" style="text-align:left">'+(+x.date.slice(4,6))+'/'+(+x.date.slice(6))+'</td>'
      +'<td class="n" style="text-align:left">'+(x.repeat?'<span class="ob-rep">★</span>':'')+'<span class="'+(x.side==='P'?'ob-p':'ob-c')+'">'+x.side+obN(x.k)+'</span><br><span style="color:var(--sub)">'+(+x.exp.slice(2))+'月限</span></td>'
      +'<td class="n">'+obN(obTot(x))+'</td>'
      +'<td><span style="color:var(--sub)">'+obLegs(x).slice(0,3).map(function(y){return obNm(y.broker).replace('・ホンコン','');}).join('・')+'</span></td>'
      +'<td class="n" style="text-align:left">'+obS(x.chg)+'</td></tr>';}
  h+='</tbody></table>';
  }
  h+='<div class="ob-note">大口＝J-NET（立会外の取引）で、1つの銘柄に50枚以上の売買があったもの。手口には売りと買いの区別がないため、どの社が買ったかは分かりません。'
    +'<b>大口計</b>＝その銘柄の大口各社の手口（売り・買いの合計）を足したもの。1枚の取引は売り手と買い手の両方に数えるので、取引した枚数のおよそ2倍になります。⇔の左右は売りと買いの相手どうしです。'
    +'<b>建玉の増減</b>を見ると、大口の売買で新しい建玉ができた（増えた）のか、建玉が閉じられた（減った）のか、持ち主が入れ替わっただけ（ほぼ変わらない）のかの目安になります。'
    +'★＝期間中に同じ銘柄で2回以上の大口。SBI・楽天などのネット証券は個人の注文をまとめたものなので除いています。</div>';
  return h;
}
"""

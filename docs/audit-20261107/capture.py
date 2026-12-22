"""Read-only focused audit; historical comparisons use ORIGINAL outbox report, not the later overwritten file."""
import sqlite3,json,datetime,zoneinfo,collections,bisect,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from btc5m import coverage,versions
Z=zoneinfo.ZoneInfo('Europe/Berlin')
def iso(ms):return datetime.datetime.fromtimestamp(ms/1000,Z).isoformat() if ms is not None else None
def ms(s):return int(datetime.datetime.fromisoformat(s).timestamp()*1000)
def ro(n):
 c=sqlite3.connect(f'file:{ROOT}/data/{n}.db?mode=ro',uri=True);c.row_factory=sqlite3.Row;c.execute('BEGIN');return c
d=ro('desk'); c=ro('market_data')
cut=d.execute("select created_ms from outbox where dedupe_key='daily-2026-11-02'").fetchone()[0]
start=ms('2026-11-02T21:40:00+01:00'); endday=ms('2026-11-03T00:00:00+01:00')
out={'captured_at':iso(int(datetime.datetime.now().timestamp()*1000)),'original_report_enqueued':iso(cut),'original_report_sent':iso(d.execute("select sent_ms from outbox where dedupe_key='daily-2026-11-02'").fetchone()[0]),'atomic_historical_cutoff':'not recorded; enqueue is upper bound, not an exact database snapshot timestamp'}
fix={'rtds':ms('2026-11-02T20:54:12.852+01:00'),'clob':ms('2026-11-02T20:22:16.151+01:00'),'binance':ms('2026-11-02T20:22:16.151+01:00')}
out['feed_classification']={}
for f,bound in fix.items():
 rows=[dict(r) for r in c.execute("select rowid,* from feed_events where feed=? and ts_ms<=? order by ts_ms,rowid",(f,cut))]
 disc=[r for r in rows if r['kind']=='disconnected']; groups={}
 for label,pred in [('before',lambda r:r['ts_ms']<bound),('after',lambda r:r['ts_ms']>=bound)]:
  rr=[r for r in disc if pred(r)]; episodes=[]
  for r in rr:
   n=next((q for q in rows if q['ts_ms']>r['ts_ms'] and q['kind']=='connected'),None)
   sub=next((q for q in rows if q['ts_ms']>r['ts_ms'] and q['kind']=='subscribing'),None)
   episodes.append(dict(start=iso(r['ts_ms']),connected=iso(n['ts_ms']) if n else None,subscribing=iso(sub['ts_ms']) if sub and n and sub['ts_ms']<n['ts_ms'] else None,seconds_to_connected=(n['ts_ms']-r['ts_ms'])/1000 if n else None,detail=r['detail']))
  groups[label]={'disconnect_transitions':len(rr),'reasons':dict(collections.Counter(r['detail'] for r in rr)),'last':iso(rr[-1]['ts_ms']) if rr else None,'sum_disconnect_to_connected_seconds':round(sum(e['seconds_to_connected'] or 0 for e in episodes),3),'episodes':episodes}
 out['feed_classification'][f]={'fix_boundary':iso(bound),'note':'CLOB/BN shared feed infrastructure fix deployed 20:17:39; re-deployed 20:22:16. BN latest 21:39 instrumentation is not a transport fix.' if f!='rtds' else 'RTDS silence grace/backoff fix deployment','groups':groups}
# full historical saved window rows; qualification snapshots persisted only at finalization
wins=[dict(r) for r in d.execute('select * from windows where market_start>=? and market_start+300<=? order by market_start',(start//1000,cut//1000))]
for w in wins:
 w['open_berlin']=iso(w['market_start']*1000);w['finalized_berlin']=iso(w['finalized_ms']);w['known_in_report']=w['finalized_ms'] is not None and w['finalized_ms']<=cut
 if w['known_in_report']:
  a=w['market_start']; b=a+240; lim=2000
  sess=[s for s in coverage._sessions(c,b*1000,lim) if (s['end'] is None or s['end']>a*1000) and s['start']<b*1000]
  s0=min((s['start'] for s in sess),default=b*1000);p=c.execute('select max(sec) from binance_1s where sec<? and last_recv_ms>?',(a-4,s0)).fetchone()[0];lo=p if p is not None else a-4
  bars=[tuple(r) for r in c.execute('select sec,last_src_ms,last_recv_ms,first_agg,last_agg,max_lag_ms from binance_1s where sec>=? and sec<? and last_recv_ms>? order by sec',(lo,b+1,s0))]
  taint=set()
  for i,r in enumerate(bars):
   if i and r[3]!=bars[i-1][4]+1:taint.update(range(bars[i-1][0],r[0]+1))
   if r[5] is not None and r[5]>lim:taint.update(range(r[0],bars[i+1][0] if i+1<len(bars) else b))
  for (t,) in c.execute("select ts_ms from feed_events where feed='binance' and kind='agg_gap' and ts_ms>=? and ts_ms<?",((a-4)*1000,(b+4)*1000)):taint.update(range(t//1000-4,t//1000+1))
  tw=[r[0] for r in c.execute('select recv_ms from cl_twap where recv_ms>=? and recv_ms<=? and recv_ms-ts_ms<=15000 order by recv_ms',(a*1000-30000,b*1000+1000))];secs=[r[0] for r in bars];why=collections.Counter()
  # mutually exclusive first-failure labels reproduce coverage v3 without changing it
  for s in range(a,b):
   t0=s*1000;t=(s+1)*1000
   if s in taint:why['gap_or_stale_message_taint']+=1;continue
   ss=next((x for x in sess if x['start']<=t0 and (x['end'] is None or x['end']>=t)),None)
   if ss is None or ss['flowing'] is None or ss['flowing']>t0:why['not_in_healthy_flowing_session']+=1;continue
   last=None;j=bisect.bisect_right(secs,s)-1
   while j>=0 and secs[j]>=s-4:
    r=bars[j]
    if r[2]<=t and r[2]>ss['start']:last=r;break
    j-=1
   if last is None or t-last[1]>lim:why['no_bar_received_by_second_end_with_original_source_age_le_2s']+=1;continue
   i=bisect.bisect_right(tw,t)-1
   if i<0 or t-tw[i]>30000:why['no_fresh_chainlink_receipt_in_30s']+=1;continue
   why['covered']+=1
  w['v3_second_first_failure_counts']=dict(why)
out['windows_since_2140']=wins
# nearby real execution evidence
fa=ms('2026-11-02T22:50:00+01:00');fb=ms('2026-11-02T23:10:00+01:00')
out['freeze']={}
for tab,col in [('orders','created_ms'),('fills','sim_ms'),('decisions','ts_ms')]:
 out['freeze'][tab]=[dict(r) for r in d.execute(f'select * from {tab} where {col}>=? and {col}<? order by {col}',(fa,fb))]
 for r in out['freeze'][tab]:r['time_berlin']=iso(r[col])
# adjacent receipt gaps (observations, not proof of all in-memory availability)
out['receipt_gaps']={}
for feed,table,col in [('rtds','cl_twap','recv_ms'),('binance','binance_1s','last_recv_ms')]:
 rows=[r[0] for r in c.execute(f'select distinct {col} from {table} where {col}<=? order by {col}',(cut,))]
 gaps=sorted([(b-a,a,b) for a,b in zip(rows,rows[1:])],reverse=True)[:10]
 out['receipt_gaps'][feed]=[{'gap_seconds':v/1000,'from':iso(a),'to':iso(b)} for v,a,b in gaps]
out['current_version_counters']=versions.counters(d)
out['fingerprint']=versions.fingerprint()
Path(__file__).with_name('evidence.json').write_text(json.dumps(out,indent=2))
print('saved evidence.json')
for f,v in out['feed_classification'].items():print(f,{k:{x:y for x,y in s.items() if x!='episodes'} for k,s in v['groups'].items()})
print('WINDOWS completed',len(wins),'known',sum(w['known_in_report'] for w in wins))
for w in wins:print(w['open_berlin'],w['known_in_report'],w.get('v3_second_first_failure_counts'),w['cov_v3_status'])
print('GAPS',out['receipt_gaps'])
print('FREEZE FILLS',out['freeze']['fills'])

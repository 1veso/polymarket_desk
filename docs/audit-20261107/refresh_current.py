"""Current-only audit snapshot. Does not rewrite historical findings or any trading state."""
from pathlib import Path
import sqlite3,datetime,zoneinfo,json,sys,time,collections,urllib.request
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from btc5m import versions
from dashboard.snapshot import proc_trading_count
Z=zoneinfo.ZoneInfo('Europe/Berlin'); now=int(time.time()*1000)
def iso(ms):return datetime.datetime.fromtimestamp(ms/1000,Z).isoformat() if ms is not None else None
def ro(n):
 c=sqlite3.connect(f'file:{ROOT}/data/{n}.db?mode=ro',uri=True);c.row_factory=sqlite3.Row;c.execute('BEGIN');return c
D=ro('desk');M=ro('market_data');h=json.loads((ROOT/'run/heartbeat.json').read_text());out={'as_of':iso(now),'as_of_ms':now,'note':'Current snapshot; historical Nov2 findings unchanged. Each DB is a separate read transaction, not an atomic multi-DB snapshot.','engine_pids':proc_trading_count(),'heartbeat':h,'heartbeat_age_ms':now-h['ts_ms'],'version_counters':versions.counters(D),'fingerprint':versions.fingerprint()}
for field,sql in [('window_status',"SELECT COUNT(*) settled, SUM(observed_v3) observed_v3,SUM(eligible_v3) eligible_v3,SUM(cov_v3_status LIKE 'undeterminable%') undeterminable_v3 FROM windows WHERE settled=1 AND finalized_ms<=?"),('window_exclusion_reasons',"SELECT cov_v3_status,COUNT(*) n FROM windows WHERE settled=1 AND finalized_ms<=? GROUP BY cov_v3_status")]:out[field]=[dict(r) for r in D.execute(sql,(now,))]
out['current_feed_transitions']={}
for label,start in [('nov7',int(datetime.datetime(2026,11,7,tzinfo=Z).timestamp()*1000)),('since_audit_1917',int(datetime.datetime(2026,11,7,19,17,tzinfo=Z).timestamp()*1000))]:
 out['current_feed_transitions'][label]=[dict(r)|{'last_berlin':iso(r['last_ms'])} for r in M.execute('SELECT feed,kind,detail,COUNT(*) n,MAX(ts_ms) last_ms FROM feed_events WHERE ts_ms>=? AND ts_ms<=? AND kind IN (\'connected\',\'disconnected\',\'data_flowing\',\'subscribing\',\'agg_gap\') GROUP BY feed,kind,detail',(start,now))]
out['largest_saved_receipt_gaps_nov7']={}
start=int(datetime.datetime(2026,11,7,tzinfo=Z).timestamp()*1000)
for feed,table,col in [('rtds','cl_twap','recv_ms'),('binance','binance_1s','last_recv_ms')]:
 ts=[r[0] for r in M.execute(f'SELECT DISTINCT {col} FROM {table} WHERE {col}>=? AND {col}<=? ORDER BY {col}',(start,now))]
 gaps=sorted([(b-a,a,b) for a,b in zip(ts,ts[1:])],reverse=True)[:5]
 out['largest_saved_receipt_gaps_nov7'][feed]=[dict(seconds=n/1000,start=iso(a),end=iso(b)) for n,a,b in gaps]
 out['largest_saved_receipt_gaps_nov7'][feed+'_last_receipt']=iso(ts[-1]) if ts else None
out['incident_classes_open']=[dict(r) for r in D.execute('SELECT id,cls,opened_ms,last_ms,n,last_detail FROM incidents WHERE closed_ms IS NULL')]
out['post_audit_new_orders']=D.execute('SELECT COUNT(*) FROM orders WHERE created_ms>=?',(1794075420000,)).fetchone()[0]
out['post_audit_fills']=D.execute('SELECT COUNT(*) FROM fills WHERE sim_ms>=?',(1794075420000,)).fetchone()[0]
out['caution']='Feed transitions are not independent incidents; retries while already disconnected can be suppressed. Saved aggregate receipt gaps are not exact complete fresh-data downtime.'
for p in ['/healthz','/']:
 try:out['http'+p]=urllib.request.urlopen('http://127.0.0.1:8795'+p,timeout=5).status
 except urllib.error.HTTPError as ex:out['http'+p]=ex.code
(ROOT/'docs/audit-20261107/current-2135.json').write_text(json.dumps(out,indent=2))
print('asof',out['as_of'],'pids',out['engine_pids'],'hb_age',out['heartbeat_age_ms'],'status',h['status'],h['reason'],'bn_age',h['bn_age_ms'],'twap_age',h['twap_age_ms'])
print('account',h['account']);print('windows',out['window_status'])
print('version net',[(r['epoch'],r['realized_pnl'],r['wins'],r['positions_settled']-r['wins']) for r in out['version_counters']])
for k,rows in out['current_feed_transitions'].items():print(k,'disconnects',[(r['feed'],r['n'],r['detail'],r['last_berlin']) for r in rows if r['kind']=='disconnected'])
print('gaps',out['largest_saved_receipt_gaps_nov7']);print('incidents',out['incident_classes_open'])

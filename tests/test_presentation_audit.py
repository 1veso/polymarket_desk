"""Reporting/safety regression tests, synthetic only; not evidence of historical execution."""
import sqlite3
from btc5m.presentation_stats import strategy_stats

def stats_db():
    c=sqlite3.connect(':memory:')
    c.executescript('''CREATE TABLE run_epochs(label,from_market,to_market);
    INSERT INTO run_epochs VALUES('exec-v1-provisional',0,100),('exec-v2',100,NULL);
    CREATE TABLE positions(market_start,play,settled,settle_ms,payout,cost,fees);
    INSERT INTO positions VALUES(50,'B',1,1000,12,10,1),(150,'B',1,2000,0,10,1);
    CREATE TABLE orders(market_start,play,created_ms,filled,status);
    INSERT INTO orders VALUES(50,'B',900,1,'filled'),(150,'B',1900,1,'filled');
    CREATE TABLE fills(market_start,play,sim_ms,shares,fee);
    INSERT INTO fills VALUES(50,'B',950,1,1),(150,'B',1950,1,1);
    CREATE TABLE windows(market_start,settled,finalized_ms,eligible_v3);
    INSERT INTO windows VALUES(50,1,1000,NULL),(150,1,2000,0);''')
    return c

def test_strategy_versions_net_fees_and_unqualified_trades():
    c=stats_db(); rows=[r for r in strategy_stats(c) if r['play']=='B']
    assert [(r['epoch'],r['net_pnl']) for r in rows]==[('exec-v1-provisional',1),('exec-v2',-11)]
    assert all(r['qualified_windows']==0 and r['orders']==1 and r['fills']==1 for r in rows)
    assert sum(r['net_pnl'] for r in rows)==-10 # NOT -12 (fees are already included)
    assert rows[0]['provisional'] and not rows[1]['provisional']

def test_strategy_period_cutoff_and_query_only():
    c=stats_db();c.execute('PRAGMA query_only=ON'); before=c.total_changes
    rows=[r for r in strategy_stats(c,0,1500) if r['play']=='B']
    assert [r['net_pnl'] for r in rows]==[1,0]
    assert c.total_changes==before

def test_freeze_guard_uses_actual_age(desk):
    from fixtures import market,feed_state,START
    m=market(); t=START*1000+65000;feed_state(desk,m,t)
    assert desk.guard.data_ok([m['up_token']],t) is None
    assert desk.guard.data_ok([m['up_token']],t+66000)=='binance stale'

def test_recovery_cancels_pending_without_fills(desk):
    from fixtures import market,feed_state,START
    from btc5m import config as C
    m=market();t=START*1000+65000;feed_state(desk,m,t)
    oid=desk.ex.submit('B',m,'Up','taker',.55,10,t,None,'synthetic recovery test')
    assert oid
    n=desk.db.execute('SELECT COUNT(*) FROM fills').fetchone()[0]
    desk.recover()
    assert desk.db.execute('SELECT status FROM orders WHERE id=?',(oid,)).fetchone()[0]=='cancelled'
    assert desk.db.execute('SELECT COUNT(*) FROM fills').fetchone()[0]==n

def test_future_report_is_version_grouped(desk):
    from btc5m import reports
    txt,_=reports.build('daily','2026-11-07',write=False)
    assert 'Generated / query cutoff:' in txt
    assert 'Net P&L = payout - cost - fees' in txt
    assert 'Executor exec-v1-provisional [PROVISIONAL / unvalidated]' in txt
    assert 'All-time strategy metrics grouped by executor.' in txt

def test_dashboard_snapshot_is_read_only_and_stale_keeps_values(desk,tmp_path):
    import json,time
    from dashboard import snapshot as S
    from btc5m import config as C
    t=int(time.time()*1000);hb=tmp_path/'old-heartbeat.json';hb.write_text(json.dumps({'ts_ms':t-95000,'pid':123,'bn_age_ms':100}))
    from btc5m import incidents
    incidents.ensure(desk.db)
    before='\n'.join(desk.db.iterdump()); beforedata='\n'.join(desk.ddb.iterdump())
    s=S.build(desk_db=C.DESK_DB,data_db=C.DATA_DB,heartbeat=str(hb),now_ms=t,check_procs=False)
    assert not s['engine']['available'] and not s['live_market_data']
    assert s['account']['free_cash']==1000 and s['account']['identity_ok']
    assert len(s['account']['strategies'])==6
    assert '\n'.join(desk.db.iterdump())==before
    assert '\n'.join(desk.ddb.iterdump())==beforedata
    c=S.ro(C.DESK_DB)
    import pytest
    with pytest.raises(sqlite3.OperationalError):c.execute('UPDATE account SET v=0')
    c.close()

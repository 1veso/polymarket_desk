"""Read-only reporting statistics. Account history is never filtered by coverage.
Payout - cost - fees is already NET; fees are informational, never subtracted again.
Epoch ranges come from recorded run_epochs, not today's configuration.
"""
def strategy_stats(db, start_ms=0, end_ms=10**15):
    out = []
    for label, lo, hi in db.execute('SELECT label,from_market,to_market FROM run_epochs ORDER BY from_market'):
        hi = hi or 10**12
        for play in ('A','B','C'):
            p = db.execute('''SELECT COUNT(*),COALESCE(SUM(payout>cost+fees),0),COALESCE(SUM(payout-cost-fees),0),
                COALESCE(SUM(fees),0),COALESCE(SUM(cost),0) FROM positions WHERE settled=1 AND market_start>=? AND market_start<?
                AND settle_ms>=? AND settle_ms<? AND play=?''',(lo,hi,start_ms,end_ms,play)).fetchone()
            o = db.execute('''SELECT COUNT(*),COALESCE(SUM(filled>0),0),COALESCE(SUM(status='rejected'),0)
                FROM orders WHERE market_start>=? AND market_start<? AND created_ms>=? AND created_ms<? AND play=?''',
                (lo,hi,start_ms,end_ms,play)).fetchone()
            f = db.execute('''SELECT COUNT(*),COALESCE(SUM(shares),0),COALESCE(SUM(fee),0) FROM fills WHERE market_start>=? AND market_start<?
                AND sim_ms>=? AND sim_ms<? AND play=?''',(lo,hi,start_ms,end_ms,play)).fetchone()
            w = db.execute('''SELECT COUNT(*),COALESCE(SUM(eligible_v3),0) FROM windows WHERE settled=1 AND market_start>=? AND market_start<?
                AND finalized_ms>=? AND finalized_ms<?''',(lo,hi,start_ms,end_ms)).fetchone()
            out.append(dict(epoch=label,provisional=label.startswith('exec-v1'),play=play,settled=p[0],wins=p[1],losses=p[0]-p[1],
                net_pnl=p[2],settled_fees=p[3],cost=p[4],orders=o[0],orders_with_fills=o[1],rejected=o[2],fills=f[0],shares=f[1],
                fees_paid=f[2],completed_windows=w[0],qualified_windows=w[1]))
    return out

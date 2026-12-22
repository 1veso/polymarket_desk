"""Brain: deterministic probability model for P(final TWAP60 >= priceToBeat). No LLM anywhere in this path.

Model (an ESTIMATE, calibrated only on Binance 1s history, see backtest/):
  chainlink_t ~= binance_t + basis, basis = latest official TWAP60 point - mean(binance 1s closes over its 60s lookback)
  binance follows driftless Brownian motion with sigma ($/sqrt(s)) = realized std of 1s diffs over VOL_LOOKBACK_S.
  final = mean of chainlink over (E-60, E].  For t <= E-60:  final - X_t ~ N(0, sigma^2 * ((E-60-t) + 60/3))
  For t > E-60: known part averaged in, remaining r=E-t seconds contribute variance sigma^2 * r^3 / 3 / 60^2.
"""
import math
from . import config as C

def phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))

def fee_per_share(price, rate, exponent=1):
    """Polymarket documented taker fee: fee = C * feeRate * p * (1-p). Only exponent 1 is supported (Guard enforces)."""
    if exponent != 1: raise ValueError("unsupported fee exponent")
    return rate * price * (1 - price)

def fee_total(shares, price, rate, exponent=1):
    """Rounded UP to 5 decimals (docs: fees rounded to 5 dp; rounding up is the conservative choice)."""
    f = shares * fee_per_share(price, rate, exponent)
    return math.ceil(f * 1e5 - 1e-9) / 1e5

def p_up(x_now, K, sigma, t_now, end_ts, known_sum=None, known_n=0, lookback=C.TWAP_LOOKBACK):
    """x_now: current chainlink-equivalent estimate. t_now/end_ts seconds. known_sum/known_n: sum/count of
    chainlink-equivalent 1s prices already inside the final averaging window."""
    r = end_ts - t_now
    if r <= 0:
        mean = known_sum / known_n if known_n else x_now; var = 0.0
    elif r >= lookback:
        mean = x_now; var = sigma ** 2 * ((r - lookback) + lookback / 3.0)
    else:
        n_known = lookback - r
        ks = (known_sum / known_n * n_known) if known_n else x_now * n_known
        mean = (ks + r * x_now) / lookback
        var = sigma ** 2 * r ** 3 / 3.0 / lookback ** 2
    if var <= 0: return 1.0 if mean >= K else 0.0
    return phi((mean - K) / math.sqrt(var))

class Brain:
    def __init__(self, state): self.s = state

    def basis(self, start_ts, K):
        """basis from the most recent official TWAP point we hold (lag ~2s); fallback to the opening reference."""
        s = self.s
        if s.twap:
            ts = max(s.twap); v = s.twap[ts]; sec = ts // 1000
            if s.bn_closes and max(s.bn_closes) - sec <= 15:
                m, n = s.binance_mean(sec - C.TWAP_LOOKBACK, sec)
                if n >= 50: return v - m, "latest_twap"
        m, n = s.binance_mean(start_ts - C.TWAP_LOOKBACK, start_ts)
        if n >= 50: return K - m, "open_ref"
        return None, "no_basis"

    def evaluate(self, start_ts, K, now_s):
        s = self.s
        if s.bn_price is None: return None
        b, how = self.basis(start_ts, K)
        if b is None: return None
        sec = int(now_s)
        sig = s.sigma(sec)
        if sig is None: return None
        x = s.bn_price + b; end = start_ts + C.WINDOW
        ks, kn = 0.0, 0
        for t in range(end - C.TWAP_LOOKBACK + 1, min(sec, end) + 1):
            v = s.binance_close_at(t)
            if v is not None: ks += v + b; kn += 1
        pu = p_up(x, K, sig, now_s, end, ks if kn else None, kn)
        return dict(p_up=pu, p_down=1 - pu, x=x, basis=b, basis_src=how, sigma=sig, K=K,
                    bn=s.bn_price, dist=x - K)

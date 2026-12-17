"""Hourly Solana bars bot: full-weight start, slow rotation, trend-scaled gross.

The final window is only 72 hourly bars and starts cold, so this bot does not
wait for a long indicator warm-up. It opens equal-weight across the whole
universe on the first tradable bar, the same starting point as buy-and-hold,
then earns its margin three ways:

1. Rotation every 24 bars (first at bar 6): rank symbols by volatility-
   normalised momentum over 6/12/24 hours and move halfway toward an
   equal-weight top five. A no-trade band of 8% of equity keeps small
   reshuffles from paying the 10 bps fee, 5 bps slippage and pool impact
   over and over. Sells go out on the rotation bar and the buys they fund
   on the next bar, because sell proceeds cannot fund a same-reply buy.
2. Gross exposure follows the equal-weight index trend. The 12-hour index
   return, divided by its own hourly volatility, feeds a sigmoid that maps
   a clear downtrend toward 20% gross and a neutral or rising tape toward
   full weight. Neutral stays mostly invested on purpose: sitting in cash
   loses to buy-and-hold in any rally.
3. Between rotations, a confirmed trend can still move gross: an index
   z-score above 1.2 tops the largest holdings up toward the 25% weight
   cap, and one below -2.5 halves every position. Both checks run every
   six bars and need a strong reading, so chop does not churn the book.

Everything is deterministic: fixed parameters, sorted symbol order, no
clock, no randomness, no network.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MAX_SLIPPAGE_BPS = 500
FIRST_ROTATION = 6
ROTATION_EVERY = 24
TOP_N = 5
NO_TRADE_BAND = 0.08
ADJUST = 0.5
MOMENTUM = ((6, 1.0), (12, 2.0), (24, 1.0))
GROSS_FLOOR = 0.20
TREND_HOURS = 12
RERISK_Z = 1.2
CUT_Z = -2.5
WEIGHT_CAP = 0.245

closes = {}          # symbol -> [close prices as floats, oldest first]
first_close = {}     # symbol -> first close seen, for the index
index_series = []    # equal-weight index, each symbol normalised to 1.0
started = False
pending_targets = None   # quote-unit targets whose buys go out next bar
pending_at = -1


def record(state, batch):
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        scale = state.symbols[symbol]["price_scale"]
        price = int(bar["c"]) / (10 ** scale)
        closes.setdefault(symbol, []).append(price)
        first_close.setdefault(symbol, price)
    if closes:
        level = sum(closes[s][-1] / first_close[s] for s in closes) / len(closes)
        index_series.append(level)


def hourly_vol(series, floor):
    returns = [math.log(series[i] / series[i - 1])
               for i in range(max(1, len(series) - 24), len(series))
               if series[i] > 0 and series[i - 1] > 0]
    if len(returns) < 3:
        return floor
    return max(statistics.pstdev(returns), floor)


def trend_z():
    """12-hour index return in units of its own expected move."""
    hours = min(TREND_HOURS, len(index_series) - 1)
    if hours <= 0:
        return 0.0
    vol = hourly_vol(index_series, 0.0025)
    return math.log(index_series[-1] / index_series[-1 - hours]) / (vol * math.sqrt(hours))


def score(symbol):
    """Volatility-normalised momentum; low-volatility strength counts more."""
    series = closes.get(symbol, [])
    vol = hourly_vol(series, 0.003)
    total = 0.0
    weight = 0.0
    for hours, w in MOMENTUM:
        if len(series) > hours:
            total += w * math.log(series[-1] / series[-1 - hours]) / (vol * math.sqrt(hours))
            weight += w
    return total / weight if weight else 0.0


def current_values(state):
    values = {}
    for symbol in state.symbols:
        held = state.positions.get(symbol)
        values[symbol] = state.value(symbol, held.qty) if held else 0
    return values


def orders_toward(state, targets, values):
    """Sell orders for targets below current value, buys for targets above.

    Buys are capped by the cash on hand right now and by the weight room;
    when a rotation needs both sides, the caller sends sells first and
    holds the buys for the next bar.
    """
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    # Dust guard: a trade under 0.5% of equity pays fee and impact for a
    # position change too small to matter. Full exits still go through.
    dust = max(min_notional, int(0.005 * state.equity))
    sells = []
    buys = []
    cash = state.cash
    for symbol in sorted(targets):
        diff = targets[symbol] - values[symbol]
        held = state.positions.get(symbol)
        if diff < 0 and held and values[symbol] > 0:
            sell_value = min(-diff, values[symbol])
            if sell_value >= 0.98 * values[symbol]:
                qty = held.qty
            else:
                qty = int(held.qty * sell_value / values[symbol])
            if qty > 0 and (sell_value >= dust or qty == held.qty):
                sells.append({"side": "sell", "symbol": symbol, "qty": qty,
                              "max_slippage_bps": MAX_SLIPPAGE_BPS})
        elif diff > 0:
            notional = int(min(diff, cash, state.weight_room(symbol)))
            if notional >= dust:
                buys.append({"side": "buy", "symbol": symbol,
                             "notional_quote_units": notional,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash -= notional
    return sells, buys


def rotation_targets(state, values):
    equity = state.equity
    gross = GROSS_FLOOR + (1.0 - GROSS_FLOOR) / (1.0 + math.exp(-(2.0 * trend_z() + 1.2)))
    ranked = sorted(state.symbols, key=lambda s: (-score(s), s))
    chosen = set(ranked[:TOP_N])
    weight = min(0.25, gross / TOP_N)
    targets = {}
    for symbol in state.symbols:
        goal = equity * weight if symbol in chosen else 0.0
        diff = goal - values[symbol]
        if abs(diff) < NO_TRADE_BAND * equity:
            targets[symbol] = float(values[symbol])
        else:
            targets[symbol] = values[symbol] + ADJUST * diff
    return targets


def overlay_targets(state, values):
    """Between rotations: top up on a confirmed rise, halve on a breakdown."""
    equity = state.equity
    gross_now = sum(values.values()) / equity if equity else 0.0
    z = trend_z()
    if z > RERISK_Z and gross_now < 0.92:
        targets = dict(values)
        budget = min(state.cash, 0.98 * equity - sum(values.values()))
        for symbol in sorted(values, key=lambda s: (-values[s], s)):
            if budget <= 0.02 * equity:
                break
            add = min(WEIGHT_CAP * equity - targets[symbol], budget)
            if add > 0.02 * equity:
                targets[symbol] += add
                budget -= add
        return targets
    if z < CUT_Z and gross_now > 0.45:
        return {symbol: values[symbol] * 0.5 for symbol in values}
    return None


def on_batch(state, batch):
    global started, pending_targets, pending_at
    record(state, batch)
    if state.warming_up:
        return []
    seq = state.seq
    values = current_values(state)

    if not started:
        priced = [s for s in sorted(state.symbols) if state.close(s) is not None]
        if not priced:
            return []
        started = True
        slice_units = min(state.cash // len(priced),
                          state.hello["caps"]["max_weight_bps"] * state.equity // 10_000)
        targets = {s: float(slice_units) for s in priced}
        _, buys = orders_toward(state, targets, values)
        return buys

    if pending_targets is not None and seq >= pending_at:
        targets = {s: max(float(values[s]), pending_targets.get(s, 0.0))
                   for s in state.symbols}
        pending_targets = None
        _, buys = orders_toward(state, targets, values)
        return buys

    elapsed = seq - state.warmup_bars
    if elapsed >= FIRST_ROTATION and (elapsed - FIRST_ROTATION) % ROTATION_EVERY == 0:
        targets = rotation_targets(state, values)
        sells, buys = orders_toward(state, targets, values)
        if sells and buys:
            # Sell proceeds cannot fund same-reply buys; buy next bar.
            pending_targets = targets
            pending_at = seq + 1
            return sells
        return sells + buys

    if elapsed >= 9 and elapsed % 6 == 3:
        targets = overlay_targets(state, values)
        if targets is not None:
            sells, buys = orders_toward(state, targets, values)
            return sells + buys
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)

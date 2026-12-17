# Slow rotation, trend-scaled gross

An hourly Solana trading bot built for a make.fun bounty. The scoring window
is 72 hourly bars, long only, across FARTCOIN, JITOSOL, POPCAT, RAY, SOL,
WETH and WIF, with a 25% cap per symbol and fees plus pool impact on every
trade.

[![make.fun](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/dankurniaone/u-tidy-panda-57-1115-free-solana-e325f39e/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/dankurniaone/u-tidy-panda-57-1115-free-solana-e325f39e/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

Bounty: https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e

## How it trades

72 bars is short and the window starts cold, so the bot opens equal-weight
across all seven symbols on the first bar instead of waiting for indicators
to warm up. That is the same starting point as buy-and-hold. From there it
tries to earn a margin without churning, because each round trip pays the
fee, the modelled slippage and price impact against the pool.

Every 24 bars, starting at bar 6, it ranks the symbols by momentum over 6,
12 and 24 hours, each return divided by that symbol's own hourly volatility,
and moves halfway toward an equal-weight top five. Moves smaller than 8% of
equity are skipped. Gross exposure scales with the trend of an equal-weight
index: a clear 12-hour downtrend pulls the book toward 20% invested, while a
flat or rising tape stays close to full weight, since cash loses to
buy-and-hold in any rally.

Between rotations it only acts on a strong index reading. A trend z-score
above 1.2 tops the largest holdings up toward the weight cap. One below -2.5
halves every position. Anything in between, it sits still.

Sell proceeds cannot fund a buy in the same reply, so a rotation sends its
sells first and the buys they pay for on the next bar.

## Run it

`main.py` speaks the agent-fun/bars-replay/v1 line protocol on stdin and
stdout through the vendored shim in `vendor/makefun_bars.py`. Python 3.13,
standard library only, no network. Parameters are fixed in the file and the
bot is deterministic: no clock, no randomness.

## Files

- `main.py` — the strategy
- `vendor/makefun_bars.py` — the protocol shim from the competition kit

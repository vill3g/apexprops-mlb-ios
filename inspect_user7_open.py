from backend.database.trade_store import TradeStore
from backend.engine.live_pnl import annotate_trade_live_pnl

open_t = TradeStore.get_open_trades(7)
print("Total open trades for user 7:", len(open_t))
for t in open_t:
    ann = annotate_trade_live_pnl(t)
    print("---------------------------------")
    print("ID:", ann.get('id'))
    print("Ticker:", ann.get('ticker'))
    print("Status:", ann.get('status'))
    print("Side:", ann.get('side'))
    print("Entry Price:", ann.get('entry_price'))
    print("Count:", ann.get('count'))
    print("Cost:", ann.get('cost'))
    print("Trade Size Dollars:", ann.get('trade_size_dollars'))
    print("Cur Price:", ann.get('cur_price'))
    print("Live PnL:", ann.get('live_pnl'))
    print("Live PnL Pct:", ann.get('live_pnl_pct'))
    print("PnL:", ann.get('pnl'))
    print("PnL Dollars:", ann.get('pnl_dollars'))
    print("Market Status:", ann.get('market_status'))
    print("Market Title:", ann.get('market_title'))
    print("MVE Leg Stats:", ann.get('mve_leg_stats'))

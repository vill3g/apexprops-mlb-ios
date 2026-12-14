import sqlite3
import json

def inspect_users_db():
    conn = sqlite3.connect("backend/data/users.db")
    c = conn.cursor()
    print("=== USERS.DB ===")
    total = c.execute("SELECT count(*) FROM trades").fetchone()[0]
    print(f"Total trades: {total}")
    
    # By asset (ticker LIKE %BTC%, %ETH%, etc.)
    btc_trades = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%BTC%'").fetchone()[0]
    eth_trades = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%ETH%'").fetchone()[0]
    other_trades = c.execute("SELECT count(*) FROM trades WHERE ticker NOT LIKE '%BTC%' AND ticker NOT LIKE '%ETH%'").fetchone()[0]
    print(f"BTC trades: {btc_trades}, ETH trades: {eth_trades}, Other: {other_trades}")
    
    # Losses
    total_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0").fetchone()
    print(f"Total losses: {total_losses[0]}, PnL: {total_losses[1]}")
    
    btc_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0 AND ticker LIKE '%BTC%'").fetchone()
    print(f"BTC losses: {btc_losses[0]}, PnL: {btc_losses[1]}")
    
    eth_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0 AND ticker LIKE '%ETH%'").fetchone()
    print(f"ETH losses: {eth_losses[0]}, PnL: {eth_losses[1]}")

    other_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0 AND ticker NOT LIKE '%BTC%' AND ticker NOT LIKE '%ETH%'").fetchone()
    print(f"Other losses: {other_losses[0]}, PnL: {other_losses[1]}")
    
    # By mode
    for m in ['live', 'paper']:
        cnt = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE lower(mode) = ?", (m,)).fetchone()
        l_cnt = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE lower(mode) = ? AND pnl < 0", (m,)).fetchone()
        print(f"Mode {m}: total={cnt[0]}, PnL={cnt[1]}, losses={l_cnt[0]}, loss_pnl={l_cnt[1]}")
    
    conn.close()

def inspect_trades_db():
    conn = sqlite3.connect("backend/data/trades.db")
    c = conn.cursor()
    print("\n=== TRADES.DB ===")
    total = c.execute("SELECT count(*) FROM trades").fetchone()[0]
    print(f"Total trades: {total}")
    
    # columns
    cols = [r[1] for r in c.execute("PRAGMA table_info(trades)").fetchall()]
    print(f"Columns: {cols}")
    
    # By ticker / asset
    tickers = c.execute("SELECT ticker, count(*) FROM trades GROUP BY ticker").fetchall()
    print(f"Tickers: {len(tickers)} distinct tickers")
    
    btc_cnt = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%BTC%'").fetchone()[0]
    print(f"BTC trades: {btc_cnt}")
    
    total_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0").fetchone()
    print(f"Total losses: {total_losses[0]}, PnL: {total_losses[1]}")
    
    btc_losses = c.execute("SELECT count(*), sum(pnl) FROM trades WHERE pnl < 0 AND ticker LIKE '%BTC%'").fetchone()
    print(f"BTC losses: {btc_losses[0]}, PnL: {btc_losses[1]}")
    
    # Win rate / payoff ratio for BTC trades
    btc_wins = c.execute("SELECT count(*), avg(pnl), sum(pnl) FROM trades WHERE pnl > 0 AND ticker LIKE '%BTC%'").fetchone()
    btc_loss = c.execute("SELECT count(*), avg(pnl), sum(pnl) FROM trades WHERE pnl < 0 AND ticker LIKE '%BTC%'").fetchone()
    btc_breakeven = c.execute("SELECT count(*) FROM trades WHERE pnl = 0 AND ticker LIKE '%BTC%'").fetchone()[0]
    print(f"BTC Wins: {btc_wins[0]}, avg={btc_wins[1]}, sum={btc_wins[2]}")
    print(f"BTC Losses: {btc_loss[0]}, avg={btc_loss[1]}, sum={btc_loss[2]}")
    print(f"BTC Breakeven: {btc_breakeven}")
    if btc_loss[1] and btc_wins[1]:
        payoff = abs(btc_wins[1] / btc_loss[1])
        print(f"Payoff ratio: {payoff:.4f}")
    
    print("BTC result values:", c.execute("SELECT result, count(id) FROM trades WHERE ticker LIKE '%BTC%' GROUP BY result").fetchall())
    print("Non-BTC result values:", c.execute("SELECT result, count(id) FROM trades WHERE ticker NOT LIKE '%BTC%' GROUP BY result").fetchall())
    conn.close()

if __name__ == "__main__":
    inspect_users_db()
    inspect_trades_db()

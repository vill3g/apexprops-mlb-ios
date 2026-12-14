# -*- coding: utf-8 -*-
path_route = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\routes\engine_investments.py"
with open(path_route, "r", encoding="utf-8") as f:
    text = f.read()

endpoint_code = """
@router.get("/portfolio-builder/research")
def get_portfolio_builder_research(
    symbol: str = Query(..., description="Ticker symbol to research"),
    current_user: dict = Depends(get_current_user)
):
    \"\"\"Deep stock & dividend research endpoint with live yield, payout schedule, metrics & thesis.\"\"\"
    from backend.investments.portfolio_builder import get_portfolio_builder
    pb = get_portfolio_builder()
    return pb.get_ticker_research(symbol=symbol, user_id=current_user["id"])
"""

if "/portfolio-builder/research" not in text:
    p_search = text.find('@router.get("/portfolio-builder/search")')
    if p_search != -1:
        text = text[:p_search] + endpoint_code.strip() + "\n\n\n" + text[p_search:]
        with open(path_route, "w", encoding="utf-8") as f:
            f.write(text)
        print("Added /portfolio-builder/research endpoint successfully!")
    else:
        print("Could not locate search route in engine_investments.py")
else:
    print("Endpoint already present")

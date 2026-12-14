---
description: "Compression Deadzone Breakdown Continuation Rule: Default to NO when spot is trapped below strike with negative CVD"
globs: ["backend/btc/**/*.py", "backend/worker.py"]
---

# Compression Deadzone Breakdown Continuation Rule

When spot price is compressed within the structural deadzone below strike:
- **ETH Threshold**: $\le \$3.50$ below strike
- **BTC Threshold**: $\le \$60.00$ below strike
- **Condition**: spot is below strike AND 1m/5m Cumulative Volume Delta (CVD) is negative.

## Directive
1. **Never bid YES on wick bounces**: Do NOT interpret lower wick absorption ($\ge 45\%$) as a bottom bounce when spot is below strike and CVD is negative.
2. **Force NO (Momentum Continuation)**: Institutional breakdown momentum takes precedence. The system must default to `NO` or veto any `YES` recommendation.
3. This applies to both primary model fallback tiebreakers and Haiku / Gemini Sentinel evaluations.

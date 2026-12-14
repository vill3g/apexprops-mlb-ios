# EIT Settled-Trade Replay & Calibration
Scope: user 7 · settled 15M crypto trades: **282**

**Overall:** 168/282 = 59.6% · avg price 59¢ · breakeven ≈ 60.5% · EV -0.9¢/contract · net $-171.73

## By Singularity tier / signal
| Bucket | N | W | Win% | Avg price | EV/contract after fees | Net P&L |
|---|---|---|---|---|---|---|
| GEMINI_REASONING ❌ | 187 | 108 | 57.8% | 58¢ | -2.6¢ | $-217.81 |
| CHART_ONLY ✅ | 25 | 16 | 64.0% | 60¢ | +2.0¢ | $-1.27 |
| AUTO ✅ | 22 | 15 | 68.2% | 54¢ | +12.0¢ | $4.86 |
| 7F_FLIP | 13 | 8 | 61.5% | 59¢ | +0.1¢ | $1.17 |
| BLEND | 12 | 3 | 25.0% | 49¢ | -25.8¢ | $-6.47 |
| MANUAL | 11 | 8 | 72.7% | 60¢ | +10.8¢ | $14.86 |
| RL_DQN | 8 | 7 | 87.5% | 75¢ | +11.0¢ | $2.59 |
| T3 | 2 | 2 | 100.0% | 66¢ | +32.0¢ | $30.60 |
| T4 | 2 | 1 | 50.0% | 64¢ | -16.5¢ | $-0.26 |

## By asset
| Bucket | N | W | Win% | Avg price | EV/contract after fees | Net P&L |
|---|---|---|---|---|---|---|
| BTC | 162 | 101 | 62.3% | 60¢ | +0.5¢ | $-12.37 |
| ETH | 91 | 53 | 58.2% | 56¢ | +0.5¢ | $-103.77 |
| SOL ❌ | 29 | 14 | 48.3% | 59¢ | -12.7¢ | $-55.59 |

## By side
| Bucket | N | W | Win% | Avg price | EV/contract after fees | Net P&L |
|---|---|---|---|---|---|---|
| YES ❌ | 142 | 82 | 57.7% | 59¢ | -3.1¢ | $-54.76 |
| NO | 140 | 86 | 61.4% | 58¢ | +1.4¢ | $-116.96 |

## By entry-price band
| Bucket | N | W | Win% | Avg price | EV/contract after fees | Net P&L |
|---|---|---|---|---|---|---|
| 60c+ | 125 | 94 | 75.2% | 71¢ | +2.0¢ | $-50.08 |
| 45-51c ❌ | 75 | 34 | 45.3% | 47¢ | -3.9¢ | $-25.33 |
| 52-59c ❌ | 54 | 29 | 53.7% | 56¢ | -4.3¢ | $-85.39 |
| <45c | 28 | 11 | 39.3% | 36¢ | +1.2¢ | $-10.93 |

## Confidence calibration (269 trades with stated confidence)
| Stated conf | N | Actual win% | Gap |
|---|---|---|---|
| 0–60% | 29 | 44.8% | -7.9 pts |
| 60–65% | 103 | 58.3% | -3.3 pts |
| 65–70% | 40 | 67.5% | -0.3 pts |
| 70–75% | 21 | 71.4% | -0.9 pts |
| 75–80% | 44 | 50.0% | -26.4 pts |
| 80–90% | 27 | 66.7% | -17.1 pts |
| 90–100% | 5 | 80.0% | -11.8 pts |

Isotonic calibrator fitted · Brier raw 0.2525 → calibrated 0.2369 (in-sample)

## Tier health (last 20 settled each) — mute = negative EV
- **RL_DQN**: 87.5% over 8, EV +11.0¢ 
- **BLEND**: 25.0% over 12, EV -25.8¢ 🔇 MUTE
- **AUTO**: 65.0% over 20, EV +10.0¢ 
- **CHART_ONLY**: 55.0% over 20, EV -2.4¢ 
- **MANUAL**: 72.7% over 11, EV +10.8¢ 
- **GEMINI_REASONING**: 55.0% over 20, EV +0.6¢ 
- **7F_FLIP**: 61.5% over 13, EV +0.1¢ 
- **T3**: 100.0% over 2, EV +32.0¢ 
- **T4**: 50.0% over 2, EV -16.5¢ 
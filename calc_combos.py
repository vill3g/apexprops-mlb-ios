p1 = 0.73
p2 = 0.74
p = p1 * p2
pout = 15.83 / p
prof = ((1.0 / p) - 1.0) * 100.0
print(f"Combo 1: Combined=${p:.4f}, Payout=${pout:.2f}, Profit=+{prof:.1f}%")

p3 = 0.75
p_3leg = p1 * p3 * p2
pout_3 = 15.83 / p_3leg
prof_3 = ((1.0 / p_3leg) - 1.0) * 100.0
print(f"Combo 2 (3-leg): Combined=${p_3leg:.4f}, Payout=${pout_3:.2f}, Profit=+{prof_3:.1f}%")

p_jac = 0.81
p_nfl = p1 * p_jac
pout_nfl = 15.83 / p_nfl
prof_nfl = ((1.0 / p_nfl) - 1.0) * 100.0
print(f"Combo 3 (Cross-Sport): Combined=${p_nfl:.4f}, Payout=${pout_nfl:.2f}, Profit=+{prof_nfl:.1f}%")

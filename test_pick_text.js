const testLegs = [
  {
    ticker: "KXUELTOTAL-26NOV26CRYRSO-4",
    matchup: "Crystal Palace vs Real Sociedad",
    title: "Crystal Palace vs Real Sociedad",
    team: "Crystal Palace vs Real Sociedad",
    line: "Crystal Palace vs Real Sociedad",
    side: "NO",
    sport: "SOC"
  },
  {
    ticker: "KXUELTOTAL-26NOV26CRYRSO-4",
    matchup: "Crystal Palace vs Real Sociedad",
    title: "Crystal Palace vs Real Sociedad",
    team: "Crystal Palace vs Real Sociedad",
    line: "",
    side: "NO",
    sport: "SOC"
  },
  {
    ticker: "KXNFLTOTAL-26NOV26KCBUF-50",
    matchup: "Kansas City Chiefs @ Buffalo Bills",
    team: "Kansas City Chiefs @ Buffalo Bills",
    line: "",
    side: "NO",
    sport: "NFL"
  },
  {
    ticker: "KXNBAGAME-26NOV27DALPHX-PHX",
    matchup: "Dallas Mavericks @ Phoenix Suns",
    team: "Phoenix",
    line: "Phoenix",
    side: "YES",
    sport: "NBA"
  },
  {
    ticker: "KXNCAAFSPREAD-26NOV27TEXTXAM-TEX15",
    matchup: "TEXTXAM",
    team: "NO · Texas wins by over 14.5 points",
    line: "NO · Texas wins by over 14.5 points",
    side: "NO",
    sport: "NCAAF"
  }
];

function lgbLegPickText(l) {
  if (!l) return 'Pick';
  const m = String(l.matchup || l.title || '').trim().toLowerCase();
  
  const isMatchupName = (s) => {
    if (!s) return true;
    const str = String(s).trim().toLowerCase();
    if (!str) return true;
    if (m && (str === m || (m.length > 5 && str.length > 5 && (m.includes(str) || str.includes(m))))) {
      if (!/(?:over|under|spread|\+|\-|\bgoals?\b|\bpts\b|\bpoints\b|\bwin\b|\bwins\b)/i.test(str)) {
        return true;
      }
    }
    if (/\b(?:vs\.?|@|v)\b/i.test(str)) {
      if (!/(?:over|under|spread|\+|\-|\bgoals?\b|\bpts\b|\bpoints\b)/i.test(str)) {
        return true;
      }
    }
    return false;
  };

  // 1. Direct explicit prop fields if valid
  const candidates = [l.strike_details, l.line, l.pick, l.team, l.selection, l.prop_name, l.yes_sub_title, l.no_sub_title];
  for (const c of candidates) {
    if (c && !isMatchupName(c)) {
      return String(c).trim();
    }
  }

  // 2. Parse from market title (e.g. "Will over 3.5 goals be scored?")
  const title = String(l.market_title || l.title || '');
  const mGoal = title.match(/will\s+(over|under)\s+([\d\.]+)\s+(\w+)/i);
  if (mGoal) {
    const dir = mGoal[1].charAt(0).toUpperCase() + mGoal[1].slice(1).toLowerCase();
    return `${dir} ${mGoal[2]} ${mGoal[3]} scored`;
  }

  // 3. Parse from Kalshi ticker
  const tk = String(l.ticker || l.event_ticker || '').toUpperCase();
  if (tk.includes('TOTAL')) {
    const parts = tk.split('-');
    const last = parts[parts.length - 1];
    if (/^\d+$/.test(last)) {
      const strike = parseFloat(last) - 0.5;
      const isSoccerOrHockey = /(?:UEL|UECL|UCL|EPL|LIGA|SERIE|BUNDES|MLS|SOC|NHL)/i.test(tk);
      const unit = isSoccerOrHockey ? 'goals scored' : 'points scored';
      return `Over ${strike} ${unit}`;
    }
  }
  if (tk.includes('SPREAD')) {
    const parts = tk.split('-');
    const last = parts[parts.length - 1];
    const mSpr = last.match(/^([A-Z]+)(\d+)$/);
    if (mSpr) {
      const spPts = parseFloat(mSpr[2]) - 0.5;
      return `${mSpr[1]} wins by over ${spPts} points`;
    }
  }

  return l.line || l.team || l.pick || 'Pick';
}

testLegs.forEach((leg, i) => {
  console.log(`Leg ${i} (${leg.ticker}): -> "${lgbLegPickText(leg)}"`);
});

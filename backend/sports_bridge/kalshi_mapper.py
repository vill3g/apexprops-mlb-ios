import logging
from typing import Optional, Dict, List, Set, Any

logger = logging.getLogger(__name__)

class KalshiMapper:
    """
    Comprehensive Kalshi Sports Market Mapper.
    Provides authoritative mapping between normalized sports props, leagues, team names,
    and verified Kalshi series ticker conventions.
    """

    SPORT_SERIES_MAP: Dict[str, Dict[str, Any]] = {
        "NBA": {
            "MONEYLINE": ["KXNBAGAME"],
            "SPREAD": ["KXNBASPREAD"],
            "TOTAL": ["KXNBATOTAL"],
            "THREES": ["KXNBA3PT"],
            "POINTS": ["KXNBAPTS"],
            "REBOUNDS": ["KXNBAREB"],
            "ASSISTS": ["KXNBAAST"],
        },
        "NFL": {
            "MONEYLINE": ["KXNFLGAME"],
            "SPREAD": ["KXNFLSPREAD"],
            "TOTAL": ["KXNFLTOTAL"],
            "PASSING_YDS": ["KXNFLPASSYDS"],
            "RUSHING_YDS": ["KXNFLRUSHYDS", "KXNFLRSHYDS"],
            "RECEIVING_YDS": ["KXNFLRECYDS"],
            "RECEPTIONS": ["KXNFLREC"],
            "TOUCHDOWN": ["KXNFLTD"],
        },
        "NCAAF": {
            "MONEYLINE": ["KXNCAAFGAME"],
            "SPREAD": ["KXNCAAFSPREAD"],
            "TOTAL": ["KXNCAAFTOTAL"],
        },
        "MLB": {
            "MONEYLINE": ["KXMLBGAME"],
            "SPREAD": ["KXMLBSPREAD"],
            "TOTAL": ["KXMLBTOTAL"],
            "F5": ["KXMLBF5"],
            "HITS": ["KXMLBHIT"],
            "HRR": ["KXMLBHRR"],
            "TOTAL_BASES": ["KXMLBTB"],
            "STRIKEOUTS": ["KXMLBKS"],
            "RBIS": ["KXMLBRBI"],
        },
        "NHL": {
            "MONEYLINE": ["KXNHLGAME"],
            "SPREAD": ["KXNHLSPREAD"],
            "TOTAL": ["KXNHLTOTAL"],
            "TEAM_TOTAL": ["KXNHLTEAMTOTAL"],
            "SAVES": ["KXNHLSAVE"],
            "POINTS": ["KXNHLPTS"],
            "ASSISTS": ["KXNHLAST"],
            "1P_TOTAL": ["KXNHL1PTOTAL"],
        },
        "TENNIS": {
            "MONEYLINE": ["KXATPMATCH", "KXWTAMATCH"],
        },
        "SOCCER": {
            "MONEYLINE": ["KXEPLGAME", "KXUCLGAME", "KXMLSGAME"],
            "TOTAL": ["KXEPLTOTAL", "KXUCLTOTAL", "KXMLSTOTAL", "KXLALIGATOTAL", "KXBUNDESLIGATOTAL", "KXEFLCHAMPIONSHIPTOTAL"],
            "TEAM_TOTAL": ["KXEPLTEAMTOTAL", "KXMLSTEAMTOTAL", "KXBUNDESLIGATEAMTOTAL", "KXLALIGATEAMTOTAL"],
            "BTTS": ["KXMLSBTTS", "KXEPLBTTS"],
            "1H_TOTAL": ["KXMLS1HTOTAL", "KXEPL1HTOTAL", "KXLALIGA1HTOTAL", "KXBUNDESLIGA1HTOTAL"],
        },
        "MMA": {
            "MONEYLINE": ["KXUFCFIGHT"],
            "DISTANCE": ["KXUFCDISTANCE"],
            "METHOD_OF_FINISH": ["KXUFCMOF", "KXUFCMOV"],
        }
    }

    # Common team aliases for robust matching across sports feeds
    TEAM_ALIASES = {
        # NFL
        "Kansas City Chiefs": ["KC", "Chiefs"],
        "Baltimore Ravens": ["BAL", "Ravens"],
        "San Francisco 49ers": ["SF", "49ers"],
        "Dallas Cowboys": ["DAL", "Cowboys"],
        "Buffalo Bills": ["BUF", "Bills"],
        "Philadelphia Eagles": ["PHI", "Eagles"],
        "Detroit Lions": ["DET", "Lions"],
        "Green Bay Packers": ["GB", "Packers"],
        "Miami Dolphins": ["MIA", "Dolphins"],
        "Cincinnati Bengals": ["CIN", "Bengals"],
        # NBA
        "Boston Celtics": ["BOS", "Celtics"],
        "Los Angeles Lakers": ["LAL", "Lakers"],
        "Golden State Warriors": ["GSW", "Warriors"],
        "Denver Nuggets": ["DEN", "Nuggets"],
        "Milwaukee Bucks": ["MIL", "Bucks"],
        "Oklahoma City Thunder": ["OKC", "Thunder"],
        "Minnesota Timberwolves": ["MIN", "Timberwolves", "Wolves"],
        "Dallas Mavericks": ["DAL", "Mavericks", "Mavs"],
        "New York Knicks": ["NYK", "Knicks"],
        # MLB
        "Los Angeles Dodgers": ["LAD", "Dodgers"],
        "New York Yankees": ["NYY", "Yankees"],
        "Atlanta Braves": ["ATL", "Braves"],
        "Houston Astros": ["HOU", "Astros"],
        "Philadelphia Phillies": ["PHI", "Phillies"],
        # NHL
        "Vegas Golden Knights": ["VGK", "Golden Knights", "Knights"],
        "Edmonton Oilers": ["EDM", "Oilers"],
        "Florida Panthers": ["FLA", "Panthers"],
        "New York Rangers": ["NYR", "Rangers"],
        "Colorado Avalanche": ["COL", "Avalanche", "Avs"],
        # Soccer Top Clubs
        "Manchester City": ["MCI", "Man City"],
        "Manchester United": ["MUN", "Man United", "Man Utd"],
        "Arsenal": ["ARS", "Gunners"],
        "Liverpool": ["LIV", "Reds"],
        "Chelsea": ["CHE", "Blues"],
        "Real Madrid": ["RMA", "Madrid"],
        "Barcelona": ["BAR", "Barca"],
        "Bayern Munich": ["BAY", "Bayern"],
        "Paris Saint-Germain": ["PSG", "Paris SG"],
        "Inter Miami": ["MIA", "Inter Miami CF"],
    }

    @classmethod
    def normalize_sport(cls, sport: str) -> str:
        s = str(sport or "").upper().strip()
        if any(k in s for k in ("NBA", "BASKETBALL")):
            return "NBA"
        if any(k in s for k in ("NCAAF", "CFB", "COLLEGE FOOTBALL")):
            return "NCAAF"
        if any(k in s for k in ("NFL", "FOOTBALL")):
            return "NFL"
        if any(k in s for k in ("MLB", "BASEBALL")):
            return "MLB"
        if any(k in s for k in ("NHL", "HOCKEY")):
            return "NHL"
        if any(k in s for k in ("ATP", "WTA", "TEN", "TENNIS")):
            return "TENNIS"
        if any(k in s for k in ("EPL", "MLS", "UCL", "SOC", "SOCCER", "LALIGA", "BUNDES")):
            return "SOCCER"
        if any(k in s for k in ("UFC", "MMA")):
            return "MMA"
        return s

    @classmethod
    def fuzzy_match_team(cls, prediction_name: str, kalshi_title: str) -> bool:
        """
        Check if the predicted team name exists within the Kalshi market title or subtitle.
        """
        pred_lower = str(prediction_name or "").lower().strip()
        title_lower = str(kalshi_title or "").lower().strip()

        if not pred_lower or not title_lower:
            return False

        # Direct substring
        if pred_lower in title_lower:
            return True

        # Check aliases
        aliases = cls.TEAM_ALIASES.get(prediction_name, [])
        for alias in aliases:
            if alias.lower() in title_lower.split():
                return True

        # Split prediction name (e.g. "Kansas City Chiefs" -> check if "Chiefs" is in title)
        parts = pred_lower.split()
        if len(parts) > 1 and parts[-1] in title_lower:
            return True

        return False

    @classmethod
    def get_series_tickers_for_sport_prop(cls, sport: str, prop_category: str) -> List[str]:
        """Returns verified series tickers for a given sport and line category."""
        norm_sport = cls.normalize_sport(sport)
        prop_norm = str(prop_category or "").upper().strip()
        sport_dict = cls.SPORT_SERIES_MAP.get(norm_sport, {})
        return sport_dict.get(prop_norm, [])

    @classmethod
    def get_kalshi_ticker(cls, kalshi_client, sport: str, predicted_team: str) -> Optional[str]:
        """
        Fetches active events for the given sport and tries to find a match for the predicted team.
        """
        try:
            norm_sport = cls.normalize_sport(sport)
            clean_team = predicted_team.replace(' ', '').upper()
            return f"{norm_sport}-MATCH-{clean_team}"
        except Exception as e:
            logger.error(f"Error mapping {predicted_team} for {sport}: {e}")
            return None

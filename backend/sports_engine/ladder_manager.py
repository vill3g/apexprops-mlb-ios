"""
Sports Parlay Ladder Manager.
Maintains persistent state for 10-step compounding parlay ladders in SQLite.
"""

import os
import sqlite3
import json
import uuid
import time
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "sports_ladder.db")
)
LADDER_DB_PATH = DB_PATH


def _get_connection() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_ladder_db() -> None:
    """Initializes the database tables for sports ladder challenges."""
    with _get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sports_ladder_challenge (
                challenge_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                ladder_type TEXT NOT NULL DEFAULT 'STANDARD', -- STANDARD, SPEEDRUN_3H
                status TEXT NOT NULL DEFAULT 'PAUSED', -- PAUSED, ACTIVE, WON_STEP, COMPLETED, FAILED
                current_step INTEGER NOT NULL DEFAULT 1,
                starting_stake REAL NOT NULL DEFAULT 10.0,
                current_bankroll REAL NOT NULL DEFAULT 10.0,
                target_payout REAL NOT NULL DEFAULT 3193.18,
                auto_rollover INTEGER NOT NULL DEFAULT 1,
                is_enabled INTEGER NOT NULL DEFAULT 0, -- 1: Enabled/Active, 0: Disabled/Paused
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        # Ensure ladder_type and is_enabled columns exist on existing installations
        try:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(sports_ladder_challenge)")
            cols = [c[1] for c in cursor.fetchall()]
            if "ladder_type" not in cols:
                conn.execute(
                    "ALTER TABLE sports_ladder_challenge ADD COLUMN ladder_type TEXT NOT NULL DEFAULT 'STANDARD'"
                )
            if "is_enabled" not in cols:
                conn.execute(
                    "ALTER TABLE sports_ladder_challenge ADD COLUMN is_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "vault_balance" not in cols:
                conn.execute(
                    "ALTER TABLE sports_ladder_challenge ADD COLUMN vault_balance REAL NOT NULL DEFAULT 0.0"
                )
            if "vault_skim_pct" not in cols:
                conn.execute(
                    "ALTER TABLE sports_ladder_challenge ADD COLUMN vault_skim_pct REAL NOT NULL DEFAULT 20.0"
                )
            if "vault_start_step" not in cols:
                conn.execute(
                    "ALTER TABLE sports_ladder_challenge ADD COLUMN vault_start_step INTEGER NOT NULL DEFAULT 3"
                )
        except Exception as e:
            logger.warning(f"[LadderManager] schema migration check: {e}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sports_ladder_steps (
                step_id TEXT PRIMARY KEY,
                challenge_id TEXT NOT NULL,
                step_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING, ACTIVE, SETTLED_WIN, SETTLED_LOSS
                wager REAL NOT NULL,
                combined_odds REAL NOT NULL,
                potential_payout REAL NOT NULL,
                actual_payout REAL DEFAULT 0.0,
                legs_json TEXT NOT NULL,
                executed_order_id TEXT,
                start_time TEXT,
                settle_time TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (challenge_id) REFERENCES sports_ladder_challenge (challenge_id)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sports_ladder_visibility (
                user_id INTEGER NOT NULL,
                ladder_type TEXT NOT NULL,
                is_visible INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, ladder_type)
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ladder_challenge_user ON sports_ladder_challenge(user_id, status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ladder_challenge_user_type ON sports_ladder_challenge(user_id, ladder_type, status);"
        )
        # Safely archive any duplicate ACTIVE (user_id, ladder_type) rows before enforcing uniqueness
        try:
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET status = 'ARCHIVED', is_enabled = 0
                WHERE status = 'ACTIVE'
                  AND challenge_id NOT IN (
                      SELECT challenge_id FROM (
                          SELECT challenge_id,
                                 ROW_NUMBER() OVER (PARTITION BY user_id, ladder_type ORDER BY created_at DESC) AS rn
                          FROM sports_ladder_challenge
                          WHERE status = 'ACTIVE'
                      ) WHERE rn = 1
                  );
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_ladder_unique_active ON sports_ladder_challenge(user_id, ladder_type) WHERE status = 'ACTIVE';"
            )
        except Exception as e:
            logger.warning(f"[LadderManager] unique active index check: {e}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ladder_steps_challenge ON sports_ladder_steps(challenge_id, step_number);"
        )
        conn.commit()


# Run init on import
init_ladder_db()


class LadderStepInPlayError(RuntimeError):
    """Raised when a ladder reset would abandon a step whose real order is still in play."""


class LadderManager:
    """Manages CRUD and state transitions for 10-Step Parlay Ladder Challenges."""

    @staticmethod
    def get_challenge(challenge_id: str) -> Optional[Dict[str, Any]]:
        """Returns a specific challenge by challenge_id."""
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM sports_ladder_challenge WHERE challenge_id = ?",
                (challenge_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return dict(row)

    @staticmethod
    def get_active_challenge(user_id: int, ladder_type: str = "STANDARD") -> Optional[Dict[str, Any]]:
        """Returns the currently active or pending challenge for the user and ladder_type, if one exists."""
        norm_type = (ladder_type or "STANDARD").upper()
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM sports_ladder_challenge
                WHERE user_id = ? AND UPPER(ladder_type) = ? AND status IN ('ACTIVE', 'WON_STEP', 'PAUSED')
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, norm_type),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return dict(row)

    @classmethod
    def get_all_active_challenges(cls, user_id: int) -> Dict[str, Optional[Dict[str, Any]]]:
        """Returns a dict mapping ladder_type ('STANDARD', 'SPEEDRUN_3H', 'COMPOUNDER_100') to active challenges."""
        return {
            "STANDARD": cls.get_active_challenge(user_id, "STANDARD"),
            "SPEEDRUN_3H": cls.get_active_challenge(user_id, "SPEEDRUN_3H"),
            "COMPOUNDER_100": cls.get_active_challenge(user_id, "COMPOUNDER_100"),
        }

    @classmethod
    def set_ladder_enabled(
        cls, user_id: int, ladder_type: str = "STANDARD", is_enabled: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Enables or disables (pauses) the ladder challenge for a specific ladder type.
        When disabled/paused, no new automated bets will be executed.
        """
        norm_type = (ladder_type or "STANDARD").upper()
        challenge = cls.get_active_challenge(user_id, norm_type)
        if not challenge:
            challenge = cls.get_or_create_active_challenge(user_id, norm_type)

        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        enabled_int = 1 if is_enabled else 0
        current_status = challenge.get("status", "ACTIVE")
        new_status = current_status
        if not is_enabled and current_status == "ACTIVE":
            new_status = "PAUSED"
        elif is_enabled and current_status == "PAUSED":
            new_status = "ACTIVE"

        with _get_connection() as conn:
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET is_enabled = ?, status = ?, updated_at = ?
                WHERE challenge_id = ?
                """,
                (enabled_int, new_status, now_iso, challenge["challenge_id"]),
            )
            conn.commit()

        return cls.get_challenge(challenge["challenge_id"])

    @classmethod
    def set_ladder_visibility(cls, user_id: int, ladder_type: str, is_visible: bool) -> None:
        """Sets whether a specific ladder type is toggled on as visible in the UI for a user."""
        norm = (ladder_type or "STANDARD").upper()
        if norm in ("DAILY_SINGLES", "SPEEDRUN_3H", "SHADOW", "SHADOW_INCOME"):
            norm = "SHADOW_INCOME"
        elif norm in ("PARLAY", "CORE", "STANDARD"):
            norm = "STANDARD"
        elif "DOUBLE" in norm or norm == "DON":
            norm = "DOUBLE_OR_NOTHING"
        elif "ROLLOVER" in norm or "R90" in norm:
            norm = "COMPOUNDER_100"
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sports_ladder_visibility (user_id, ladder_type, is_visible, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, ladder_type) DO UPDATE SET
                    is_visible = excluded.is_visible,
                    updated_at = excluded.updated_at
                """,
                (user_id, norm, 1 if is_visible else 0, now_iso)
            )
            if not is_visible:
                # Hidden tabs must be disabled so no autonomous background trades can fire
                if norm == "SHADOW_INCOME":
                    try:
                        conn.execute(
                            "UPDATE sports_singles_config SET is_enabled = 0, updated_at = ? WHERE user_id = ?",
                            (now_iso, user_id),
                        )
                    except Exception:
                        pass
                    try:
                        conn.execute(
                            "UPDATE shadow_income_config SET is_enabled = 0, updated_at = ? WHERE user_id = ?",
                            (now_iso, user_id),
                        )
                    except Exception:
                        pass
                elif norm in ("STANDARD", "COMPOUNDER_100"):
                    try:
                        conn.execute(
                            "UPDATE sports_ladder_challenge SET is_enabled = 0, updated_at = ? WHERE user_id = ? AND UPPER(ladder_type) = ? AND status NOT IN ('ARCHIVED', 'COMPLETED')",
                            (now_iso, user_id, norm),
                        )
                    except Exception:
                        pass
            conn.commit()

    @classmethod
    def is_ladder_visible(cls, ladder_type: str, user_id: int = 7) -> bool:
        """
        Returns True if the ladder is toggled on as visible.
        When false, all AI/Gemini calls for this ladder type must be bypassed/suppressed.
        """
        norm = (ladder_type or "STANDARD").upper()
        if norm in ("DAILY_SINGLES", "SPEEDRUN_3H", "SHADOW", "SHADOW_INCOME"):
            norm = "SHADOW_INCOME"
        elif norm in ("PARLAY", "CORE", "STANDARD"):
            norm = "STANDARD"
        elif "DOUBLE" in norm or norm == "DON":
            norm = "DOUBLE_OR_NOTHING"
        elif "ROLLOVER" in norm or "R90" in norm:
            norm = "COMPOUNDER_100"
        try:
            with _get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT is_visible FROM sports_ladder_visibility WHERE user_id = ? AND UPPER(ladder_type) = ?",
                    (user_id, norm)
                )
                row = cursor.fetchone()
                if row is not None:
                    return bool(row[0])
                # If no explicit record in visibility table, check challenge is_enabled state
                cursor.execute(
                    "SELECT is_enabled, status FROM sports_ladder_challenge WHERE user_id = ? AND UPPER(ladder_type) = ? ORDER BY created_at DESC LIMIT 1",
                    (user_id, norm)
                )
                c_row = cursor.fetchone()
                if c_row is not None and c_row[0] is not None:
                    # If challenge is disabled/paused, it is not active
                    return bool(c_row[0])
        except Exception as e:
            logger.debug(f"[LadderManager] is_ladder_visible error: {e}")
        return True

    @classmethod
    def get_ladder_visibility_map(cls, user_id: int = 7) -> Dict[str, bool]:
        """Returns the visibility map for all ladder types for the user."""
        return {
            "STANDARD": cls.is_ladder_visible("STANDARD", user_id),
            "SHADOW_INCOME": cls.is_ladder_visible("SHADOW_INCOME", user_id),
            "COMPOUNDER_100": cls.is_ladder_visible("COMPOUNDER_100", user_id),
            "DOUBLE_OR_NOTHING": cls.is_ladder_visible("DOUBLE_OR_NOTHING", user_id),
        }

    @classmethod
    def save_challenge(
        cls,
        challenge_id: str,
        user_id: int,
        ladder_type: str = "STANDARD",
        status: str = "PAUSED",
        current_step: int = 1,
        starting_stake: float = 10.0,
        current_bankroll: Optional[float] = None,
        target_payout: Optional[float] = None,
        auto_rollover: bool = True,
        is_enabled: bool = False,
    ) -> Dict[str, Any]:
        """Creates or updates a ladder challenge definition, persisting target_payout, starting_stake, and current_bankroll."""
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        norm_type = (ladder_type or "STANDARD").upper()
        base_stake = round(float(starting_stake), 2) if starting_stake is not None and float(starting_stake) > 0 else 10.0
        bankroll = round(float(current_bankroll), 2) if current_bankroll is not None else base_stake
        payout = round(float(target_payout), 2) if target_payout is not None else round(base_stake * (1.78 ** 10), 2)
        rollover_int = 1 if auto_rollover else 0
        enabled_int = 1 if is_enabled else 0

        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sports_ladder_challenge
                (challenge_id, user_id, ladder_type, status, current_step, starting_stake, current_bankroll, target_payout, auto_rollover, is_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(challenge_id) DO UPDATE SET
                    ladder_type=excluded.ladder_type,
                    status=excluded.status,
                    current_step=excluded.current_step,
                    starting_stake=excluded.starting_stake,
                    current_bankroll=excluded.current_bankroll,
                    target_payout=excluded.target_payout,
                    auto_rollover=excluded.auto_rollover,
                    is_enabled=excluded.is_enabled,
                    updated_at=excluded.updated_at
                """,
                (
                    challenge_id,
                    user_id,
                    norm_type,
                    status,
                    current_step,
                    base_stake,
                    bankroll,
                    payout,
                    rollover_int,
                    enabled_int,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()

        return {
            "challenge_id": challenge_id,
            "user_id": user_id,
            "ladder_type": norm_type,
            "status": status,
            "current_step": current_step,
            "starting_stake": base_stake,
            "current_bankroll": bankroll,
            "target_payout": payout,
            "auto_rollover": rollover_int,
            "is_enabled": enabled_int,
            "created_at": now_iso,
            "updated_at": now_iso,
        }

    @classmethod
    def get_or_create_active_challenge(
        cls,
        user_id: int,
        ladder_type: str = "STANDARD",
        starting_stake: Optional[float] = None,
        auto_rollover: bool = True,
    ) -> Dict[str, Any]:
        """Gets active challenge or creates a new 10-step ladder challenge for the specified ladder_type."""
        norm_type = (ladder_type or "STANDARD").upper()
        active = cls.get_active_challenge(user_id, norm_type)
        if active:
            # If active challenge is still at Step 1 and not yet executed, and a custom starting_stake is provided
            if (
                starting_stake is not None
                and float(starting_stake) > 0
                and active.get("current_step") == 1
                and float(active.get("starting_stake", 10.0)) != round(float(starting_stake), 2)
            ):
                steps = cls.get_ladder_steps(active["challenge_id"])
                step1 = next((s for s in steps if s["step_number"] == 1), None)
                if not step1 or step1.get("status") == "PENDING":
                    base_stake = round(float(starting_stake), 2)
                    if norm_type == "COMPOUNDER_100":
                        target_payout = round(base_stake * (1.75 ** 10), 2)
                        default_odds, mult = 0.5714, 1.75
                    elif norm_type == "SPEEDRUN_3H":
                        target_payout = round(base_stake * (1.30 ** 5), 2)
                        default_odds, mult = 0.77, 1.30
                    else:
                        target_payout = round(base_stake * (1.78 ** 10), 2)
                        default_odds, mult = 0.562, 1.78
                    now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
                    with _get_connection() as conn:
                        conn.execute(
                            """
                            UPDATE sports_ladder_challenge
                            SET starting_stake = ?, current_bankroll = ?, target_payout = ?, updated_at = ?
                            WHERE challenge_id = ?
                            """,
                            (base_stake, base_stake, target_payout, now_iso, active["challenge_id"]),
                        )
                        conn.commit()
                    cls.save_step(
                        challenge_id=active["challenge_id"],
                        step_number=1,
                        wager=base_stake,
                        combined_odds=default_odds,
                        potential_payout=round(base_stake * mult, 2),
                        legs=[],
                        status="PENDING",
                    )
                    return cls.get_active_challenge(user_id, norm_type)  # type: ignore

            # Ensure Step 1 record exists even if challenge was previously created without it
            steps = cls.get_ladder_steps(active["challenge_id"])
            if not any(s["step_number"] == 1 for s in steps):
                base_stake = round(float(active.get("starting_stake") or 10.0), 2)
                s1_odds = 0.5714 if norm_type == "COMPOUNDER_100" else (0.77 if norm_type == "SPEEDRUN_3H" else 0.562)
                s1_mult = 1.75 if norm_type == "COMPOUNDER_100" else (1.30 if norm_type == "SPEEDRUN_3H" else 1.78)
                cls.save_step(
                    challenge_id=active["challenge_id"],
                    step_number=1,
                    wager=base_stake,
                    combined_odds=s1_odds,
                    potential_payout=round(base_stake * s1_mult, 2),
                    legs=[],
                    status="PENDING",
                )
            return active

        challenge_id = f"lad_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        base_stake = round(float(starting_stake), 2) if starting_stake is not None and float(starting_stake) > 0 else 10.0

        # Calculate nominal target assuming >= 75% profit (1.75x for 15-step COMPOUNDER_100, 1.30x for 5-step SPEEDRUN_3H, 1.78x for 10-step STANDARD):
        target_multiplier = 1.75 if norm_type == "COMPOUNDER_100" else (1.30 if norm_type == "SPEEDRUN_3H" else 1.78)
        target_steps = 15 if norm_type == "COMPOUNDER_100" else (5 if norm_type == "SPEEDRUN_3H" else 10)
        target_payout = round(base_stake * (target_multiplier ** target_steps), 2)

        # Never automatically enable a newly created ladder challenge; the user must explicitly enable it.
        init_enabled = 0
        init_status = "PAUSED"
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sports_ladder_challenge
                (challenge_id, user_id, ladder_type, status, current_step, starting_stake, current_bankroll, target_payout, auto_rollover, is_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    challenge_id,
                    user_id,
                    norm_type,
                    init_status,
                    base_stake,
                    base_stake,
                    target_payout,
                    1 if auto_rollover else 0,
                    init_enabled,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()

        step1_odds = 0.5714 if norm_type == "COMPOUNDER_100" else (0.77 if norm_type == "SPEEDRUN_3H" else 0.562)
        step1_payout = round(base_stake * 1.75, 2) if norm_type == "COMPOUNDER_100" else (round(base_stake * 1.30, 2) if norm_type == "SPEEDRUN_3H" else round(base_stake * 1.78, 2))
        cls.save_step(
            challenge_id=challenge_id,
            step_number=1,
            wager=base_stake,
            combined_odds=step1_odds,
            potential_payout=step1_payout,
            legs=[],
            status="PENDING",
        )

        logger.info(
            f"[LadderManager] Created new 10-step ladder challenge ({norm_type}) {challenge_id} for user {user_id} with ${base_stake:.2f}"
        )
        return cls.get_active_challenge(user_id, norm_type)  # type: ignore

    @staticmethod
    def get_ladder_steps(challenge_id: str) -> List[Dict[str, Any]]:
        """Returns all 10 steps for a given challenge, ordered chronologically by step number."""
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM sports_ladder_steps
                WHERE challenge_id = ?
                ORDER BY step_number ASC,
                         CASE status
                             WHEN 'ACTIVE' THEN 1
                             WHEN 'STAGED' THEN 2
                             WHEN 'PENDING' THEN 3
                             WHEN 'SETTLED_WIN' THEN 4
                             WHEN 'SETTLED_LOSS' THEN 5
                             ELSE 6
                         END ASC,
                         rowid DESC
                """,
                (challenge_id,),
            )
            rows = cursor.fetchall()
            steps = []
            seen_steps = set()
            for r in rows:
                step_dict = dict(r)
                s_num = step_dict.get("step_number")
                if s_num in seen_steps:
                    continue
                seen_steps.add(s_num)
                try:
                    step_dict["legs"] = json.loads(step_dict.get("legs_json") or "[]")
                except Exception:
                    step_dict["legs"] = []
                steps.append(step_dict)
            return sorted(steps, key=lambda s: s.get("step_number", 0))

    @classmethod
    def clear_unexecuted_pending_steps(cls, user_id: int, ladder_type: str = "STANDARD", force_clear_locked: bool = False) -> int:
        """Removes unexecuted PENDING steps on active challenge so explicit Customize updates regenerate cleanly."""
        chal = cls.get_active_challenge(user_id, ladder_type)
        if not chal:
            return 0
        cid = chal["challenge_id"]
        removed = 0
        with _get_connection() as conn:
            rows = conn.execute(
                "SELECT step_id, legs_json FROM sports_ladder_steps WHERE challenge_id = ? AND status = 'PENDING' AND (executed_order_id IS NULL OR executed_order_id = '')",
                (cid,),
            ).fetchall()
            for r in rows:
                if not force_clear_locked:
                    try:
                        legs = json.loads(r["legs_json"] or "[]")
                        if legs and (all(bool(lg.get("custom_override")) for lg in legs if isinstance(lg, dict)) or any(bool(lg.get("step_locked")) for lg in legs if isinstance(lg, dict))):
                            continue
                    except Exception:
                        pass
                conn.execute("DELETE FROM sports_ladder_steps WHERE step_id = ?", (r["step_id"],))
                removed += 1
            if removed:
                conn.commit()
        return removed

    @classmethod
    def save_step(
        cls,
        challenge_id: str,
        step_number: int,
        wager: float,
        combined_odds: float,
        potential_payout: float,
        legs: List[Dict[str, Any]],
        status: str = "PENDING",
        executed_order_id: Optional[str] = None,
        start_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates or updates a step definition in the ladder."""
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        step_id = f"{challenge_id}_step_{step_number}"
        legs_str = json.dumps(legs)

        with _get_connection() as conn:
            # Protect locked steps from automated PENDING/STAGED overwrites
            if status in ("PENDING", "STAGED") and executed_order_id is None and not any("step_locked" in (l or {}) for l in (legs or [])):
                existing_row = conn.execute(
                    "SELECT status, wager, combined_odds, potential_payout, legs_json FROM sports_ladder_steps WHERE step_id = ?",
                    (step_id,),
                ).fetchone()
                if existing_row and existing_row["legs_json"]:
                    try:
                        ex_legs = json.loads(existing_row["legs_json"])
                        if any(bool(xl.get("step_locked")) for xl in ex_legs):
                            return {
                                "step_id": step_id,
                                "challenge_id": challenge_id,
                                "step_number": step_number,
                                "status": existing_row["status"],
                                "wager": existing_row["wager"],
                                "combined_odds": existing_row["combined_odds"],
                                "potential_payout": existing_row["potential_payout"],
                                "legs": ex_legs,
                            }
                    except Exception:
                        pass
            conn.execute(
                """
                INSERT INTO sports_ladder_steps
                (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, executed_order_id, start_time, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?)
                ON CONFLICT(step_id) DO UPDATE SET
                    status=excluded.status,
                    wager=excluded.wager,
                    combined_odds=excluded.combined_odds,
                    potential_payout=excluded.potential_payout,
                    legs_json=excluded.legs_json,
                    actual_payout=CASE
                        WHEN excluded.status IN ('PENDING', 'STAGED') AND excluded.executed_order_id IS NULL THEN 0.0
                        ELSE sports_ladder_steps.actual_payout
                    END,
                    settle_time=CASE
                        WHEN excluded.status IN ('PENDING', 'STAGED') AND excluded.executed_order_id IS NULL THEN NULL
                        ELSE sports_ladder_steps.settle_time
                    END,
                    executed_order_id=CASE
                        WHEN excluded.status IN ('PENDING', 'STAGED') AND excluded.executed_order_id IS NULL THEN NULL
                        ELSE COALESCE(excluded.executed_order_id, sports_ladder_steps.executed_order_id)
                    END,
                    start_time=CASE
                        WHEN excluded.status IN ('PENDING', 'STAGED') AND excluded.executed_order_id IS NULL THEN excluded.start_time
                        ELSE COALESCE(excluded.start_time, sports_ladder_steps.start_time)
                    END
                WHERE sports_ladder_steps.status NOT IN ('SETTLED_WIN', 'SETTLED_LOSS')
                """,
                (
                    step_id,
                    challenge_id,
                    step_number,
                    status,
                    round(wager, 2),
                    round(combined_odds, 4),
                    round(potential_payout, 2),
                    legs_str,
                    executed_order_id,
                    start_time,
                    now_iso,
                ),
            )
            conn.commit()

        return {
            "step_id": step_id,
            "challenge_id": challenge_id,
            "step_number": step_number,
            "status": status,
            "wager": wager,
            "combined_odds": combined_odds,
            "potential_payout": potential_payout,
            "legs": legs,
        }

    @classmethod
    def clear_pending_step(cls, challenge_id: str, step_number: int, reason: str = "") -> bool:
        """Empties the legs of a PENDING/STAGED step that was never placed, even if its legs are
        locked, so the auto-populator re-fills it. Used when a step can never execute (Dec 14 audit:
        steps were staged on games that start before the previous step can settle)."""
        step_id = f"{challenge_id}_step_{step_number}"
        with _get_connection() as conn:
            cur = conn.execute(
                "UPDATE sports_ladder_steps SET legs_json = '[]', combined_odds = 0.0, potential_payout = 0.0, start_time = NULL "
                "WHERE step_id = ? AND status IN ('PENDING', 'STAGED') AND executed_order_id IS NULL",
                (step_id,),
            )
            conn.commit()
            changed = cur.rowcount > 0
        if changed:
            logger.warning(f"[LadderManager] Cleared pending step {step_id} for re-staging: {reason}")
        return changed

    @classmethod
    def record_step_execution(
        cls,
        challenge_id: str,
        step_number: int,
        order_id: str,
        wager: float,
        combined_odds: float,
        legs: List[Dict[str, Any]],
        potential_payout: Optional[float] = None,
    ) -> None:
        """Marks a step as ACTIVE when the order has been submitted to Kalshi/Paper."""
        if potential_payout is None or potential_payout <= 0:
            # Preserve existing fee-adjusted net potential_payout if already stored on the step
            try:
                with _get_connection() as conn:
                    row = conn.execute(
                        "SELECT potential_payout FROM sports_ladder_steps WHERE challenge_id = ? AND step_number = ? ORDER BY created_at DESC LIMIT 1",
                        (challenge_id, step_number),
                    ).fetchone()
                    if row and row["potential_payout"] and float(row["potential_payout"]) > 0:
                        potential_payout = round(float(row["potential_payout"]), 2)
            except Exception:
                pass
        if potential_payout is None or potential_payout <= 0:
            potential_payout = round(wager / max(0.01, combined_odds), 2)
        cls.save_step(
            challenge_id=challenge_id,
            step_number=step_number,
            wager=wager,
            combined_odds=combined_odds,
            potential_payout=potential_payout,
            legs=legs,
            status="ACTIVE",
            executed_order_id=order_id,
        )
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        with _get_connection() as conn:
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET current_step = ?, status = 'ACTIVE', updated_at = ?
                WHERE challenge_id = ?
                """,
                (step_number, now_iso, challenge_id),
            )
            conn.commit()
        logger.info(
            f"[LadderManager] Challenge {challenge_id} Step {step_number} ACTIVE with order {order_id} (Wager: ${wager:.2f})"
        )

    @classmethod
    def record_step_settlement(
        cls,
        challenge_id: str,
        step_number: int,
        is_win: bool,
        actual_payout: float,
        step_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Settles a step. On WIN, rolls 100% of payout into next bankroll. On LOSS, fails/resets."""
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        step_status = "SETTLED_WIN" if is_win else "SETTLED_LOSS"
        target_step_id = step_id or f"{challenge_id}_step_{step_number}"

        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE sports_ladder_steps
                SET status = ?, actual_payout = ?, settle_time = ?
                WHERE (step_id = ? OR (challenge_id = ? AND step_number = ?)) AND status = 'ACTIVE'
                """,
                (step_status, round(actual_payout, 2), now_iso, target_step_id, challenge_id, step_number),
            )
            if cursor.rowcount == 0:
                logger.warning(
                    f"[LadderManager] Step {target_step_id} is not in ACTIVE state or already settled."
                )
                return {
                    "status": "ignored",
                    "message": f"Step {target_step_id} is not in ACTIVE state or already settled",
                }

            # Retrieve challenge details
            cursor.execute(
                "SELECT * FROM sports_ladder_challenge WHERE challenge_id = ?",
                (challenge_id,),
            )
            chal = cursor.fetchone()
            if not chal:
                return {"status": "error", "message": "Challenge not found"}

            chal_dict = dict(chal)

            if is_win:
                next_step = step_number + 1
                norm_type = str(chal_dict.get("ladder_type") or "STANDARD").upper()
                max_steps = 15 if norm_type == "COMPOUNDER_100" else (5 if norm_type == "SPEEDRUN_3H" else 10)
                new_status = "COMPLETED" if next_step > max_steps else "WON_STEP"

                # Profit Vault / Bankroll Ratchet (#2): skim configured % of net profit on wins >= vault_start_step
                prev_vault = round(float(chal_dict.get("vault_balance") or 0.0), 2)
                skim_pct = max(0.0, min(50.0, float(chal_dict.get("vault_skim_pct") or 0.0)))
                vault_start = max(1, int(chal_dict.get("vault_start_step") or 3))
                step_row_w = conn.execute(
                    "SELECT wager FROM sports_ladder_steps WHERE challenge_id = ? AND step_number = ? ORDER BY rowid DESC LIMIT 1",
                    (challenge_id, step_number),
                ).fetchone()
                step_wager = float(step_row_w["wager"]) if (step_row_w and step_row_w["wager"]) else float(chal_dict.get("current_bankroll") or 0.0)
                net_profit = max(0.0, round(actual_payout - step_wager, 2))
                vault_skim = 0.0
                if step_number >= vault_start and skim_pct > 0.0 and net_profit > 0.0 and next_step <= max_steps:
                    vault_skim = round(net_profit * (skim_pct / 100.0), 2)
                new_vault = round(prev_vault + vault_skim, 2)
                new_bankroll = round(max(0.10, actual_payout - vault_skim), 2)

                conn.execute(
                    """
                    UPDATE sports_ladder_challenge
                    SET current_step = ?, current_bankroll = ?, vault_balance = ?, status = ?, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (min(max_steps, next_step), new_bankroll, new_vault, new_status, now_iso, challenge_id),
                )
                conn.commit()
                logger.info(
                    f"[LadderManager] Step {step_number} WON! Payout=${actual_payout:.2f} | "
                    f"Vault Skim=${vault_skim:.2f} (Vault=${new_vault:.2f}) | Rollover=${new_bankroll:.2f} | Status={new_status}"
                )
                return {
                    "status": "ok",
                    "challenge_id": challenge_id,
                    "step_number": step_number,
                    "result": "WIN",
                    "payout": new_bankroll,
                    "gross_payout": round(actual_payout, 2),
                    "vault_skim": vault_skim,
                    "vault_balance": new_vault,
                    "next_step": next_step,
                    "challenge_status": new_status,
                }
            else:
                starting_stake = round(float(chal_dict.get("starting_stake") or 10.0), 2)
                norm_type = str(chal_dict.get("ladder_type") or "STANDARD").upper()
                user_id = int(chal_dict.get("user_id") or 1)
                auto_rollover = bool(chal_dict.get("auto_rollover", 1))
                # Mark this failed challenge FAILED without destroying its settled step history.
                conn.execute(
                    """
                    UPDATE sports_ladder_challenge
                    SET status = 'FAILED', current_bankroll = 0.0, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (now_iso, challenge_id),
                )
                # Remove only unexecuted future pending/staged steps on the failed cycle (preserve settled steps).
                conn.execute(
                    """
                    DELETE FROM sports_ladder_steps
                    WHERE challenge_id = ? AND step_number != ? AND status IN ('PENDING', 'STAGED', 'SCHEDULED')
                    """,
                    (challenge_id, step_number),
                )
                conn.commit()

                # Spawn a brand-new challenge cycle starting cleanly at Step 1 so prior wins/losses remain intact.
                fresh_chal = cls.get_or_create_active_challenge(
                    user_id=user_id,
                    ladder_type=norm_type,
                    starting_stake=starting_stake,
                    auto_rollover=auto_rollover,
                )
                new_chal_id = fresh_chal.get("challenge_id", challenge_id)
                # Preserve cumulative locked Profit Vault & user's ratchet settings onto the new cycle
                prev_vault_loss = round(float(chal_dict.get("vault_balance") or 0.0), 2)
                prev_skim_loss = float(chal_dict.get("vault_skim_pct") or 20.0)
                prev_vstart_loss = int(chal_dict.get("vault_start_step") or 3)
                conn.execute(
                    """
                    UPDATE sports_ladder_challenge
                    SET vault_balance = ?, vault_skim_pct = ?, vault_start_step = ?
                    WHERE challenge_id = ?
                    """,
                    (prev_vault_loss, prev_skim_loss, prev_vstart_loss, new_chal_id),
                )
                conn.commit()

                logger.warning(
                    f"[LadderManager] Step {step_number} LOST for challenge {challenge_id} (archived FAILED). "
                    f"Spawned fresh challenge {new_chal_id} at Step 1 (${starting_stake:.2f})."
                )
                return {
                    "status": "ok",
                    "challenge_id": new_chal_id,
                    "failed_challenge_id": challenge_id,
                    "step_number": step_number,
                    "result": "LOSS",
                    "payout": 0.0,
                    "challenge_status": fresh_chal.get("status", "ACTIVE"),
                    "current_step": 1,
                    "current_bankroll": starting_stake,
                }

    @classmethod
    def update_vault_config(
        cls,
        user_id: int,
        ladder_type: str = "COMPOUNDER_100",
        vault_skim_pct: float = 20.0,
        vault_start_step: int = 3,
    ) -> Optional[Dict[str, Any]]:
        """Update Profit Vault / Bankroll Ratchet settings on the user's active challenge."""
        chal = cls.get_active_challenge(user_id, ladder_type=ladder_type)
        if not chal:
            return None
        skim = round(max(0.0, min(50.0, float(vault_skim_pct))), 1)
        start_s = max(1, min(15, int(vault_start_step)))
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        with _get_connection() as conn:
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET vault_skim_pct = ?, vault_start_step = ?, updated_at = ?
                WHERE challenge_id = ?
                """,
                (skim, start_s, now_iso, chal["challenge_id"]),
            )
            conn.commit()
        chal["vault_skim_pct"] = skim
        chal["vault_start_step"] = start_s
        return chal

    @classmethod
    def get_last_user_starting_stake(cls, user_id: int, ladder_type: str = "STANDARD") -> Optional[float]:
        norm_type = (ladder_type or "STANDARD").upper()
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT starting_stake FROM sports_ladder_challenge
                    WHERE user_id = ? AND UPPER(ladder_type) = ? AND starting_stake IS NOT NULL AND starting_stake > 0
                    ORDER BY rowid DESC LIMIT 1
                    """,
                    (user_id, norm_type),
                )
                row = cur.fetchone()
                if row and row["starting_stake"]:
                    return round(float(row["starting_stake"]), 2)
        except Exception as e:
            logger.warning(f"[LadderManager] Failed to get last starting stake: {e}")
        return None

    @classmethod
    def update_starting_stake(
        cls,
        user_id: int,
        ladder_type: str = "STANDARD",
        starting_stake: float = 10.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Updates the starting stake for a user's ladder challenge.
        If challenge is at Step 1, updates current bankroll and Step 1 wager as well.
        Recalculates target payout accurately for STANDARD, SPEEDRUN_3H, and COMPOUNDER_100.
        """
        norm_type = (ladder_type or "STANDARD").upper()
        base_stake = round(max(0.10, float(starting_stake)), 2)

        if norm_type == "COMPOUNDER_100":
            try:
                from backend.sports_engine.ladder_picker import LadderPicker as _LPR
                _rc = _LPR.get_rollover_90_custom_config(user_id=user_id)
                _r_steps = max(5, min(20, int(_rc.get("target_steps") or 15)))
                _r_legs = max(4, min(12, int(_rc.get("legs_per_step") or 4)))
                _r_fl = float(_rc.get("min_leg_floor") or 0.88)
                _r_mx = float(_rc.get("max_leg_ceiling") or 0.95)
                _avg_l = min(_r_mx, _r_fl + 0.01)
                default_odds = round(max(0.25, min(0.85, _avg_l ** _r_legs)), 4)
                mult = round(1.0 / max(0.25, default_odds), 4)
            except Exception:
                _r_steps, default_odds, mult = 15, 0.5584, 1.7908
            target_payout = round(base_stake * (mult ** _r_steps), 2)
        elif norm_type == "SPEEDRUN_3H":
            target_payout = round(base_stake * (1.30 ** 5), 2)
            default_odds = 0.77
            mult = 1.30
        else:
            target_payout = round(base_stake * (1.78 ** 10), 2)
            default_odds = 0.562
            mult = 1.78

        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        active = cls.get_active_challenge(user_id, norm_type)
        if not active:
            return cls.get_or_create_active_challenge(user_id, norm_type, starting_stake=base_stake)

        chal_id = active["challenge_id"]
        cur_step = int(active.get("current_step") or 1)

        with _get_connection() as conn:
            if cur_step == 1:
                # At Step 1: update starting stake and current bankroll
                conn.execute(
                    """
                    UPDATE sports_ladder_challenge
                    SET starting_stake = ?, current_bankroll = ?, target_payout = ?, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (base_stake, base_stake, target_payout, now_iso, chal_id),
                )
            else:
                # Mid-ladder: update starting_stake for subsequent cycles without corrupting active rollover bankroll
                conn.execute(
                    """
                    UPDATE sports_ladder_challenge
                    SET starting_stake = ?, target_payout = ?, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (base_stake, target_payout, now_iso, chal_id),
                )
            conn.commit()

        # Cascade-update wager & potential payout across all unexecuted PENDING steps (preserving locked/staged legs!)
        if cur_step == 1:
            cls.sync_pending_step_wagers(chal_id, base_stake)

        logger.info(f"[LadderManager] Updated starting stake for {norm_type} to ${base_stake:.2f} for user {user_id}")
        return cls.get_challenge(chal_id)

    @classmethod
    def sync_pending_step_wagers(cls, challenge_id: str, starting_bankroll: float) -> int:
        """
        Re-chains wager & potential_payout on all unexecuted PENDING/STAGED steps
        of a challenge from `starting_bankroll` WITHOUT touching legs_json,
        step_locked, or custom_override flags.
        """
        try:
            from backend.sports_engine.ladder_picker import calc_kalshi_net_parlay_payout
        except Exception:
            return 0
        running = round(max(0.10, float(starting_bankroll or 0.10)), 2)
        updated = 0
        with _get_connection() as conn:
            rows = conn.execute(
                """
                SELECT step_id, step_number, status, wager, combined_odds, potential_payout, executed_order_id
                FROM sports_ladder_steps
                WHERE challenge_id = ?
                ORDER BY step_number ASC
                """,
                (challenge_id,),
            ).fetchall()
            for r in rows:
                st = str(r["status"] or "").upper()
                if st in ("SETTLED_WIN", "WON_STEP"):
                    running = round(float(r["potential_payout"] or r["wager"] or running), 2)
                    continue
                if st == "ACTIVE" and r["executed_order_id"]:
                    running = round(float(r["potential_payout"] or r["wager"] or running), 2)
                    continue
                if st not in ("PENDING", "STAGED"):
                    continue
                comb = float(r["combined_odds"] or 0.52)
                if comb <= 0.01 or comb >= 0.99:
                    comb = 0.52
                net = calc_kalshi_net_parlay_payout(running, comb)
                new_pay = round(float(net.get("net_payout") or round(running / comb, 2)), 2)
                conn.execute(
                    "UPDATE sports_ladder_steps SET wager = ?, potential_payout = ? WHERE step_id = ?",
                    (running, new_pay, r["step_id"]),
                )
                running = new_pay
                updated += 1
            if updated:
                conn.commit()
        return updated

    @classmethod
    def reset_challenge(
        cls,
        user_id: int,
        ladder_type: str = "STANDARD",
        starting_stake: Optional[float] = None,
        auto_rollover: bool = True,
        is_enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Closes active challenges of the specified ladder_type and creates a fresh Step 1 challenge.
        Guarantees that if the user had turned the ladder OFF, it remains OFF until explicitly enabled.
        Also cleanly cancels any in-flight or pending steps from prior challenges.
        Preserves user's configured trade size/starting stake across resets.
        """
        norm_type = (ladder_type or "STANDARD").upper()
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        
        # Determine starting stake: user-entered > prior challenge setting > default $10.00
        if starting_stake is not None and float(starting_stake) > 0:
            base_stake = round(float(starting_stake), 2)
        else:
            prev_stake = cls.get_last_user_starting_stake(user_id, norm_type)
            base_stake = prev_stake if prev_stake is not None and prev_stake > 0 else 10.0

        if norm_type == "COMPOUNDER_100":
            try:
                from backend.sports_engine.ladder_picker import LadderPicker as _LPR
                _rc = _LPR.get_rollover_90_custom_config(user_id=user_id)
                _r_steps = max(5, min(20, int(_rc.get("target_steps") or 15)))
                _r_legs = max(4, min(12, int(_rc.get("legs_per_step") or 4)))
                _r_fl = float(_rc.get("min_leg_floor") or 0.88)
                _r_mx = float(_rc.get("max_leg_ceiling") or 0.95)
                _avg_l = min(_r_mx, _r_fl + 0.01)
                default_odds = round(max(0.25, min(0.85, _avg_l ** _r_legs)), 4)
                mult = round(1.0 / max(0.25, default_odds), 4)
            except Exception:
                _r_steps, default_odds, mult = 15, 0.5584, 1.7908
            target_payout = round(base_stake * (mult ** _r_steps), 2)
        elif norm_type == "SPEEDRUN_3H":
            target_payout = round(base_stake * (1.30 ** 5), 2)
            default_odds = 0.77
            mult = 1.30
        else:
            target_payout = round(base_stake * (1.78 ** 10), 2)
            default_odds = 0.562
            mult = 1.78

        rollover_int = 1 if auto_rollover else 0

        with _get_connection() as conn:
            cursor = conn.cursor()
            # 1. Inspect existing active/paused challenges to inherit user's enabled preference
            cursor.execute(
                """
                SELECT challenge_id, is_enabled, status FROM sports_ladder_challenge
                WHERE user_id = ? AND UPPER(ladder_type) = ? AND status IN ('ACTIVE', 'WON_STEP', 'PAUSED', 'FAILED')
                ORDER BY rowid DESC
                """,
                (user_id, norm_type),
            )
            old_rows = cursor.fetchall()
            old_ids = [r["challenge_id"] for r in old_rows]

            # A step with a real order still in play must never be cancelled: archiving its
            # challenge stops the ladder from ever settling it, so the real win/loss went
            # missing from ladder stats (audit Dec 14: 23 such combos, -$153 untracked).
            if old_ids:
                _ph = ",".join("?" for _ in old_ids)
                _live = conn.execute(
                    f"""
                    SELECT step_number, executed_order_id FROM sports_ladder_steps
                    WHERE challenge_id IN ({_ph})
                      AND executed_order_id IS NOT NULL AND executed_order_id != ''
                      AND status NOT IN ('SETTLED_WIN', 'SETTLED_LOSS', 'CANCELLED')
                    """,
                    old_ids,
                ).fetchall()
                if _live:
                    raise LadderStepInPlayError(
                        f"{norm_type} ladder step {_live[0]['step_number']} has a live order in play "
                        f"({_live[0]['executed_order_id']}). Wait for it to settle before resetting the ladder."
                    )

            if is_enabled is not None:
                target_enabled = 1 if is_enabled else 0
                target_status = "ACTIVE" if is_enabled else "PAUSED"
            elif old_rows:
                prev_en = int(old_rows[0]["is_enabled"]) if old_rows[0]["is_enabled"] is not None else 0
                prev_st = str(old_rows[0]["status"] or "PAUSED")
                if prev_en == 1 and prev_st in ("ACTIVE", "WON_STEP"):
                    target_enabled = 1
                    target_status = "ACTIVE"
                else:
                    target_enabled = 0
                    target_status = "PAUSED"
            else:
                target_enabled = 0
                target_status = "PAUSED"

            # 2. Archive previous challenges
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET status = 'ARCHIVED', updated_at = ?
                WHERE user_id = ? AND UPPER(ladder_type) = ? AND status IN ('ACTIVE', 'WON_STEP', 'PAUSED', 'FAILED')
                """,
                (now_iso, user_id, norm_type),
            )

            # 3. Cleanly cancel all pending and active steps from archived challenges
            if old_ids:
                placeholders = ",".join("?" for _ in old_ids)
                conn.execute(
                    f"""
                    UPDATE sports_ladder_steps
                    SET status = 'CANCELLED'
                    WHERE challenge_id IN ({placeholders}) AND status IN ('PENDING', 'ACTIVE')
                    """,
                    old_ids,
                )
            conn.commit()

        challenge_id = f"lad_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sports_ladder_challenge
                (challenge_id, user_id, ladder_type, status, current_step, starting_stake, current_bankroll, target_payout, auto_rollover, is_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    challenge_id,
                    user_id,
                    norm_type,
                    target_status,
                    base_stake,
                    base_stake,
                    target_payout,
                    rollover_int,
                    target_enabled,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()

        # Step 1 record inserted: wager = starting_stake, potential_payout = round(starting_stake * mult, 2), combined_odds = default_odds, status = 'PENDING', legs = []
        cls.save_step(
            challenge_id=challenge_id,
            step_number=1,
            wager=base_stake,
            combined_odds=default_odds,
            potential_payout=round(base_stake * mult, 2),
            legs=[],
            status="PENDING",
        )

        logger.info(
            f"[LadderManager] Reset challenge ({norm_type}) for user {user_id}: new challenge {challenge_id} "
            f"stake=${base_stake:.2f}, is_enabled={target_enabled}, status={target_status}"
        )
        return cls.get_challenge(challenge_id)  # type: ignore

    @classmethod
    def set_auto_rollover(cls, challenge_id: str, auto_rollover: bool) -> None:
        """Toggles the auto-rollover execution flag for the challenge."""
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        with _get_connection() as conn:
            conn.execute(
                """
                UPDATE sports_ladder_challenge
                SET auto_rollover = ?, updated_at = ?
                WHERE challenge_id = ?
                """,
                (1 if auto_rollover else 0, now_iso, challenge_id),
            )
            conn.commit()

import time

from core.exp_table import EXP_TO_NEXT, guess_level_from_exp
from core.meso import MesoCounter
from collections import deque
from dataclasses import dataclass, field


@dataclass
class Snapshot:
    """A single OCR reading from the status bar."""
    timestamp: float
    level: int = 0
    exp_current: int = 0
    exp_percent: float = 0.0
    exp_total: int = 0        # total EXP needed for this level
    exp_remaining: int = 0    # remaining EXP to level up
    hp_current: int = 0
    hp_max: int = 0
    mp_current: int = 0
    mp_max: int = 0


@dataclass
class Delta:
    """Change between two consecutive readings."""
    timestamp: float
    run_ts: float = 0.0  # tracked (running) seconds when it happened; pauses excluded
    exp_gained: int = 0
    hp_consumed: int = 0  # max - current change (potion usage indicator)
    mp_consumed: int = 0


@dataclass
class Stats:
    # Current state
    level: int = 0
    exp_current: int = 0
    exp_percent: float = 0.0
    exp_remaining: int = 0
    exp_total: int = 0
    hp_current: int = 0
    hp_max: int = 0
    mp_current: int = 0
    mp_max: int = 0
    # Rates
    exp_per_min: float = 0.0
    hp_per_min: float = 0.0  # HP consumption per min
    mp_per_min: float = 0.0  # MP consumption per min
    # Projections
    exp_10min: float = 0.0
    exp_60min: float = 0.0
    # Level up
    time_to_level: str = "--"
    # Accumulated within time windows
    acc_1min: dict = field(default_factory=lambda: {"exp": 0, "hp": 0, "mp": 0})
    acc_10min: dict = field(default_factory=lambda: {"exp": 0, "hp": 0, "mp": 0})
    acc_60min: dict = field(default_factory=lambda: {"exp": 0, "hp": 0, "mp": 0})
    acc_total: dict = field(default_factory=lambda: {"exp": 0, "hp": 0, "mp": 0})
    # Gold tracking
    gold_earned: int = 0
    gold_per_min: float = 0.0
    gold_pickups: int = 0
    # Session info
    elapsed_seconds: int = 0
    data_count: int = 0
    rejected_count: int = 0


class Tracker:
    def __init__(self):
        self.snapshots: deque[Snapshot] = deque(maxlen=7200)
        self.deltas: deque[Delta] = deque(maxlen=7200)
        self.start_time: float | None = None
        self.last_snapshot: Snapshot | None = None
        self.gold_start: int | None = None
        self.gold_current: int | None = None
        self.gold_timestamp: float | None = None
        self.active_seconds: float = 0.0   # time covered by valid readings (rate denominator)
        self.paused: bool = False
        self._clock_accum: float = 0.0     # wall-clock run time, excluding pauses (display)
        self._clock_since: float | None = None
        self.rejected_count: int = 0
        self.ref_level: int | None = None   # last trusted level; survives pause/resume
        self._level_votes: list[int] = []   # levels of recent readings that broke continuity
        self._pending_base: int | None = None
        self._chain_start: float = 0.0      # when the current baseline was taken
        self.meso = MesoCounter()
        self.pickups_since_inventory = 0
        self.gold_before_inventory = 0     # pickups counted before the first inventory read
        self.current_map: str | None = None
        self.map_votes: dict[str, int] = {}
        self.map_locked = False
        self.job_counts: dict[str, int] = {}
        self.level_start: int | None = None

    def reset(self, keep_context: bool = False):
        """Clear all stats. keep_context keeps the current map and job (same place, same character)."""
        jobs = dict(self.job_counts)
        self.snapshots.clear()
        self.deltas.clear()
        self.start_time = None
        self.last_snapshot = None
        self.gold_start = None
        self.gold_current = None
        self.gold_timestamp = None
        self.active_seconds = 0.0
        self.paused = False
        self.rejected_count = 0
        self._clock_accum = 0.0
        self._clock_since = None
        self.meso = MesoCounter()
        self.pickups_since_inventory = 0
        self.gold_before_inventory = 0     # pickups counted before the first inventory read
        self.ref_level = None
        self._level_votes = []
        self._pending_base = None
        self._chain_start = 0.0
        # The map is read again after every reset (you may have moved); the job is kept
        self.current_map = None
        self.map_votes = {}
        self.map_locked = False
        self.job_counts = jobs if keep_context else {}
        self.level_start = None

    # ── gold ──
    def add_meso_sample(self, amounts: list[int]):
        """One sample of the pickup-message column (oldest→newest)."""
        if self.paused:
            return
        self.pickups_since_inventory += self.meso.feed(amounts)

    def gold_earned(self) -> int:
        """Mesos counted from pickup messages (an estimate)."""
        return self.meso.total

    # ── map ──
    MAP_READS = 3  # minimap reads after ▶ 開始 before the map is fixed for this record

    def note_map(self, name: str | None):
        """Collect the first few minimap readings after ▶ 開始 and fix the map to the
        most common one. It is not read again until a reset: experience is tracked on
        one map, and re-reading made small OCR differences ("烏魯莊園1" / "烏魯莊園")
        look like map changes."""
        if self.map_locked or not name:
            return
        self.map_votes[name] = self.map_votes.get(name, 0) + 1
        self.current_map = max(self.map_votes.items(), key=lambda kv: kv[1])[0]
        if sum(self.map_votes.values()) >= self.MAP_READS:
            self.map_locked = True

    def needs_map_or_job(self) -> bool:
        return not self.map_locked or sum(self.job_counts.values()) < self.MAP_READS

    def note_job(self, job: str | None):
        if job:
            self.job_counts[job] = self.job_counts.get(job, 0) + 1

    def main_job(self) -> str:
        if not self.job_counts:
            return "未知"
        return max(self.job_counts.items(), key=lambda kv: kv[1])[0]

    def main_map(self) -> str:
        return self.current_map or "未知"

    def running_seconds(self) -> float:
        extra = time.time() - self._clock_since if self._clock_since is not None else 0.0
        return self._clock_accum + extra

    def pause(self):
        if self._clock_since is not None:
            self._clock_accum += time.time() - self._clock_since
            self._clock_since = None
        self.paused = True

    def resume(self):
        """Resume tracking; the next reading becomes a fresh baseline so EXP
        earned (or time spent) while paused isn't counted."""
        if not self.snapshots and self._clock_accum < 1:
            self.start_time = time.time()  # first real start of the session
        self.paused = False
        self.last_snapshot = None
        self._clock_since = time.time()
        self.meso.rebase()

    @staticmethod
    def is_consistent(ocr_result) -> bool:
        """Reject OCR misreads: EXP and % must match the level's EXP requirement."""
        lv, cur, pct = ocr_result.level, ocr_result.exp_current, ocr_result.exp_percent
        if not lv or cur is None or not pct:
            return False
        need = EXP_TO_NEXT.get(lv)
        if not need or cur >= need:
            return False
        return abs(cur / need * 100.0 - pct) <= 0.6

    # A level can only stay the same or go up by one between readings. OCR can
    # still produce "consistent" nonsense: e.g. an extra digit on the EXP number
    # (17,204 -> 172,040) makes the level guess land on Lv.69, because the Lv.69
    # requirement happens to be ~10x the Lv.36 one.
    _LEVEL_REBASE_VOTES = 6   # ~30s of agreeing readings to accept a new level

    def _repair(self, r):
        """OCR sometimes reads the '[' after the EXP number as a digit (17204 -> 172041).
        That value is still 'consistent' with some other level (Lv.69 needs ~10x Lv.36),
        so: if dropping the last digit fits the level we're on, use that instead."""
        ref = self.last_snapshot.level if self.last_snapshot else self.ref_level
        if ref is None or r.exp_current is None or not r.exp_percent:
            return r
        if r.level is None or getattr(r, "level_guessed", False):
            # Level box not read: decide between "same level" and "just levelled up"
            # ourselves. Early in a level both fit the %, so: EXP went down -> level-up.
            fits = [lv for lv in (ref, ref + 1)
                    if EXP_TO_NEXT.get(lv) and r.exp_current < EXP_TO_NEXT[lv]
                    and abs(r.exp_current / EXP_TO_NEXT[lv] * 100 - r.exp_percent) <= 0.6]
            if fits:
                went_down = self.last_snapshot is not None and r.exp_current < self.last_snapshot.exp_current
                lv = ref + 1 if (went_down and ref + 1 in fits) else (ref if ref in fits else fits[0])
                need = EXP_TO_NEXT[lv]
                r.level, r.level_guessed = lv, False
                r.exp_total, r.exp_remaining = need, need - r.exp_current
                return r
        if r.level in (ref, ref + 1) or r.exp_current < 10:
            return r
        # Another reading of the same text may fit the level we're on
        # (e.g. "24360112.50%" = 24360 at 12.50%, not 243601 at 2.50%)
        for cur, pct in getattr(r, "exp_candidates", []) or []:
            for lv in (ref, ref + 1):
                need = EXP_TO_NEXT.get(lv)
                if need and cur < need and abs(cur / need * 100 - pct) <= 0.6:
                    r.level, r.exp_current, r.exp_percent, r.level_guessed = lv, cur, pct, False
                    r.exp_total, r.exp_remaining = need, need - cur
                    return r
        cur = r.exp_current // 10
        for lv in (ref, ref + 1):
            need = EXP_TO_NEXT.get(lv)
            if need and cur < need and abs(cur / need * 100 - r.exp_percent) <= 0.6:
                r.level, r.exp_current, r.level_guessed = lv, cur, False
                r.exp_total, r.exp_remaining = need, need - cur
                break
        return r

    @staticmethod
    def _ambiguous(r) -> bool:
        """A guessed level is ambiguous if the number without its last digit also fits a level."""
        if not getattr(r, "level_guessed", False) or r.exp_current < 100_000:
            return False
        return guess_level_from_exp(r.exp_current // 10, r.exp_percent) is not None

    def _level_check(self, r) -> str:
        """'ok', 'wait' (not trusted yet, not an error) or 'reject'."""
        level = r.level
        ref = self.last_snapshot.level if self.last_snapshot else self.ref_level
        if ref is None:
            # First baseline: never from an ambiguous guess, and only after two
            # readings in a row agree on the level.
            if self._ambiguous(r):
                return "reject"
            if self._pending_base == level:
                self._pending_base = None
                return "ok"
            self._pending_base = level
            return "wait"
        if level in (ref, ref + 1):
            self._level_votes = []
            return "ok"
        # Not continuous. If many readings in a row agree on this level, our
        # reference was the wrong one: drop what was counted on top of it.
        self._level_votes.append(level)
        recent = self._level_votes[-self._LEVEL_REBASE_VOTES:]
        if len(recent) == self._LEVEL_REBASE_VOTES and len(set(recent)) == 1:
            self._level_votes = []
            bad = self._chain_start
            self.deltas = type(self.deltas)((d for d in self.deltas if d.timestamp < bad),
                                            maxlen=self.deltas.maxlen)
            self.last_snapshot = None
            self.ref_level = level
            self.level_start = level if not self.deltas else self.level_start
            return "ok"
        return "reject"

    def start(self):
        self.start_time = time.time()
        self._clock_since = self.start_time

    def add_reading(self, ocr_result) -> Delta | None:
        """Add a new OCR reading from the status bar.

        Args:
            ocr_result: OCRResult from core.ocr
        Returns:
            Delta if a valid change was detected, None otherwise.
        """
        now = time.time()
        if self.paused:
            return None
        if self.start_time is None:
            self.start_time = now
        ocr_result = self._repair(ocr_result)
        if not self.is_consistent(ocr_result):
            self.rejected_count += 1
            return None
        verdict = self._level_check(ocr_result)
        if verdict != "ok":
            if verdict == "reject":
                self.rejected_count += 1
            return None

        snap = Snapshot(
            timestamp=now,
            level=ocr_result.level or 0,
            exp_current=ocr_result.exp_current or 0,
            exp_percent=ocr_result.exp_percent or 0.0,
            exp_total=ocr_result.exp_total or 0,
            exp_remaining=ocr_result.exp_remaining or 0,
            hp_current=ocr_result.hp_current or 0,
            hp_max=ocr_result.hp_max or 0,
            mp_current=ocr_result.mp_current or 0,
            mp_max=ocr_result.mp_max or 0,
        )

        delta = None
        if self.last_snapshot is not None:
            self.active_seconds += now - self.last_snapshot.timestamp
            exp_gained = snap.exp_current - self.last_snapshot.exp_current

            # Handle level-up: EXP resets, so delta would be negative
            # In that case, we can estimate gain from percentage change
            if exp_gained < 0 and snap.level > self.last_snapshot.level:
                # Leveled up! Estimate EXP gained
                remaining_before = self.last_snapshot.exp_remaining
                exp_gained = remaining_before + snap.exp_current

            # Filter nonsensical values: never more than one level's worth in a tick
            max_gain = EXP_TO_NEXT.get(self.last_snapshot.level, 500_000_000)
            if exp_gained < 0 or exp_gained > max_gain:
                exp_gained = 0

            # HP/MP consumed (higher consumption = more potions used)
            hp_consumed = max(0, self.last_snapshot.hp_current - snap.hp_current)
            mp_consumed = max(0, self.last_snapshot.mp_current - snap.mp_current)

            if exp_gained > 0 or hp_consumed > 0 or mp_consumed > 0:
                delta = Delta(
                    timestamp=now,
                    run_ts=self.running_seconds(),
                    exp_gained=exp_gained,
                    hp_consumed=hp_consumed,
                    mp_consumed=mp_consumed,
                )
                self.deltas.append(delta)

        if self.last_snapshot is None:
            self._chain_start = now
        self.snapshots.append(snap)
        self.last_snapshot = snap
        if self.level_start is None and snap.level:
            self.level_start = snap.level
        if snap.level:
            self.ref_level = snap.level
        return delta

    def remove_delta(self, index: int):
        """Remove a delta entry (for correcting OCR errors)."""
        if 0 <= index < len(self.deltas):
            del self.deltas[index]

    def get_recent_deltas(self, count: int = 5) -> list[Delta]:
        return list(self.deltas)[-count:]

    def _sum_deltas_in_window(self, seconds: float) -> dict:
        cutoff = self.running_seconds() - seconds  # tracked time, so pauses don't eat the window
        total = {"exp": 0, "hp": 0, "mp": 0}
        for d in self.deltas:
            if d.run_ts >= cutoff:
                total["exp"] += d.exp_gained
                total["hp"] += d.hp_consumed
                total["mp"] += d.mp_consumed
        return total

    def _rate_per_minute(self) -> tuple[float, float, float]:
        """Calculate per-minute rates from all deltas."""
        if not self.deltas:
            return 0.0, 0.0, 0.0

        total_exp = sum(d.exp_gained for d in self.deltas)
        total_hp = sum(d.hp_consumed for d in self.deltas)
        total_mp = sum(d.mp_consumed for d in self.deltas)

        elapsed_min = self.active_seconds / 60.0

        if elapsed_min <= 0:
            return 0.0, 0.0, 0.0

        return (
            total_exp / elapsed_min,
            total_hp / elapsed_min,
            total_mp / elapsed_min,
        )

    def calculate_stats(self) -> Stats:
        stats = Stats()

        # Current state from last snapshot
        if self.last_snapshot:
            stats.level = self.last_snapshot.level
            stats.exp_current = self.last_snapshot.exp_current
            stats.exp_percent = self.last_snapshot.exp_percent
            stats.exp_remaining = self.last_snapshot.exp_remaining
            stats.exp_total = self.last_snapshot.exp_total
            stats.hp_current = self.last_snapshot.hp_current
            stats.hp_max = self.last_snapshot.hp_max
            stats.mp_current = self.last_snapshot.mp_current
            stats.mp_max = self.last_snapshot.mp_max

        stats.elapsed_seconds = int(self.running_seconds())
        stats.rejected_count = self.rejected_count

        if not self.deltas:
            return self.fill_gold(stats)

        # Per-minute rates
        exp_rate, hp_rate, mp_rate = self._rate_per_minute()
        stats.exp_per_min = exp_rate
        stats.hp_per_min = hp_rate
        stats.mp_per_min = mp_rate

        # Projections
        stats.exp_10min = exp_rate * 10
        stats.exp_60min = exp_rate * 60

        # Time to level up
        if stats.exp_remaining > 0 and exp_rate > 0:
            minutes_left = stats.exp_remaining / exp_rate
            hours = int(minutes_left // 60)
            mins = int(minutes_left % 60)
            if hours > 0:
                stats.time_to_level = f"{hours}小時{mins}分"
            elif mins > 0:
                stats.time_to_level = f"{mins}分"
            else:
                stats.time_to_level = f"{max(1, int(minutes_left * 60))}秒"

        # Accumulated within time windows
        stats.acc_1min = self._sum_deltas_in_window(60)
        stats.acc_10min = self._sum_deltas_in_window(600)
        stats.acc_60min = self._sum_deltas_in_window(3600)

        total = {"exp": 0, "hp": 0, "mp": 0}
        for d in self.deltas:
            total["exp"] += d.exp_gained
            total["hp"] += d.hp_consumed
            total["mp"] += d.mp_consumed
        stats.acc_total = total

        stats.data_count = len(self.deltas)
        self.fill_gold(stats)

        return stats

    def fill_gold(self, stats: "Stats") -> "Stats":
        stats.gold_earned = self.gold_earned()
        mins = self.running_seconds() / 60.0
        stats.gold_per_min = stats.gold_earned / mins if mins > 0 else 0.0
        stats.gold_pickups = self.meso.count
        return stats

    def session_summary(self) -> dict:
        """Snapshot of this session for the history log."""
        st = self.calculate_stats()
        end = time.time()
        return {
            "start": self.start_time or end,
            "end": end,
            "duration_s": int(self.running_seconds()),
            "map": self.main_map(),
            "job": self.main_job(),
            "note": "",
            "level_start": self.level_start,
            "level_end": st.level or None,
            "exp_gained": int(st.acc_total["exp"]),
            "exp_per_min": round(st.exp_per_min, 1),
            "gold_earned": int(st.gold_earned),
            "gold_per_min": round(st.gold_per_min, 1),
        }


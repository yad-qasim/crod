'''Randomized daily farming schedule, executed inside the app.

"Run until maxed" mode: instead of one continuous run, the bot plays ~9 hours a
day split into 3-4 blocks at times that drift daily — the game opens and closes
by itself around each block, so there is no fixed pattern. The plan is drawn
fresh every calendar day and persisted in the user data dir.

The scheduler owns the clock; each block runs the bot with no time limit and
stops it when the block ends. The caller supplies start/stop/is-active hooks
(see :class:`BotController.start_scheduled`).
'''
from __future__ import annotations

import datetime as dt
import json
import random
import threading
import time
from pathlib import Path

from app.services.game_window import (
    coc_close, coc_ensure_visible, coc_find, coc_launch, coc_running,
    coc_wait_window,
)
from app.utils.common import get_user_app_data_dir
from app.utils.logger import setup_logger

logger = setup_logger('DailyScheduler')

PLAN_FILE_NAME = 'farm_schedule.json'

PLAY_MINUTES_LO = 510          # daily play budget: ~8.5h
PLAY_MINUTES_HI = 570          #                    ..9.5h (avg ~9h)
BLOCK_MIN_LO = 90              # shortest block ~1.5h
BLOCK_MAX_HI = 210             # longest block ~3.5h
BLOCKS_LO, BLOCKS_HI = 3, 4
GAP_MIN_MINUTES = 45           # minimum off-time between blocks
LIGHT_DAY_CHANCE = 0.15        # ~15% of days run a short ~4h day instead
LIGHT_MINUTES_LO, LIGHT_MINUTES_HI = 210, 300

GAME_WINDOW_TIMEOUT_S = 240
GAME_SETTLE_S = 25
MIN_REMAINING_MINUTES = 30     # skip a block with less than this left
GAME_DEAD_GRACE_S = 120

# Believable awake window: blocks only ever run ~8AM-midnight. Overnight hours
# stay dark — a daily 4AM session is a bot signature.
AWAKE_START_H = 8
AWAKE_END_M = 24 * 60          # blocks must end by midnight


def fmt_ampm(t):
    '''Portable 12-hour clock: 9:05 AM / 11:47 PM (Windows strftime lacks %-I).'''
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _plan_path():
    return get_user_app_data_dir() / PLAN_FILE_NAME


def _rand_blocks(total_minutes):
    for _ in range(200):
        k = random.randint(BLOCKS_LO, BLOCKS_HI)
        parts = [random.uniform(BLOCK_MIN_LO, BLOCK_MAX_HI) for _ in range(k)]
        scale = total_minutes / sum(parts)
        parts = [p * scale for p in parts]
        if all(BLOCK_MIN_LO * 0.7 <= p <= BLOCK_MAX_HI * 1.3 for p in parts):
            return [max(45, round(p)) for p in parts]
    return [total_minutes // 3] * 3


def generate_plan(day):
    '''Random block schedule for a calendar day → list of (start, end) datetimes.'''
    if random.random() < LIGHT_DAY_CHANCE:
        total = random.randint(LIGHT_MINUTES_LO, LIGHT_MINUTES_HI)
        kind = f'light day ({total}min)'
    else:
        total = random.randint(PLAY_MINUTES_LO, PLAY_MINUTES_HI)
        kind = f'normal day ({total}min)'
    durations = _rand_blocks(total)
    day_start = dt.datetime.combine(day, dt.time())
    # Even scatter across the whole 24h: the day is split into k equal slices and
    # each block lands at a random offset inside ITS slice — blocks can never
    # cluster together, gaps stay proportional all day. Half of GAP_MIN_MINUTES
    # is kept as breathing room at each slice edge so neighbours can't touch.
    k = len(durations)
    seg = (24 * 60) // k
    half_gap = GAP_MIN_MINUTES // 2
    blocks = []
    for i, dur in enumerate(durations):
        lo = i * seg + (half_gap if i else 0)
        hi = (i + 1) * seg - dur - (half_gap if i + 1 < k else 0)
        if hi < lo:
            start_min = max(0, i * seg + max(0, (seg - dur) // 2))
        else:
            start_min = random.randint(lo, hi)
        start = day_start + dt.timedelta(minutes=start_min)
        end = start + dt.timedelta(minutes=dur)
        blocks.append((start, end))
    logger.info('Generated %s: %s', kind,
                ' | '.join(f'{s:%H:%M}-{e:%H:%M}' for s, e in blocks))
    return blocks


def load_plan(day):
    '''Today's plan from disk, or generate + persist a fresh one.'''
    path = _plan_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if raw.get('date') == day.isoformat():
                blocks = [
                    (dt.datetime.fromisoformat(b['start']), dt.datetime.fromisoformat(b['end']))
                    for b in raw['blocks']]
                return blocks
        except (json.JSONDecodeError, KeyError, ValueError):
            pass
    blocks = generate_plan(day)
    path.write_text(json.dumps({
        'date': day.isoformat(),
        'blocks': [{'start': s.isoformat(), 'end': e.isoformat()} for s, e in blocks],
    }, indent=2), encoding='utf-8')
    return blocks


class DailyScheduler:
    '''Runs the daily plan on a worker thread. Hooks: ``start_run()`` (bot with
    no time limit), ``stop_run()``, ``is_run_active()``; callbacks
    ``status_cb(msg)`` and ``finished_cb()`` (scheduler loop exited).'''

    def __init__(self, start_run, stop_run, is_run_active, status_cb=None, finished_cb=None):
        self._start_run = start_run
        self._stop_run = stop_run
        self._is_run_active = is_run_active
        self._status_cb = status_cb
        self._finished_cb = finished_cb
        self._stop = threading.Event()
        self._thread = None

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.is_running():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name='DailyScheduler')
        self._thread.start()

    def stop(self):
        self._stop.set()

    # ------------------------------------------------------------------

    def _status(self, msg):
        logger.info(msg)
        if self._status_cb:
            try:
                self._status_cb(msg)
            except Exception:
                pass

    def _wait(self, seconds):
        '''Interruptible sleep.'''
        return self._stop.wait(max(0.0, seconds))

    def _run_block(self, end):
        remaining = (end - dt.datetime.now()).total_seconds() / 60
        if remaining < MIN_REMAINING_MINUTES:
            self._status(f'Block has {remaining:.0f}min left (< {MIN_REMAINING_MINUTES}min) — skipping')
            return

        if not coc_find():
            coc_launch()
            hwnd = coc_wait_window(GAME_WINDOW_TIMEOUT_S)
            if not hwnd:
                self._status('CoC window never appeared — skipping block')
                return
        coc_ensure_visible()
        self._status(f'CoC open; settling {GAME_SETTLE_S}s before the run starts')
        if self._wait(GAME_SETTLE_S):
            return
        coc_ensure_visible()

        self._status('Block started — farming')
        self._start_run()

        game_dead_since = None
        run_relaunched = False
        while not self._stop.is_set() and dt.datetime.now() < end:
            if coc_find():
                game_dead_since = None
                coc_ensure_visible()
            elif game_dead_since is None:
                game_dead_since = time.monotonic()
                self._status('CoC window vanished mid-block — giving it 120s')
            elif time.monotonic() - game_dead_since > GAME_DEAD_GRACE_S:
                self._status('CoC stayed dead — ending block early')
                break
            if (not run_relaunched and not self._is_run_active()
                    and not self._stop.is_set()):
                self._status('Bot stopped mid-block — relaunching')
                self._start_run()
                run_relaunched = True
            if self._wait(10):
                break

        self._stop_run()
        coc_close()
        self._status('Block finished')

    def _loop(self):
        try:
            first = True
            attempts = {}        # block start iso -> tries; max 2 per block/day
            attempts_day = None
            while not self._stop.is_set():
                today = dt.date.today()
                if attempts_day != today:
                    attempts = {}
                    attempts_day = today
                blocks = load_plan(today)
                now = dt.datetime.now()
                upcoming = [b for b in blocks if b[1] > now
                            and attempts.get(b[0].isoformat(), 0) < 2]

                if first:
                    first = False
                    if upcoming:
                        nstart = upcoming[0][0]
                        if nstart > now:
                            gap_min = (nstart - now).total_seconds() / 60 - 10
                            catchup = min(90, gap_min)
                            if catchup >= MIN_REMAINING_MINUTES:
                                self._status(
                                    f'Catch-up block now — {catchup:.0f}min before the scheduled plan')
                                self._run_block(now + dt.timedelta(minutes=catchup))
                                continue

                if not upcoming:
                    tomorrow = dt.datetime.combine(today + dt.timedelta(days=1), dt.time())
                    wait = max(60, (tomorrow - dt.datetime.now()).total_seconds() + 60)
                    self._status(f"Today's blocks done — new plan at midnight ({wait/3600:.1f}h)")
                    if self._wait(wait):
                        break
                    continue

                start, end = upcoming[0]
                now = dt.datetime.now()
                if now >= start:
                    self._status(f'Block window active until {fmt_ampm(end)}')
                    attempts[start.isoformat()] = attempts.get(start.isoformat(), 0) + 1
                    self._run_block(end)
                    self._wait(30)  # never tight-spin on a bailed block
                else:
                    wait = (start - now).total_seconds()
                    self._status(
                        f'Schedule: next block {fmt_ampm(start)} – {fmt_ampm(end)} — waiting {wait/60:.0f}min')
                    if self._wait(min(wait, 30)):
                        break
        except Exception:
            logger.exception('Daily scheduler loop crashed')
        finally:
            try:
                self._stop_run()
                coc_close()
            except Exception:
                pass
            self._status('Schedule stopped')
            if self._finished_cb:
                try:
                    self._finished_cb()
                except Exception:
                    pass

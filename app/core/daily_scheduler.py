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
import shutil
import sys
import threading
import time
from pathlib import Path

from app.services.game_window import (
    coc_close, coc_ensure_visible, coc_find, coc_launch, coc_running,
    coc_wait_window,
)
from app.utils.common import ensure_dir, get_user_app_data_dir, write_json_atomic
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


def _legacy_plan_paths():
    '''Pre-GUI scheduler state beside the source tree or executable.'''
    if getattr(sys, 'frozen', False):
        return [Path(sys.executable).parent / PLAN_FILE_NAME]
    return [Path(__file__).resolve().parent.parent.parent / PLAN_FILE_NAME]


def _plan_path():
    dest = get_user_app_data_dir() / PLAN_FILE_NAME
    ensure_dir(dest.parent)
    if not dest.is_file():
        for legacy in _legacy_plan_paths():
            try:
                if legacy.is_file() and legacy.resolve() != dest.resolve():
                    shutil.copy2(legacy, dest)
                    break
            except OSError:
                continue
    return dest


def _rand_blocks(total_minutes):
    for _ in range(200):
        k = random.randint(BLOCKS_LO, BLOCKS_HI)
        parts = [random.uniform(BLOCK_MIN_LO, BLOCK_MAX_HI) for _ in range(k)]
        scale = total_minutes / sum(parts)
        parts = [p * scale for p in parts]
        if all(BLOCK_MIN_LO * 0.7 <= p <= BLOCK_MAX_HI * 1.3 for p in parts):
            return [max(45, round(p)) for p in parts]
    base = total_minutes // 3
    durations = [base] * 3
    for i in range(total_minutes - sum(durations)):
        durations[i] += 1
    return durations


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
    # Scatter inside the believable awake window only. The remaining slack after
    # play time and mandatory gaps is divided randomly before the first block,
    # between blocks, and after the final block. This guarantees ordering,
    # minimum off-time, and a hard midnight end while still drifting every day.
    k = len(durations)
    awake_lo = AWAKE_START_H * 60
    awake_span = AWAKE_END_M - awake_lo
    required_gap = GAP_MIN_MINUTES * max(0, k - 1)
    slack_total = max(0, awake_span - sum(durations) - required_gap)
    weights = [random.random() + 0.05 for _ in range(k + 1)]
    weight_sum = sum(weights)
    slack = [slack_total * w / weight_sum for w in weights]
    blocks = []
    cursor = awake_lo + slack[0]
    for i, dur in enumerate(durations):
        start_min = int(cursor)
        end_min = start_min + dur
        start = day_start + dt.timedelta(minutes=start_min)
        end = day_start + dt.timedelta(minutes=end_min)
        blocks.append((start, end))
        if i + 1 < k:
            cursor = end_min + GAP_MIN_MINUTES + slack[i + 1]
    logger.info('Generated %s: %s', kind,
                ' | '.join(f'{s:%H:%M}-{e:%H:%M}' for s, e in blocks))
    return blocks


def valid_plan(blocks, day):
    '''True when a persisted plan satisfies the awake-window and gap invariants.'''
    if not (BLOCKS_LO <= len(blocks) <= BLOCKS_HI):
        return False
    total_minutes = sum((end - start).total_seconds() / 60 for start, end in blocks)
    if not (LIGHT_MINUTES_LO - 5 <= total_minutes <= PLAY_MINUTES_HI + 5):
        return False
    day_start = dt.datetime.combine(day, dt.time())
    awake_start = day_start + dt.timedelta(hours=AWAKE_START_H)
    midnight = day_start + dt.timedelta(minutes=AWAKE_END_M)
    previous_end = None
    for start, end in blocks:
        if start < awake_start or end > midnight or end <= start:
            return False
        if previous_end is not None and (start - previous_end).total_seconds() / 60 < GAP_MIN_MINUTES:
            return False
        previous_end = end
    return True


def load_plan(day):
    '''Today's valid plan from disk, or generate + persist a fresh one.'''
    path = _plan_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if raw.get('date') == day.isoformat():
                blocks = [
                    (dt.datetime.fromisoformat(b['start']), dt.datetime.fromisoformat(b['end']))
                    for b in raw['blocks']]
                if valid_plan(blocks, day):
                    return blocks
                logger.info('Discarding persisted schedule outside the awake window')
        except (json.JSONDecodeError, KeyError, ValueError, TypeError):
            pass
    blocks = generate_plan(day)
    write_json_atomic(path, {
        'date': day.isoformat(),
        'blocks': [{'start': s.isoformat(), 'end': e.isoformat()} for s, e in blocks],
    })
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
        relaunch_count = 0
        next_relaunch_at = 0.0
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
            if not self._is_run_active() and not self._stop.is_set():
                now_m = time.monotonic()
                # A transient startup failure must not idle away the rest of a 2-3h
                # block, but a tight relaunch loop would spam OpenCV/OCR failures.
                if relaunch_count < 3 and now_m >= next_relaunch_at:
                    relaunch_count += 1
                    self._status(f'Bot stopped mid-block — relaunching ({relaunch_count}/3)')
                    self._start_run()
                    next_relaunch_at = now_m + 30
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

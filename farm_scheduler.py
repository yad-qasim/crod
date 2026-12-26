'''Farm scheduler for Crod — randomized daily sessions, self-driving.

Runs 24/7 in the background. Once per calendar day it draws a random plan:
~8 hours of play split into 3-4 blocks scattered across the day (times drift
daily — no fixed pattern). For each block it:

  1. launches Clash of Clans (Google Play Games shortcut)
  2. waits for the game window, lets it settle to the home screen
  3. starts Crod with --autostart (duration = the rest of the block)
  4. when the block ends, stops Crod and closes the game
  5. sleeps until the next block

Usage:
    python farm_scheduler.py              # run the scheduler (24/7)
    python farm_scheduler.py --dry-run    # print today's plan, exit
    python farm_scheduler.py --test-cycle # one short end-to-end cycle, exit

State lives in farm_schedule.json next to this file (survives restarts:
today's plan stays today's plan). Logs to farm_scheduler.log + console.
'''
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import datetime as dt
import json
import logging
import random
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Config — tweak these, not the logic below.

BOT_DIR = Path(__file__).resolve().parent
MAIN_PY = BOT_DIR / 'main.py'
COC_SHORTCUT = (
    Path.home()
    / 'AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Google Play Games/Clash of Clans.lnk'
)
STATE_FILE = BOT_DIR / 'farm_schedule.json'
LOG_FILE = BOT_DIR / 'farm_scheduler.log'

COC_TITLE_PREFIX = 'Clash of Clans'   # real title is 'Clash of Clans - <player>'
BOT_TITLE_PREFIX = 'Crod'

PLAY_MINUTES_LO = 510          # daily play budget: ~8.5h
PLAY_MINUTES_HI = 570          #                    ..9.5h (avg ~9h)
BLOCK_MIN_LO = 90              # shortest block 1.5h
BLOCK_MAX_HI = 210             # longest block 3.5h
BLOCKS_LO, BLOCKS_HI = 3, 4
GAP_MIN_MINUTES = 45           # minimum off-time between blocks
LIGHT_DAY_CHANCE = 0.15        # ~15% of days run a short ~4h day instead
LIGHT_MINUTES_LO, LIGHT_MINUTES_HI = 210, 300

GAME_WINDOW_TIMEOUT_S = 240    # wait this long for CoC to appear after launch
GAME_SETTLE_S = 25             # let the village load before the bot starts
GAME_CLOSE_TIMEOUT_S = 90
POLL_S = 30                    # main-loop tick
MIN_REMAINING_MINUTES = 30
AWAKE_START_H = 8              # believable awake window: blocks ~8AM-midnight
AWAKE_END_M = 24 * 60     # skip a block with less than this left

# ---------------------------------------------------------------------------

from logging.handlers import RotatingFileHandler
_handlers = [RotatingFileHandler(LOG_FILE, encoding='utf-8', maxBytes=2 * 1024 * 1024, backupCount=2)]
if sys.stdout is not None:  # pythonw has no console streams
    _handlers.insert(0, logging.StreamHandler(sys.stdout))
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    handlers=_handlers,
)
log = logging.getLogger('FarmScheduler')

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WM_CLOSE = 0x0010


def _each_window(cb):
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(enum_proc(cb), 0)


def _window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ''
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _window_pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def find_window(prefix):
    '''First visible top-level window whose title starts with ``prefix`` → (hwnd, pid).'''
    found = {'hwnd': 0, 'pid': 0}

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _window_title(hwnd).startswith(prefix):
            found['hwnd'] = hwnd
            found['pid'] = _window_pid(hwnd)
            return False
        return True

    _each_window(cb)
    return found['hwnd'], found['pid']


def keep_awake():
    '''Prevent the system from sleeping while this script runs (reverts on exit).'''
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)


def release_awake():
    kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS


# ---------------------------------------------------------------------------
# Game control

def coc_open():
    log.info('Launching Clash of Clans')
    ctypes.windll.shell32.ShellExecuteW(None, 'open', str(COC_SHORTCUT), None, None, 1)


def coc_wait_window(timeout_s=GAME_WINDOW_TIMEOUT_S):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        hwnd, _ = find_window(COC_TITLE_PREFIX)
        if hwnd:
            return hwnd
        time.sleep(4)
    return 0


def coc_close():
    '''Close the CoC window gracefully; force-kill the owning process if it lingers.'''
    hwnd, pid = find_window(COC_TITLE_PREFIX)
    if not hwnd:
        log.info('CoC window already gone')
        return
    log.info('Closing Clash of Clans (hwnd=%s, pid=%s)', hwnd, pid)
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.monotonic() + GAME_CLOSE_TIMEOUT_S
    while time.monotonic() < deadline:
        still, _ = find_window(COC_TITLE_PREFIX)
        if not still:
            log.info('Clash of Clans closed')
            return
        time.sleep(5)
    log.warning('CoC window survived WM_CLOSE — taskkill /PID %s', pid)
    subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                   capture_output=True)


def coc_running():
    hwnd, _ = find_window(COC_TITLE_PREFIX)
    return bool(hwnd)


# ---------------------------------------------------------------------------
# Bot control

def bot_running():
    hwnd, _ = find_window(BOT_TITLE_PREFIX)
    return bool(hwnd)


def bot_stop():
    '''Close every Crod GUI (graceful WM_CLOSE → taskkill fallback).'''
    for _ in range(3):
        hwnd, pid = find_window(BOT_TITLE_PREFIX)
        if not hwnd:
            return
        log.info('Stopping Crod (hwnd=%s, pid=%s)', hwnd, pid)
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        for _ in range(12):
            if not user32.IsWindow(hwnd):
                break
            time.sleep(1)
        if user32.IsWindow(hwnd):
            log.warning('Crod ignored WM_CLOSE — taskkill /PID %s', pid)
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                           capture_output=True)
            time.sleep(2)


def bot_start(minutes):
    '''Launch Crod autostarting a run-until-maxed session (walls on).

    ``--minutes 0`` = the app's "Run until maxed" toggle: the bot never stops on
    its own inside the block — the scheduler owns the clock and kills it when
    the block ends. ``minutes`` is kept for logging only.'''
    bot_stop()  # a stale GUI must not collide with the autostart instance
    args = [
        sys.executable, str(MAIN_PY),
        '--autostart', '--minutes', '0', '--walls',
    ]
    log.info('Starting Crod (run-until-maxed, ~%dmin block): %s', minutes, ' '.join(args))
    return subprocess.Popen(
        args, cwd=str(BOT_DIR),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------
# Schedule generation

def _rand_blocks(total_minutes):
    '''Split `total_minutes` into 3-4 blocks within the per-block bounds.'''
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
    log.info('Generated %s: %s', kind,
             ' | '.join(f'{s:%H:%M}-{e:%H:%M}' for s, e in blocks))
    return blocks


def load_plan(day):
    '''Today's plan from disk, or generate + persist a fresh one.'''
    if STATE_FILE.is_file():
        try:
            raw = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if raw.get('date') == day.isoformat():
                blocks = [
                    (dt.datetime.fromisoformat(b['start']), dt.datetime.fromisoformat(b['end']))
                    for b in raw['blocks']]
                log.info('Loaded saved plan for %s: %s', day,
                         ' | '.join(f'{s:%H:%M}-{e:%H:%M}' for s, e in blocks))
                return blocks
        except (json.JSONDecodeError, KeyError, ValueError):
            pass
    blocks = generate_plan(day)
    STATE_FILE.write_text(json.dumps({
        'date': day.isoformat(),
        'blocks': [{'start': s.isoformat(), 'end': e.isoformat()} for s, e in blocks],
    }, indent=2), encoding='utf-8')
    return blocks


# ---------------------------------------------------------------------------
# Block execution

def run_block(end, force=False):
    '''One play block: open CoC → run Crod until `end` → close everything.'''
    remaining = (end - dt.datetime.now()).total_seconds() / 60
    if not force and remaining < MIN_REMAINING_MINUTES:
        log.info('Block has %.0fmin left (< %dmin) — skipping', remaining, MIN_REMAINING_MINUTES)
        return

    coc_open()
    hwnd = coc_wait_window()
    if not hwnd:
        log.error('CoC window never appeared — skipping block')
        return
    log.info('CoC window up; settling %ds before bot start', GAME_SETTLE_S)
    time.sleep(GAME_SETTLE_S)

    # Recompute after launch+settle so the bot's timer matches the real window.
    minutes = max(15, int((end - dt.datetime.now()).total_seconds() / 60))
    proc = bot_start(minutes)

    # Watch the block: bail early if the game dies and stays dead;
    # relaunch the bot once if its GUI crashed while the game is alive.
    game_dead_since = None
    bot_relaunched = False
    while dt.datetime.now() < end:
        if coc_running():
            game_dead_since = None
        elif game_dead_since is None:
            game_dead_since = time.monotonic()
            log.warning('CoC window vanished mid-block — giving it 120s')
        elif time.monotonic() - game_dead_since > 120:
            log.warning('CoC stayed dead — ending block early')
            break
        if not bot_relaunched and proc.poll() is not None and not bot_running():
            log.warning('Crod died mid-block — relaunching')
            proc = bot_start(max(15, int((end - dt.datetime.now()).total_seconds() / 60)))
            bot_relaunched = True
        time.sleep(10)

    bot_stop()
    if proc.poll() is None:
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
    coc_close()
    log.info('Block finished')


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description='Crod randomized daily farm scheduler')
    ap.add_argument('--dry-run', action='store_true', help='print today\'s plan and exit')
    ap.add_argument('--test-cycle', action='store_true',
                    help='one short end-to-end cycle (10min block starting now)')
    args = ap.parse_args()

    if args.dry_run:
        blocks = load_plan(dt.date.today())
        print('Today\'s plan:')
        for s, e in blocks:
            print(f'  {s:%H:%M} - {e:%H:%M}  ({(e - s).seconds // 60}min)')
        print(f'  total: {sum((e - s).seconds for s, e in blocks) // 60}min')
        return

    keep_awake()
    log.info('Farm scheduler started (Ctrl+C to stop — game and bot are closed on exit)')
    try:
        if args.test_cycle:
            end = dt.datetime.now() + dt.timedelta(minutes=10)
            run_block(end, force=True)
            return

        while True:
            today = dt.date.today()
            blocks = load_plan(today)
            now = dt.datetime.now()
            upcoming = [b for b in blocks if b[1] > now]

            if not upcoming:
                # Day's blocks are done — sleep until just after midnight.
                tomorrow = dt.datetime.combine(today + dt.timedelta(days=1), dt.time())
                wait = max(60, (tomorrow - now).total_seconds() + 60)
                log.info('All blocks done for today — next plan at midnight (%.0fh)', wait / 3600)
                time.sleep(wait)
                continue

            start, end = upcoming[0]
            if now >= start:
                log.info('Block window active until %s', end.strftime('%H:%M'))
                run_block(end)
            else:
                wait = (start - now).total_seconds()
                log.info('Next block %s-%s — sleeping %.0fmin',
                         start.strftime('%H:%M'), end.strftime('%H:%M'), wait / 60)
                time.sleep(min(wait, POLL_S))
    except KeyboardInterrupt:
        log.info('Interrupted — shutting down')
    finally:
        bot_stop()
        coc_close()
        release_awake()
        log.info('Farm scheduler stopped')


if __name__ == '__main__':
    main()

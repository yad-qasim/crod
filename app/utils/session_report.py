'''Per-session farming report — the one thing worth keeping long-term.

Each finished run appends one JSON line to ``daily_report.jsonl`` in the user
data dir (~150 bytes/session, a few hundred bytes a day — nothing like a log).
``today_totals`` aggregates the day for the GUI.
'''
from __future__ import annotations

import datetime as dt
import json
import os

from app.utils.common import ensure_dir, get_user_app_data_dir

REPORT_FILE_NAME = 'daily_report.jsonl'


def _report_path():
    return get_user_app_data_dir() / REPORT_FILE_NAME


def append_session_report(*, seconds, battles, walls, gold, elixir, dark_elixir):
    ensure_dir(get_user_app_data_dir())
    rec = {
        'date': dt.date.today().isoformat(),
        'ended': dt.datetime.now().isoformat(timespec='seconds'),
        'seconds': int(seconds),
        'battles': int(battles),
        'walls': int(walls),
        'gold': int(gold),
        'elixir': int(elixir),
        'dark_elixir': int(dark_elixir),
    }
    with open(_report_path(), 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec) + '\n')
        f.flush()
        os.fsync(f.fileno())


def _nonnegative_int(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def read_sessions():
    path = _report_path()
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get('date'), str):
            continue
        for key in ('seconds', 'battles', 'walls', 'gold', 'elixir', 'dark_elixir'):
            rec[key] = _nonnegative_int(rec.get(key, 0))
        out.append(rec)
    return out


def totals_for(day):
    '''Aggregate all sessions on a date → dict with sessions/battles/walls/loot.'''
    tot = {'sessions': 0, 'seconds': 0, 'battles': 0, 'walls': 0,
           'gold': 0, 'elixir': 0, 'dark_elixir': 0}
    for rec in read_sessions():
        if rec.get('date') != day.isoformat():
            continue
        tot['sessions'] += 1
        tot['seconds'] += int(rec.get('seconds', 0))
        for k in ('battles', 'walls', 'gold', 'elixir', 'dark_elixir'):
            tot[k] += int(rec.get(k, 0))
    return tot

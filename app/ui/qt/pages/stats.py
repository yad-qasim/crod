'''Statistics page — per-day farming report from daily_report.jsonl.

Left: date list (newest first). Right: that day's sessions and totals.
Top: rolling totals for 7 days / 30 days / year / all time.
'''
from __future__ import annotations

import datetime as dt
from collections import OrderedDict
from decimal import Decimal, ROUND_HALF_UP

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QSplitter, QVBoxLayout, QWidget,
)

from app.ui.qt.theme import SPACING, TOKENS
from app.ui.qt.widgets import Card, PageSubtitle, PageTitle, SectionTitle
from app.utils.session_report import read_sessions


def _fmt_num(n):
    n = int(n)
    if n >= 1_000_000:
        millions = (Decimal(n) / Decimal(1_000_000)).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        return f'{millions}M'
    if n >= 10_000:
        return f'{n / 1_000:.0f}k'
    return f'{n:,}'


def _fmt_duration(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600}h{(seconds % 3600) // 60:02d}m'


def _totals(sessions):
    tot = {'sessions': len(sessions), 'seconds': 0, 'battles': 0, 'walls': 0,
           'gold': 0, 'elixir': 0, 'dark_elixir': 0}
    for r in sessions:
        for k in ('seconds', 'battles', 'walls', 'gold', 'elixir', 'dark_elixir'):
            tot[k] += int(r.get(k, 0))
    return tot


def _totals_line(t):
    return (f"{t['sessions']} runs • {t['battles']} battles • {t['walls']} walls • "
            f"{_fmt_num(t['gold'])} G • {_fmt_num(t['elixir'])} E • "
            f"{_fmt_num(t['dark_elixir'])} DE • {_fmt_duration(t['seconds'])}")


def sessions_within_days(sessions, today, days):
    '''Calendar-date rolling window including ``today`` and ``days - 1`` prior days.'''
    cut = (today - dt.timedelta(days=max(1, days) - 1)).isoformat()
    return [r for r in sessions if r.get('date', '') >= cut]


class StatsPage(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self._by_date = OrderedDict()
        self._timer = QTimer(self)
        self._timer.setInterval(60000)
        self._timer.timeout.connect(self._refresh)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING['lg'], SPACING['lg'], SPACING['lg'], SPACING['lg'])
        layout.setSpacing(SPACING['md'])
        layout.addWidget(PageTitle('Statistics'))
        layout.addWidget(PageSubtitle('Daily production, wall progress, and long-term farming yield.'))

        summary = Card()
        summary.card_layout.addWidget(SectionTitle('Totals'))
        self._totals_label = QLabel('—')
        self._totals_label.setWordWrap(True)
        self._totals_label.setStyleSheet(f"color: {TOKENS['text_muted']};")
        summary.card_layout.addWidget(self._totals_label)
        layout.addWidget(summary)

        split = QSplitter()
        self._dates = QListWidget()
        self._dates.currentRowChanged.connect(self._show_date)
        self._dates.setMaximumWidth(320)
        split.addWidget(self._dates)
        self._detail = QPlainTextEdit()
        self._detail.setReadOnly(True)
        mono = QFont('Courier New', 9)
        self._detail.setFont(mono)
        split.addWidget(self._detail)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, stretch=1)

    # ------------------------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _refresh(self):
        sessions = read_sessions()
        by_date = {}
        for rec in sessions:
            by_date.setdefault(rec.get('date', '?'), []).append(rec)
        self._by_date = OrderedDict(
            sorted(by_date.items(), key=lambda kv: kv[0], reverse=True))

        today = dt.date.today()

        def window(days):
            return sessions_within_days([r for ds in self._by_date.values() for r in ds], today, days)

        lines = [
            f"Last 7 days:   {_totals_line(_totals(window(7)))}",
            f"Last 30 days:  {_totals_line(_totals(window(30)))}",
            f"Last 365 days: {_totals_line(_totals(window(365)))}",
            f"All time:      {_totals_line(_totals(sessions))}",
        ]
        self._totals_label.setText('\n'.join(lines))

        cur = self._dates.currentItem()
        cur_key = cur.data(Qt.ItemDataRole.UserRole) if cur else None
        self._dates.blockSignals(True)
        self._dates.clear()
        for d, recs in self._by_date.items():
            t = _totals(recs)
            item = QListWidgetItem(
                f"{d}   {t['walls']} walls • {_fmt_num(t['gold'] + t['elixir'])} loot")
            item.setData(Qt.ItemDataRole.UserRole, d)
            self._dates.addItem(item)
            if d == cur_key:
                self._dates.setCurrentItem(item)
        self._dates.blockSignals(False)
        if self._dates.currentRow() < 0 and self._dates.count():
            self._dates.setCurrentRow(0)
        elif self._dates.count() == 0:
            empty = QListWidgetItem('No farming days yet')
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            empty.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._dates.addItem(empty)
            self._detail.setPlainText('No runs recorded yet — daily report starts filling in after your first farming block.')

    def _show_date(self, row):
        items = self._dates.item(row)
        if not items:
            return
        d = items.data(Qt.ItemDataRole.UserRole)
        recs = self._by_date.get(d, [])
        t = _totals(recs)
        lines = [f'{d}',
                 '',
                 f"Sessions: {t['sessions']}   Play time: {_fmt_duration(t['seconds'])}",
                 f"Battles:  {t['battles']}   Walls upgraded: {t['walls']}",
                 f"Loot:     {_fmt_num(t['gold'])} gold • {_fmt_num(t['elixir'])} elixir • {_fmt_num(t['dark_elixir'])} dark elixir",
                 '',
                 'Runs:']
        for r in sorted(recs, key=lambda r: r.get('ended', '')):
            ended = r.get('ended', '')[11:16]
            lines.append(
                f"  {ended}  {_fmt_duration(r.get('seconds', 0)):>6}  "
                f"{r.get('battles', 0):>3} battles  {r.get('walls', 0):>2} walls  "
                f"{_fmt_num(r.get('gold', 0)):>6} G  {_fmt_num(r.get('elixir', 0)):>6} E  "
                f"{_fmt_num(r.get('dark_elixir', 0)):>4} DE")
        self._detail.setPlainText('\n'.join(lines))

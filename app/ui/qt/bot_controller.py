'''Bot orchestration for the Qt UI.'''
from __future__ import annotations
import threading
from PySide6.QtCore import QObject, Signal
from app.core.bot import Bot
from app.core.wall_money import millions_to_units
from app.utils.logger import setup_logger
from app.utils.profile_settings_store import load_profile_settings
logger = setup_logger('BotController')

class BotController(QObject):
    statusChanged = Signal(str, bool)
    botStarted = Signal()
    botFinished = Signal(object)
    scheduleFinished = Signal()
    runningChanged = Signal(bool)
    # Live village state from the bot thread: dict with any of
    # state/builders/lab/storages/note (missing keys = unchanged/unknown).
    stateChanged = Signal(dict)
    # Session loot totals: gold, elixir, dark elixir, elapsed seconds.
    lootChanged = Signal(int, int, int, float)

    def __init__(self, bot_version):
        super().__init__()
        self._bot_version = bot_version
        self._bot = Bot()
        self._bot_thread = None
        self._sched = None


    def is_running(self):
        return self._bot_thread is not None and self._bot_thread.is_alive()


    def is_scheduled_running(self):
        '''True while the daily schedule loop is active (even between blocks).'''
        return self._sched is not None and self._sched.is_running()


    def start_scheduled(self, *, method, upgrade_walls, auto_upgrade):
        '''"Run until maxed": the 24/7 randomized daily schedule — opens/closes
        CoC itself around each play block and farms inside it.'''
        if self.is_running() or self.is_scheduled_running():
            return None
        from app.core.daily_scheduler import DailyScheduler

        def start_run():
            self.start(method = method, minutes = 0, star_bonus = False,
                       ranked_fill = False, upgrade_walls = upgrade_walls,
                       multi_run_players = None, builder_base = False,
                       auto_upgrade = auto_upgrade, _from_schedule = True)

        def stop_run():
            if self.is_running():
                self._bot.stop()

        self._sched = DailyScheduler(
            start_run, stop_run, self.is_running,
            status_cb = (lambda m: self.statusChanged.emit(m, False)),
            finished_cb = (lambda : self.scheduleFinished.emit()))
        self._sched.start()
        self.botStarted.emit()
        self.runningChanged.emit(True)


    def start(self, *, method, minutes, star_bonus, ranked_fill, upgrade_walls, multi_run_players, builder_base = False, loot_prioritise = 'both', auto_upgrade = 'off', _from_schedule = False):
        '''``minutes <= 0`` = unlimited ("run until maxed") — single Home Village runs only.'''
        if self.is_running() or (not _from_schedule and self.is_scheduled_running()):
            return None

        def worker():
            error_msg = None

            def on_status(msg):
                self.statusChanged.emit(msg, 'not found' in msg.lower())

            def on_state(payload):
                self.stateChanged.emit(dict(payload))

            def on_loot(gold, elixir, dark, elapsed):
                self.lootChanged.emit(int(gold), int(elixir), int(dark), float(elapsed))


            try:
                profile = load_profile_settings()
                self._bot.start(method, minutes, star_bonus = star_bonus, status_callback = on_status, loot_callback = on_loot, state_callback = on_state, multi_run_players = multi_run_players, ranked_fill = ranked_fill, upgrade_walls = upgrade_walls, earthquake_method = profile.earthquake_method, builder_base = builder_base, loot_prioritise = loot_prioritise, wall_upgrade_threshold = millions_to_units(profile.wall_upgrade_threshold_m), wall_cost = millions_to_units(profile.wall_cost_m), auto_upgrade = auto_upgrade, reserve_builders = profile.reserve_builders, upgrade_order = profile.upgrade_order, min_loot = millions_to_units(profile.min_loot_m))
            except InterruptedError:
                logger.info('Bot thread stopped by user')
            except Exception as exc:
                error_msg = str(exc)
                logger.exception('Bot thread failed')
            if _from_schedule:
                if error_msg:
                    self.statusChanged.emit(f'Scheduled block failed: {error_msg}', True)
            else:
                self.botFinished.emit(error_msg)

        self._bot_thread = threading.Thread(target = worker, daemon = True, name = 'BotThread')
        self.runningChanged.emit(True)
        self.botStarted.emit()
        self._bot_thread.start()


    def stop(self):
        if self._sched is not None:
            # Keep the reference until its thread really exits. Clearing it here would
            # make is_scheduled_running() false during the shutdown grace period and
            # allow a new schedule to overlap the old one's final stop/cleanup.
            self._sched.stop()
        self._bot.stop()
        self.statusChanged.emit('Stopping...', False)


    def on_bot_finished(self):
        self.runningChanged.emit(False)

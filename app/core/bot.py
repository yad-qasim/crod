import re
import time
import cv2
from app.core.battle_rewards import BattleRewards
import random
import threading
from typing import Callable, List, Optional, Tuple
from app.config import ASPECT_16_10, ASPECT_16_9, Config
from app.core.strategies import AttackStrategy, EdragStrategy, TroopSpamStrategy, _EDRAG_DELAY
from app.core.upgrader import AUTO_UPGRADE_MODES, LIVE_UPGRADE_MODES, MODE_OFF, UpgradeAdvisor
from app.core.village_state import plausible_hud_triplet, read_hud_triplet_stable, read_village_state, read_village_state_stable
from app.core.wall_money import WALL_COST_CAP, normalize_wall_cost_digits, preferred_wall_payment_resource, resource_can_pay, valid_resource_amount, wallet_can_afford, wall_threshold_reached
from app.services.input import InputService
from app.services.vision import BOTTOM_HALF_BOT_TEMPLATES, TOP_HALF_BOT_TEMPLATES, VisionService
from app.services.window import WindowService
from app.utils.common import get_template_path
from app.utils.logger import setup_logger
from app.utils.player_list_store import PlayerEntry
from app.utils.profile_settings_store import EARTHQUAKE_METHOD_CURVE
logger = setup_logger('BotCore')
_HOME_VILLAGE_BUILDER_TEMPLATES = ('builder.png', 'gbuilder.png')
_WALL_OCR_RETRY_DRAG_BASELINE: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    ASPECT_16_9: ((1300, 280), (1300, 830)),
    ASPECT_16_10: ((1300, 280), (1300, 980)) }
_BB_BABY_DRAGON_RECLICK_WAIT = 10
_BB_RETURN_HOME_TEMPLATE = 'breturnhome.png'
_BB_RETURN_HOME_TEMPLATE_1080P = 'breturnhome1920.png'
_BB_1080P_CAPTURE_SIZE = (1920, 1080)
_BB_1080P_SIZE_TOLERANCE = 40
_BB_TEMPLATE_SUPPRESS_PAD = 0.1
_BB_FULL_ELIXIR_CART_TEMPLATES = ('fullecart.png', 'fullecart2.png', 'fullecart3.png')
_BB_COLLECT_TEMPLATE = 'collect.png'
_BB_STAR_BONUS_TEMPLATE = 'bstar.png'
_BB_BATTLE_STAR_TEMPLATE = 'bbstar.png'
_BB_BATTLE_MACHINE_TEMPLATE = 'battlemachine.png'
_BB_FLYING_MACHINE_TEMPLATE = 'flyingmachine.png'
_BB_GOLD_PRIORITISE_MIN_STARS = 2
_BB_RETURN_HOME_END_BATTLE_RETRIES = 5
_STAR_BONUS_THRESHOLD = 0.75
_TROOP_FAILURE_LIMIT = 4
_TROOP_RETRY_WAIT_SECONDS = 15  # training is instant since the Mar 2025 "Clash Anytime" update — this only lets the UI settle
_LOOT_SKIP_MAX = 20  # max bases skipped per attack cycle when below the loot gate (each skip = one Find a Match fee)
_RELOAD_GRACE_SECONDS = 180  # let a quick phone check finish before reconnecting over it
_WALL_BATCH_MAX_ADDS = 15
_WALL_MENU_SCROLL_STEPS = 15  # scroll nudges per direction — one wheel+drag step covers ~10 rows, so this out-ranges the longest TH15+ list
_WALL_MENU_MAX_SWEEPS = 3   # full down+up sweeps before giving up (one sweep sees every row — Wall is NOT always the last row)
_WALL_MENU_WHEEL_CLICKS = 2  # ~3-4 rows per nudge; the OCR band spans the whole popup so a nudge cannot jump the Wall row past it
_WALL_MENU_EDGE_POLLS = 3   # identical word signatures while scroll commands land = list pinned at that end → reverse direction
_WALL_MENU_POLL_CAP = 80    # hard bound on OCR polls per hunt pass
_WALL_MENU_PIN_TOP_CLICKS = 8  # short wheel-up burst so a reopened popup starts near the top (the sweep covers the rest)
_WALL_HUNT_MAX_SECONDS = 90  # total Wall-hunt budget per pass — farming must resume even when the row never resolves
_WALL_ROW_STABLE_TOL = 30  # ref px: max y drift between consecutive frames before the row is trusted for a click
_AUTO_UPGRADE_SCAN_INTERVAL_SECONDS = 600  # full popup scan is OCR-heavy (~15-25s); keep it rare vs the ~35s attack cycle
_IDLE_RECHECK_SECONDS = 300  # while idling (storages full, nothing startable): wake, recover the screen, re-read state
# Loot-tracker plausibility caps per snapshot interval (one battle): a raid tops out
# well under these even with boosts — anything larger is an OCR misread that slipped
# past the ≥0 filter (live repro: "+15.5M elixir" in one battle).
_LOOT_DELTA_MAX_MAIN = 4500000
_LOOT_DELTA_MAX_DARK = 50000
_WALL_MENU_SCROLL_BASELINE: dict[str, tuple[int, int]] = {
    ASPECT_16_9: (1305, 605),
    ASPECT_16_10: (1305, 672) }


def loot_gate_allows(triplet, minimum_combined):
    '''True only when the available loot is verified against the configured gate.

    An unreadable panel is not evidence of enough loot. Callers may still attack after
    their skip budget is exhausted, but one OCR failure must not silently bypass the
    user's minimum on the first base.
    '''
    try:
        minimum = max(0, int(minimum_combined or 0))
    except (TypeError, ValueError, OverflowError):
        minimum = 0
    if minimum <= 0:
        return True
    if triplet is None:
        return False
    try:
        return int(triplet[0]) + int(triplet[1]) >= minimum
    except (TypeError, ValueError, IndexError):
        return False


class Bot:
    '''Main Bot Logic.'''

    def __init__(self):
        self.config = Config()
        self.window = WindowService()
        self.stop_event = threading.Event()
        self.input = InputService(self.window, self.stop_event)
        self.vision = VisionService()
        self._battle_rewards = BattleRewards(self.window, self.input, self.stop_event)
        self.running = False
        self._earthquake_method = EARTHQUAKE_METHOD_CURVE
        self._loot_totals = (0, 0, 0)
        self._loot_prev_resources = None
        self._loot_session_start_mono = 0
        self._loot_callback = None
        self._suppress_loot_negative_error_once = False
        self._session_battles = 0
        self._session_walls = 0
        self._min_loot = 0
        self._wall_level = None          # learned wall-upgrade level this session
        self._last_wall_resource = None  # 'gold' | 'elixir' spent on the last buy


    def start(self, method, run_time_minutes, star_bonus = False, status_callback = None, loot_callback = None, multi_run_players = None, ranked_fill = False, upgrade_walls = False, earthquake_method = EARTHQUAKE_METHOD_CURVE, builder_base = False, loot_prioritise = 'both', wall_upgrade_threshold = 0, auto_upgrade = MODE_OFF, reserve_builders = 1, state_callback = None, upgrade_order = None, min_loot = 0, wall_cost = 0):
        '''Starts the bot loop. With ``multi_run_players``, runs a full session per enabled player.
        ``run_time_minutes <= 0`` (single Home Village runs only) means UNLIMITED — farm,
        upgrade and idle until the user stops the bot ("run until maxed").'''
        self._status_callback = status_callback
        self._loot_callback = loot_callback
        self._state_callback = state_callback
        self._earthquake_method = earthquake_method
        if not self.window.find_window():
            raise RuntimeError('Clash of Clans window not found. Please ensure the game is open.')
        self._reset_loot_session()
        self._session_battles = 0
        self._session_walls = 0
        self._emit_loot_update()
        self.running = True
        self.stop_event.clear()
        unlimited = not star_bonus and multi_run_players is None and not builder_base and int(run_time_minutes or 0) <= 0
        duration = 900 if star_bonus else (0 if unlimited else max(1, int(run_time_minutes)) * 60)
        mr = multi_run_players is not None
        self._builder_base = builder_base
        self._loot_prioritise = loot_prioritise
        self._wall_upgrade_threshold = max(0, int(wall_upgrade_threshold or 0))
        self._wall_cost = max(0, int(wall_cost or 0))
        self._min_loot = max(0, int(min_loot or 0))
        self._auto_upgrade_mode = auto_upgrade if auto_upgrade in AUTO_UPGRADE_MODES else MODE_OFF
        self._auto_upgrade_last_scan = 0
        self._reserve_builders = max(0, int(reserve_builders or 0))
        self._upgrade_order = upgrade_order
        self._advisor = None  # one UpgradeAdvisor per session (it holds execution cooldowns)
        logger.info(f'''Bot started. Method: {method}, Time: {'unlimited' if unlimited else f'{run_time_minutes}m'}, StarBonus: {star_bonus}, MultiRun: {mr}, RankedFill: {ranked_fill}, UpgradeWalls: {upgrade_walls}, WallThreshold: {self._wall_upgrade_threshold}, AutoUpgrade: {self._auto_upgrade_mode}, ReserveBuilders: {self._reserve_builders}, Earthquake: {earthquake_method}, BuilderBase: {builder_base}, LootPrioritise: {loot_prioritise}''')

        try:

            if not multi_run_players is None:
                self._ensure_correct_village(builder_base = False)
                queue = [ p for p in multi_run_players if p.enabled ]
                if not queue:
                    raise RuntimeError('Multi-run: no players marked Run')
                for player in queue:
                    self._check_stop()
                    self._switch_account_and_load_home(player.name)
                    self._check_stop()
                    self._run_loop(method, duration, star_bonus, ranked_fill, upgrade_walls)
                    self._check_stop()
                    self._multi_run_builder_base_after_session()
                    self._check_stop()
            elif self._builder_base:  # [recovered: decompiler nested this single-run block inside the multi-run `if`]
                self._ensure_correct_village(builder_base = True)
                self._run_builder_base_loop(duration, star_bonus = star_bonus)
            else:
                self._ensure_correct_village(builder_base = False)
                self._run_loop(method, duration, star_bonus, ranked_fill, upgrade_walls)
        except InterruptedError:
            logger.info('Bot stopped by user.')
        except Exception as e:
            logger.error(f'''Bot crashed: {e}''', exc_info = True)
            raise
        finally:
            self.running = False
            self._earthquake_method = EARTHQUAKE_METHOD_CURVE
            try:
                from app.utils.session_report import append_session_report
                (g, el, de) = self._loot_totals
                append_session_report(
                    seconds = max(0, time.monotonic() - float(self._loot_session_start_mono)),
                    battles = self._session_battles, walls = self._session_walls,
                    gold = g, elixir = el, dark_elixir = de)
            except Exception:
                logger.debug('session report write failed', exc_info = True)
            logger.info('Bot stopped.')


    def stop(self):
        '''Signals the bot to stop.'''
        self.running = False
        self.stop_event.set()


    def _reset_loot_session(self):
        '''Reset counters for a new :meth:`start` — no disk persistence.'''
        self._loot_totals = (0, 0, 0)
        self._loot_prev_resources = None
        self._loot_session_start_mono = time.monotonic()
        self._suppress_loot_negative_error_once = False
        self._last_hud_triplet = None
        self._gold_pinned = False
        self._elixir_pinned = False
        self._gold_same_reads = 0
        self._elixir_same_reads = 0


    def _emit_loot_update(self):
        cb = self._loot_callback
        if not cb:
            return None
        (g, el, de) = self._loot_totals
        elapsed = max(0, time.monotonic() - float(self._loot_session_start_mono))
        cb(g, el, de, elapsed)


    def _loot_snapshot_before_attack(self):
        '''
On home: OCR top‑right HUD, diff vs previous snapshot, accumulate non‑negative deltas,
refresh the baseline.

Called before wall upgrades (when storages full) **and** immediately before tapping
Attack so post‑raid gains are recorded **before** wall spend can make the next snapshot
look like a decrease on every resource vs that baseline (which would skip the add).

When deltas vs the previous snapshot are not all non-negative, session totals are not
incremented unless ``_suppress_loot_negative_error_once`` suppresses one skip (set after
wall upgrades for the first pre-Attack snapshot that would otherwise count as an error).
'''
        # Consecutive-frame agreement: single HUD reads get corrupted by animations
        # (live repro: elixir "115M" — an upward misread passes the ≥0 filter and
        # poisons the session totals). No stable read this cycle → just skip.
        triplet = self._read_hud_triplet_stable()
        if triplet is None:
            logger.debug('Loot tracker: no stable HUD read this cycle')
            self._emit_loot_update()
            return None
        self._last_hud_triplet = triplet
        (cur_g, cur_el, cur_de) = triplet
        prev = self._loot_prev_resources
        # Cap detection without TH-specific numbers: at a TRUE cap, consecutive
        # stable pre-attack reads pin to the identical value (raids refill the
        # entry fee back to cap); below cap every battle moves the number. The
        # full-storage icons fire from ~85% up, so they alone must not idle the
        # bot away from real remaining headroom.
        if prev is not None:
            self._gold_same_reads = getattr(self, '_gold_same_reads', 0) + 1 if cur_g == prev[0] else 0
            self._elixir_same_reads = getattr(self, '_elixir_same_reads', 0) + 1 if cur_el == prev[1] else 0
            # One identical pair can be a no-loot/failed attack or an OCR coincidence.
            # Require repeated agreement before treating a moving storage as truly capped.
            self._gold_pinned = self._gold_same_reads >= 2
            self._elixir_pinned = self._elixir_same_reads >= 2
        skipped_due_to_negative_delta = False
        if not prev is None:
            (lg, le, ld) = prev
            dg = cur_g - lg
            d_el = cur_el - le
            d_de = cur_de - ld
            if dg >= 0 and d_el >= 0 and d_de >= 0:
                if dg <= _LOOT_DELTA_MAX_MAIN and d_el <= _LOOT_DELTA_MAX_MAIN and d_de <= _LOOT_DELTA_MAX_DARK:
                    (tg, te, td) = self._loot_totals
                    self._loot_totals = (tg + dg, te + d_el, td + d_de)
                    logger.info('Loot tracker: +%s / +%s / +%s (G/E/DE) → session %s / %s / %s', dg, d_el, d_de, self._loot_totals[0], self._loot_totals[1], self._loot_totals[2])
                else:
                    # One battle cannot earn this much — an OCR misread slipped through.
                    logger.warning('Loot tracker: implausible gain +%s/+%s/+%s discarded (OCR misread); baseline refreshed', dg, d_el, d_de)
            else:
                skipped_due_to_negative_delta = True
                logger.warning('Loot tracker: negative delta — previous gold/elixir/dark=%s/%s/%s current read=%s/%s/%s', lg, le, ld, cur_g, cur_el, cur_de)
        self._loot_prev_resources = triplet
        self._emit_loot_update()
        if skipped_due_to_negative_delta:
            if self._suppress_loot_negative_error_once:
                self._suppress_loot_negative_error_once = False
                return None
            return None
        self._suppress_loot_negative_error_once = False


    def _check_stop(self):
        if self.stop_event.is_set():
            raise InterruptedError('Bot stopped by user')


    def _update_config_size(self, frame):
        '''Reload aspect profile if screenshot size implies a different template folder.'''
        self.config.set_target_size_from_frame(frame)


    def _scroll_point(self):
        '''Scroll anchor in authoring space [1000,1000]; scaled to current capture.'''
        (x, y) = self.config.scale_point([
            1000,
            1000])
        return (x, y)


    def _nudge_view_to_reveal_attack(self):
        '''Click ``empty`` (``data.json``) and scroll at anchor to nudge village until Attack is findable.'''
        self.input.click(pause = 0.15, *self.config.get_point('empty'))
        self.input.scroll(*self._scroll_point(), 5)


    def _find_home_village_builder(self, frame, region):
        for name in _HOME_VILLAGE_BUILDER_TEMPLATES:
            (x, y) = self.vision.find_template(frame, name, region = region)
            if not x:
                continue
            return (x, y)
        # New-UI home screens have no builder chip up top — the Battle tile in
        # the bottom-left is the reliable home anchor there.
        return self._find_home_battle(frame)


    def _find_home_battle(self, frame):
        '''Locate the home-screen Battle tile. The tile's position never changes — use the fixed point.'''
        try:
            return self.config.get_point('battle')
        except KeyError:
            (h, w) = frame.shape[:2]
            return (int(w * 0.06), int(h * 0.92))


    def _wall_menu_drag_to_bottom(self):
        '''Drag the builder upgrade list to its bottom so ``Wall`` (list end) is revealed.

Touch-style swipe up: click low in the list, drag to the top, release — the reverse of
the old wheel scroll. Baseline coords are scaled via :meth:`Config.scale_point`. Dragging
past the bottom is a harmless no-op, so this can be called repeatedly.
'''
        pair = _WALL_OCR_RETRY_DRAG_BASELINE.get(self.config.aspect_key)
        if pair is None:
            logger.warning('wall menu drag: unknown aspect %r; skipping drag', self.config.aspect_key)
            return None
        (top_ref, bottom_ref) = pair
        top = self.config.scale_point([
            top_ref[0],
            top_ref[1]])
        bottom = self.config.scale_point([
            bottom_ref[0],
            bottom_ref[1]])
        (x_top, y_top) = (int(top[0]), int(top[1]))  # [recovered: pycdc reversed STORE_FAST_STORE_FAST pairs]
        (x_bot, y_bot) = (int(bottom[0]), int(bottom[1]))
        self.input.move(x_bot, y_bot)
        self.input.mouse_down(x_bot, y_bot)

        try:
            self.input.human_move(x_bot, y_bot, x_top, y_top, duration = 0.5)
            self.input.mouse_up(x_top, y_top)
            return None
        except:
            self.input.mouse_up(x_top, y_top)



    def _wall_menu_drag_retry_nudge(self):
        '''Vertical drag in the builder list when ``wall`` OCR misses (~0.5s eased move + hold pause).'''
        pair = _WALL_OCR_RETRY_DRAG_BASELINE.get(self.config.aspect_key)
        if pair is None:
            logger.warning('wall OCR retry drag: unknown aspect %r; skipping drag', self.config.aspect_key)
            return None
        (p1_ref, p2_ref) = pair
        p1 = self.config.scale_point([
            p1_ref[0],
            p1_ref[1]])
        p2 = self.config.scale_point([
            p2_ref[0],
            p2_ref[1]])
        (x1, y1) = (int(p1[0]), int(p1[1]))  # [recovered: pycdc reversed STORE_FAST_STORE_FAST pairs]
        (x2, y2) = (int(p2[0]), int(p2[1]))
        self.input.move(x1, y1)
        self.input.mouse_down(x1, y1)

        try:
            self.input.human_move(x1, y1, x2, y2, duration = 0.5)
            if self.stop_event.wait(0.3):
                self.input.mouse_up(x2, y2)
                return None
            self.input.mouse_up(x2, y2)
            return None
        except:
            self.input.mouse_up(x2, y2)



    def _find_wall_row_once(self, words_out = None):
        '''One fresh screenshot → Wall label OCR, both polarities (dark popup text first).
        ``words_out`` (optional list) collects every OCR word seen so the caller can
        distinguish "menu closed" (zero words) from "Wall row not in view yet".'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        self._last_ocr_frame = frame
        # Blob filter kills the small label glyphs at this capture size (live A/B:
        # 0/83 hits with filter, 14/83 without), keep it off.
        for white in (False, True):
            pt = VisionService.find_wall_labels_top_center_ocr(frame, white_text = white, cc_filter_blobs = False, words_out = words_out)
            if pt:
                return pt
        return None


    def _reopen_builder_menu(self):
        '''The builder popup closed unexpectedly during the Wall hunt (mis-tap, game
        hiccup). Re-tap the builder portrait and pin the list back to the top so the
        sweep restarts cleanly. NEVER dismiss okay/exit while menu words are still on
        screen — exit.png is the suggestions popup's own X, so clicking it closes the
        very menu we are trying to keep open.'''
        logger.info('Wall upgrade: builder menu closed — reopening and resuming the Wall hunt')
        for _ in range(3):
            probe = []
            self._find_wall_row_once(words_out = probe)
            if probe:
                # Menu is actually still open (the wordless frames were scroll-motion
                # blur) — do not touch okay/exit, just re-pin the list to the top.
                for _ in range(3):
                    self._check_stop()
                    self._wall_menu_drag_retry_nudge()
                    if self.stop_event.wait(0.3):
                        return False
                return True
            frame = self.window.screenshot()
            if frame is None:
                continue
            self._update_config_size(frame)
            self._dismiss_okay_or_exit_on_frame(frame)
            top_roi = VisionService.top_half_region(frame)
            (bx, by) = self._find_home_village_builder(frame, top_roi)
            if not bx:
                continue
            self.input.click(bx, by, pause = 0.5)
            if self.stop_event.wait(0.8):
                return False
            for _ in range(3):
                self._check_stop()
                self._wall_menu_drag_retry_nudge()
                if self.stop_event.wait(0.3):
                    return False
            return True
        logger.info('Wall upgrade: could not reopen the builder menu')
        return False


    def _wall_menu_scroll_point(self):
        '''Wheel target inside the builder popup body (authoring space, per aspect).'''
        ref = _WALL_MENU_SCROLL_BASELINE.get(self.config.aspect_key)
        if ref is None:
            ref = _WALL_MENU_SCROLL_BASELINE[ASPECT_16_10]
        (x, y) = self.config.scale_point([
            ref[0],
            ref[1]])
        return (int(x), int(y))


    def _should_upgrade_walls(self):
        '''True when storage is full or the configured trigger threshold is crossed.

        The threshold is only the trigger. The configured wall cost is intentionally
        not part of this comparison: once the threshold starts a wall pass, the drawer
        flow verifies the exact wall price and the verified wallet before spending.
        '''
        frame = self.window.screenshot()
        if frame is None:
            return False
        self._update_config_size(frame)
        (gx, gy) = VisionService.find_active_hgoldfull(frame)
        (ex, ey) = VisionService.find_active_helixirfull(frame)
        if gx is not None or ex is not None:
            logger.info('Wall upgrades: full-storage icon detected')
            return True
        threshold = int(getattr(self, '_wall_upgrade_threshold', 0) or 0)
        if threshold <= 0:
            return False
        triplet = self._read_hud_triplet_stable()
        if triplet is None:
            logger.info('Wall upgrades: HUD wallet read was not stable — threshold trigger skipped this cycle')
            return False
        (gold, elixir, _) = triplet
        if wall_threshold_reached(gold, elixir, threshold):
            target = int(getattr(self, '_wall_cost', 0) or 0)
            logger.info('Wall upgrades: threshold %s crossed (gold=%s elixir=%s); target wall cost=%s',
                        threshold, gold, elixir, target or 'first wall row')
            return True
        logger.debug('Wall upgrades: threshold %s not crossed (gold=%s elixir=%s)', threshold, gold, elixir)
        return False


    def _deselect_wall_ui(self):
        '''Tap empty ground to close the wall selection bar / gem dialog remnants. The wall
bar has no X button — while it is open, the next tap anywhere is swallowed by the
deselect, which would eat the upcoming Attack click.'''
        self._dismiss_open_popup()
        self.input.click(pause = 0.3, *self.config.get_point('empty'))


    def _maybe_upgrade_walls(self, upgrade_walls):
        '''Upgrade walls on home when enabled and loot is high enough (threshold or full storages).'''
        if not upgrade_walls or not self._should_upgrade_walls():  # [recovered: decompiler dropped the second `not`, so it upgraded only when storages were NOT full]
            return None
        cb = getattr(self, '_status_callback', None)
        if cb:
            cb('Upgrading walls...')
        self._loot_snapshot_before_attack()
        for _ in range(2):
            self._check_stop()
            self._upgrade_walls()
            self._deselect_wall_ui()
        self._suppress_loot_negative_error_once = True


    def _maybe_auto_upgrade(self, force = False):
        '''Interval-gated builder-popup scan + upgrade decision/execution (see
        UpgradeAdvisor). ``force=True`` bypasses the interval (used when storages fill
        up — the idle gate needs a spend attempt NOW, not in 10 minutes). A failure
        here must never take down the farm loop. Returns the PassResult or None.'''
        mode = getattr(self, '_auto_upgrade_mode', MODE_OFF)
        if mode == MODE_OFF:
            return None
        now = time.monotonic()
        if not force and now - getattr(self, '_auto_upgrade_last_scan', 0) < _AUTO_UPGRADE_SCAN_INTERVAL_SECONDS:
            return None
        self._auto_upgrade_last_scan = now
        try:
            if getattr(self, '_advisor', None) is None:
                self._advisor = UpgradeAdvisor(self.window, self.input, self.vision, self.config, self.stop_event)
            result = self._advisor.run_pass(mode, reserve_builders = getattr(self, '_reserve_builders', 1),
                                            order = getattr(self, '_upgrade_order', None))
            cb = getattr(self, '_status_callback', None)
            if cb and result is not None and result.pick is not None:
                cb(f'''Upgrades: {result.note}''')
            self._emit_state(note = result.note if result else None,
                             builders = result.scan.chip if result and result.scan else None)
            return result
        except InterruptedError:
            raise
        except Exception:
            logger.warning('Auto-upgrade pass failed; continuing farm loop', exc_info = True)
            return None

    def _emit_state(self, state = None, builders = None, lab = None, storages = None, note = None):
        '''Push a live-state update to the UI panel (best-effort, never raises).'''
        cb = getattr(self, '_state_callback', None)
        if not cb:
            return None
        try:
            cb({ 'state': state, 'builders': builders, 'lab': lab, 'storages': storages, 'note': note })
        except Exception:
            logger.debug('State callback failed', exc_info = True)

    def _read_state_stable(self, attempts = 3):
        def _capture():
            frame = self.window.screenshot()
            if frame is not None and frame.size:
                self._update_config_size(frame)
            return frame
        return read_village_state_stable(_capture, self.stop_event.wait, attempts)

    def _read_hud_triplet_stable(self):
        def _capture():
            frame = self.window.screenshot()
            if frame is not None and frame.size:
                self._update_config_size(frame)
            return frame
        return read_hud_triplet_stable(_capture, self.stop_event.wait)

    def _read_wallet_stable(self, fallback_frame = None):
        '''Verified ``[gold, elixir]`` wallet or ``None``.

        Zero is a valid balance. Missing/unstable OCR is not treated as infinite money;
        wall spending requires both resource counters to be known.
        '''
        trip = self._read_hud_triplet_stable()
        if (trip is None or not valid_resource_amount(trip[0]) or not valid_resource_amount(trip[1])) and fallback_frame is not None:
            # The already-captured clean home frame may serve as the FIRST vote, but
            # never as the only vote: wall money requires the same consecutive-read
            # agreement as every other wallet read.
            groups = VisionService.extract_top_right_hud_numbers(fallback_frame)
            candidate = VisionService.parse_hud_resources_triplet(groups)
            if candidate is not None:
                for attempt in range(3):
                    if attempt and self.stop_event.wait(0.25):
                        break
                    frame = self.window.screenshot()
                    if frame is None:
                        continue
                    groups = VisionService.extract_top_right_hud_numbers(frame)
                    fresh = VisionService.parse_hud_resources_triplet(groups)
                    if fresh is None:
                        candidate = None
                        break
                    if fresh == candidate:
                        trip = fresh
                        break
                    candidate = fresh
        if (trip is None or not valid_resource_amount(trip[0]) or not valid_resource_amount(trip[1])
                or not plausible_hud_triplet(trip)):
            return None
        return [int(trip[0]), int(trip[1])]

    @staticmethod
    def _fmt_resource(value):
        value = int(value)
        if value >= 1000000:
            return f'''{value / 1000000:.1f}M'''
        if value >= 10000:
            return f'''{value / 1000:.0f}k'''
        return str(value)

    def _emit_village_state(self, state, mode_label):
        if state is None:
            return None
        # Storages field: real OCR'd amounts (from the last stable loot snapshot) plus
        # the game's bar-fill flags. The flat-swatch "full" templates fire from ~90%
        # up, so they are labeled "~full", never "full".
        flags = []
        if state.gold_full:
            flags.append('gold ~full')
        if state.elixir_full:
            flags.append('elixir ~full')
        triplet = getattr(self, '_last_hud_triplet', None)
        if triplet is not None:
            storages = f'''{self._fmt_resource(triplet[0])} / {self._fmt_resource(triplet[1])} / {self._fmt_resource(triplet[2])}'''
            if flags:
                storages += f''' ({', '.join(flags)})'''
        else:
            storages = ', '.join(flags) if flags else 'filling'
        self._emit_state(state = mode_label, builders = state.builders, lab = state.lab, storages = storages)

    def _maybe_idle(self, deadline):
        '''The "run until maxed" idle gate. When both main storages are full and a
        forced upgrade pass could not spend anything, attacking earns nothing — wait
        in place (game session kept alive via recovery on each wake) until a builder
        frees up or loot is spent, instead of stopping or attacking pointlessly.

        Dark elixir has no full-storage indicator; while gold/elixir still have room
        the normal farm loop is what fills DE. Pet House state is invisible on the
        home screen (no HUD chip, no builder-popup row — verified live), so pets are
        the user's manual job and never block idling; the status line calls out an
        idle LAB so research (also manual for now) is never silently forgotten.'''
        if getattr(self, '_auto_upgrade_mode', MODE_OFF) not in LIVE_UPGRADE_MODES:
            return None
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        state = read_village_state(frame)
        self._emit_village_state(state, 'farming')
        if state is None:
            return None
        reserve = getattr(self, '_reserve_builders', 1)
        free = state.free_builders
        # Spend eagerly: ANY full storage with a spare builder is money leaking (live
        # pain: Grand Warden started with elixir, then the free builder sat next to a
        # full gold storage for 10 minutes waiting on the interval pass).
        eager = free is not None and free > reserve and (state.gold_full or state.elixir_full)
        if not state.storages_full and not eager:
            return None
        if not state.storages_full:
            # Eager-only trigger: rate-limit so a full-gold stretch with nothing
            # startable does not burn a ~20s scan every battle cycle.
            now = time.monotonic()
            if now - getattr(self, '_eager_spend_last', 0) < 180:
                return None
            self._eager_spend_last = now
        logger.info('Idle gate: spend burst (%s) — forcing upgrade passes', state.summary())
        # Burn through candidates NOW instead of one per 5-minute wake: every failed
        # pick lands on cooldown so each retry reaches the next candidate, and every
        # SUCCESS frees loot but may leave another builder idle — keep going until
        # nothing is pickable or the attempts are spent.
        for _attempt in range(5):
            result = self._maybe_auto_upgrade(force = True)
            if result is None:
                break  # scan preconditions failed
            if result.pick is None and not result.collecting:
                break  # genuinely nothing pickable remains (a collect pass is not a verdict)
        state = self._read_state_stable()
        if state is None or not state.storages_full:
            return None
        if not (getattr(self, '_gold_pinned', False) and getattr(self, '_elixir_pinned', False)):
            # Icons say ~full but the values are still moving — real headroom remains
            # (live: idled at 18M/21M gold, wasting ~3M of farmable gold). Keep
            # farming until both numbers pin at their caps.
            logger.info('Idle gate: storages ~full but still filling (gold pinned=%s, elixir pinned=%s) — farming on', getattr(self, '_gold_pinned', False), getattr(self, '_elixir_pinned', False))
            return None
        reserve = getattr(self, '_reserve_builders', 1)
        cb = getattr(self, '_status_callback', None)
        logger.info('Idle gate: nothing startable with storages full (%s) — pausing attacks, rechecking every %ds', state.summary(), _IDLE_RECHECK_SECONDS)
        while True:
            self._check_stop()
            if deadline and time.time() >= deadline:
                return None
            msg = f'''Idling — {state.summary() if state else 'state unreadable'}; recheck in {_IDLE_RECHECK_SECONDS // 60}m'''
            if state is not None and state.lab_idle:
                msg += ' — LAB IS IDLE: start a research!'
            if cb:
                cb(msg)
            self._emit_village_state(state, 'idling')
            if self.stop_event.wait(_IDLE_RECHECK_SECONDS):
                return None
            # The game disconnects after a few idle minutes — recovery clicks Reload
            # (after its own grace period) and walks back to the home screen.
            self._home_screen_recovery()
            state = self._read_state_stable()
            if state is None:
                continue
            if not state.storages_full:
                if state.builders is None:
                    # Unreadable builder chip = probably not a clean home frame (mid-
                    # recovery, reload dialog) — the missing full-icons prove nothing.
                    # Stay idle; the next wake re-reads (live repro: one wake exited on
                    # "builders ? free, storages filling" right after a disconnect).
                    logger.info('Idle: degraded read (%s) — staying idle', state.summary())
                    continue
                logger.info('Idle over: storages have room again (%s)', state.summary())
                break
            free = state.free_builders
            if free is not None and free > reserve:
                logger.info('Idle over: %d builder(s) free (%s)', free, state.summary())
                break
        self._auto_upgrade_last_scan = 0  # resume with an immediate scan so the freed builder is used
        if cb:
            cb('Resuming — ' + state.summary())
        self._emit_village_state(state, 'farming')


    def _upgrade_walls_pick_resource_and_okay(self):
        '''Fresh frame → click an affordable resource slot → Okay. If neither resource can pay, close the popup instead (never confirm a red cost).'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        pair = VisionService.upgrade_cost_redness_by_resource_icons(frame)
        for _ in range(2):
            if pair.gold.cost_roi_xywh or pair.elixir.cost_roi_xywh:
                break
            # The popup re-renders for a beat after the last add click and the cost buttons
            # can miss the template match — settle and re-read before giving up.
            if self.stop_event.wait(0.4):
                return None
            frame = self.window.screenshot()
            if frame is None:
                return None
            self._update_config_size(frame)
            pair = VisionService.upgrade_cost_redness_by_resource_icons(frame)
        picked = False
        # cost_roi_xywh None means the cost text could not be measured — never click a slot
        # on a blind reading (an unaffordable click opens the buy-with-gems dialog).
        # Default is elixir first: attacking costs GOLD (Find a Match entry fee), so
        # spend elixir on walls whenever it can pay and keep gold for matchmaking.
        # Under 'cheapest' order the user asked for the cheaper spend outright — both
        # wall costs are the same number in-game, so 'cheaper' = the resource the
        # account is fuller on.
        affordable = []
        if pair.elixir.redness < 0.2 and pair.elixir.cost_roi_xywh and pair.elixir.center:
            affordable.append('elixir')
        if pair.gold.redness < 0.2 and pair.gold.cost_roi_xywh and pair.gold.center:
            affordable.append('gold')
        res = None
        if len(affordable) == 2 and getattr(self, '_upgrade_order', None) == 'cheapest':
            triplet = VisionService.parse_hud_resources_triplet(VisionService.extract_top_right_hud_numbers(frame))
            if triplet is not None:
                res = 'gold' if triplet[0] >= triplet[1] else 'elixir'
        if res is None:
            res = 'elixir' if 'elixir' in affordable else (affordable[0] if affordable else None)
        if res == 'elixir':
            logger.info('Wall upgrade: paying with elixir (redness %.2f)', pair.elixir.redness)
            self.input.click(pause = 0.3, *pair.elixir.center)
            picked = True
        elif res == 'gold':
            logger.info('Wall upgrade: paying with gold (redness %.2f)', pair.gold.redness)
            self.input.click(pause = 0.3, *pair.gold.center)
            picked = True
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        if not picked:
            logger.info('Wall upgrade: no affordable resource slot (gold %.2f, elixir %.2f) — dismissing without confirming', pair.gold.redness, pair.elixir.redness)
            if not pair.gold.cost_roi_xywh and not pair.elixir.cost_roi_xywh:
                try:
                    import time as _time
                    import cv2 as _cv2
                    from app.utils.common import get_user_app_data_dir
                    dbg = get_user_app_data_dir() / 'debug'
                    dbg.mkdir(parents = True, exist_ok = True)
                    path = dbg / f'''wallfail_{int(_time.time())}.jpg'''
                    _cv2.imwrite(str(path), frame, [_cv2.IMWRITE_JPEG_QUALITY, 88])
                    logger.info('Wall upgrade: confirm-time frame saved to %s', path)
                except Exception:
                    logger.debug('Wall upgrade: debug frame dump failed', exc_info = True)
            self._deselect_wall_ui()
            return None
        (ox, oy) = self.vision.find_template(frame, 'okay.png')
        if ox:
            self.input.click(ox, oy, pause = 0.3)
            logger.info('Wall upgrade batch confirmed')
            return True
        return False


    def _upgrade_walls(self):
        '''New UI: Build tile -> Buildings & Heroes drawer -> Wall row -> Upgrade.
        Falls back to the legacy builder-popup flow when the Build tile is absent.'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        if self.vision.find_template(frame, 'buildtile.png', threshold = 0.75,
                                     region = VisionService.bottom_half_region(frame))[0] \
                or self._wall_drawer_open(frame):
            return self._upgrade_walls_build_drawer()
        return self._upgrade_walls_legacy()


    _WALL_DRAWER_SCROLL_LIMIT = 60   # wheel scrolls while hunting the Wall row
    _WALL_DRAWER_BUY_CAP = 40        # buys stop on money first; cap is just a loop guard
    _WALL_DRAWER_ROI_F = (0.72, 0.05, 0.28, 0.86)   # x0,y0,w,h fractions


    def _wall_drawer_open(self, frame):
        '''True when the right-docked Buildings & Heroes drawer is up.'''
        (h, w) = frame.shape[:2]
        (ex, _ey) = self.vision.find_template(frame, 'exit.png',
                                              region = (int(w * 0.9), 0, int(w * 0.1), int(h * 0.12)))
        if not ex:
            return False
        words = self.vision.find_words_ocr(frame, region = self._wall_drawer_roi(frame),
                                           white_text = True, roi_upscale = 3,
                                           tesseract_config = '--psm 11')
        t = ' '.join((wd.text or '').lower() for wd in words)
        keys = ('building', 'hero', 'wal', 'upgrad', 'tesla', 'mortar', 'cannon',
                'bomb', 'elixir', 'gold', 'dark', 'collector', 'storage', 'factory',
                'barracks', 'army', 'monolith', 'wizard', 'queen', 'king', 'prince',
                'warden', 'hut', 'mine', 'trap', 'station', 'hall')
        return any(k in t for k in keys)


    def _wall_drawer_roi(self, frame):
        (h, w) = frame.shape[:2]
        (x0, y0, ww, hh) = self._WALL_DRAWER_ROI_F
        return (int(x0 * w), int(y0 * h), int(ww * w), int(hh * h))


    def _dump_debug_frame(self, frame, tag):
        try:
            from app.utils.common import get_user_app_data_dir, prune_debug_frames
            dbg = get_user_app_data_dir() / 'debug'
            dbg.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(dbg / f'dump_{tag}_{int(time.time() * 1000)}.png'), frame)
            prune_debug_frames(dbg)
        except Exception:
            pass


    def _drawer_settled(self, frame):
        '''Wait until the drawer stops gliding after a scroll — OCR coords from
        a moving frame land the tap on the wrong row.'''
        (h, w) = frame.shape[:2]
        (x, y, rw, rh) = (int(w * 0.72), int(h * 0.05), int(w * 0.28), int(h * 0.86))
        prev = frame[y:y + rh, x:x + rw]
        for _ in range(6):
            if self.stop_event.wait(0.45):
                return None
            frame2 = self.window.screenshot()
            if frame2 is None:
                return None
            cur = frame2[y:y + rh, x:x + rw]
            if cur.shape == prev.shape and float(cv2.absdiff(cur, prev).mean()) < 1.5:
                return frame2
            prev = cur
        return frame2


    def _wall_drawer_rows(self, frame):
        '''OCR the drawer -> (all_rows, wall_rows); each row is
        (cy, cx, cost_or_None, text) sorted top->bottom. ``all_rows`` covers
        every named row in the list — used as the scroll signature so the
        scan runs to the true bottom even when no wall row is in view.'''
        roi = self._wall_drawer_roi(frame)
        # Use psm 11 (sparse text) which is better for individual row labels
        words = self.vision.find_words_ocr(frame, region = roi, white_text = True,
                                           roi_upscale = 3, tesseract_config = '--psm 11')
        if not words:
            return ([], [])
        lines = {}
        for wd in words:
            key = round((wd.top + wd.height // 2) / max(1, int(wd.height * 0.9)))
            lines.setdefault(key, []).append(wd)
        all_rows = []
        wall_rows = []
        for _key, ws in lines.items():
            ws.sort(key = lambda w: w.left)
            text = ' '.join((w.text or '').lower() for w in ws)
            # skip pure-cost/timer fragments — a real row has letters in its name part
            rx0 = roi[0] + int(roi[2] * 0.6)
            left_txt = ' '.join(w.text for w in ws if w.left < rx0)
            if not re.search(r'[a-z]', left_txt):
                continue
            cy = int(round(sum(w.top + w.height / 2 for w in ws) / len(ws)))
            cx = ws[0].left + max(4, ws[0].width // 3)
            row = (cy, cx, None, text)
            all_rows.append(row)
            # tap the 'wall' WORD itself — line-groups can merge two rows and a
            # line-center click lands on the wrong row
            # Use lenient 'wal' match to handle OCR mangling (wall -> waill, etc.)
            wall_word = next((w for w in ws if 'wal' in (w.text or '').lower()), None)
            if wall_word is not None:
                wcy = int(wall_word.top + wall_word.height / 2)
                wcx = int(wall_word.left + wall_word.width / 2)
                # The price sits on the row's lower sub-line (~15px under the
                # name) on the right side. Events also show a struck-through
                # ORIGINAL price — keep EVERY digit cluster separately and let
                # the caller match whichever is the real price. Timer text
                # ("3d") on the name line is excluded by the y-band.
                dws = [d for d in words if d.left >= rx0
                       and -2 <= (d.top + d.height / 2) - wcy < int(frame.shape[0] * 0.055)
                       and any(ch.isdigit() for ch in (d.text or ''))]
                dws.sort(key = lambda d: d.left)
                runs = []
                for d in dws:
                    if not runs or d.left - (runs[-1][-1].left + runs[-1][-1].width) > 25:
                        runs.append([d])
                    else:
                        runs[-1].append(d)
                costs = []
                for run in runs:
                    # mostly digits — a stray noise word in the run is skipped
                    val = normalize_wall_cost_digits(''.join(d.text for d in run))
                    if val is not None and val not in costs:
                        costs.append(val)
                # whole-price fallback: '4 000 000' can split into a '4000'
                # run + a '000' run — the joined digits still equal the price
                joined = normalize_wall_cost_digits(''.join(d.text for d in dws))
                if joined is not None and joined not in costs:
                    costs.append(joined)
                wall_rows.append((wcy, wcx, costs, text))
        all_rows.sort(key = lambda r: r[0])
        wall_rows.sort(key = lambda r: r[0])
        return (all_rows, wall_rows)


    def _wall_confirm_dialog(self, target_cost):
        '''"Upgrade Wall to Level N?" dialog: the green Confirm button shows
        the price — verify it says "wall" and (when configured) that the cost
        matches, then click Confirm or close the dialog.
        Returns 'bought' | 'skip' | 'gone'.'''
        for _ in range(6):
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                return 'gone'
            self._update_config_size(frame)
            words = self.vision.find_words_ocr(frame, white_text = True,
                                               roi_upscale = 3, tesseract_config = '--psm 11')
            if words:
                text = ' '.join((wd.text or '').lower() for wd in words)
                # The dialog is identified by its title "Upgrade X to Level N?"
                # at the TOP of the card — the green Confirm button's stylized
                # text never OCRs, so we click it by config point instead.
                top_txt = ' '.join((wd.text or '').lower() for wd in words
                                   if wd.top < int(frame.shape[0] * 0.12))
                # dialog title "Upgrade Wall to Level N?" — 'Level' renders in
                # gold so only "Upgrade <name> to" OCRs reliably
                is_upgrade_dialog = 'upgrad' in top_txt
                # Use lenient 'wal' match to handle OCR mangling (wall -> waill, etc.)
                is_wall_dialog = is_upgrade_dialog and 'wal' in top_txt
                if is_upgrade_dialog and target_cost and not is_wall_dialog:
                    logger.info('Wall upgrade: dialog is not for a Wall (%s) — closing',
                                top_txt[:60] or 'unreadable')
                    self.input.click(*self.config.get_point('dialogx'), pause = 0.5)
                    return 'skip'
                if is_wall_dialog or (is_upgrade_dialog and not target_cost):
                    # batch-consistency: once a wall is bought at "Level N", a
                    # later dialog at a different level means a wrong row was
                    # tapped — never confirm it
                    lvl = None
                    m = re.search(r'level\s*(\d+)', top_txt)
                    if m:
                        lvl = int(m.group(1))
                    if self._wall_level and lvl and lvl != self._wall_level:
                        logger.info('Wall upgrade: dialog says Level %s, expected %s — closing',
                                    lvl, self._wall_level)
                        self.input.click(*self.config.get_point('dialogx'), pause = 0.5)
                        return 'skip'
                    logger.info('Wall upgrade: confirming (%s)', top_txt[:60])
                    self.input.click(*self.config.get_point('wallconfirm'), pause = 0.6)
                    self._session_walls += 1
                    if lvl:
                        self._wall_level = lvl
                    return 'bought'
                # fallback for dialogs whose confirm DOES OCR (non-green buttons)
                conf = [wd for wd in words if 'confirm' in wd.text.lower()]
                if conf and 'wal' in text:  # lenient match for OCR mangling
                    c = conf[0]
                    self.input.click(c.left + c.width // 2, c.top + c.height // 2, pause = 0.6)
                    self._session_walls += 1
                    return 'bought'
            if self.stop_event.wait(0.4):
                return 'gone'
        logger.info('Wall upgrade: no confirm dialog after Upgrade tap')
        self._dump_debug_frame(frame, 'nodlg')
        return 'gone'


    def _tap_frame_pos(self, frame, fx, fy):
        (h, w) = frame.shape[:2]
        self.input.click(int(w * fx), int(h * fy), pause = 0.3)


    def _word_digits(self, words):
        '''Digit-fragments of the given OCR words, joined. The letter-whitelist
        OCR drops digits, so callers pass words from a no-whitelist pass.'''
        return ''.join(ch for w in words for ch in (w.text or '') if ch.isdigit())


    def _wall_bar_upgrade(self, target_cost, row_cost, wallet):
        '''After tapping a Wall row: read the bottom wall-select bar, find the
        Upgrade buttons (gold then elixir, left-to-right) with the cost digits
        printed above each, and click the one whose cost matches the
        configured ``target_cost``. Returns 'bought' | 'skip' | 'broke' | 'gone'.'''
        if self.stop_event.wait(0.9):
            return 'gone'
        frame = self.window.screenshot()
        if frame is None:
            return 'gone'
        self._update_config_size(frame)
        (h, w) = frame.shape[:2]
        strip = (0, int(h * 0.68), w, int(h * 0.32))
        words = self.vision.find_words_ocr(frame, region = strip, white_text = True,
                                           roi_upscale = 3, tesseract_config = '--psm 11')
        if not words:
            return 'gone'          # row tap didn't open the bar
        text = ' '.join((wd.text or '').lower() for wd in words)
        def _is_upgrade_word(wd, all_words):
            if 'upgrad' not in wd.text.lower() or 'more' in wd.text.lower():
                return False
            # "Upgrade More" can OCR as two words — reject an 'upgrade' label
            # immediately followed by a 'more' word on the same line
            more = [m for m in all_words if 'more' in m.text.lower()
                    and abs((m.top + m.height / 2) - (wd.top + wd.height / 2)) < 12
                    and 0 <= m.left - (wd.left + wd.width) < 40]
            return not more

        def _bar_is_open(txt):
            return 'wal' in txt or 'remove' in txt or 'add' in txt

        if not _bar_is_open(text):
            # bar can take a beat to render — one retry before giving up
            if self.stop_event.wait(0.7):
                return 'gone'
            frame = self.window.screenshot()
            if frame is None:
                return 'gone'
            self._update_config_size(frame)
            (h, w) = frame.shape[:2]
            strip = (0, int(h * 0.68), w, int(h * 0.32))
            # Use psm 6 with full alphanumeric whitelist for better digit/price recognition
            words = self.vision.find_words_ocr(frame, region = strip, white_text = True,
                                               roi_upscale = 3, tesseract_config = '--psm 6 -c tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')
            text = ' '.join((wd.text or '').lower() for wd in words)
            if not _bar_is_open(text):
                logger.info('Wall upgrade: row tap did not open the wall bar')
                self._dump_debug_frame(frame, 'bar_noup')
                return 'gone'
        # a mis-tap can open another building's bar ("Mortar (Level 13)") —
        # a real wall bar's title always contains "wall"
        if target_cost and 'wall' not in text:
            logger.info('Wall upgrade: bar is not a Wall (%s) — skipping', text[:60] or 'unreadable')
            return 'skip'

        # Price clusters INSIDE the bar only (the drawer behind it still shows
        # rows on the right). Each button shows "current [struck original]" —
        # match the target against EVERY cluster, never concatenate.
        def _digit_clusters(pool):
            dws = [d for d in pool if d.left < int(w * 0.78)
                   and any(ch.isdigit() for ch in (d.text or ''))]
            dws.sort(key = lambda d: d.left)
            runs = []
            for d in dws:
                if not runs or d.left - (runs[-1][-1].left + runs[-1][-1].width) > 25:
                    runs.append([d])
                else:
                    runs[-1].append(d)
            out = []
            for run in runs:
                val = normalize_wall_cost_digits(''.join(d.text for d in run))
                if val is not None:
                    cx = int(sum(d.left + d.width / 2 for d in run) / len(run))
                    ccy = int(sum(d.top + d.height / 2 for d in run) / len(run))
                    out.append((val, cx, ccy))
            return out

        # only words sitting on the buttons' line — the lower strip holds the
        # gold/elixir Upgrade buttons with their prices
        low = [wd for wd in words if wd.top > int(h * 0.74)]
        bar_costs = _digit_clusters(low)
        self._last_bar_cost = bar_costs[0][0] if bar_costs else row_cost
        # A wrong-batch bar shows the SAME non-target price on both buttons —
        # reject only when two clean clusters agree it isn't the target; single
        # garbage reads (struck price, icon noise) must not reject a good bar.
        if target_cost and bar_costs and target_cost not in [v for v, _x, _y in bar_costs]:
            clean = [v for v, _x, _y in bar_costs if 100000 <= v <= WALL_COST_CAP]
            if len(clean) >= 2 and len(set(clean)) == 1:
                logger.info('Wall upgrade: both buttons read %s, want %s — wrong wall row, skipping',
                            clean[0], target_cost)
                self._dump_debug_frame(frame, 'bar_wrongprice')
                return 'skip'
        ups = [wd for wd in words if _is_upgrade_word(wd, words)]
        ups.sort(key = lambda w: w.left)
        (gold, elixir) = wallet
        pick = None
        # Buttons whose price cluster equals the target: click the price text
        # itself — it sits inside the button. Rightmost match = elixir,
        # leftmost = gold (gold button is left of elixir on the wall bar).
        matches = sorted((cx2, cy2) for v, cx2, cy2 in bar_costs
                         if target_cost and v == target_cost)
        if matches:
            # A partial OCR read must never turn into the wrong currency: when only
            # one button's price decoded, its x position determines whether it was
            # the gold (left) or elixir (right) button.
            try:
                gold_btn_x = self.config.get_point('wallupg_gold')[0]
                elixir_btn_x = self.config.get_point('wallupg_elixir')[0]
                boundary_x = (gold_btn_x + elixir_btn_x) / 2
            except Exception:
                boundary_x = w * 0.5
            gold_matches = sorted(m for m in matches if m[0] < boundary_x)
            elixir_matches = sorted(m for m in matches if m[0] >= boundary_x)
            preferred = preferred_wall_payment_resource(gold, elixir, target_cost, prefer_fuller = getattr(self, '_upgrade_order', None) == 'cheapest')
            payment_order = []
            if preferred:
                payment_order.append(preferred)
            other = 'gold' if preferred == 'elixir' else 'elixir'
            other_amount = gold if other == 'gold' else elixir
            if resource_can_pay(other_amount, target_cost) and other not in payment_order:
                payment_order.append(other)
            for payment in payment_order:
                if payment == 'gold' and gold_matches:
                    pick = ('gold', *gold_matches[0])
                    break
                if payment == 'elixir' and elixir_matches:
                    pick = ('elixir', *elixir_matches[-1])
                    break
        else:
            # prices unreadable but bar confirmed a Wall — fixed button points
            try:
                (egx, egy) = self.config.get_point('wallupg_elixir')
            except KeyError:
                (egx, egy) = (None, None)
            try:
                (ggx, ggy) = self.config.get_point('wallupg_gold')
            except KeyError:
                (ggx, ggy) = (None, None)
            need = target_cost or row_cost or 0
            if need <= 0:
                logger.info('Wall upgrade: wall price unreadable — not spending without a verified cost')
                return 'skip'
            payment = preferred_wall_payment_resource(gold, elixir, need, prefer_fuller = getattr(self, '_upgrade_order', None) == 'cheapest')
            points = {'elixir': (egx, egy), 'gold': (ggx, ggy)}
            if payment in points and points[payment][0] is not None:
                pick = (payment, *points[payment])
        if pick is None:
            if not valid_resource_amount(gold) or not valid_resource_amount(elixir):
                logger.info('Wall upgrade: wallet incomplete (gold=%s elixir=%s) — not spending without verified money',
                            gold, elixir)
                return 'skip'
            logger.info('Wall upgrade: cost %s exceeds gold=%s elixir=%s — out of money, back to fighting',
                        target_cost or row_cost, gold, elixir)
            return 'broke'
        (name, ux, uy) = pick
        self._last_wall_resource = name
        logger.info('Wall upgrade: clicking %s Upgrade (cost=%s have=%s)',
                    name, target_cost or row_cost, elixir if name == 'elixir' else gold)
        self.input.click(ux, uy, pause = 0.6, rand = False)
        return self._wall_confirm_dialog(target_cost)


    def _upgrade_walls_build_drawer(self):
        '''Build tile -> drawer -> scroll to the Wall row at the configured level -> Upgrade.'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        home_roi = VisionService.bottom_half_region(frame)
        (hax, hay) = self._find_home_battle(frame)
        if not hax:
            logger.info('Wall upgrade: not on the home screen (Battle tile missing) — skipping this pass')
            return None
        (bx, by) = self.vision.find_template(frame, 'buildtile.png', threshold = 0.75, region = home_roi)
        already_open = not bx and self._wall_drawer_open(frame)
        if not bx and not already_open:
            logger.info('Wall upgrade: Build tile not found — skipping this pass')
            return None
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
        except Exception as e:
            logger.error('Wall upgrade: Tesseract unavailable (%s) — cannot OCR the drawer; skipping wall pass', e)
            return None
        # Resources: read on the clean home frame BEFORE the drawer opens
        # (the panel can cover the HUD counters).
        wallet = self._read_wallet_stable(frame)
        logger.info('Wall upgrade: wallet gold=%s elixir=%s',
                    wallet[0] if wallet else None, wallet[1] if wallet else None)
        if wallet is None:
            logger.info('Wall upgrade: wallet could not be verified — not opening the drawer or spending')
            return None
        # The configured wall cost is the spend gate inside an already-triggered
        # pass. The trigger threshold lives only in _should_upgrade_walls().
        target = int(getattr(self, '_wall_cost', 0) or 0)
        if target and not wallet_can_afford(wallet[0], wallet[1], target):
            logger.info('Wall upgrade: gold=%s and elixir=%s both below %s — back to fighting',
                        wallet[0], wallet[1], target)
            return None
        drawer_open = already_open
        if bx:
            self.input.click(bx, by, pause = 0.6)
            # Wait for the drawer: panel X top-right OR drawer OCR words.
            for _ in range(8):
                self._check_stop()
                frame = self.window.screenshot()
                if frame is not None:
                    self._update_config_size(frame)
                    if self._wall_drawer_open(frame):
                        drawer_open = True
                        break
                if self.stop_event.wait(0.4):
                    return None
        if not drawer_open:
            logger.info('Wall upgrade: Buildings & Heroes drawer did not open — skipping this pass')
            return None
        (h, w) = frame.shape[:2]
        scroll_pt = (int(w * 0.86), int(h * 0.5))
        bought = 0
        stall = 0
        direction = 1                 # 1 = down, -1 = up — sweep both ways
        last_rows = None
        tried_rows = set()
        res = None
        rescan_view = False
        wall_scan_start = time.time()
        WALL_SCAN_TIMEOUT = 120      # 2 minutes before closing and reopening drawer
        wall_pass_start = time.time()
        WALL_PASS_TIMEOUT = 180      # 3 minutes from pass start without upgrade -> abort to fighting
        for _ in range(self._WALL_DRAWER_SCROLL_LIMIT):
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                break
            self._update_config_size(frame)
            # drawer went away (deselect tap on the village closes it) — reopen
            (h2, w2) = frame.shape[:2]
            if not self.vision.find_template(frame, 'exit.png',
                                             region = (int(w2 * 0.9), 0, int(w2 * 0.1), int(h2 * 0.12)))[0]:
                (bx2, by2) = self.vision.find_template(frame, 'buildtile.png', threshold = 0.75, region = VisionService.bottom_half_region(frame))
                if not bx2:
                    logger.info('Wall upgrade: drawer closed and no Build tile — stopping wall pass')
                    break
                self.input.click(bx2, by2, pause = 0.8)
                for _try in range(8):
                    frame2 = self.window.screenshot()
                    if frame2 is not None and self._wall_drawer_open(frame2):
                        self._update_config_size(frame2)
                        break
                    if self.stop_event.wait(0.4):
                        return None
                continue
            frame = self._drawer_settled(frame)
            if frame is None:
                return None
            (all_rows, wall_rows) = self._wall_drawer_rows(frame)
            # Overall timeout: if we haven't bought anything in 3 minutes since pass start, abort to fighting
            elapsed_since_pass_start = time.time() - wall_pass_start
            if elapsed_since_pass_start > WALL_PASS_TIMEOUT:
                logger.info('Wall upgrade: 3-minute timeout since pass start without successful upgrade (costs unreadable/verifiable) — aborting to fighting (elapsed %.1fs)', elapsed_since_pass_start)
                break
            # spent wallet tracking: once BOTH resources drop under the target
            # cost, nothing left to buy — straight back to fighting
            if target and not wallet_can_afford(wallet[0], wallet[1], target):
                logger.info('Wall upgrade: gold=%s and elixir=%s both below %s — bought %d, back to fighting',
                            wallet[0], wallet[1], target, bought)
                break
            # Wall rows carry their upgrade cost on the row — BOTH "wall" and
            # the configured price must read true before a tap is allowed.
            tried_row = False
            for (cy, cx, costs, text) in wall_rows:
                sig_row = re.sub(r'\s+', '', text)   # 'wallx150'-ish identity
                if target:
                    if not costs:
                        logger.info('Wall upgrade: Wall row cost unreadable — not verified, keep scanning: %s', text)
                        continue
                    # the row shows the REAL price (plus maybe a struck original)
                    # — tap only when the exact configured amount appears on it
                    if target not in costs:
                        logger.info('Wall upgrade: Wall row costs %s != target %s — skipping without tapping: %s',
                                    costs, target, text)
                        continue
                if sig_row in tried_rows:
                    continue
                tried_rows.add(sig_row)
                tried_row = True
                cost = target if target else (costs[0] if costs else None)
                logger.info('Wall upgrade: Wall row found (cost=%s): %s', cost, text)
                # rows are ~53px apart — jitter would land on the neighbor row
                self.input.click(cx, cy, pause = 0.8, rand = False)
                res = self._wall_bar_upgrade(target, cost, tuple(wallet))
                if res == 'bought':
                    bought += 1
                    # Only failed taps are one-shot. A bought row must be eligible
                    # again on the immediate rescan — the same verified row is exactly
                    # what a wall batch buys repeatedly until money runs out.
                    tried_rows.discard(sig_row)
                    rescan_view = True
                    # No need to reset wall_pass_start - the 3-minute timeout is from pass start
                    spent = getattr(self, '_last_wall_resource', None)
                    if cost and spent in ('gold', 'elixir'):
                        idx = 0 if spent == 'gold' else 1
                        if wallet[idx] is not None:
                            wallet[idx] -= cost
                    break                 # rescan the same view — same row sells more walls
                if res == 'broke':
                    logger.info('Wall upgrade: bought %d wall(s), resources spent — fighting next', bought)
                    break
                # skip / gone: close the leftover wall bar (also closes the
                # drawer — the reopen branch at loop top puts it back)
                self._deselect_wall_ui()
                if res == 'gone':
                    stall += 1
                break                 # bar/screen state churned — rescan the view
            if res == 'broke':
                break
            if bought >= self._WALL_DRAWER_BUY_CAP:
                break
            if rescan_view:
                rescan_view = False
                continue              # same scroll position — buy the row again
            # small scroll so no row escapes — stall only when the WHOLE list
            # stops changing (true edge of the drawer); at an edge we flip
            # direction and keep sweeping so the target can't be skipped
            # signature by row POSITION — text varies with OCR noise and would
            # reset the stall counter even when the drawer hasn't moved
            sig = tuple(int(r[0] // 8) for r in all_rows)
            if sig == last_rows:
                stall += 1
                if stall >= 4:
                    if direction == 1:
                        direction = -1
                        stall = 0
                        logger.info('Wall upgrade: drawer bottom reached — sweeping back up')
                    else:
                        logger.info('Wall upgrade: swept the drawer top-to-bottom, target Wall not found — done (%d bought)', bought)
                        break
            else:
                stall = 0
            last_rows = sig
            # Timeout check: if we've been scanning for 2 minutes without finding a wall, close and reopen
            if time.time() - wall_scan_start > WALL_SCAN_TIMEOUT:
                logger.info('Wall upgrade: 2-minute timeout without finding target Wall — closing drawer and reopening')
                # Close the drawer
                (xx, xy) = self.vision.find_template(frame, 'exit.png',
                                                     region = (int(w * 0.9), 0, int(w * 0.1), int(h * 0.12)))
                if xx:
                    self.input.click(xx, xy, pause = 0.3)
                self._deselect_wall_ui()
                # Reopen the drawer
                (bx3, by3) = self.vision.find_template(frame, 'buildtile.png', threshold = 0.75, region = VisionService.bottom_half_region(frame))
                if bx3:
                    self.input.click(bx3, by3, pause = 0.6)
                    for _try in range(8):
                        frame2 = self.window.screenshot()
                        if frame2 is not None and self._wall_drawer_open(frame2):
                            self._update_config_size(frame2)
                            break
                        if self.stop_event.wait(0.4):
                            return None
                # Re-read HUD to get fresh wallet values after drawer reopen
                wallet = self._read_wallet_stable(frame)
                logger.info('Wall upgrade: re-read wallet after drawer reopen: gold=%s elixir=%s',
                            wallet[0] if wallet else None, wallet[1] if wallet else None)
                if wallet is None:
                    logger.info('Wall upgrade: wallet unreadable after drawer reopen — aborting instead of spending blind')
                    break
                # Check if we can still afford walls with fresh values
                if target and not wallet_can_afford(wallet[0], wallet[1], target):
                    logger.info('Wall upgrade: after re-read, both resources below %s — aborting to fighting', target)
                    break
                # Reset scan state (but NOT the overall 3-minute pass timeout)
                wall_scan_start = time.time()
                last_rows = None
                stall = 0
                direction = 1
                tried_rows.clear()
                continue
            self.input.scroll(*scroll_pt, 2, upward = direction < 0)
            if self.stop_event.wait(0.6):
                return None
        # close the drawer — tap its X if visible, else a void tap dismisses it
        frame = self.window.screenshot()
        if frame is not None:
            self._update_config_size(frame)
            (xx, xy) = self.vision.find_template(frame, 'exit.png',
                                                 region = (int(frame.shape[1] * 0.9), 0, int(frame.shape[1] * 0.1), int(frame.shape[0] * 0.12)))
            if xx:
                self.input.click(xx, xy, pause = 0.3)
        self._deselect_wall_ui()
        return None


    def _upgrade_walls_legacy(self):
        '''Open builder menu, scroll to Wall, add walls → remove if both red → Okay.'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        top_roi = VisionService.top_half_region(frame)
        home_roi = VisionService.bottom_half_region(frame)
        (hax, hay) = self._find_home_battle(frame)
        if not hax:
            logger.info('Wall upgrade: not on the home screen (Attack button missing) — skipping this pass')
            return None
        (bx, by) = self._find_home_village_builder(frame, top_roi)
        if not bx:
            logger.info('Wall upgrade: builder portrait not found — skipping this pass')
            return None
        self.input.click(bx, by, pause = 0.5)
        if self.stop_event.wait(0.3):
            return None
        # Blind-hunt guard: a missing Tesseract makes every frame wordless, which
        # reads as "menu closed" and churns open/close forever — bail up front.
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
        except Exception as e:
            logger.error('Wall upgrade: Tesseract unavailable (%s) — cannot OCR the menu; skipping wall pass', e)
            return None
        # Confirm the builder popup actually opened before sending ANY wheel/drag:
        # on the bare village the same inputs zoom and pan the base instead of
        # scrolling the list (live repro: the click missed, the menu never opened,
        # and the hunt zoomed the village in/out for minutes).
        menu_open = False
        for _ in range(6):
            self._check_stop()
            frame = self.window.screenshot()
            if frame is not None:
                self._update_config_size(frame)
                (ex, _ey) = self.vision.find_template(frame, 'exit.png')
                if ex:
                    menu_open = True
                    break
            if self.stop_event.wait(0.4):
                return None
        if not menu_open:
            logger.info('Wall upgrade: builder popup did not open — skipping this pass (no scrolls sent)')
            return None
        # TH15+ overflows the builder popup, so the Wall row can sit anywhere below
        # the fold — not just at the end. The popup reopens at its last scroll
        # position, so nudge toward the top first (short burst only: the sweep below
        # covers the whole list wherever it starts).
        for _ in range(_WALL_MENU_PIN_TOP_CLICKS):
            self.input.scroll(*self._wall_menu_scroll_point(), _WALL_MENU_WHEEL_CLICKS, upward = True)
            if self.stop_event.wait(0.15):
                return None
        # Wheel messages are ignored by the in-game list on some builds — follow up
        # with touch-drags (finger down = list toward top) so the pin is guaranteed.
        for _ in range(2):
            self._check_stop()
            self._wall_menu_drag_retry_nudge()
            if self.stop_event.wait(0.3):
                return None
        (umx, umy) = (None, None)
        wordless = 0      # consecutive OCR frames with zero menu words → popup closed
        reopen_fails = 0
        click_attempts = 0
        hunt_deadline = time.monotonic() + _WALL_HUNT_MAX_SECONDS
        # Hunt until the Wall row is found AND Upgrade More opens. The sweep goes
        # DOWN first; the moment the word signature stops changing while scrolls
        # land, the list is pinned at the bottom and the sweep reverses UP — the
        # Wall row is searched at every position in both directions, so a full
        # sweep covers the whole list no matter where Wall sits.
        while not umx:
            wall_pt = None
            sweeps = 0
            while wall_pt is None:
                self._check_stop()
                candidate = None
                direction = 'down'
                bottom_hits = 0
                scrolls = 0
                stalls = 0
                moved = False
                last_sig = None
                edge_stable = 0
                menu_closed = False
                for _ in range(_WALL_MENU_POLL_CAP):
                    self._check_stop()
                    if time.monotonic() > hunt_deadline:
                        break
                    seen_words = []
                    found = self._find_wall_row_once(words_out = seen_words)
                    if not seen_words:
                        wordless += 1
                        if wordless >= 4:
                            # Zero menu words across four polls — either the popup is
                            # gone (wheel/drag now zooms+pans the village) or OCR is
                            # blind. The popup's own X (exit.png) on the same frame
                            # tells which; while the X is up, keep scrolling.
                            fr = getattr(self, '_last_ocr_frame', None)
                            (ex_, ey_) = self.vision.find_template(fr, 'exit.png') if fr is not None else (None, None)
                            if not ex_:
                                menu_closed = True
                                break
                        else:
                            # Mid-glide blur reads no words — re-poll WITHOUT
                            # scrolling (wheel on a closed menu zooms the village).
                            if self.stop_event.wait(0.25):
                                return None
                            continue
                    else:
                        wordless = 0
                    if found:
                        if candidate and abs(found[1] - candidate[1]) <= self.config.scale_scalar(_WALL_ROW_STABLE_TOL):
                            wall_pt = found
                            if scrolls:
                                logger.info('Wall upgrade: Wall row found after %d scroll nudge(s) (%s sweep)', scrolls, direction)
                            break
                        # One agreeing frame is required before clicking — the list keeps
                        # easing after a nudge, and a click on stale coordinates lands on
                        # whatever row slid underneath (live repro: the Blacksmith's
                        # Forge). A hit that never repeats at the same y is a moving row
                        # or a false positive — do not let it freeze the scroll forever.
                        candidate = found
                        stalls += 1
                        if stalls < 4:
                            if self.stop_event.wait(0.25):
                                return None
                            continue
                        candidate = None
                        stalls = 0
                    else:
                        candidate = None
                        stalls = 0
                    # Pinned-at-an-end detection: the word signature stops changing
                    # while scroll commands keep landing → the list is at an end.
                    # Signature = sorted row-label words only; digit-bearing tokens
                    # (costs, "5h 18m" timers) change every frame even when the list
                    # is motionless, so they never count toward stability. Hitting an
                    # end flips the sweep immediately instead of grinding dead
                    # scrolls at the bottom (Wall can sit anywhere in the list).
                    sig = tuple(sorted(b.text.lower() for b in seen_words
                                       if not any(ch.isdigit() for ch in b.text)))
                    if sig:
                        if last_sig is not None and sig != last_sig:
                            moved = True
                        if sig == last_sig:
                            edge_stable += 1
                        else:
                            edge_stable = 0
                        last_sig = sig
                    edge_polls = _WALL_MENU_EDGE_POLLS if moved else _WALL_MENU_EDGE_POLLS * 2
                    hit_edge = (sig and edge_stable >= edge_polls) or scrolls >= _WALL_MENU_SCROLL_STEPS
                    scrolls += 1
                    if hit_edge:
                        if direction == 'down':
                            bottom_hits += 1
                            if bottom_hits >= 2:
                                # Down→up→down still produced no "wall" match. Wall is
                                # OFTEN the last row, so as a last resort click the
                                # lowest visible row label (or the last-row position
                                # when OCR is blind) — but only after BOTH directions
                                # were covered, never as the first guess.
                                if seen_words:
                                    lowest = max(seen_words, key = lambda b: b.top + b.height)
                                    wall_pt = lowest.center
                                else:
                                    fr = getattr(self, '_last_ocr_frame', None)
                                    (bh, bw) = fr.shape[:2] if fr is not None else (self.config.height, self.config.width)
                                    wall_pt = (bw // 2, int(bh * 0.84))
                                logger.info('Wall upgrade: full list swept with no "wall" match — last-resort click on the last row %s', wall_pt)
                                break
                            direction = 'up'
                            scrolls = 0
                            edge_stable = 0
                            last_sig = None
                            moved = False
                            logger.info('Wall upgrade: bottom of the list reached — sweeping back up')
                            continue
                        # Back at the top: the down+up sweep covered the whole list.
                        logger.info('Wall upgrade: top reached on the up-sweep — full list covered, no Wall match')
                        break
                    # Touch-drag advances the list several rows per swipe — the wheel
                    # alone never reaches the ends of long TH15+ lists on builds
                    # where the popup ignores WM_MOUSEWHEEL.
                    if direction == 'down':
                        self.input.scroll(*self._wall_menu_scroll_point(), _WALL_MENU_WHEEL_CLICKS)
                        self._wall_menu_drag_to_bottom()
                    else:
                        self.input.scroll(*self._wall_menu_scroll_point(), _WALL_MENU_WHEEL_CLICKS, upward = True)
                        self._wall_menu_drag_retry_nudge()
                    if self.stop_event.wait(0.4):
                        return None
                if wall_pt:
                    break
                if menu_closed:
                    wordless = 0
                    if self._reopen_builder_menu():
                        reopen_fails = 0
                    else:
                        reopen_fails += 1
                        if reopen_fails >= 5:
                            logger.info('Wall upgrade: builder menu keeps closing — giving up this pass')
                            return None
                        if self.stop_event.wait(1.0):
                            return None
                    continue
                sweeps += 1
                if sweeps >= _WALL_MENU_MAX_SWEEPS or time.monotonic() > hunt_deadline:
                    logger.info('Wall upgrade: Wall row not found after %d sweep(s) — giving up this pass so farming can resume', sweeps)
                    return None
                logger.info('Wall upgrade: Wall row not found on sweep %d — re-pinning to the top and retrying', sweeps)
                for _ in range(_WALL_MENU_PIN_TOP_CLICKS):
                    self._check_stop()
                    self.input.scroll(*self._wall_menu_scroll_point(), _WALL_MENU_WHEEL_CLICKS, upward = True)
                    if self.stop_event.wait(0.15):
                        return None
                for _ in range(2):
                    self._check_stop()
                    self._wall_menu_drag_retry_nudge()
                    if self.stop_event.wait(0.3):
                        return None
            click_attempts += 1
            self.input.click(pause = 0.6, *wall_pt)
            # Clicking the Wall row pans the camera to a wall before the selection bar
            # renders (often >1s) — poll for Upgrade More instead of trusting one early
            # frame (live rate before polling: ~1 success in 8 passes).
            frame = None
            for _ in range(8):
                self._check_stop()
                frame = self.window.screenshot()
                if frame is None:
                    return None
                self._update_config_size(frame)
                bot_roi = VisionService.bottom_half_region(frame)
                (umx, umy) = self.vision.find_template(frame, 'upgrademore.png', region = bot_roi)
                if umx:
                    break
                if self.stop_event.wait(0.5):
                    return None
            if umx:
                break
            # The Wall click missed (wrong row / a building dialog opened instead) —
            # recover and hunt again; if the click closed the menu, the wordless
            # counter detects it on the next sweep and the popup is reopened.
            logger.info('Wall upgrade: upgrademore.png not visible after Wall row click (attempt %d) — re-hunting', click_attempts)
            if frame is not None:
                try:
                    import time as _time
                    import cv2 as _cv2
                    from app.utils.common import get_user_app_data_dir
                    dbg = get_user_app_data_dir() / 'debug'
                    dbg.mkdir(parents = True, exist_ok = True)
                    path = dbg / f'''wallrow_{int(_time.time())}.jpg'''
                    _cv2.imwrite(str(path), frame, [_cv2.IMWRITE_JPEG_QUALITY, 88])
                    logger.info('Wall upgrade: post-click frame saved to %s', path)
                except Exception:
                    logger.debug('Wall upgrade: wallrow debug dump failed', exc_info = True)
                self._dismiss_okay_or_exit_on_frame(frame)
            if click_attempts >= 3:
                logger.info('Wall upgrade: Wall row click never opened the upgrade popup — skipping this pass')
                return None
            if self.stop_event.wait(0.5):
                return None
        self.input.click(umx, umy, pause = 0.4)
        # Add walls to the batch while at least one resource can still pay the total.
        added = 0
        for _ in range(_WALL_BATCH_MAX_ADDS):
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                return None
            self._update_config_size(frame)
            pair = VisionService.upgrade_cost_redness_by_resource_icons(frame)
            if not pair.gold.cost_roi_xywh and not pair.elixir.cost_roi_xywh:
                # The cost buttons are the only reliable proof the multi-upgrade popup is
                # actually open — addwall/removewall false-positive on home-screen greens
                # (incl. the Attack button checkmark), so never click blind.
                logger.info('Wall upgrade: cost buttons not visible — popup not open, stopping batch')
                break
            if pair.gold.redness >= 0.2 and pair.elixir.redness >= 0.2:
                break
            # Mid-bottom only: the real Add Wall button sits in the popup's center cluster.
            # A plain bottom-half search grabs the home Attack! button's green checkmark
            # (bottom-left, still visible beside the popup) once +1 greys out.
            (fh, fw) = frame.shape[:2]
            mid_roi = (fw // 4, fh // 2, fw // 2, fh - fh // 2)
            (awx, awy) = VisionService.find_active_addwall(frame, region = mid_roi)
            if not awx:
                break
            self.input.click(awx, awy, pause = 0.3)
            added += 1
        if added == 0:
            self._deselect_wall_ui()
            return None
        self._check_stop()
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        pair = VisionService.upgrade_cost_redness_by_resource_icons(frame)
        (fh, fw) = frame.shape[:2]
        mid_roi = (fw // 4, fh // 2, fw // 2, fh - fh // 2)
        removed = 0
        if added and pair.gold.redness >= 0.2 and pair.elixir.redness >= 0.2:
            # Last add pushed the total over both resources — take one back before confirming.
            (rwx, rwy) = VisionService.find_active_removewall(frame, region = mid_roi)
            if rwx:
                self.input.click(rwx, rwy, pause = 0.4)
                removed += 1
        elif added > 1 and pair.elixir.redness >= 0.2 and pair.gold.redness < 0.2 and pair.gold.cost_roi_xywh:
            # Gold will pay (elixir can't) — drop one wall so a maxed batch never drains gold
            # to 0. Find a Match costs ~1300 gold; a zeroed gold storage blocks all attacking.
            (rwx, rwy) = VisionService.find_active_removewall(frame, region = mid_roi)
            if rwx:
                logger.info('Wall upgrade: gold is the payer — removing one wall to keep the attack entry fee')
                self.input.click(rwx, rwy, pause = 0.4)
                removed += 1
        logger.info('Wall upgrade: %d wall(s) added to batch', added)
        if self._upgrade_walls_pick_resource_and_okay():
            self._session_walls += max(0, added - removed)


    def _dismiss_okay_or_exit_on_frame(self, frame):
        '''If ``okay.png``, ``exit.png``, or a known dialog-specific control is visible,
        click it. Returns True if dismissed. The Daily Reward popup (blocked the bot a
        whole night) must be CLAIMED before its X works ("Claim reward first!"), so the
        green Claim button outranks its grey X; both have their own art (exit.png does
        not match).'''
        names = ['okay.png', 'exit.png']
        for extra in ('claim_btn.png', 'dailyreward_x.png', 'needgold_x.png'):
            if get_template_path(extra).exists():
                names.append(extra)
        for name in names:
            (x, y) = self.vision.find_template(frame, name)
            if not x:
                continue
            self.input.click(x, y, pause = 0.15)
            return True
        return False


    def _wait_for_attack_with_nudge(self, timeout = 10, error = True):
        '''Dismiss popups and wait, then return the fixed Battle tile position.'''
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None)
                continue
            self._update_config_size(frame)
            if self._dismiss_okay_or_exit_on_frame(frame):
                if self.stop_event.wait(0.25):
                    return (None, None)
                continue
            (sx, sy) = self.vision.find_template(frame, 'surrender.png')
            if sx:
                # We are inside a live battle — nudge clicks would deploy troops. Bail out and
                # let _home_screen_recovery surrender/return-home.
                logger.warning('Attack wait: live battle detected (surrender visible) — leaving it to recovery')
                return (None, None)
            # Battle tile position never changes — return it directly
            try:
                return self.config.get_point('battle')
            except KeyError:
                (h, w) = frame.shape[:2]
                return (int(w * 0.06), int(h * 0.92))
        if error:
            logger.warning('Timeout waiting for attack.png')
        return (None, None)


    def _run_loop(self, method_id, duration_seconds, star_bonus = False, ranked_fill = False, upgrade_walls = False):
        start_time = time.time()
        if self.stop_event.wait(1):
            return None
        frame = self.window.screenshot()
        self._update_config_size(frame)
        empty_pt = self.config.get_point('empty')
        self.input.click(pause = 0.2, *empty_pt)
        self.input.scroll(*self._scroll_point(), 20)
        delay = random.uniform(0.1, 0.3)
        if self.stop_event.wait(delay):
            return None
        if star_bonus and self._is_star_bonus_claimed():
            logger.info('Star bonus mode: no star bonus template matched on home — nothing to collect. Finishing without attacks.')
            return None
        # duration_seconds == 0 → unlimited ("run until maxed"): only the user's Stop
        # ends the session; full storages park the loop in _maybe_idle instead.
        deadline = start_time + duration_seconds if duration_seconds else None
        self._maybe_upgrade_walls(upgrade_walls)
        self._maybe_auto_upgrade()
        self._maybe_idle(deadline)
        cb = getattr(self, '_status_callback', None)
        troop_failures = 0
        while deadline is None or time.time() < deadline:
            self._check_stop()
            outcome = self._find_match_and_attack(method_id, ranked_fill)
            self._return_home()
            self._home_screen_recovery()
            if outcome == 'ranked_limit':
                return None
            if outcome == 'troop':
                troop_failures += 1
                if troop_failures >= _TROOP_FAILURE_LIMIT:
                    if deadline is None:
                        # Run-until-maxed must never stop on its own: long back-off
                        # instead (a stuck popup / event screen usually clears, and
                        # recovery runs again on the next attempt).
                        msg = f'''Troops not found {troop_failures} times in a row — backing off {_IDLE_RECHECK_SECONDS // 60}m, then retrying (run until maxed).'''
                        logger.warning(msg)
                        if cb:
                            cb(msg)
                        troop_failures = 0
                        if self.stop_event.wait(_IDLE_RECHECK_SECONDS):
                            return None
                        self._home_screen_recovery()
                        continue
                    msg = f'''Troops not found {troop_failures} times in a row — stopping. Check the army / saved recipe.'''
                    logger.warning(msg)
                    if cb:
                        cb(msg)
                    return None
                msg = f'''Troops not found ({troop_failures}/{_TROOP_FAILURE_LIMIT}) — retrying in {_TROOP_RETRY_WAIT_SECONDS}s.'''
                logger.warning(msg)
                if cb:
                    cb(msg)
                # Tap any collect bubbles while we are home — if the failure was really the
                # need-more-gold dialog (entry fee unaffordable), mine gold un-wedges it.
                self._multi_run_collect_home_village_resources()
                if self.stop_event.wait(_TROOP_RETRY_WAIT_SECONDS):
                    return None
            else:
                troop_failures = 0
                self._session_battles += 1
            self._maybe_upgrade_walls(upgrade_walls)
            self._maybe_auto_upgrade()
            self._maybe_idle(deadline)
            self.input.scroll(*self._scroll_point(), 5)
            if self.stop_event.wait(random.uniform(0.15, 0.25)):
                return None
            if star_bonus and self._is_star_bonus_claimed():
                logger.info('Star bonus claimed (star icons no longer visible). Stopping.')
                return None
        return None


    def _run_builder_base_loop(self, duration_seconds, star_bonus = False):
        '''Builder Base farming: Attack → Find Now → Baby Dragon deploy → end battle or surrender → Return Home.'''
        start_time = time.time()
        cb = getattr(self, '_status_callback', None)
        if self.stop_event.wait(1):
            return None
        frame = self.window.screenshot()
        if not frame is None:
            self._update_config_size(frame)
        empty_pt = self.config.get_point('empty')
        self.input.click(pause = 0.2, *empty_pt)
        self.input.scroll(*self._scroll_point(), 20)
        if self.stop_event.wait(random.uniform(0.1, 0.3)):
            return None
        if star_bonus and self._is_bb_star_bonus_finished():
            msg = 'Builder Base star bonus: bstar.png not visible — nothing to collect. Finishing without attacks.'
            logger.info(msg)
            if cb:
                cb(msg)
            return None
        while time.time() - start_time < duration_seconds:
            self._check_stop()
            self.input.scroll(*self._scroll_point(), 20)
            if self.stop_event.wait(random.uniform(0.1, 0.25)):
                return None
            (ax, ay) = self._wait_for_image('attack.png', timeout = 10)
            if not ax:
                logger.warning('Builder Base: attack.png not found')
                continue
            self.input.click(ax, ay, pause = 0.15)
            (fx, fy) = self._wait_for_image('findnow.png', timeout = 10)
            if not fx:
                logger.warning('Builder Base: findnow.png not found')
                continue
            self.input.click(fx, fy, pause = 0.15)
            (bx, by) = self._wait_for_image('babydragon.png', timeout = 30, error = False)
            if not bx:
                msg = 'Builder Base: babydragon.png not found after Find Now'
                logger.warning(msg)
                if cb:
                    cb(msg)
                continue
            frame = self.window.screenshot()
            if frame is None:
                continue
            self._update_config_size(frame)
            (h, w) = frame.shape[:2]
            cy = h // 2
            cx = w // 2
            self.input.move(cx, cy)
            if self.stop_event.wait(0.05):
                return None
            self.input.scroll(cx, cy, 4)
            if self.stop_event.wait(0.15):
                return None
            frame = self.window.screenshot()
            if frame is None:
                continue
            self._update_config_size(frame)
            if not self._deploy_bb_baby_dragons(frame):
                logger.warning('Builder Base: babydragon.png lost after zoom nudge / deploy failed')
                continue
            if self._loot_prioritise == 'elixir':
                self._bb_surrender_and_return_home()
            elif self._loot_prioritise == 'gold':
                self._bb_gold_prioritise_end_battle_and_return_home()
            else:
                self._bb_end_battle_and_return_home()
            self._bb_collect_elixir_cart_after_attack()
            if star_bonus and self._is_bb_star_bonus_finished():
                logger.info('Builder Base star bonus finished (bstar.png no longer visible). Stopping.')
                return None
            if self.stop_event.wait(random.uniform(0.35, 0.6)):
                return None
        return None


    def _bb_pan_down_left_from_center(self):
        '''Pan BB view down-left from screen center (~500px) to reveal the boat / elixir cart.'''
        self._check_stop()
        frame = self.window.screenshot()
        if frame is None or frame.size == 0:
            return None
        self._update_config_size(frame)
        (h, w) = frame.shape[:2]
        cx = w // 2 + random.randint(-25, 25)
        cy = h // 2 + random.randint(-25, 25)
        cx = max(8, min(w - 8, cx))
        cy = max(8, min(h - 8, cy))
        self.input.move(cx, cy, 0)
        self.input.mouse_up(cx, cy)
        if self.stop_event.wait(0.06):
            self._check_stop()
        step = 500
        x2 = max(8, min(w - 8, cx - step))
        y2 = max(8, min(h - 8, cy + step))
        self.input.mouse_down(cx, cy)
        self.input.human_move(cx, cy, x2, y2, duration = random.uniform(0.35, 0.55))
        self.input.mouse_up(x2, y2)
        if self.stop_event.wait(0.45):
            self._check_stop()
            return None


    def _find_bb_full_elixir_cart(self, attempts = 3):
        '''Up to ``attempts`` screenshots; try fullecart templates in order (top-right quadrant).'''
        empty_pt = self.config.get_point('empty')
        for _ in range(attempts):
            self._check_stop()
            frame = self.window.screenshot()
            if not frame is None:  # [recovered: decompiler turned this `if` into a `while` and made the return unconditional]
                self._update_config_size(frame)
                roi = VisionService.top_right_quadrant_region(frame)
                for template in _BB_FULL_ELIXIR_CART_TEMPLATES:
                    (x, y) = self.vision.find_template(frame, template, threshold = 0.8, region = roi)
                    if x:
                        return (x, y)
            self.input.click(pause = 0.15, *empty_pt)
        return (None, None)


    def _bb_collect_elixir_cart_after_attack(self):
        '''After a BB raid: dismiss popups, pan to cart, collect full elixir cart if visible.'''
        if self.stop_event.wait(0.35):
            return None
        self.input.click(pause = 0.15, *self.config.get_point('empty'))
        if self.stop_event.wait(0.15):
            return None
        self._bb_pan_down_left_from_center()
        (cx, cy) = self._find_bb_full_elixir_cart(attempts = 3)
        if cx:
            self.input.click(cx, cy, pause = 0.2)
            (coll_x, coll_y) = self._wait_for_image(_BB_COLLECT_TEMPLATE, timeout = 8, error = False)
            if coll_x:
                self.input.click(coll_x, coll_y, pause = 0.2)
            else:
                logger.warning('Builder Base: collect.png not found after elixir cart')
        else:
            logger.debug('Builder Base: fullecart not visible — skipping cart collect')
        self.input.click(pause = 0.15, *self.config.get_point('empty'))


    def _deploy_bb_baby_dragons(self, frame):
        '''Find all Baby Dragon icons, deploy on diamond edges, wait, then re-click saved icons.'''
        strategy = AttackStrategy(self.input, self.vision, self.config, self.stop_event)
        roi = VisionService.bottom_half_region(frame)
        centers = VisionService.find_all_template_centers(frame, 'babydragon.png', region = roi, max_matches = 12, suppress_pad_frac = _BB_TEMPLATE_SUPPRESS_PAD)
        if not centers:
            return False
        deploy_count = len(centers)
        self.input.click(centers[0][0], centers[0][1], pause = 0.3, rand = False)
        if self.stop_event.wait(0.2):
            return True
        for px, py in strategy._even_diamond_top_perimeter_points(frame, deploy_count, reserve_top_corner_slot = True):
            self._check_stop()
            self.input.click(px, py, pause = _EDRAG_DELAY, rand = False)
        self._deploy_bb_battle_or_flying_machine(strategy)
        if self._loot_prioritise != 'elixir':
            if self.stop_event.wait(_BB_BABY_DRAGON_RECLICK_WAIT):
                return True
            for x, y in centers:
                self._check_stop()
                self.input.click(x, y, pause = 0.15, rand = False)
        return True


    def _deploy_bb_battle_or_flying_machine(self, strategy):
        '''One bar lookup: Battle Machine, else Flying Machine; deploy on a random diamond edge.'''
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        roi = VisionService.bottom_half_region(frame)
        (tx, ty) = self.vision.find_template(frame, _BB_BATTLE_MACHINE_TEMPLATE, region = roi)
        if not tx:
            (tx, ty) = self.vision.find_template(frame, _BB_FLYING_MACHINE_TEMPLATE, region = roi)
        if not tx:
            logger.debug('Builder Base: %s / %s not found on troop bar', _BB_BATTLE_MACHINE_TEMPLATE, _BB_FLYING_MACHINE_TEMPLATE)
            return None
        (px, py) = strategy._random_diamond_perimeter_point(frame)
        self.input.click(tx, ty, pause = 0.3, rand = False)
        if self.stop_event.wait(0.2):
            return None
        self.input.click(px, py, pause = _EDRAG_DELAY, rand = False)


    def _bb_end_battle_and_return_home(self):
        '''Wait for natural battle end, dismiss Okay, then tap BB Return Home.'''
        (ex, ey) = self._wait_for_image('endbattle.png', timeout = 90, error = False)
        if ex:
            self.input.click(ex, ey, pause = 0.15)
        else:
            logger.warning('Builder Base: endbattle.png not found')
            return None
        self._bb_dismiss_okay_and_return_home()


    def _bb_gold_prioritise_end_battle_and_return_home(self):
        '''Gold prioritise: wait for 2+ battle stars, then End Battle → Okay → Return Home.'''
        start = time.time()
        timeout = 90
        end_battle_clicked = False
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return None
                continue
            self._update_config_size(frame)
            bot_roi = VisionService.bottom_half_region(frame)
            stars = VisionService.find_all_template_centers(frame, _BB_BATTLE_STAR_TEMPLATE, threshold = 0.8, region = bot_roi, max_matches = 3, suppress_pad_frac = 0.35)
            if len(stars) >= _BB_GOLD_PRIORITISE_MIN_STARS:
                bot_roi = VisionService.bottom_half_region(frame)
                (ex, ey) = self.vision.find_template(frame, 'endbattle.png', region = bot_roi)
                if ex:
                    logger.info('Builder Base (gold): %d bbstar.png — clicking endbattle', len(stars))
                    self.input.click(ex, ey, pause = 0.15)
                    end_battle_clicked = True
                    break  # [recovered: decompiler dropped this break and misnested the timeout warning inside the loop]
            if self.stop_event.wait(0.5):
                return None
        if not end_battle_clicked:
            logger.warning('Builder Base (gold): timed out waiting for %d+ %s', _BB_GOLD_PRIORITISE_MIN_STARS, _BB_BATTLE_STAR_TEMPLATE)
            return None
        self._bb_dismiss_okay_and_return_home()


    def _bb_return_home_template_for_screen(self, width, height):
        '''Return (template name, scale_template) for Builder Base Return Home.'''
        (tw, th) = _BB_1080P_CAPTURE_SIZE
        tol = _BB_1080P_SIZE_TOLERANCE
        if abs(width - tw) <= tol and abs(height - th) <= tol:
            return (_BB_RETURN_HOME_TEMPLATE_1080P, False)
        return (_BB_RETURN_HOME_TEMPLATE, True)


    def _wait_for_bb_return_home(self, timeout = 15):
        '''Wait for BB Return Home; picks 1080p-native template when capture is ~1920x1080.'''
        start = time.time()
        template_name = _BB_RETURN_HOME_TEMPLATE
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                continue
            self._update_config_size(frame)
            (h, w) = frame.shape[:2]
            (template_name, scale_template) = self._bb_return_home_template_for_screen(w, h)
            search_region = self._search_region_for_template(frame, template_name, None, None, 200)
            (x, y) = self.vision.find_template(frame, template_name, threshold = 0.8, region = search_region, scale_template = scale_template)
            if x:
                return (x, y, template_name)
            if self.stop_event.wait(0.5):
                return (None, None, template_name)
        return (None, None, template_name)


    def _bb_dismiss_okay_and_return_home(self, *, retry_battle_template = 'endbattle.png', max_retries = _BB_RETURN_HOME_END_BATTLE_RETRIES):
        '''Dismiss Okay, tap Return Home; retry battle-end + Okay if Return Home stays hidden.'''
        return_home_template = _BB_RETURN_HOME_TEMPLATE
        for attempt in range(max_retries + 1):
            self._check_stop()
            if attempt > 0:
                (bx, by) = self._wait_for_image(retry_battle_template, timeout = 3, error = False)
                if bx:
                    self.input.click(bx, by, pause = 0.15)
                else:
                    logger.debug('Builder Base: %s retry %d/%d — control not visible', retry_battle_template, attempt, max_retries)
            okay_timeout = 10 if attempt == 0 else 5
            (ox, oy) = self._wait_for_image('okay.png', timeout = okay_timeout, error = False)
            if ox:
                self.input.click(ox, oy, pause = 0.15)
            (rx, ry, return_home_template) = self._wait_for_bb_return_home(timeout = 15)
            if rx:
                self.input.click(rx, ry, pause = 0.2)
                if attempt > 0:
                    logger.info('Builder Base: return home after %d %s retry(ies)', attempt, retry_battle_template)
                return None
            if not attempt < max_retries:
                continue
            logger.info('Builder Base: %s not found — retrying %s + okay (%d/%d)', return_home_template, retry_battle_template, attempt + 1, max_retries)
        logger.warning('Builder Base: %s not found after %d %s retries', return_home_template, max_retries, retry_battle_template)


    def _bb_surrender_and_return_home(self):
        '''Elixir prioritise: surrender right after deploy, then Okay + Return Home.'''
        (sx, sy) = self._wait_for_image('surrender.png', timeout = 10, error = False)
        if sx:
            self.input.click(sx, sy, pause = 0.15)
        else:
            logger.warning('Builder Base (elixir): surrender.png not found')
            return None
        self._bb_dismiss_okay_and_return_home(retry_battle_template = 'surrender.png')


    def _battle_panel_open(self, frame):
        '''True when the left-docked battle panel is up (tab strip visible).'''
        (h, w) = frame.shape[:2]
        words = self.vision.find_words_ocr(frame, region = (0, 0, int(w * 0.2), int(h * 0.12)),
                                           white_text = True, roi_upscale = 2,
                                           tesseract_config = '--psm 11')
        t = ' '.join((wd.text or '').lower() for wd in words)
        return 'multiplayer' in t or 'practice' in t or 'single' in t


    def _navigate_to_base(self, method_id, ranked_fill = False):
        '''Home → Attack → Find a Match → enemy base screen.
        Returns None when a base is up, ``'ranked_limit'`` to stop the run, or
        ``'nav_fail'`` when navigation broke down (caller decides the cycle outcome).'''
        battle_template = 'rankedbattle.png' if ranked_fill else 'farmbattle.png'
        (fx, fy) = self._find_template_once(battle_template)
        if fx:
            # A previous cycle left the battle-selection screen open (stolen tap / derail) —
            # use it directly instead of hunting for the home Attack button it covers.
            logger.info('Attack: battle-selection screen already open — continuing from Find a Match')
        else:
            (ax, ay) = self._wait_for_attack_with_nudge()
            if not ax:
                # The battle panel may be open on the Practice/Single Player tab
                # (it covers the home Attack tile) — normalize to Multiplayer,
                # but only if a battle panel is really up (else this taps the profile icon).
                frame = self.window.screenshot()
                if frame is not None and self._battle_panel_open(frame):
                    self.input.click(pause = 0.5, *self.config.get_point('multitab'))
                    (fx, fy) = self._wait_for_image(battle_template, timeout = 6, error = False)
                if not fx:
                    return 'nav_fail'
            elif ax:
                # Home screen confirmed (Attack visible) → the HUD is readable: record the
                # pre-attack loot baseline / accumulate the previous battle's gains.
                # [recovered: this call existed only in the wall path — with walls off the
                # loot tracker never ran (live repro: 3 battles, session totals stuck at 0)]
                self._loot_snapshot_before_attack()
                self.input.click(ax, ay, pause = 0.1)
                (fx, fy) = self._wait_for_image(battle_template)
            if not fx:
                # The battle panel can reopen on the Practice/Single Player tab —
                # Find a Match only lives on the Multiplayer tab (top-left).
                frame = self.window.screenshot()
                if frame is not None and self._battle_panel_open(frame):
                    self.input.click(pause = 0.5, *self.config.get_point('multitab'))
                    (fx, fy) = self._wait_for_image(battle_template, timeout = 6, error = False)
        if not fx:
            if ranked_fill:
                msg = 'Ranked battle button not found — daily limit may be reached. Stopping.'
                logger.info(msg)
                cb = getattr(self, '_status_callback', None)
                if cb:
                    cb(msg)
                return 'ranked_limit'
            return 'nav_fail'
        self.input.click(fx, fy, pause = 0.1)
        # A single tap here is unreliable: event popups (Card Hunt etc.) or a still-animating
        # screen can eat it. Verify the army screen (attack2) actually appeared; while the
        # Find a Match button is still on screen, the tap was stolen — tap again (the first
        # stolen tap also closes whatever popup ate it).
        (a2x, a2y) = self._wait_for_image('attack2.png', timeout = 5, error = False)
        for _ in range(3):
            if a2x:
                break
            (rfx, rfy) = self._find_template_once(battle_template)
            if not rfx:
                break
            logger.info('%s still on screen — click was eaten (popup?); re-clicking', battle_template)
            self.input.click(rfx, rfy, pause = 0.1)
            (a2x, a2y) = self._wait_for_image('attack2.png', timeout = 5, error = False)
        if not a2x:
            (a2x, a2y) = self._wait_for_image('attack2.png')
        if method_id == 3 and not self._ensure_valkyrie_army_from_recipes():
            # Attack anyway with whatever is trained — a partial Valkyrie army still loots, and
            # bailing out here would leave the Find a Match screen open with nothing to recover it.
            msg = 'Valkyrie army not confirmed (slow screen or missing saved recipe) — attacking with current army'
            logger.warning(msg)
            cb = getattr(self, '_status_callback', None)
            if cb:
                cb(msg)
        if a2x:
            self.input.click(a2x, a2y, pause = 0.1)
            if ranked_fill:
                (rx, ry) = self._wait_for_image('rankedattackconfirm.png', timeout = 10)
                if not rx:
                    logger.warning('rankedattackconfirm.png not found after attack2.png')
                else:
                    self.input.click(rx, ry, pause = 0.1)
        self._wait_for_any_image(('surrender.png', 'endbattle.png'), timeout = 30)
        return None


    def _read_available_loot(self):
        '''OCR the enemy "Available loot" panel with consecutive-read agreement.

        Returns ``(gold, elixir, dark)`` or None when unreadable. The gate spends a
        Find a Match fee every time it skips, so a single noisy OCR frame must neither
        fake a rich base nor needlessly skip a good one.'''
        previous = None
        for attempt in range(4):
            if attempt and self.stop_event.wait(0.3):
                return None
            frame = self.window.screenshot()
            if frame is None:
                continue
            self._update_config_size(frame)
            (fh, fw) = frame.shape[:2]
            roi = (0, int(fh * 0.085), int(fw * 0.17), int(fh * 0.17))
            groups = VisionService.extract_grouped_numbers_in_region(frame, roi, white_text = True)
            triplet = VisionService.parse_available_loot_triplet(groups) if groups else None
            if triplet is None:
                previous = None
                continue
            if triplet == previous:
                return triplet
            previous = triplet
        return None


    def _end_battle_to_home(self):
        '''On the enemy-base screen: End Battle → straight back home (no results
        screen on an un-attacked base). False when it fails.'''
        (ex, ey) = self._wait_for_image('endbattle.png', timeout = 6, error = False)
        if not ex:
            (ex, ey) = self._wait_for_image('surrender.png', timeout = 3, error = False)
        if not ex:
            return False
        self.input.click(ex, ey, pause = 0.4)
        (ox, oy) = self._wait_for_image('okay.png', timeout = 3, error = False)
        if ox:
            self.input.click(ox, oy, pause = 0.4)
        (ax, ay) = self._wait_for_image('attack.png', timeout = 15,
                                        region = None, error = False)
        if not ax:
            fr = self.window.screenshot()
            if fr is not None:
                self._update_config_size(fr)
                (ax, ay) = self._find_home_battle(fr)
        if ax:
            return True
        # did not land home — run the normal post-battle + recovery path
        self._return_home()
        self._home_screen_recovery()
        return True


    def _find_match_and_attack(self, method_id, ranked_fill = False):
        """One attack cycle. Returns ``'ranked_limit'`` (stop now), ``'troop'`` (troops missing — retry later), or None."""
        skips_left = _LOOT_SKIP_MAX if self._min_loot else 0
        while True:
            nav = self._navigate_to_base(method_id, ranked_fill)
            if nav == 'ranked_limit':
                return 'ranked_limit'
            if nav is not None:
                return None
            self._check_stop()
            if not self._min_loot or skips_left <= 0:
                break
            trip = self._read_available_loot()
            if loot_gate_allows(trip, self._min_loot):
                logger.info('Loot gate: %s G + %s E available — attacking', f'{trip[0]:,}', f'{trip[1]:,}')
                break
            skips_left -= 1
            if trip is None:
                logger.info('Loot gate: available loot unreadable — not treating it as enough loot; skipping base (%d left)', skips_left)
                status = 'Skipping base: available loot unreadable'
            else:
                logger.info('Loot gate: %s G + %s E < %s combined — skipping base (%d left)', f'{trip[0]:,}', f'{trip[1]:,}', f'{self._min_loot:,}', skips_left)
                status = f'''Skipping base: {trip[0] + trip[1]:,} loot < {self._min_loot:,}'''
            cb = getattr(self, '_status_callback', None)
            if cb:
                cb(status)
            if not self._end_battle_to_home():
                logger.warning('Loot gate: could not leave the base screen — attacking anyway')
                break
        if skips_left <= 0 and self._min_loot:
            logger.info('Loot gate: skip limit reached — attacking whatever is on screen')
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        (h, w) = frame.shape[:2]
        cy = h // 2
        cx = w // 2
        self.input.move(cx, cy)
        if self.stop_event.wait(0.05):
            return None
        self.input.scroll(cx, cy, 3)
        frame = self.window.screenshot()
        if frame is None:
            return None
        self._update_config_size(frame)
        strategy = self._get_strategy(method_id)
        strategy.event_handler = self._battle_rewards
        result = strategy.execute(frame, self.stop_event)
        self._wait_for_battle_end(is_sneaky = method_id == 1)
        return 'troop' if result is False else None


    def _get_strategy(self, method_id):
        cb = getattr(self, '_status_callback', None)
        eq = getattr(self, '_earthquake_method', EARTHQUAKE_METHOD_CURVE)
        if method_id == 1:
            return TroopSpamStrategy(self.input, self.vision, self.config, self.stop_event, 'sneaky', 15, status_callback = cb, earthquake_method = eq)
        if method_id == 2:
            return TroopSpamStrategy(self.input, self.vision, self.config, self.stop_event, 'superminion', 3.1, status_callback = cb, earthquake_method = eq)
        if method_id == 3:
            return TroopSpamStrategy(self.input, self.vision, self.config, self.stop_event, 'valkyrie', 5.5, status_callback = cb, earthquake_method = eq)
        if method_id == 4:
            return EdragStrategy(self.input, self.vision, self.config, self.stop_event, status_callback = cb, earthquake_method = eq)
        return TroopSpamStrategy(self.input, self.vision, self.config, self.stop_event, 'sneaky', 15, status_callback = cb, earthquake_method = eq)


    def _wait_for_battle_end(self, is_sneaky):
        if is_sneaky:
            if self.stop_event.wait(3):
                return None
            (sx, sy) = self._wait_for_image('surrender.png', timeout = 2, error = False)
            if sx:
                self.input.click(sx, sy, pause = 0.1)
                return None
            (bx, by) = self._wait_for_image('endbattle.png', timeout = 2, error = False)
            if bx:
                self.input.click(bx, by, pause = 0.1)
                return None
            return None
        (bx, by) = self._wait_for_image('endbattle.png', timeout = 60, error = False)
        if bx:
            self.input.click(bx, by, pause = 0.1)
            return None
        (sx, sy) = self._wait_for_image('surrender.png', timeout = 2, error = False)
        if sx:
            self.input.click(sx, sy, pause = 0.1)
            return None


    def _return_home(self):
        '''Dismiss Okay if present, then wait for ``returnhome.png`` (+ ``returnhome2.png`` on 16:10) or ``chestclaim.png`` (mutually exclusive).'''
        (ox, oy) = self._wait_for_image('okay.png', timeout = 10)
        if ox:
            self.input.click(ox, oy, pause = 0.1)
        (kind, hx, hy) = self._wait_for_return_home_or_chest_claim(timeout = 10)
        if kind == 'return' and hx:
            self.input.click(hx, hy, pause = 0.1)
            return ox is not None
        if kind == 'chest' and hx:
            logger.info('Post-battle UI: chestclaim.png (replacing return home); running chest flow')
            self.input.click(hx, hy, pause = 0.2)
            if self.stop_event.wait(0.35):
                return ox is not None
            self._tap_empty_until_chest_continue()
        return ox is not None


    def _wait_for_return_home_or_chest_claim(self, timeout = 10):
        '''
Poll one frame for ``returnhome.png`` (+ ``returnhome2.png`` on 16:10 only) then ``chestclaim.png`` (only one should match).
Returns (``"return"`` | ``"chest"``, x, y) or (None, None, None) on timeout.
'''
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None, None)
                continue
            self._update_config_size(frame)
            if self._battle_rewards.handle(frame):
                continue
            (rx, ry) = (None, None)
            returnhome_tpls = ('returnhome.png', 'returnhome2.png') if self.config.aspect_key == ASPECT_16_10 else ('returnhome.png',)
            for tpl in returnhome_tpls:
                (rx, ry) = self.vision.find_template(frame, tpl)
                if rx:
                    break  # [recovered: decompiler dropped this break, letting the last template overwrite a match]
            if rx:
                return ('return', rx, ry)
            (cx, cy) = self.vision.find_template(frame, 'chestclaim.png')
            if cx:
                return ('chest', cx, cy)
            if self.stop_event.wait(0.5):
                return (None, None, None)
            if time.time() - start < timeout:
                continue
        logger.warning('Timeout waiting for returnhome.png / returnhome2.png (16:10) or chestclaim.png')
        return (None, None, None)


    def _random_point_chest_tap_through(self):
        '''Random point near center-right of the capture for chest tap-through (±85 px from anchor).'''
        (w, h) = (self.config.width, self.config.height)  # [recovered: pycdc reversed STORE_FAST_STORE_FAST pairs]
        if w <= 1 or h <= 1:
            (w, h) = (self.config.ref_width, self.config.ref_height)
        cx = int(w * 0.75)
        cy = h // 2
        j = 85
        return (max(0, min(w - 1, cx + random.randint(-j, j))), max(0, min(h - 1, cy + random.randint(-j, j))))


    def _tap_empty_until_chest_continue(self):
        '''After ``chestclaim`` was clicked: tap center-right (±85px) until ``chestcontinue.png``, then click it (home).'''
        CHEST_TAP_TIMEOUT = 120
        deadline = time.time() + CHEST_TAP_TIMEOUT
        while time.time() < deadline:
            self._check_stop()
            (nx, ny) = self._random_point_chest_tap_through()
            self.input.click_at(nx, ny, rand = False)
            t0 = time.time()
            if self.stop_event.wait(0.15):
                return None
            frame2 = self.window.screenshot()
            if not frame2 is None:
                self._update_config_size(frame2)
                (tx, ty) = self.vision.find_template(frame2, 'chestcontinue.png')
                if tx:
                    logger.info('Chest reward: chestcontinue.png found; clicking (expect home village)')
                    self.input.click(tx, ty, pause = 0.25)
                    return None
            elapsed = time.time() - t0
            to_wait = max(0.05, 0.5 - elapsed)
            if self.stop_event.wait(to_wait):
                return None
        logger.warning(f'''chestcontinue.png not seen within {int(CHEST_TAP_TIMEOUT)}s after chest claim; continuing bot loop''')  # [recovered: decompiler misnested this inside the loop, ending the tap-through after one tap]
        return None


    def _is_star_bonus_claimed(self):
        '''True if neither emptystar nor glowstar matches strongly (bonus claimed / not shown).'''
        frame = self.window.screenshot()
        if frame is None:
            return False
        self._update_config_size(frame)
        for template in ('emptystar.png', 'glowstar.png'):
            (_, _, confidence) = self.vision.find_template_with_confidence(frame, template, threshold = 0)  # [recovered + verified against original bytecode]
            if confidence >= _STAR_BONUS_THRESHOLD:
                return False
        return True


    def _is_bb_star_bonus_finished(self):
        '''True when ``bstar.png`` is not visible in the bottom half (BB star bonus attacks done).'''
        frame = self.window.screenshot()
        if frame is None:
            return False
        self._update_config_size(frame)
        bot_roi = VisionService.bottom_half_region(frame)
        (_, _, confidence) = self.vision.find_template_with_confidence(frame, _BB_STAR_BONUS_TEMPLATE, threshold = 0.0, region = bot_roi)  # [recovered + verified against original bytecode]
        return confidence < _STAR_BONUS_THRESHOLD


    def _home_screen_recovery(self):
        '''Ensures we are back at home screen. Escapes popups, stray screens, live battles, and end screens.'''
        for _ in range(20):
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(1):
                    return None
                continue
            self._update_config_size(frame)
            if self._battle_rewards.handle(frame):
                continue
            if self._dismiss_okay_or_exit_on_frame(frame):
                if self.stop_event.wait(0.3):
                    return None
                continue
            (sx, sy) = self.vision.find_template(frame, 'surrender.png')
            if sx:
                logger.info('Recovery: live battle — surrendering to get home')
                self.input.click(sx, sy, pause = 0.3)
                if self.stop_event.wait(0.5):
                    return None
                continue
            (rx, ry) = self.vision.find_template(frame, 'returnhome.png')
            if rx:
                logger.info('Recovery: clicking Return Home')
                self.input.click(rx, ry, pause = 0.3)
                if self.stop_event.wait(0.5):
                    return None
                continue
            # War map / misc screens use a text "Return Home" button the template misses
            lh, lw = frame.shape[:2]
            left_strip = (0, int(lh * 0.8), int(lw * 0.22), int(lh * 0.2))
            words = self.vision.find_words_ocr(frame, region = left_strip, white_text = True,
                                               roi_upscale = 2, tesseract_config = '--psm 11')
            tgt = next((wd for wd in words if 'return' in (wd.text or '').lower()), None)
            if tgt is not None:
                logger.info('Recovery: OCR Return Home button — clicking')
                self.input.click(tgt.left + tgt.width // 2, tgt.top + tgt.height // 2, pause = 0.3)
                if self.stop_event.wait(0.5):
                    return None
                continue
            if get_template_path('reload.png').exists():
                (lx, ly) = self.vision.find_template(frame, 'reload.png')
                if not lx and get_template_path('reload2.png').exists():
                    (lx, ly) = self.vision.find_template(frame, 'reload2.png')
                if lx:
                    now = time.monotonic()
                    first = getattr(self, '_reload_first_seen', None)
                    if first is None:
                        self._reload_first_seen = now
                        logger.warning('Recovery: connection-lost dialog detected — waiting %ds before reloading (another device may be using the account)', _RELOAD_GRACE_SECONDS)
                    elif now - first >= _RELOAD_GRACE_SECONDS:
                        logger.warning('Recovery: connection-lost dialog persisted — clicking RELOAD')
                        self.input.click(lx, ly, pause = 1.0)
                        self._reload_first_seen = None
                        if self.stop_event.wait(10):
                            return None
                    if self.stop_event.wait(2):
                        return None
                    continue
            top_roi = VisionService.top_half_region(frame)
            (hx, hy) = self._find_home_village_builder(frame, top_roi)
            if hx:
                self._reload_first_seen = None
                return None
            if not self.stop_event.wait(1):
                continue
        return None


    def _switch_account_and_load_home(self, username):
        '''Open Settings → Change user, OCR-click username, wait for home. Raises on failure.'''
        cb = getattr(self, '_status_callback', None)
        msg = f'''Multi-run: switching to {username!r}'''
        logger.info(msg)
        if cb:
            cb(msg)
        (stx, sty) = self._wait_for_image('settings.png')
        if not stx:
            raise RuntimeError('Multi-run: settings button not found')
        self.input.click(stx, sty, pause = 0.25)
        (cux, cuy) = self._wait_for_image('changeuser.png')
        if not cux:
            raise RuntimeError('Multi-run: change user button not found')
        self.input.click(cux, cuy, pause = 1)
        (ucx, ucy) = self._wait_for_player_name(username, timeout = 25, min_confidence = 70, tesseract_config = '--psm 11', match_alnum_only = True, fuzzy_min_ratio = 0.8, white_text = True)
        if not ucx:
            err = f'''Multi-run: could not find username "{username}" on screen (OCR)'''
            logger.error(err)
            if cb:
                cb(err)
            raise RuntimeError(err)
        self.input.click(ucx, ucy, pause = 0.2)
        if self.stop_event.wait(1):
            self._check_stop()
        (ax, ay) = self._wake_home_and_wait_for_attack(timeout = 30)
        if not ax:
            err = f'''Multi-run: Home Village not ready after loading {username!r} (builder.png|gbuilder.png / attack.png timeout after login / leaving Builder Base)'''
            logger.error(err)
            if cb:
                cb(err)
            raise RuntimeError(err)
        self._loot_prev_resources = None


    def _wake_home_and_wait_for_attack(self, timeout = 30):
        '''
After switching accounts: dismiss idle UI, then poll the **top half** for village type
(``mbuilder.png`` = Builder Base; ``builder.png`` or ``gbuilder.png`` = Home Village). If Builder Base,
leave via :meth:`_leave_builder_base_with_nboat`. When Home Village is detected, return
``attack.png`` coordinates from the **bottom half** (battle bar) once visible — same
template as :meth:`_find_match_and_attack` uses to start battles.
Each iteration dismisses ``okay.png`` / ``exit.png`` if present, then village / attack logic; else nudge.
'''
        frame = self.window.screenshot()
        self._update_config_size(frame)
        empty_pt = self.config.get_point('empty')
        self.input.click(pause = 0.2, *empty_pt)
        self.input.scroll(*self._scroll_point(), 20)
        delay = random.uniform(0.1, 0.3)
        if self.stop_event.wait(delay):
            return (None, None)
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if not frame is None:
                self._update_config_size(frame)
                if self._dismiss_okay_or_exit_on_frame(frame):
                    if self.stop_event.wait(0.25):
                        return (None, None)
                    continue
                top_roi = VisionService.top_half_region(frame)
                (mx, my) = self.vision.find_template(frame, 'mbuilder.png', region = top_roi)
                if mx:
                    logger.info('Account loaded in Builder Base (mbuilder.png); leaving to Home Village')
                    cb = getattr(self, '_status_callback', None)
                    if cb:
                        cb('Multi-run: Builder Base on login — leaving (nboat)')
                    self._leave_builder_base_with_nboat(settle_before_drag = False)
                    if self.stop_event.wait(1):
                        return (None, None)
                    continue
                (hx, hy) = self._find_home_village_builder(frame, top_roi)
                if hx:
                    (ax, ay) = self._find_home_battle(frame)
                    if ax:
                        return (ax, ay)
            self._nudge_view_to_reveal_attack()
            if self.stop_event.wait(0.35):
                return (None, None)
        return (None, None)  # [recovered: decompiler put an unconditional return inside the loop, so only one poll ever ran]


    def _detect_village_type(self, frame = None):
        '''Return ``"home"``, ``"builder"``, or ``None`` from top-half builder portraits.'''
        if frame is None:
            frame = self.window.screenshot()
        if frame is None or frame.size == 0:
            return None
        self._update_config_size(frame)
        top_roi = VisionService.top_half_region(frame)
        (mx, my) = self.vision.find_template(frame, 'mbuilder.png', region = top_roi)
        if mx:
            return 'builder'
        (hx, hy) = self._find_home_village_builder(frame, top_roi)
        if hx:
            return 'home'


    def _go_to_builder_base_with_boat(self):
        '''Home Village → Builder Base via ``boat.png``.'''
        self._check_stop()
        (bx, by) = self._wait_for_image('boat.png', timeout = 15, error = False)
        if not bx:
            logger.warning('boat.png not found — cannot switch to Builder Base')
            return False
        self.input.click(bx, by, pause = 0.25)
        if self.stop_event.wait(1):
            return False
        (mx, my) = self._wait_for_image('mbuilder.png', timeout = 15, error = False)
        if not mx:
            logger.warning('mbuilder.png not found after boat — may still be in Home Village')
            return False
        return True


    def _ensure_correct_village(self, builder_base):
        '''Before farming: switch villages if the wrong builder portrait is showing.'''
        self._check_stop()
        self.input.click(pause = 0.15, *self.config.get_point('empty'))
        if self.stop_event.wait(0.2):
            return None
        village = self._detect_village_type()
        if builder_base:
            if village == 'builder':
                return None
            if village == 'home':
                logger.info('Startup: in Home Village but Builder Base was selected — taking boat')
                self._go_to_builder_base_with_boat()
                return None
            logger.warning('Startup: could not detect village (expected Builder Base)')
            return None
        if village == 'home':
            return None
        if village == 'builder':
            logger.info('Startup: in Builder Base but Home Village was selected — leaving (nboat)')
            self._leave_builder_base_with_nboat()
            return None
        logger.warning('Startup: could not detect village (expected Home Village)')


    def _leave_builder_base_with_nboat(self, settle_before_drag = True):
        '''
Pan down-left from screen center (~500px), then click ``nboat.png`` to return to Home Village.
Does not check ``mbuilder.png`` first — call only when a BB→HV trip is intended.

``settle_before_drag``: small delay after prior UI (e.g. collect clicks) before capturing
dimensions and dragging.
'''
        self._check_stop()
        if settle_before_drag and self.stop_event.wait(0.75):
            self._check_stop()
        logger.info('Leaving Builder Base (drag + nboat)')
        cb = getattr(self, '_status_callback', None)
        if cb:
            cb('Multi-run: leaving Builder Base (nboat)')
        self._bb_pan_down_left_from_center()
        (nx, ny) = self._wait_for_image('nboat.png', timeout = 12, error = False)
        if nx:
            self.input.click(nx, ny, pause = 0.25)
            return None
        logger.warning('nboat.png not found after Builder Base drag — may still be in Builder Base')


    def _multi_run_collect_home_village_resources(self):
        '''Multi-run: tap Home Village collect bubbles if visible, before taking the boat to Builder Base.'''
        cb = getattr(self, '_status_callback', None)
        logger.info('Multi-run: Home Village collect (hgold, helixir, hdelixir)')
        if cb:
            cb('Multi-run: Home Village collect')
        for tpl in ('hgold.png', 'helixir.png', 'hdelixir.png'):
            self._check_stop()
            (rx, ry) = self._find_template_once(tpl, threshold = 0.7)
            if not rx:
                continue
            self.input.click(rx, ry, pause = 0.15)


    def _multi_run_builder_base_after_session(self):
        """
Multi-run only: after an account's farming session, collect Home Village resources if icons
appear, open the secondary base via boat, collect builder resources if icons appear,
optionally run the clock boost chain, then leave Builder Base.
"""
        self._multi_run_collect_home_village_resources()
        cb = getattr(self, '_status_callback', None)
        msg = 'Multi-run: Builder Base (boat → collect)'
        logger.info(msg)
        if cb:
            cb(msg)
        (bx, by) = self._wait_for_image('boat.png', timeout = 15, error = False)
        if not bx:
            logger.warning('Multi-run: boat.png not found — skipping Builder Base step')
            return None
        self.input.click(bx, by, pause = 0.2)
        if self.stop_event.wait(1):
            self._check_stop()
        for tpl in ('bgold.png', 'belixir.png', 'bgem.png'):
            self._check_stop()
            (rx, ry) = self._find_template_once(tpl, threshold = 0.7)
            if not rx:
                continue
            self.input.click(rx, ry, pause = 0.15)
        self._check_stop()
        (cx, cy) = self._wait_for_image('bclock.png', timeout = 2, error = False)
        if cx:
            self.input.click(cx, cy, pause = 0.2)
            if self.stop_event.wait(1):
                self._check_stop()
            (cbx, cby) = self._wait_for_image('clockboost.png', timeout = 10, error = False)
            if cbx:
                self.input.click(cbx, cby, pause = 0.2)
            if self.stop_event.wait(1):
                self._check_stop()
            (bux, buy) = self._wait_for_image('boost.png', timeout = 10, error = False)
            if bux:
                self.input.click(bux, buy, pause = 0.15)
        self._leave_builder_base_with_nboat(settle_before_drag = True)


    def _frame_shows_supercell_login_prompt(self, frame):
        """True if OCR sees the Supercell ID login line (list scroll won't help)."""
        if frame is None or frame.size == 0:
            return False
        words = self.vision.find_words_ocr(frame, query = None, min_confidence = 20, preprocess = True, tesseract_config = '--psm 11', white_text = True)
        blob = ' '.join([ w.text for w in words ]).lower()
        if 'supercell id' in blob:
            return True
        if 'log in' in blob and 'supercell' in blob:
            return True
        return False


    def _scroll_player_list_with_drag(self, frame):
        '''Drag ~200px upward from lower-right (client coords) to scroll the change-user list.'''
        if frame is None or frame.size == 0:
            return None
        (h, w) = frame.shape[:2]
        x1 = int(w * 0.86) + random.randint(-15, 15)
        x1 = max(int(w * 0.72), min(w - 8, x1))
        y1 = int(h * 0.86) + random.randint(-12, 12)
        y1 = max(int(h * 0.55), min(h - 12, y1))
        y2 = max(int(h * 0.12), y1 - 200)
        x2 = x1
        self.input.mouse_down(x1, y1)
        self.input.human_move(x1, y1, x2, y2, duration = random.uniform(0.28, 0.42))
        self.input.mouse_up(x2, y2)


    def _wait_for_player_name(self, text, timeout = 25, error = True, region = None, **ocr_kwargs):
        '''
Like :meth:`_wait_for_text`, but after each failed OCR pass drags upward in the lower-right
to scroll the account list before trying again.

OCR is limited to the right half of the window unless ``region`` is passed explicitly.
'''
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None)
                continue
            self._update_config_size(frame)
            roi = region if not region is None else VisionService.right_half_region(frame)
            (x, y) = self.vision.find_word_on_screen(frame, text, region = roi, **ocr_kwargs)
            if x:
                return (x, y)
            if self._frame_shows_supercell_login_prompt(frame):
                msg = f'''Multi-run: "Log in to Supercell ID" is showing and {text!r} was not found — log in or dismiss that screen, then retry.'''
                logger.warning(msg)
                cb = getattr(self, '_status_callback', None)
                if cb:
                    cb(msg)
                raise RuntimeError(msg)
            self._scroll_player_list_with_drag(frame)
            if self.stop_event.wait(0.45):
                return (None, None)
            if error:
                logger.warning(f'''Timeout waiting for player name OCR match: {text!r}''')
        return (None, None)


    def _wait_for_text(self, text, timeout = 10, error = True, region = None, **ocr_kwargs):
        '''Poll screenshots until OCR finds ``text`` (substring match). Returns click center.'''
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None)
                continue
            self._update_config_size(frame)
            (x, y) = self.vision.find_word_on_screen(frame, text, region = region, **ocr_kwargs)
            if x:
                return (x, y)
            if self.stop_event.wait(0.5):
                return (None, None)
        if error:
            logger.warning(f'''Timeout waiting for OCR text containing {text!r}''')
        return (None, None)


    def _dismiss_open_popup(self):
        '''Best-effort close of whatever popup is on screen (okay/exit) so the flow underneath is usable again.'''
        frame = self.window.screenshot()
        if frame is None:
            return False
        self._update_config_size(frame)
        return self._dismiss_okay_or_exit_on_frame(frame)


    def _ensure_valkyrie_army_from_recipes(self):
        '''If Valkyrie army template is missing, load it from Saved Recipes. Returns False on failure.'''
        (vx, vy) = self._wait_for_image('valkarmy.png', timeout = 3, error = False)
        if vx:
            return True
        (sx, sy) = self._wait_for_image('savedrecipes.png')
        if not sx:
            logger.warning('Saved Recipes button not found while ensuring Valkyrie army')
            return False
        self.input.click(sx, sy, pause = 0.2)
        (rx, ry) = self._wait_for_image('valkrecipe.png')
        if not rx:
            logger.warning('Valkyrie recipe template not found')
            self._dismiss_open_popup()  # close the recipes popup we opened
            return False
        (ux, uy) = self._wait_for_image('use.png', y_anchor = ry, y_slop = 200)
        if not ux:
            logger.warning('Use button not found near Valkyrie recipe row')
            self._dismiss_open_popup()  # close the recipes popup we opened
            return False
        self.input.click(ux, uy, pause = 0.2)
        if self.stop_event.wait(0.35):
            return False
        (vx2, _) = self._wait_for_image('valkarmy.png', timeout = 5, error = False)
        if not vx2:
            logger.warning('valkarmy.png still not visible after applying saved recipe')
            return False
        return True


    def _search_region_for_template(self, frame, template, region = None, y_anchor = None, y_slop = 200):
        if not region is None:
            return region
        if not y_anchor is None:
            (h, w) = frame.shape[:2]
            y0 = max(0, y_anchor - y_slop)
            y1 = min(h, y_anchor + y_slop)
            return (0, y0, w, y1 - y0)
        if template in TOP_HALF_BOT_TEMPLATES:
            return VisionService.top_half_region(frame)
        if template in BOTTOM_HALF_BOT_TEMPLATES:
            return VisionService.bottom_half_region(frame)


    def _find_template_once(self, template, region = None, y_anchor = None, y_slop = 200, threshold = 0.8):
        '''One screenshot; match template or return (None, None). No polling.'''
        self._check_stop()
        frame = self.window.screenshot()
        if frame is None:
            return (None, None)
        self._update_config_size(frame)
        search_region = self._search_region_for_template(frame, template, region, y_anchor, y_slop)
        return self.vision.find_template(frame, template, threshold = threshold, region = search_region)


    def _wait_for_any_image(self, templates, timeout = 10, error = True, threshold = 0.8, region = None, region_from_frame = None):
        '''First ordered template match wins (checked left-to-right each frame).'''
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None)
                continue
            self._update_config_size(frame)
            if self._battle_rewards.handle(frame):
                continue
            search_region = region
            if search_region is None and region_from_frame is not None:  # [recovered: both conditions were inverted]
                search_region = region_from_frame(frame)
            for template in templates:
                tpl_region = search_region
                if tpl_region is None:
                    tpl_region = self._search_region_for_template(frame, template, None, None, 200)
                (x, y) = self.vision.find_template(frame, template, threshold = threshold, region = tpl_region)
                if x:  # [recovered: was an unconditional `return`, so only the first template was ever checked]
                    return (x, y)
            if self.stop_event.wait(0.5):
                return (None, None)
            if time.time() - start < timeout:
                continue
        if error:
            logger.warning(f'''Timeout waiting for any of {templates}''')
        return (None, None)


    def _wait_for_image(self, template, timeout = 10, error = True, region = None, y_anchor = None, y_slop = 200, threshold = 0.8):
        start = time.time()
        while time.time() - start < timeout:
            self._check_stop()
            frame = self.window.screenshot()
            if frame is None:
                if self.stop_event.wait(0.5):
                    return (None, None)
                continue
            self._update_config_size(frame)
            if self._battle_rewards.handle(frame):
                continue
            search_region = self._search_region_for_template(frame, template, region, y_anchor, y_slop)
            (x, y) = self.vision.find_template(frame, template, threshold = threshold, region = search_region)
            if x:
                return (x, y)
            if self.stop_event.wait(0.5):
                return (None, None)
        if error:
            logger.warning(f'''Timeout waiting for {template}''')
        return (None, None)

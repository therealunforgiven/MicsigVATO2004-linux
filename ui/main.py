"""Diagnostic oscilloscope: menu bar, dockable panels, and guided tests."""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QCursor, QKeySequence, QPixmap
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from guided_tests import (
    CATEGORIES,
    ChannelConfig,
    GuideInfo,
    GuidedTest,
    PANEL_NAMES,
    TestRegistry,
    TriggerConfig,
    _slug,
    guide_html,
    repo_root,
)
from reference_math import (
    COMPARE_PRESETS,
    COMPARE_PRESET_TIPS,
    COMPARE_SOURCES,
    DISPLAY_VDIV_BY_LABEL,
    DISPLAY_VDIV_STEPS,
    MATH_MODES,
    METRIC_NAMES,
    PROBE_SCALES,
    TIMEBASE_LABELS,
    VDIV_LABELS,
    choose_display_vdiv,
    compare_verdict,
    dump_settings,
    format_compare_summary,
    format_delta_t,
    format_voltage,
    hardware_vdiv_volts,
    is_waveform_path,
    load_waveform_file,
    suggest_hardware_scale,
    suggest_timebase,
    live_rate_for_timebase,
    timebase_to_us,
    write_waveform_csv,
    write_waveform_json,
    write_waveform_npz,
)
from app_icon import (
    BRAND_NAME,
    BRAND_TAGLINE,
    apply_app_icon,
    apply_window_icon,
    apply_windows_app_id,
    logo_png_path,
    mark_png_path,
)
from math_channels import MATH_OPS, OP_LABELS, MathChannelSpec, spec_from_legacy_mode
from viewport import slider_to_zoom_factor, zoom_factor_to_slider
from zoom_overview import ZoomOverviewBar
from quick_tips import set_tips_disabled, tip_for_launch, tips_disabled
from view_layer import (
    MODE_LINKED,
    MODE_LINKED_SPLIT,
    MODE_UNLOCKED,
    ViewLayout,
    apply_timebase_to_channels,
    find_trigger_time,
    format_cursor_delta,
    format_ms_per_div,
    linked_layout,
    ms_per_div_from_label,
    slice_samples,
    snap_channels_together,
    span_seconds,
    timebases_differ,
    window_timebase_label,
    window_timebase_values,
    windows_are_time_linked,
)
from view_presets import list_view_presets, load_view_preset, save_user_layout
from view_widgets import LinkedSplitView, UnlockedLaneView
from toolbar_icons import (
    compare_icon,
    load_layout_icon,
    pencil_icon,
    save_layout_icon,
    settings_panel_icon,
    split_icon,
    unlocked_icon,
)
from toolbar_customize import (
    CustomizeToolbarDialog,
    load_toolbar_layout,
    reset_toolbar_layout,
    save_toolbar_layout,
)
from battery_gauge import (
    CRITICAL_PCT,
    GAUGE_HEIGHT,
    LOCKED_NOTICE_LIMIT,
    WARNING_PCT,
    BatteryBorderGauge,
    BatteryWarningState,
    battery_blocks_run,
    critical_warning_text,
    run_locked_notice_text,
    run_locked_status_text,
    warning_text,
)
from driver_api import (
    SOURCE_HANTEK,
    SOURCE_HANTEK_SIM,
    SOURCE_MICSIG,
    SOURCE_SIM,
    SOURCE_STM32,
    channel_count_for_source,
    is_hantek_source,
)
from hantek1008c.simulator import HantekSimWorker
from hantek1008c.worker import Hantek1008CWorker
from panel_popout import (
    GEOM_KEY,
    HIDDEN_KEY,
    ONTOP_KEY,
    POPPED_KEY,
    RIGHT_SIDE_PANELS,
    SETTINGS_PANEL,
    TOGGLE_SHORTCUT,
    DockTitleBar,
    PoppedPanelWindow,
    connected_screen_rects,
    panel_key,
    primary_screen_rect,
    rect_on_connected_screen,
)
from channel_drag import (
    EDGE_THRESHOLD_PX,
    ChannelDragGhost,
    ChannelDropPreview,
    pointer_past_window_edge,
    target_monitor_for_drag,
)
from channel_monitors import (
    PRESET_1_3,
    PRESET_2_2_SIDE,
    PRESET_2_2_STACK,
    PRESET_ALL_ONE,
    PRESET_LABELS,
    ChannelBoard,
    DetachedScopeWindow,
    channels_on_monitor,
    default_monitors,
    fallback_monitors,
    monitors_for_preset,
    normalize_monitors,
    place_on_second_screen,
    second_monitor_available,
)
from multi_view import (
    LAYOUT_MODES,
    LAYOUT_OVERLAY,
    LAYOUT_SPLIT,
    LAYOUT_STACKED,
    LAYOUT_PRESETS,
    PRESET_DUAL_CONTROLS,
    PRESET_DUAL_SPLIT,
    PRESET_SINGLE,
    PopoutPlotWindow,
    SplitBankView,
    StackedLaneView,
)
from scope_backend import ScopeWorker
from simulator import SimulatorWorker
from stm32_backend import STM32Worker
from waveform_view import CH_COLORS, GraphingMeterView, WaveformView

pg.setConfigOptions(useOpenGL=False)

SOURCES = (SOURCE_MICSIG, SOURCE_STM32, SOURCE_SIM)
RING_CHOICES = ("100k (Live Frame)", "1M (10x Disk/RAM)", "5M (50x Disk/RAM)")
DECODER_CHOICES = (
    ("Off", "Off", None),
    ("CAN (auto 500k / 250k / 125k)", "CAN", None),
    ("LIN auto", "LIN", None),
    ("LIN 19.2 kbit/s", "LIN", 19200),
    ("LIN 10.4 kbit/s", "LIN", 10400),
    ("LIN 9.6 kbit/s", "LIN", 9600),
    ("UART auto", "UART", None),
    ("UART 115200", "UART", 115200),
    ("UART 57600", "UART", 57600),
    ("UART 38400", "UART", 38400),
    ("UART 19200", "UART", 19200),
    ("UART 9600", "UART", 9600),
)

_STYLE = """
QMainWindow, QWidget { background-color: #181B20; color: #E6EDF3; font-size: 13px; }
QMenuBar { background: #161B22; color: #E6EDF3; }
QMenuBar::item:selected { background: #1F6FEB; }
QMenu { background: #161B22; color: #E6EDF3; border: 1px solid #30363D; }
QMenu::item:selected { background: #1F6FEB; }
QToolBar { background: #161B22; border-bottom: 1px solid #30363D; spacing: 2px; padding: 1px; }
QToolBar QPushButton { padding: 4px 7px; }
QToolBar QComboBox, QToolBar QLineEdit { padding: 2px 4px; }
QToolBar QLabel { padding: 0 1px; }
QDockWidget { color: #E6EDF3; font-weight: bold; }
QDockWidget::title { background: #21262D; padding: 6px; border: 1px solid #30363D; }
QStatusBar { background: #0D1117; color: #C9D1D9; }
QStatusBar QLabel { color: #C9D1D9; font-family: monospace; }
QPushButton { background-color: #21262D; border: 1px solid #30363D; border-radius: 5px; padding: 6px 10px; }
QPushButton:hover { background-color: #30363D; }
QPushButton#runBtn { background-color: #1F6FEB; border-color: #388BFD; font-weight: bold; }
QPushButton#stopBtn { background-color: #DA3633; border-color: #F85149; font-weight: bold; }
QComboBox, QDoubleSpinBox, QLineEdit, QTextEdit, QPlainTextEdit, QListWidget, QTextBrowser {
    background-color: #0D1117; color: #E6EDF3; border: 1px solid #30363D; border-radius: 4px; padding: 4px;
}
QTableWidget { background: #0D1117; color: #E6EDF3; gridline-color: #30363D; }
QHeaderView::section { background: #21262D; color: #E6EDF3; padding: 4px; border: 0; }
QSlider::groove:horizontal { height: 4px; background: #30363D; }
QSlider::handle:horizontal { background: #58A6FF; width: 12px; margin: -5px 0; border-radius: 6px; }
QScrollArea { border: 0; }
"""

_USER_GUIDE = """
<h2>Diagnostic Oscilloscope</h2>
<p>The window opens as a clean scope: Run / Stop, CH1–CH4, timebase, and trigger mode on the toolbar,
the waveform in the center, and one status bar. Everything else is a dock.
<b>Space</b> stops live capture on the current frame, and Space again resumes. It does nothing while you are typing in a text or number box. While stopped, the frozen waveform stays pannable and zoomable, and measurements stay on that frozen data. <b>Up</b> and <b>Down</b> zoom the time axis. <b>Left</b> and <b>Right</b> pan through the captured record. Hold <b>Shift</b> for a fine step. Quick taps speed up. Change the timing and step sizes in <b>Tools → Preferences</b>.
The toolbar channel buttons use the same colors as the traces and stay in step with Channels &amp; Probes.</p>
<h3>View</h3>
<p><b>Default Workspace</b> hides every dock and restores this layout.
<b>View → Panels</b> toggles Controls, Channels &amp; Probes, Trigger, Measurements,
the decoder table, reference / auto-verify, the graphing meter, and the test guide.
Rulers, the grid, Hi-Res Display, and the timebase + pan strip remember with the window.
The live trace uses peak-detect drawing so a narrow spike stays visible. <b>Hi-Res Display</b>
is an optional display-only per-pixel average; measurements and saved captures stay on the raw samples.
Mouse-wheel zooms time, Shift-drag or <b>Box Zoom</b> selects a window, drag pans when zoomed, and
<b>Reset Zoom</b> restores the full timebase. Color-coded zero markers on the left gutter drag a
channel up or down for display only; Alt-drag a trace to do the same. Measurements and math stay
on the calibrated samples. <b>Reset Layout / Offsets</b> or a double-click on a marker snaps zeros back.
<b>All</b> next to Timebase keeps every channel on one ms/div. Uncheck All and pick CH1–CH4
(or CH1–CH8 on the Hantek 1008C) to give those channels their own display window from the same
capture. An <b>Unlocked</b> badge means channel times are independent. <b>Split</b> shows a wide
overview plus a time-locked detail pane. <b>View → Save Current Layout</b> writes JSON under
<code>presets/views/</code>.
The Trigger dropdown starts at <b>Off</b> (free-run) and the orange TRIG line stays hidden until
Auto, Normal, or Single is selected.</p>
<h3>Tests</h3>
<p>The Tests menu is built from <code>tests_catalog/</code>. Choosing a test loads channel,
timebase, trigger, math, and decoder settings, opens the panels that test asks for,
and fills the Test Guide. <b>Save Current Setup as Test…</b> writes JSON to
<code>~/.config/micsig-scope/my_tests/</code>, which shows under My Tests.</p>
<h3>References</h3>
<p>Drop one or two waveform files (<code>.csv</code>, <code>.npz</code>, or <code>.json</code>) on the
scope window. The capture’s timebase, V/div, coupling, probe, and trigger are applied
when <b>Apply settings from file</b> is checked. Ref A and Ref B draw as dashed overlays.
<b>Compare</b> then arms a math channel: raw A−B, absolute error, aligned voltage error,
timing / edge error, or a tolerance band. The summary reports Max +ΔV / −ΔV, RMS, ΔVpp,
ΔVmean, Δt, phase, ΔFreq, pulse width, duty, and edge skew. PASS is an aligned voltage
match of 88% or better, so a pure timing shift does not hide a good waveform.</p>
<h3>Input</h3>
<p><b>Tools → Input Source</b> selects the live VTO2004, a custom STM32 USB CDC stream,
or the built-in simulator. <b>Plugins</b> in that same menu lists Arduino Bench Verifier
and Hantek 1008C first, then the other local plugins. The ring buffer keeps 100k, 1M,
or 5M samples; the pan slider scrubs that history.</p>
"""


def _capture_dir(settings):
    path = settings.value("capture_dir", "")
    if isinstance(path, str) and path:
        return path
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "micsig-scope", "captures")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "micsig-scope", "captures")


def _decoder_token(proto, baud):
    return f"{proto}|{'' if not baud else int(baud)}"


class OscilloscopeWindow(QMainWindow):
    def __init__(self, settings=None, user_test_dir=None):
        super().__init__()
        # Closed windows must not stay alive. The test suite opens many of them,
        # and leftover widgets slow the later draw checks.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setAcceptDrops(True)
        self.setWindowTitle("Car Computer Electric — Think Different — Diagnostic Oscilloscope")
        apply_window_icon(self)
        self.resize(1360, 820)
        self.setStyleSheet(_STYLE)
        self.setDockNestingEnabled(True)
        self._qs = settings if settings is not None else QSettings("micsig-scope", "DiagnosticOscilloscope")
        self.registry = TestRegistry(user_dir=user_test_dir)
        self._active_test = None
        self._sim_signal = "cal"
        self._math_mode = "Off"
        self._math_spec = MathChannelSpec(enabled=False)
        self._compare_preset = "Off"
        self._in_compare_set = False
        self._decoder = "Off"
        self._decoder_baud = None
        self._trigger_mode_busy = False
        self._trigger_settings_pending = False
        self._pan_follow = True
        self._last_traces = None
        self._last_rate = 0.0
        self._shown_capture = None
        self._pending_live_frame = None
        self._live_flush_scheduled = False
        self._capture_gen = 0
        self._capture_vdiv = None
        self._ring_buf = {}
        self._ring_fill = {}
        self._ring_rate = 0.0
        self._ring_vdiv = None
        self._ring_dir = None
        self._readout = "Ready — choose a test or press Run"
        self._bus = "Decoder off"
        self._rulers = "Rulers off"
        self._status = "Idle"
        self._hw_switching = False
        self.session_notes = {
            "customer": str(self._qs.value("notes_customer", "") or ""),
            "vehicle": str(self._qs.value("notes_vehicle", "") or ""),
            "vin": str(self._qs.value("notes_vin", "") or ""),
            "notes": str(self._qs.value("notes_body", "") or ""),
        }

        self.usb_worker = ScopeWorker()
        self.sim_worker = SimulatorWorker()
        self.stm_worker = STM32Worker()
        self.hantek_worker = Hantek1008CWorker()
        self.hantek_sim_worker = HantekSimWorker()
        for worker in (
            self.usb_worker, self.sim_worker, self.stm_worker,
            self.hantek_worker, self.hantek_sim_worker,
        ):
            # Queue live frames and draw only the newest one. A slow paint must
            # not pile frame_ready slots in front of Stop or the next trace.
            worker.frame_ready.connect(self._queue_live_frame)
            worker.status_changed.connect(self.on_status)
            worker.error_occurred.connect(self.on_error)
        self.usb_worker.battery_changed.connect(self.on_battery)
        self._channel_count = 4
        self._layout_mode = LAYOUT_OVERLAY
        self._view_mode = MODE_LINKED
        self._tb_all_locked = True
        self._monitor_layout = PRESET_ALL_ONE
        self._monitor_arrange = "stacked"
        self._channel_monitors = default_monitors(4)
        self._channel_window = None
        self._simulate_second_screen = os.environ.get("MICSIG_SIMULATE_SECOND_SCREEN", "").strip() in ("1", "true", "yes")
        self._cursor_t1 = None
        self._cursor_t2 = None
        self._cursors_on = False
        self._syncing_cursors = False
        self._trigger_time = None
        self._handle_drag = None
        self._drag_ghost = None
        self._main_drop_preview = None
        self._channel_ms = {f"CH{i}": 1.0 for i in range(1, 9)}
        self._detail_center_frac = 0.5
        self._overview_ms = 1.0
        self._detail_ms = 1.0
        self._view_sync = False
        self._popout = None
        self._newest_traces = None
        self._newest_rate = 0.0
        self._secondary_timer = QTimer(self)
        self._secondary_timer.setInterval(33)
        self._secondary_timer.timeout.connect(self._paint_secondary_views)
        self._secondary_timer.start()
        self._battery_warn = BatteryWarningState(WARNING_PCT)
        self._battery_crit = BatteryWarningState(CRITICAL_PCT)
        self._battery_dlg = None
        self._battery_dlg_stage = None
        self._last_battery = None
        self._battery_recheck = False
        self._battery_lock_notices = 0

        from plugin_host import PluginHost
        self.plugin_host = PluginHost(settings=self._qs)
        self._plugin_result = None
        self._docks = {}
        self._popped_panels = {}
        self._panel_widgets = {}
        self._docking_panel = False
        self._build_central()
        self._build_docks()
        self._build_toolbar()
        self._build_menus()
        self._build_statusbar()
        self.battery_gauge = BatteryBorderGauge(self)
        self.battery_gauge.setGeometry(0, 0, self.width(), GAUGE_HEIGHT)
        self.battery_gauge.raise_()
        self._install_docks()
        self._restore_layout()
        self._restore_popped_panels()
        self._sync_trigger_line()
        self.push_settings()
        self._restore_input_source()
        self._apply_source_channel_mode(self.hw_cb.currentText())
        self._sync_timebase_checks()
        self._maybe_show_quick_tip()
        notice = os.environ.get("MICSIG_UPDATE_NOTICE", "").strip()
        if notice:
            self._status = notice[:240]
            self._refresh_status()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ----- construction -------------------------------------------------
    def _build_central(self):
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(4, 4, 4, 0)
        lay.setSpacing(4)
        self.view = WaveformView()
        self.view.trigger_dragged.connect(self._on_trigger_dragged)
        self.view.rulers_moved.connect(self._on_rulers_moved)
        self.view.viewport_changed.connect(self._on_viewport_changed)
        self.view.layout_changed.connect(self._on_layout_changed)
        self.view.channel_activated.connect(self._on_channel_activated)
        self.view.handle_drag.connect(self._on_main_handle_drag)
        lay.addWidget(self.view, stretch=1)
        self.stacked_view = StackedLaneView()
        self.split_view = SplitBankView()
        self.linked_split_view = LinkedSplitView()
        self.unlocked_view = UnlockedLaneView()
        self.stacked_view.hide()
        self.split_view.hide()
        self.linked_split_view.hide()
        self.unlocked_view.hide()
        lay.addWidget(self.stacked_view, stretch=1)
        lay.addWidget(self.split_view, stretch=1)
        lay.addWidget(self.linked_split_view, stretch=1)
        lay.addWidget(self.unlocked_view, stretch=1)
        self.linked_split_view.detail_center_changed.connect(self._on_split_detail_center)
        self.time_link_bar = QWidget()
        time_link_row = QHBoxLayout(self.time_link_bar)
        time_link_row.setContentsMargins(0, 0, 0, 0)
        self.main_timebase_label = QLabel("1 ms/div")
        self.main_timebase_label.setObjectName("mainTimebaseLabel")
        self.main_timebase_label.setStyleSheet("color: #E6EDF3; font-weight: bold; padding: 3px 8px;")
        self.main_link_badge = QLabel("Time-linked")
        self.main_link_badge.setObjectName("mainTimeLinkBadge")
        self.main_link_badge.setStyleSheet(
            "background: #1F6F3A; color: #D8F5E1; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
        )
        self.main_delta_label = QLabel("")
        self.main_delta_label.setObjectName("mainDeltaLabel")
        self.main_delta_label.setStyleSheet("color: #40C4FF; font-weight: bold; padding: 3px 8px;")
        self.main_unlocked_badge = QLabel("UNLOCKED TIME")
        self.main_unlocked_badge.setStyleSheet(
            "background: #9E6A03; color: #FFF8C5; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
        )
        self.main_unlocked_badge.hide()
        time_link_row.addWidget(self.main_timebase_label)
        time_link_row.addWidget(self.main_link_badge)
        time_link_row.addWidget(self.main_delta_label)
        time_link_row.addWidget(self.main_unlocked_badge)
        time_link_row.addStretch(1)
        self.time_link_bar.hide()
        lay.addWidget(self.time_link_bar)
        self.main_channel_board = ChannelBoard(detached=False)
        self.main_channel_board.hide()
        self.main_channel_board.channel_dropped.connect(self._bring_channel_back)
        self.main_channel_board.move_requested.connect(self._move_channel_to_other_monitor)
        self.main_channel_board.cursor_moved.connect(self._on_linked_cursor_moved)
        self.main_channel_board.offset_changed.connect(self._on_pane_offset_changed)
        self.main_channel_board.handle_drag.connect(self._on_board_handle_drag)
        self.linked_split_view.cursor_moved.connect(self._on_linked_cursor_moved)
        self.unlocked_view.cursor_moved.connect(self._on_linked_cursor_moved)
        lay.addWidget(self.main_channel_board, stretch=1)
        self.setAcceptDrops(True)

        self.tips_bar = QWidget()
        tips_row = QHBoxLayout(self.tips_bar)
        tips_row.setContentsMargins(4, 2, 4, 2)
        self.tips_label = QLabel("")
        self.tips_label.setWordWrap(True)
        self.tips_label.setStyleSheet("color: #C9D1D9;")
        tips_row.addWidget(self.tips_label, stretch=1)
        self.tips_dismiss_btn = QPushButton("Dismiss")
        self.tips_dismiss_btn.clicked.connect(self.tips_bar.hide)
        tips_row.addWidget(self.tips_dismiss_btn)
        self.tips_never_btn = QPushButton("Don't show tips again")
        self.tips_never_btn.clicked.connect(self._disable_quick_tips)
        tips_row.addWidget(self.tips_never_btn)
        self.tips_bar.hide()
        lay.addWidget(self.tips_bar)

        self.zoom_bar = QWidget()
        zoom_row = QHBoxLayout(self.zoom_bar)
        zoom_row.setContentsMargins(0, 0, 0, 0)
        zoom_row.addWidget(QLabel("Zoom"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setObjectName("zoomSlider")
        self.zoom_slider.setRange(0, 1000)
        self.zoom_slider.setValue(0)
        self.zoom_slider.setToolTip("Left is 1.0x (full capture). Slide right to zoom in.")
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider)
        zoom_row.addWidget(self.zoom_slider, stretch=1)
        self.zoom_readout = QLabel("1.0x")
        self.zoom_readout.setMinimumWidth(52)
        self.zoom_readout.setToolTip("Current time zoom. 1.0x is the full capture.")
        zoom_row.addWidget(self.zoom_readout)
        zoom_row.addWidget(QLabel("Pan"))
        self.zoom_overview = ZoomOverviewBar()
        self.zoom_overview.window_changed.connect(self._on_overview_window)
        zoom_row.addWidget(self.zoom_overview, stretch=1)
        self.box_zoom_btn = QPushButton("Box Zoom")
        self.box_zoom_btn.setCheckable(True)
        self.box_zoom_btn.setToolTip("Drag a time window on the plot. Shift-drag also box-zooms.")
        self.box_zoom_btn.toggled.connect(self.view.set_box_zoom)
        zoom_row.addWidget(self.box_zoom_btn)
        self.reset_zoom_btn = QPushButton("Reset Zoom")
        self.reset_zoom_btn.setToolTip("Restore the full timebase window")
        self.reset_zoom_btn.clicked.connect(self._reset_zoom)
        zoom_row.addWidget(self.reset_zoom_btn)
        self.reset_layout_btn = QPushButton("Reset Layout / Offsets")
        self.reset_layout_btn.setToolTip("Snap every channel zero-marker back to 0. Double-click a marker to reset one channel.")
        self.reset_layout_btn.clicked.connect(self._reset_layout_offsets)
        zoom_row.addWidget(self.reset_layout_btn)
        lay.addWidget(self.zoom_bar)

        self.math_bar = QWidget()
        math_row = QHBoxLayout(self.math_bar)
        math_row.setContentsMargins(0, 0, 0, 0)
        self.math_enable = QCheckBox("Math")
        self.math_enable.setStyleSheet("color: #E040FB; font-weight: bold;")
        self.math_enable.toggled.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_enable)
        self.math_op_cb = QComboBox()
        for op in MATH_OPS:
            self.math_op_cb.addItem(OP_LABELS[op], op)
        self.math_op_cb.currentIndexChanged.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_op_cb)
        self.math_src_a = QComboBox()
        self.math_src_b = QComboBox()
        for name in ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8"):
            self.math_src_a.addItem(name)
            self.math_src_b.addItem(name)
        self.math_src_a.setCurrentText("CH1")
        self.math_src_b.setCurrentText("CH2")
        self.math_src_a.currentTextChanged.connect(self._on_math_bar_changed)
        self.math_src_b.currentTextChanged.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_src_a)
        math_row.addWidget(self.math_src_b)
        math_row.addWidget(QLabel("a"))
        self.math_scale = QDoubleSpinBox()
        self.math_scale.setRange(-1e6, 1e6)
        self.math_scale.setDecimals(4)
        self.math_scale.setValue(1.0)
        self.math_scale.valueChanged.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_scale)
        math_row.addWidget(QLabel("b"))
        self.math_offset = QDoubleSpinBox()
        self.math_offset.setRange(-1e6, 1e6)
        self.math_offset.setDecimals(4)
        self.math_offset.setValue(0.0)
        self.math_offset.valueChanged.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_offset)
        self.math_unit = QLineEdit("V")
        self.math_unit.setMaximumWidth(56)
        self.math_unit.setToolTip("Unit label for a·CHx + b (A, PSI, V, …)")
        self.math_unit.editingFinished.connect(self._on_math_bar_changed)
        math_row.addWidget(self.math_unit)
        self.math_readout = QLabel("Math off")
        self.math_readout.setStyleSheet("color: #E040FB;")
        math_row.addWidget(self.math_readout, stretch=1)
        lay.addWidget(self.math_bar)

        self.pan_bar = QWidget()
        row = QHBoxLayout(self.pan_bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Timebase"))
        self.tb_slider = QSlider(Qt.Orientation.Horizontal)
        self.tb_slider.setRange(0, len(TIMEBASE_LABELS) - 1)
        self.tb_slider.setValue(TIMEBASE_LABELS.index("1 ms/div"))
        self.tb_slider.valueChanged.connect(self._on_tb_slider)
        row.addWidget(self.tb_slider, stretch=1)
        row.addWidget(QLabel("Pan"))
        self.pan_slider = QSlider(Qt.Orientation.Horizontal)
        self.pan_slider.setRange(0, 1000)
        self.pan_slider.setValue(1000)
        self.pan_slider.valueChanged.connect(self._on_pan)
        row.addWidget(self.pan_slider, stretch=2)
        self.pan_readout = QLabel("Live")
        self.pan_readout.setMinimumWidth(64)
        row.addWidget(self.pan_readout)
        lay.addWidget(self.pan_bar)

        self.ruler_bar = QWidget()
        ruler_row = QHBoxLayout(self.ruler_bar)
        ruler_row.setContentsMargins(0, 0, 0, 0)
        ruler_row.addWidget(QLabel("Rulers"))
        self.ruler_channel = QComboBox()
        for name in ("CH1", "CH2", "CH3", "CH4"):
            self.ruler_channel.addItem(name)
        self.ruler_channel.setCurrentText("CH1")
        ruler_row.addWidget(self.ruler_channel)
        self.ruler_edge = QComboBox()
        self.ruler_edge.addItems(["Rising", "Falling"])
        ruler_row.addWidget(self.ruler_edge)
        ruler_row.addWidget(QLabel("Edges"))
        self.ruler_edges = QSpinBox()
        self.ruler_edges.setRange(2, 8)
        self.ruler_edges.setValue(4)
        self.ruler_edges.setToolTip("Place T1 and T2 across this many edges. Type 2 to 8.")
        ruler_row.addWidget(self.ruler_edges)
        self.ruler_place_btn = QPushButton("Place T1–T2")
        self.ruler_place_btn.clicked.connect(self._place_rulers)
        ruler_row.addWidget(self.ruler_place_btn)
        self.ruler_mode = QComboBox()
        self.ruler_mode.addItem("Time", "time")
        self.ruler_mode.addItem("180°", "180")
        self.ruler_mode.addItem("720°", "720")
        self.ruler_mode.setToolTip("Degree modes divide the T1–T2 span for cam and crank.")
        self.ruler_mode.currentIndexChanged.connect(self._on_ruler_mode)
        ruler_row.addWidget(self.ruler_mode)
        self.ruler_stay_zoom = QCheckBox("Stay with zoom")
        self.ruler_stay_zoom.setChecked(False)
        self.ruler_stay_zoom.setToolTip(
            "Off: T1 and T2 stay on the waveform times. "
            "On: T1 and T2 move with the zoomed time window."
        )
        self.ruler_stay_zoom.toggled.connect(self._on_ruler_stay_zoom)
        ruler_row.addWidget(self.ruler_stay_zoom)
        ruler_row.addStretch(1)
        self.ruler_bar.setVisible(False)
        lay.addWidget(self.ruler_bar)

    def _feature_button(self, text, icon, tip, checkable=False):
        btn = QPushButton(text)
        btn.setIcon(icon)
        btn.setIconSize(QSize(16, 16))
        btn.setCheckable(bool(checkable))
        btn.setToolTip(tip)
        btn.setStyleSheet("padding: 4px 7px;")
        return btn

    def _host_row(self, *widgets):
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        for widget in widgets:
            row.addWidget(widget)
        return host

    def _build_toolbar(self):
        self.toolbar = QToolBar("Main")
        self.toolbar.setObjectName("MainToolbar")
        self.toolbar.setMovable(True)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.toolbar.customContextMenuRequested.connect(self._toolbar_context_menu)
        self.addToolBar(self.toolbar)
        self.run_btn = QPushButton("Run")
        self.run_btn.setObjectName("runBtn")
        self.run_btn.setToolTip("Start or resume capture (Space)")
        self.run_btn.clicked.connect(self.start_acq)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("Stop and freeze the current frame (Space)")
        self.stop_btn.clicked.connect(self.stop_acq)
        self.brand_badge = QLabel()
        self.brand_badge.setObjectName("brandBadge")
        self.brand_badge.setToolTip(f"{BRAND_NAME} — {BRAND_TAGLINE}")
        mark = mark_png_path()
        if os.path.isfile(mark):
            pix = QPixmap(mark)
            if not pix.isNull():
                self.brand_badge.setPixmap(pix.scaledToHeight(18, Qt.TransformationMode.SmoothTransformation))
        self.brand_badge.setContentsMargins(0, 0, 0, 0)
        tag = QLabel(BRAND_TAGLINE)
        self.brand_tagline = tag
        tag.setObjectName("brandTagline")
        tag.setStyleSheet("color: #67E8F9; font-weight: bold; font-size: 12px; padding: 0 2px;")
        self.brand_host = self._host_row(self.brand_badge, tag)
        self.split_btn = self._feature_button(
            "Split",
            split_icon(),
            "Split View: wide overview plus a time-locked detail pane on the same capture.",
            checkable=True,
        )
        self.split_btn.setObjectName("splitViewBtn")
        self.split_btn.clicked.connect(self._toggle_split_view)
        self.unlocked_btn = self._feature_button(
            "Unlocked",
            unlocked_icon(),
            "Per-channel timebase. Uncheck All, then pick channels. UNLOCKED TIME means channel times are independent.",
            checkable=True,
        )
        self.unlocked_btn.setObjectName("unlockedViewBtn")
        self.unlocked_btn.clicked.connect(self._toggle_unlocked_view)
        self.compare_btn = self._feature_button(
            "Compare",
            compare_icon(),
            "Waveform Comparison: overlay a saved known-good trace and score voltage or timing error.",
            checkable=True,
        )
        self.compare_btn.setObjectName("compareBtn")
        self.compare_btn.clicked.connect(self._toggle_compare_from_toolbar)
        self.save_layout_btn = self._feature_button(
            "Save Layout",
            save_layout_icon(),
            "Save channel offsets, units, view mode, and per-channel ms/div as a JSON layout.",
        )
        self.save_layout_btn.setObjectName("saveLayoutBtn")
        self.save_layout_btn.clicked.connect(self._save_view_layout)
        self.load_layout_btn = self._feature_button(
            "Load Layout",
            load_layout_icon(),
            "Load a saved JSON view layout.",
        )
        self.load_layout_btn.setObjectName("loadLayoutBtn")
        self.load_layout_btn.clicked.connect(self._load_view_layout_dialog)
        self.monitor_cb = QComboBox()
        self.monitor_cb.setObjectName("monitorLayoutCombo")
        for key in (PRESET_ALL_ONE, PRESET_2_2_SIDE, PRESET_2_2_STACK, PRESET_1_3):
            self.monitor_cb.addItem(PRESET_LABELS[key], key)
        self.monitor_cb.setMaximumWidth(118)
        self.monitor_cb.setToolTip("Put channels on one screen, 2+2, or 1+3. Falls back to one screen if the second monitor is missing.")
        self.monitor_cb.currentIndexChanged.connect(self._on_monitor_preset_combo)
        self.ch_tb = []
        self._ch_tb_all = []
        self._ch_tb_actions = []
        self.channel_host = QWidget()
        channel_row = QHBoxLayout(self.channel_host)
        channel_row.setContentsMargins(0, 0, 0, 0)
        channel_row.setSpacing(3)
        for i in range(8):
            name = f"CH{i + 1}"
            btn = QPushButton(name)
            btn.setObjectName(f"chBtn{i + 1}")
            btn.setCheckable(True)
            btn.setChecked(self.ch_en[i].isChecked())
            btn.setToolTip(f"Show or hide {name}")
            self._ch_tb_all.append(btn)
            btn.toggled.connect(lambda on, idx=i: self._set_channel_enabled(idx, on))
            channel_row.addWidget(btn)
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, name=name, button=btn: self._channel_button_menu(name, button, pos)
            )
            self._ch_tb_actions.append(btn)
            if i < 4:
                self.ch_tb.append(btn)
                self._paint_channel_button(i)
            else:
                btn.hide()
        self.view.setXRange(0.0, timebase_to_us("1 ms/div") * 1e-6 * 10.0, padding=0)
        self.mode_cb = QComboBox()
        self.mode_cb.addItems(["Off", "Auto", "Normal", "Single"])
        self.mode_cb.setCurrentText("Off")
        self.mode_cb.currentTextChanged.connect(self._on_trigger_mode_changed)
        self.trigger_host = self._host_row(QLabel("Trigger"), self.mode_cb)
        self.auto_scale_btn = QPushButton("Auto-Scale")
        self.auto_scale_btn.setToolTip("Fit the vertical grid to the enabled channels")
        self.auto_scale_btn.clicked.connect(self.auto_scale)
        self.screen_vdiv_cb = QComboBox()
        self.screen_vdiv_cb.setToolTip(
            "On-screen vertical zoom. Does not change the hardware V/div sent to the scope."
        )
        self.screen_vdiv_cb.addItem("Auto")
        for _value, label in DISPLAY_VDIV_STEPS:
            self.screen_vdiv_cb.addItem(label)
        self.screen_vdiv_cb.setMaximumWidth(92)
        self.screen_vdiv_cb.setCurrentText("Auto")
        self.screen_vdiv_cb.currentTextChanged.connect(self._on_screen_vdiv)
        self.vdiv_host = self._host_row(QLabel("V/div"), self.screen_vdiv_cb)
        self._screen_vdiv = None
        self.load_ref_btn = QPushButton("Load")
        self.load_ref_btn.setToolTip("Load one or two reference waveforms (.csv, .npz, .json)")
        self.load_ref_btn.clicked.connect(self._load_ref_dialog)
        self.clear_ref_btn = QPushButton("Clear")
        self.clear_ref_btn.setToolTip("Remove Ref A and Ref B")
        self.clear_ref_btn.clicked.connect(self._clear_reference)
        self.compare_preset_tb = QComboBox()
        self.compare_preset_tb.setObjectName("comparePresetToolbar")
        self.compare_preset_tb.addItems(list(COMPARE_PRESETS))
        self.compare_preset_tb.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.compare_preset_tb.setMinimumContentsLength(8)
        self.compare_preset_tb.setMaximumWidth(124)
        self.compare_preset_tb.setToolTip(COMPARE_PRESET_TIPS["Off"])
        self.compare_preset_tb.currentTextChanged.connect(self._set_compare_preset)
        self.compare_mode_host = self._host_row(QLabel("Compare mode"), self.compare_preset_tb)
        self.settings_panel_btn = QPushButton("Panel")
        self.settings_panel_btn.setObjectName("settingsPanelBtn")
        self.settings_panel_btn.setIcon(settings_panel_icon())
        self.settings_panel_btn.setIconSize(QSize(16, 16))
        self.settings_panel_btn.setMaximumWidth(68)
        self.settings_panel_btn.setToolTip(
            f"Show or hide the settings panel window ({TOGGLE_SHORTCUT}). "
            "The waveform keeps the full width while the panel is popped out."
        )
        self.settings_panel_btn.clicked.connect(self._toggle_settings_panel_window)
        self.edit_toolbar_btn = QPushButton("Edit")
        self.edit_toolbar_btn.setObjectName("editToolbarBtn")
        self.edit_toolbar_btn.setIcon(pencil_icon())
        self.edit_toolbar_btn.setIconSize(QSize(14, 14))
        self.edit_toolbar_btn.setToolTip("Customize Toolbar: show, hide, and reorder buttons.")
        self.edit_toolbar_btn.clicked.connect(self._customize_toolbar)
        self._toolbar_widgets = {
            "brand": self.brand_host,
            "run": self.run_btn,
            "stop": self.stop_btn,
            "split": self.split_btn,
            "unlocked": self.unlocked_btn,
            "compare": self.compare_btn,
            "save_layout": self.save_layout_btn,
            "load_layout": self.load_layout_btn,
            "channels": self.channel_host,
            "trigger": self.trigger_host,
            "autoscale": self.auto_scale_btn,
            "vdiv": self.vdiv_host,
            "load_ref": self.load_ref_btn,
            "clear_ref": self.clear_ref_btn,
            "compare_mode": self.compare_mode_host,
            "settings_panel": self.settings_panel_btn,
            "plugin_arduino": self._make_plugin_toolbar_button("plugin_arduino", "Bench", self._open_arduino_verifier),
            "plugin_can": self._make_plugin_toolbar_button("plugin_can", "CAN", self._open_can_plugin),
            "plugin_battery": self._make_plugin_toolbar_button("plugin_battery", "Battery", self._open_battery_test),
        }
        self._toolbar_layout = load_toolbar_layout(self._qs)
        self._apply_toolbar_layout(self._toolbar_layout)

        self.tb_toolbar = QToolBar("Timebase")
        self.tb_toolbar.setObjectName("TimebaseToolbar")
        self.tb_toolbar.setMovable(True)
        self.tb_toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tb_toolbar.customContextMenuRequested.connect(self._toolbar_context_menu)
        self.addToolBarBreak()
        self.addToolBar(self.tb_toolbar)
        self.tb_toolbar.addWidget(QLabel("Timebase"))
        self.tb_cb = QComboBox()
        self.tb_cb.addItems(list(TIMEBASE_LABELS))
        self.tb_cb.setMaximumWidth(92)
        self.tb_cb.setCurrentText("1 ms/div")
        self.tb_cb.currentTextChanged.connect(self._on_tb_combo)
        self.tb_toolbar.addWidget(self.tb_cb)
        self.tb_all = QCheckBox("All")
        self.tb_all.setObjectName("tbAll")
        self.tb_all.setChecked(True)
        self.tb_all.setToolTip("All channels share one timebase. Uncheck to set ms/div on a subset.")
        self.tb_all.clicked.connect(self._on_tb_all_clicked)
        self.tb_toolbar.addWidget(self.tb_all)
        self.tb_ch = []
        self._tb_ch_actions = []
        for i in range(8):
            name = f"CH{i + 1}"
            box = QCheckBox(name)
            box.setObjectName(f"tbCh{i + 1}")
            box.setChecked(True)
            box.setStyleSheet(f"color: {CH_COLORS[name]}; font-weight: bold;")
            box.setToolTip(f"Include {name} when the Timebase dropdown is set")
            box.clicked.connect(lambda _on, idx=i: self._on_tb_channel_clicked(idx))
            action = self.tb_toolbar.addWidget(box)
            self.tb_ch.append(box)
            self._tb_ch_actions.append(action)
            if i >= 4:
                action.setVisible(False)
                box.hide()
        self.tb_badge_host = QWidget()
        badge_row = QHBoxLayout(self.tb_badge_host)
        badge_row.setContentsMargins(2, 0, 2, 0)
        badge_row.setSpacing(3)
        self.tb_badges = []
        for i in range(8):
            badge = QLabel("")
            badge.setObjectName(f"tbBadge{i + 1}")
            badge.hide()
            badge_row.addWidget(badge)
            self.tb_badges.append(badge)
        self.tb_unlocked = QLabel("Unlocked")
        self.tb_unlocked.setObjectName("tbUnlocked")
        self.tb_unlocked.setStyleSheet(
            "background: #9E6A03; color: #FFF8C5; font-weight: bold; padding: 1px 6px; border-radius: 3px;"
        )
        self.tb_unlocked.hide()
        badge_row.addWidget(self.tb_unlocked)
        self.tb_toolbar.addWidget(self.tb_badge_host)
        self.tb_toolbar.addSeparator()
        self.tb_toolbar.addWidget(QLabel("View"))
        self.view_mode_cb = QComboBox()
        self.view_mode_cb.setObjectName("viewModeCombo")
        self.view_mode_cb.addItem("Linked", MODE_LINKED)
        self.view_mode_cb.addItem("Split", MODE_LINKED_SPLIT)
        self.view_mode_cb.addItem("Unlocked", MODE_UNLOCKED)
        self.view_mode_cb.setMaximumWidth(100)
        self.view_mode_cb.setToolTip("Linked: one time axis. Split: overview + detail. Unlocked: per-channel ms/div.")
        self.view_mode_cb.currentIndexChanged.connect(self._on_view_mode_combo)
        self.tb_toolbar.addWidget(self.view_mode_cb)
        self.tb_toolbar.addSeparator()
        self.tb_toolbar.addWidget(QLabel("Monitors"))
        self.tb_toolbar.addWidget(self.monitor_cb)
        self.tb_toolbar.addSeparator()
        self.settings_panel_tb_btn = QPushButton("Panel")
        self.settings_panel_tb_btn.setObjectName("settingsPanelTimebaseBtn")
        self.settings_panel_tb_btn.setIcon(settings_panel_icon())
        self.settings_panel_tb_btn.setIconSize(QSize(16, 16))
        self.settings_panel_tb_btn.setMaximumWidth(68)
        self.settings_panel_tb_btn.setToolTip(self.settings_panel_btn.toolTip())
        self.settings_panel_tb_btn.clicked.connect(self._toggle_settings_panel_window)
        self.tb_toolbar.addWidget(self.settings_panel_tb_btn)
        self.tb_toolbar.setVisible(bool(self._toolbar_layout.get("timebase_row", True)))

    def _scroll(self, inner):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _make_dock(self, title, inner):
        dock = QDockWidget(title, self)
        dock.setObjectName(title)
        dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        dock.setWidget(self._scroll(inner) if title != "Graphing Meter" else inner)
        self._docks[title] = dock
        self._panel_widgets[title] = dock.widget()
        if title in RIGHT_SIDE_PANELS:
            bar = DockTitleBar(title, dock)
            bar.pop_out_requested.connect(lambda _checked=False, name=title: self._pop_out_panel(name))
            bar.close_requested.connect(dock.hide)
            dock.setTitleBarWidget(bar)
        return dock

    def _build_docks(self):
        self._build_controls_dock()
        self._build_channel_dock()
        self._build_trigger_dock()
        self._build_measure_dock()
        self._build_decoder_dock()
        self._build_reference_dock()
        self._build_meter_dock()
        self._build_guide_dock()

    def _build_controls_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addWidget(QLabel("Input"))
        self.hw_cb = QComboBox()
        self.hw_cb.blockSignals(True)
        self.hw_cb.addItems(list(SOURCES))
        self.hw_cb.setCurrentText(SOURCE_MICSIG)
        self.hw_cb.blockSignals(False)
        self.hw_cb.currentTextChanged.connect(self._on_hw_changed)
        lay.addWidget(self.hw_cb)
        self.plugins_btn = QPushButton("Plugins")
        self.plugins_btn.setToolTip("Arduino, Hantek 1008C, and the other local plugins")
        self.plugins_btn.clicked.connect(self._open_input_plugins_menu)
        lay.addWidget(self.plugins_btn)
        lay.addWidget(QLabel("Ring buffer"))
        row = QHBoxLayout()
        self.buf_cb = QComboBox()
        self.buf_cb.blockSignals(True)
        self.buf_cb.addItems(list(RING_CHOICES))
        self.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        self.buf_cb.blockSignals(False)
        self.buf_cb.currentTextChanged.connect(self._reset_ring_buffer)
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self._reset_ring_buffer)
        row.addWidget(self.buf_cb, stretch=1)
        row.addWidget(clear_btn)
        lay.addLayout(row)
        lay.addStretch(1)
        self._make_dock("Controls", inner)

    def _build_channel_dock(self):
        inner = QWidget()
        grid = QGridLayout(inner)
        headers = ("", "V/div", "Coup", "Probe", "Label")
        for col, text in enumerate(headers):
            grid.addWidget(QLabel(text), 0, col)
        self.ch_en, self.ch_vdiv, self.ch_coup, self.ch_probe, self.ch_label = [], [], [], [], []
        self._ch_row_widgets = []
        for i in range(8):
            name = f"CH{i + 1}"
            cb = QCheckBox(name)
            cb.setChecked(i == 0)
            cb.setStyleSheet(f"color: {CH_COLORS[name]}; font-weight: bold;")
            cb.toggled.connect(lambda on, idx=i: self._set_channel_enabled(idx, on))
            vd = QComboBox()
            vd.addItems(list(VDIV_LABELS))
            vd.blockSignals(True)
            vd.setCurrentText("5V")
            vd.blockSignals(False)
            vd.currentTextChanged.connect(self.push_settings)
            cp = QComboBox()
            cp.addItems(["DC", "AC", "GND"])
            cp.currentTextChanged.connect(self.push_settings)
            pr = QComboBox()
            pr.addItems(list(PROBE_SCALES.keys()))
            pr.setCurrentText("x1 (1:1)")
            pr.currentTextChanged.connect(self.push_settings)
            label = QLineEdit()
            label.setPlaceholderText("signal")
            grid.addWidget(cb, i + 1, 0)
            grid.addWidget(vd, i + 1, 1)
            grid.addWidget(cp, i + 1, 2)
            grid.addWidget(pr, i + 1, 3)
            grid.addWidget(label, i + 1, 4)
            self.ch_en.append(cb)
            self.ch_vdiv.append(vd)
            self.ch_coup.append(cp)
            self.ch_probe.append(pr)
            self.ch_label.append(label)
            self._ch_row_widgets.append((cb, vd, cp, pr, label))
            if i >= 4:
                for widget in (cb, vd, cp, pr, label):
                    widget.hide()
        self._make_dock("Channels & Probes", inner)

    def _build_trigger_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self.src_cb = QComboBox()
        self.src_cb.addItems(["CH1", "CH2", "CH3", "CH4"])
        self.src_cb.currentTextChanged.connect(self._on_trigger_source_changed)
        self.edge_cb = QComboBox()
        self.edge_cb.addItems(["Rising (r)", "Falling (f)", "Either (e)"])
        self.edge_cb.currentTextChanged.connect(self.push_settings)
        self.lvl_spin = QDoubleSpinBox()
        self.lvl_spin.setRange(-500.0, 500.0)
        self.lvl_spin.setSingleStep(0.2)
        self.lvl_spin.setDecimals(3)
        self.lvl_spin.setValue(1.0)
        self.lvl_spin.valueChanged.connect(self._on_level_spin)
        form = QFormLayout()
        form.addRow("Source", self.src_cb)
        form.addRow("Edge", self.edge_cb)
        form.addRow("Level", self.lvl_spin)
        lay.addLayout(form)
        lay.addWidget(QLabel("Trigger mode is on the toolbar. Drag the orange line to change level."))
        lay.addStretch(1)
        self._make_dock("Trigger", inner)

    def _build_measure_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        grid = QGridLayout()
        self.metric_checks = {}
        active = set(self.view.enabled_metrics)
        for index, name in enumerate(METRIC_NAMES):
            box = QCheckBox(name)
            box.setChecked(name in active)
            box.toggled.connect(self._on_metrics_changed)
            grid.addWidget(box, index // 3, index % 3)
            self.metric_checks[name] = box
        lay.addLayout(grid)
        row = QHBoxLayout()
        for label, handler in (
            ("All", lambda: self._set_metric_checks(METRIC_NAMES)),
            ("None", lambda: self._set_metric_checks(())),
            ("Default", lambda: self._set_metric_checks(("Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"))),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(handler)
            row.addWidget(btn)
        lay.addLayout(row)
        self._make_dock("Measurements", inner)

    def _build_decoder_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self.decoder_table = QTableWidget(0, 6)
        self.decoder_table.setHorizontalHeaderLabels(["Time", "Baud", "ID", "DLC", "Data", "Status"])
        self.decoder_table.verticalHeader().setVisible(False)
        self.decoder_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.decoder_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        lay.addWidget(self.decoder_table)
        self._make_dock("Decoder Table", inner)

    def _build_reference_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self.badge_word = QLabel("—")
        self.badge_word.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_detail = QLabel("No reference")
        self.badge_detail.setWordWrap(True)
        self.badge_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._paint_badge("—")
        lay.addWidget(self.badge_word)
        lay.addWidget(self.badge_detail)
        row = QHBoxLayout()
        for label, slot in (
            ("Save Ref", self._save_ref_dialog),
            ("Load Ref", self._load_ref_dialog),
            ("Clear", self._clear_reference),
            ("Verify", lambda: self._set_math("CH1 vs REF (Auto-Verify)")),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(slot)
            row.addWidget(btn)
        lay.addLayout(row)
        self.ref_notes = QLabel("Drop one or two waveforms on the scope to overlay them and compare.")
        self.ref_notes.setWordWrap(True)
        lay.addWidget(self.ref_notes)
        self.apply_settings_cb = QCheckBox("Apply settings from file")
        self.apply_settings_cb.setObjectName("applySettingsCheck")
        self.apply_settings_cb.setChecked(True)
        self.apply_settings_cb.setToolTip(
            "Copy timebase, V/div, coupling, probe, labels, and trigger from the dropped file. "
            "Live USB restarts on its own debounce; the window does not wait on the scope."
        )
        lay.addWidget(self.apply_settings_cb)
        show_row = QHBoxLayout()
        self.show_ref_a = QCheckBox("Ref A")
        self.show_ref_a.setObjectName("showRefA")
        self.show_ref_a.setChecked(True)
        self.show_ref_a.setStyleSheet("color: #FFAB40; font-weight: bold;")
        self.show_ref_a.toggled.connect(lambda on: self._on_ref_visible("A", on))
        self.show_ref_b = QCheckBox("Ref B")
        self.show_ref_b.setObjectName("showRefB")
        self.show_ref_b.setChecked(True)
        self.show_ref_b.setStyleSheet("color: #82B1FF; font-weight: bold;")
        self.show_ref_b.toggled.connect(lambda on: self._on_ref_visible("B", on))
        show_row.addWidget(self.show_ref_a)
        show_row.addWidget(self.show_ref_b)
        lay.addLayout(show_row)
        lay.addWidget(QLabel("Auto math"))
        self.compare_preset = QComboBox()
        self.compare_preset.setObjectName("comparePreset")
        self.compare_preset.addItems(list(COMPARE_PRESETS))
        self.compare_preset.setToolTip(COMPARE_PRESET_TIPS["Off"])
        self.compare_preset.currentTextChanged.connect(self._set_compare_preset)
        lay.addWidget(self.compare_preset)
        presets = QGridLayout()
        self._preset_buttons = {}
        preset_buttons = (
            ("A−B", "Raw Diff (A-B)"),
            ("|A−B|", "Abs Error |A-B|"),
            ("Align V", "Aligned Voltage Error"),
            ("Timing", "Timing / Edge Error"),
            ("Tol", "Envelope / Tolerance Check"),
        )
        for index, (label, preset) in enumerate(preset_buttons):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setToolTip(COMPARE_PRESET_TIPS[preset])
            btn.clicked.connect(lambda checked, mode=preset: self._set_compare_preset(mode if checked else "Off"))
            presets.addWidget(btn, index // 3, index % 3)
            self._preset_buttons[preset] = btn
        lay.addLayout(presets)
        form = QFormLayout()
        self.compare_source_a = QComboBox()
        self.compare_source_a.setObjectName("compareSourceA")
        self.compare_source_a.addItems(list(COMPARE_SOURCES))
        self.compare_source_a.setCurrentText("CH1")
        self.compare_source_a.currentTextChanged.connect(lambda _t: self._redisplay())
        self.compare_source_b = QComboBox()
        self.compare_source_b.setObjectName("compareSourceB")
        self.compare_source_b.addItems(list(COMPARE_SOURCES))
        self.compare_source_b.setCurrentText("Ref A")
        self.compare_source_b.currentTextChanged.connect(lambda _t: self._redisplay())
        form.addRow("A", self.compare_source_a)
        form.addRow("B", self.compare_source_b)
        lay.addLayout(form)
        tol_row = QHBoxLayout()
        self.tol_percent = QDoubleSpinBox()
        self.tol_percent.setObjectName("tolPercent")
        self.tol_percent.setRange(0.1, 100.0)
        self.tol_percent.setDecimals(1)
        self.tol_percent.setValue(10.0)
        self.tol_percent.setSuffix(" % Vpp")
        self.tol_percent.setToolTip("Flag |ΔV| beyond this fraction of the larger waveform's peak to peak")
        self.tol_percent.valueChanged.connect(lambda _v: self._redisplay())
        self.tol_abs_cb = QCheckBox("Absolute")
        self.tol_abs_cb.setObjectName("tolAbsolute")
        self.tol_abs_cb.setToolTip("Use a fixed volt band instead of a percent of Vpp")
        self.tol_volts = QDoubleSpinBox()
        self.tol_volts.setObjectName("tolVolts")
        self.tol_volts.setRange(0.001, 500.0)
        self.tol_volts.setDecimals(3)
        self.tol_volts.setValue(0.5)
        self.tol_volts.setSuffix(" V")
        self.tol_volts.setEnabled(False)
        self.tol_volts.valueChanged.connect(lambda _v: self._redisplay())
        self.tol_abs_cb.toggled.connect(self.tol_volts.setEnabled)
        self.tol_abs_cb.toggled.connect(self.tol_percent.setDisabled)
        self.tol_abs_cb.toggled.connect(lambda _on: self._redisplay())
        tol_row.addWidget(self.tol_percent)
        tol_row.addWidget(self.tol_abs_cb)
        tol_row.addWidget(self.tol_volts)
        lay.addLayout(tol_row)
        self.compare_summary = QLabel("Comparison is off.")
        self.compare_summary.setObjectName("compareSummary")
        self.compare_summary.setWordWrap(True)
        self.compare_summary.setTextFormat(Qt.TextFormat.RichText)
        self.compare_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.compare_summary)
        lay.addStretch(1)
        self._make_dock("Reference / Auto-Verify", inner)

    def _build_meter_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        row = QHBoxLayout()
        row.addWidget(QLabel("Trace"))
        self.meter_param = QComboBox()
        self.meter_param.addItems(["Mean", "RMS", "High", "Low", "Vpp", "Duty %"])
        self.meter_param.currentTextChanged.connect(lambda _t: self.meter.reset_history())
        row.addWidget(self.meter_param)
        lay.addLayout(row)
        self.meter = GraphingMeterView()
        lay.addWidget(self.meter, stretch=1)
        self.meter_readout = QLabel("Waiting for CH1")
        lay.addWidget(self.meter_readout)
        self._make_dock("Graphing Meter", inner)

    def _build_guide_dock(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self.guide = QTextBrowser()
        self.guide.setOpenExternalLinks(False)
        self.guide.setHtml("<p>Select a test from the <b>Tests</b> menu. The hookup, accessories, and what to look for show up here.</p>")
        lay.addWidget(self.guide)
        self._make_dock("Test Guide / Hookup", inner)

    def _install_docks(self):
        right = ["Controls", "Channels & Probes", "Trigger", "Measurements", "Reference / Auto-Verify"]
        bottom = ["Decoder Table", "Graphing Meter", "Test Guide / Hookup"]
        for name in right:
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._docks[name])
        for name in right[1:]:
            self.tabifyDockWidget(self._docks[right[0]], self._docks[name])
        for name in bottom:
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._docks[name])
        for name in bottom[1:]:
            self.tabifyDockWidget(self._docks[bottom[0]], self._docks[name])
        for dock in self._docks.values():
            dock.setFloating(False)
            dock.hide()

    def _build_menus(self):
        bar = self.menuBar()
        self._build_file_menu(bar.addMenu("File"))
        self._build_edit_menu(bar.addMenu("Edit"))
        self._build_view_menu(bar.addMenu("View"))
        self._build_plugins_menu(bar.addMenu("Plugins"))
        self.tests_menu = bar.addMenu("Tests")
        self._build_math_menu(bar.addMenu("Math && Decoders"))
        self._build_tools_menu(bar.addMenu("Tools"))
        self._build_help_menu(bar.addMenu("Help"))
        self._rebuild_tests_menu()

    def _build_file_menu(self, menu):
        new_act = QAction("New Session", self)
        new_act.setShortcut(QKeySequence.StandardKey.New)
        new_act.triggered.connect(self.new_session)
        open_act = QAction("Open Capture…", self)
        open_act.setShortcut(QKeySequence.StandardKey.Open)
        open_act.triggered.connect(self._open_capture)
        load_ref = QAction("Load Reference Waveform(s)…", self)
        load_ref.triggered.connect(self._load_ref_dialog)
        clear_ref = QAction("Clear Reference Waveforms", self)
        clear_ref.triggered.connect(self._clear_reference)
        save_act = QAction("Save Capture…", self)
        save_act.setShortcut(QKeySequence.StandardKey.Save)
        save_act.triggered.connect(self._save_capture)
        shot_act = QAction("Save Screenshot…", self)
        shot_act.triggered.connect(self._save_screenshot)
        quit_act = QAction("Exit", self)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        menu.addAction(new_act)
        menu.addAction(open_act)
        menu.addAction(load_ref)
        menu.addAction(clear_ref)
        menu.addAction(save_act)
        menu.addAction(shot_act)
        menu.addSeparator()
        menu.addAction(quit_act)

    def _build_edit_menu(self, menu):
        copy_img = QAction("Copy Plot as Image", self)
        copy_img.setShortcut(QKeySequence("Ctrl+Shift+C"))
        copy_img.triggered.connect(self._copy_plot)
        copy_txt = QAction("Copy Data as Text", self)
        copy_txt.setShortcut(QKeySequence("Ctrl+Shift+D"))
        copy_txt.triggered.connect(self._copy_data)
        notes = QAction("Notes / Vehicle && Customer Details…", self)
        notes.triggered.connect(self._edit_notes)
        menu.addAction(copy_img)
        menu.addAction(copy_txt)
        menu.addSeparator()
        menu.addAction(notes)

    def _build_view_menu(self, menu):
        reset = QAction("Default Workspace", self)
        reset.triggered.connect(self.apply_default_workspace)
        menu.addAction(reset)
        panels = menu.addMenu("Panels")
        for name in PANEL_NAMES:
            panels.addAction(self._docks[name].toggleViewAction())
        menu.addSeparator()
        self.act_rulers = QAction("Rulers", self)
        self.act_rulers.setCheckable(True)
        self.act_rulers.toggled.connect(self._on_rulers_toggled)
        self.act_grid = QAction("Grid", self)
        self.act_grid.setCheckable(True)
        self.act_grid.setChecked(True)
        self.act_grid.toggled.connect(lambda on: self.view.showGrid(x=bool(on), y=bool(on), alpha=0.25))
        self.act_hires = QAction("Hi-Res Display", self)
        self.act_hires.setCheckable(True)
        self.act_hires.setChecked(False)
        self.act_hires.setToolTip(
            "Display-only boxcar average for a quieter trace. "
            "Measurements, cursors, and saved captures stay on the raw samples. "
            "Leave this off to keep peak-detect drawing of every narrow spike."
        )
        self.act_hires.toggled.connect(self._on_hires_toggled)
        self.act_pan = QAction("Timebase Slider + Pan", self)
        self.act_pan.setCheckable(True)
        self.act_pan.setChecked(True)
        self.act_pan.toggled.connect(self.pan_bar.setVisible)
        self.act_full = QAction("Full Screen", self)
        self.act_full.setCheckable(True)
        self.act_full.setShortcut(QKeySequence("F11"))
        self.act_full.toggled.connect(self._toggle_fullscreen)
        menu.addAction(self.act_rulers)
        menu.addAction(self.act_grid)
        menu.addAction(self.act_hires)
        menu.addAction(self.act_pan)
        menu.addSeparator()
        layout_menu = menu.addMenu("8-Channel Layout")
        self._layout_group = QActionGroup(self)
        self._layout_group.setExclusive(True)
        self._layout_actions = {}
        for mode in LAYOUT_MODES:
            act = QAction(mode, self)
            act.setCheckable(True)
            act.setChecked(mode == LAYOUT_OVERLAY)
            act.setData(mode)
            self._layout_group.addAction(act)
            layout_menu.addAction(act)
            self._layout_actions[mode] = act
        self._layout_group.triggered.connect(lambda act: self._set_layout_mode(str(act.data())))
        self.act_popout = QAction("Pop Out CH5–CH8 Window", self)
        self.act_popout.triggered.connect(self._pop_out_high_channels)
        menu.addAction(self.act_popout)
        channel_monitors = menu.addMenu("Channel monitors")
        self._channel_monitor_group = QActionGroup(self)
        self._channel_monitor_group.setExclusive(True)
        self._channel_monitor_actions = {}
        for key in (PRESET_ALL_ONE, PRESET_2_2_SIDE, PRESET_2_2_STACK, PRESET_1_3):
            act = QAction(PRESET_LABELS[key], self)
            act.setCheckable(True)
            act.setChecked(key == PRESET_ALL_ONE)
            act.setData(key)
            self._channel_monitor_group.addAction(act)
            channel_monitors.addAction(act)
            self._channel_monitor_actions[key] = act
        self._channel_monitor_group.triggered.connect(
            lambda act: self._apply_monitor_channel_preset(str(act.data()))
        )
        preset_menu = menu.addMenu("Monitor Layout")
        self._preset_group = QActionGroup(self)
        self._preset_group.setExclusive(True)
        for preset in LAYOUT_PRESETS:
            act = QAction(preset, self)
            act.setCheckable(True)
            act.setChecked(preset == PRESET_SINGLE)
            act.setData(preset)
            self._preset_group.addAction(act)
            preset_menu.addAction(act)
        self._preset_group.triggered.connect(lambda act: self._apply_monitor_preset(str(act.data())))
        menu.addSeparator()
        mode_menu = menu.addMenu("Time View")
        self._view_mode_group = QActionGroup(self)
        self._view_mode_group.setExclusive(True)
        self._view_mode_actions = {}
        for label, mode in (("Linked", MODE_LINKED), ("Split overview + detail", MODE_LINKED_SPLIT), ("Unlocked per-channel", MODE_UNLOCKED)):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(mode == MODE_LINKED)
            act.setData(mode)
            self._view_mode_group.addAction(act)
            mode_menu.addAction(act)
            self._view_mode_actions[mode] = act
        self._view_mode_group.triggered.connect(lambda act: self._set_view_mode(str(act.data())))
        views_menu = menu.addMenu("View Layouts")
        self._views_menu = views_menu
        self._rebuild_views_menu()
        save_view = QAction("Save Current Layout…", self)
        save_view.triggered.connect(self._save_view_layout)
        load_view = QAction("Load Layout File…", self)
        load_view.triggered.connect(self._load_view_layout_dialog)
        menu.addAction(save_view)
        menu.addAction(load_view)
        customize = QAction("Customize Toolbar…", self)
        customize.triggered.connect(self._customize_toolbar)
        menu.addAction(customize)
        self.act_settings_popout = QAction("Settings panel in separate window", self)
        self.act_settings_popout.setCheckable(True)
        self.act_settings_popout.setToolTip(
            "Move Channels & Probes into its own window so the waveform keeps the full width."
        )
        self.act_settings_popout.toggled.connect(self._on_settings_popout_toggled)
        menu.addAction(self.act_settings_popout)
        self.act_settings_toggle = QAction(
            f"Show settings panel window ({TOGGLE_SHORTCUT})", self
        )
        self.act_settings_toggle.setShortcut(QKeySequence(TOGGLE_SHORTCUT))
        self.act_settings_toggle.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.act_settings_toggle.setToolTip(
            f"Bring the popped-out settings panel to the front, or hide it and return to the scope ({TOGGLE_SHORTCUT})."
        )
        self.act_settings_toggle.triggered.connect(self._toggle_settings_panel_window)
        menu.addAction(self.act_settings_toggle)
        self.addAction(self.act_settings_toggle)
        menu.addSeparator()
        menu.addAction(self.act_full)

    def _rebuild_views_menu(self):
        menu = getattr(self, "_views_menu", None)
        if menu is None:
            return
        menu.clear()
        presets = list_view_presets()
        if not presets:
            empty = QAction("No layouts yet", self)
            empty.setEnabled(False)
            menu.addAction(empty)
            return
        for name, path, _layout in presets:
            act = QAction(name, self)
            act.triggered.connect(lambda _checked=False, item=path: self._apply_view_preset_path(item))
            menu.addAction(act)

    def _build_math_menu(self, menu):
        math_menu = menu.addMenu("Math Channel")
        self._math_group = QActionGroup(self)
        self._math_group.setExclusive(True)
        for mode in MATH_MODES:
            act = QAction(mode, self)
            act.setCheckable(True)
            act.setData(mode)
            act.setChecked(mode == "Off")
            self._math_group.addAction(act)
            math_menu.addAction(act)
        self._math_group.triggered.connect(lambda act: self._set_math(str(act.data()), redisplay=True))
        menu.addSeparator()
        compare_menu = menu.addMenu("Waveform Compare")
        self._compare_group = QActionGroup(self)
        self._compare_group.setExclusive(True)
        for preset in COMPARE_PRESETS:
            act = QAction(preset, self)
            act.setCheckable(True)
            act.setData(preset)
            act.setChecked(preset == "Off")
            act.setToolTip(COMPARE_PRESET_TIPS.get(preset, ""))
            self._compare_group.addAction(act)
            compare_menu.addAction(act)
        self._compare_group.triggered.connect(lambda act: self._set_compare_preset(str(act.data())))
        self.act_lp = QAction("Low-Pass Filter", self)
        self.act_lp.setCheckable(True)
        self.act_lp.toggled.connect(lambda _on: self._redisplay())
        menu.addAction(self.act_lp)
        menu.addSeparator()
        dec_menu = menu.addMenu("Serial Decoding")
        self._dec_group = QActionGroup(self)
        self._dec_group.setExclusive(True)
        submenus = {}
        for label, proto, baud in DECODER_CHOICES:
            act = QAction(label, self)
            act.setCheckable(True)
            act.setData(_decoder_token(proto, baud))
            act.setChecked(proto == "Off")
            self._dec_group.addAction(act)
            if proto in ("LIN", "UART"):
                if proto not in submenus:
                    submenus[proto] = dec_menu.addMenu(proto)
                submenus[proto].addAction(act)
            else:
                dec_menu.addAction(act)
        self._dec_group.triggered.connect(self._on_decoder_action)

    def _build_tools_menu(self, menu):
        src = menu.addMenu("Input Source")
        self._src_menu = src
        self._fill_input_source_menu()

        ring = menu.addMenu("Ring Buffer")
        self._ring_group = QActionGroup(self)
        self._ring_group.setExclusive(True)
        for name in RING_CHOICES:
            act = QAction(name, self)
            act.setCheckable(True)
            act.setChecked(name == self.buf_cb.currentText())
            self._ring_group.addAction(act)
            ring.addAction(act)
        self._ring_group.triggered.connect(lambda act: self.buf_cb.setCurrentText(act.text()))
        menu.addSeparator()
        zero_cal = QAction("Zero Calibrate (ground inputs after warm-up)", self)
        zero_cal.triggered.connect(self._zero_calibrate_hantek)
        menu.addAction(zero_cal)
        menu.addSeparator()
        prefs = QAction("Preferences…", self)
        prefs.triggered.connect(self._edit_preferences)
        menu.addAction(prefs)

    def _build_help_menu(self, menu):
        guide = QAction("User Guide", self)
        guide.triggered.connect(self._show_user_guide)
        about = QAction("About", self)
        about.triggered.connect(self._show_about)
        shortcuts = QAction("Keyboard Shortcuts", self)
        shortcuts.triggered.connect(self._show_shortcuts)
        menu.addAction(guide)
        menu.addAction(shortcuts)
        self.act_tips = QAction("Don't show tips again", self)
        self.act_tips.setCheckable(True)
        self.act_tips.setChecked(tips_disabled(self._qs))
        self.act_tips.toggled.connect(self._on_tips_pref)
        menu.addAction(self.act_tips)
        menu.addAction(about)

    def _rebuild_tests_menu(self):
        menu = self.tests_menu
        menu.clear()
        grouped = self.registry.by_category()
        for category in CATEGORIES:
            tests = grouped.get(category, [])
            cat_menu = menu.addMenu(category)
            if not tests:
                empty = QAction("No tests yet", self)
                empty.setEnabled(False)
                cat_menu.addAction(empty)
                continue
            by_sub = {}
            for test in tests:
                by_sub.setdefault(test.subcategory or "", []).append(test)
            nest = len(by_sub) > 1
            for sub, items in by_sub.items():
                parent = cat_menu.addMenu(sub) if nest and sub else cat_menu
                for test in items:
                    act = QAction(test.title, self)
                    act.triggered.connect(lambda _checked=False, item=test: self.apply_guided_test(item))
                    parent.addAction(act)
        menu.addSeparator()
        library = QAction("Test Library…", self)
        library.triggered.connect(self._open_library)
        self.act_guide = self._docks["Test Guide / Hookup"].toggleViewAction()
        self.act_guide.setText("Show Test Guide")
        save = QAction("Save Current Setup as Test…", self)
        save.triggered.connect(self._save_setup_as_test)
        menu.addAction(library)
        menu.addAction(self.act_guide)
        menu.addAction(save)

    def _build_statusbar(self):
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.statusBar().addWidget(self.status_lbl, 1)
        self._refresh_status()

    def _restore_layout(self):
        state = self._qs.value("windowState")
        if state:
            self.restoreGeometry(self._qs.value("geometry"))
            self.restoreState(state)
            self.pan_bar.setVisible(self._qs.value("panBar", True) in (True, "true", "1", 1))
            self.act_pan.setChecked(self.pan_bar.isVisible())
            grid_on = self._qs.value("grid", True) in (True, "true", "1", 1)
            self.act_grid.setChecked(grid_on)
            self.view.showGrid(x=grid_on, y=grid_on, alpha=0.25)
            rulers = self._qs.value("rulers", False) in (True, "true", "1", 1)
            self.act_rulers.setChecked(rulers)
            self.view.set_rulers_visible(rulers)
            hires = self._qs.value("hires", False) in (True, "true", "1", 1)
            self.act_hires.setChecked(hires)
            self.view.set_hires_display(hires)
        else:
            self.view.showGrid(x=True, y=True, alpha=0.25)

    # ----- layout -------------------------------------------------------
    def apply_default_workspace(self):
        self._qs.remove("geometry")
        self._qs.remove("windowState")
        self._qs.remove("panBar")
        self._qs.remove("grid")
        self._qs.remove("rulers")
        self._qs.remove("hires")
        if self.isFullScreen():
            self.act_full.setChecked(False)
        self._install_docks()
        self.toolbar.show()
        if hasattr(self, "tb_toolbar"):
            self.tb_toolbar.show()
        self.menuBar().show()
        self.pan_bar.setVisible(True)
        self.act_pan.setChecked(True)
        self.act_grid.setChecked(True)
        self.view.showGrid(x=True, y=True, alpha=0.25)
        self.act_rulers.setChecked(False)
        self.view.set_rulers_visible(False)
        self.act_hires.setChecked(False)
        self.view.set_hires_display(False)
        self.resize(1360, 820)
        self._close_popout()
        self._dock_all_panels()
        self._set_layout_mode(LAYOUT_OVERLAY)
        self._apply_monitor_preset(PRESET_SINGLE)
        self._lock_all_timebases()
        self._set_view_mode(MODE_LINKED)
        self._status = "Default workspace"
        self._refresh_status()

    def _toggle_fullscreen(self, on):
        if on and not self.isFullScreen():
            self.showFullScreen()
        elif not on and self.isFullScreen():
            self.showNormal()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "act_full"):
            if self.act_full.isChecked() != self.isFullScreen():
                self.act_full.blockSignals(True)
                self.act_full.setChecked(self.isFullScreen())
                self.act_full.blockSignals(False)
        super().changeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "battery_gauge"):
            self.battery_gauge.setGeometry(0, 0, self.width(), GAUGE_HEIGHT)
            self.battery_gauge.raise_()
        self._fit_toolbar()
        if hasattr(self, "view"):
            self.view._place_hud_overlay()

    def _fit_toolbar(self):
        """Keep Run through Compare on the bar instead of the overflow menu."""
        if not hasattr(self, "toolbar"):
            return
        compact = self.width() < 1500
        tag = getattr(self, "brand_tagline", None)
        if tag is not None:
            # The tagline stays in the window title when the toolbar is tight.
            tag.setVisible(not compact)
            self.setWindowTitle(
                "Car Computer Electric — Think Different — Diagnostic Oscilloscope"
            )
        if hasattr(self, "tb_cb"):
            self.tb_cb.setMaximumWidth(78 if compact else 92)
        if hasattr(self, "screen_vdiv_cb"):
            self.screen_vdiv_cb.setMaximumWidth(72 if compact else 92)
        if hasattr(self, "compare_preset_tb"):
            self.compare_preset_tb.setMaximumWidth(80 if compact else 124)
        if hasattr(self, "monitor_cb"):
            self.monitor_cb.setMaximumWidth(96 if compact else 118)
        if hasattr(self, "save_layout_btn"):
            self.save_layout_btn.setText("Save" if compact else "Save Layout")
        if hasattr(self, "load_layout_btn"):
            self.load_layout_btn.setText("Load Lay" if compact else "Load Layout")
        if hasattr(self, "compare_mode_host"):
            label = self.compare_mode_host.findChild(QLabel)
            if label is not None:
                label.setVisible(not compact)
        if hasattr(self, "mode_cb"):
            self.mode_cb.setMaximumWidth(78 if compact else 110)
        if hasattr(self, "tb_ch"):
            for i, box in enumerate(self.tb_ch):
                box.setMaximumWidth(36 if compact else 42)
        for name in ("split_btn", "unlocked_btn", "compare_btn", "save_layout_btn", "load_layout_btn", "edit_toolbar_btn"):
            btn = getattr(self, name, None)
            if btn is None:
                continue
            btn.setStyleSheet("padding: 3px 5px; font-size: 11px;" if compact else "padding: 4px 7px;")

    def _save_layout(self):
        self._qs.setValue("geometry", self.saveGeometry())
        self._qs.setValue("windowState", self.saveState())
        self._qs.setValue("panBar", self.pan_bar.isVisible())
        self._qs.setValue("grid", self.act_grid.isChecked())
        self._qs.setValue("rulers", self.act_rulers.isChecked())
        self._qs.setValue("hires", self.act_hires.isChecked())
        self._qs.setValue("input_source", self.hw_cb.currentText())
        self._save_popped_panels()
        for key, field in (("notes_customer", "customer"), ("notes_vehicle", "vehicle"), ("notes_vin", "vin"), ("notes_body", "notes")):
            self._qs.setValue(key, self.session_notes.get(field, ""))
        self._qs.sync()

    # ----- acquisition --------------------------------------------------
    def _all_workers(self):
        return (
            self.usb_worker, self.sim_worker, self.stm_worker,
            self.hantek_worker, self.hantek_sim_worker,
        )

    def active_worker(self):
        name = self.hw_cb.currentText()
        if name.startswith("Hantek 1008C (Sim)"):
            return self.hantek_sim_worker
        if name.startswith("Hantek 1008C"):
            return self.hantek_worker
        if name.startswith("Custom STM32"):
            return self.stm_worker
        if name.startswith("Simulator"):
            return self.sim_worker
        return self.usb_worker

    def _note_plugin_use(self, plugin_id):
        from plugin_sources import note_plugin_use
        note_plugin_use(self._qs, plugin_id)

    def _ensure_source_item(self, name):
        if self.hw_cb.findText(name) < 0:
            self.hw_cb.blockSignals(True)
            self.hw_cb.addItem(name)
            self.hw_cb.blockSignals(False)

    def _trim_plugin_sources(self):
        current = self.hw_cb.currentText()
        self.hw_cb.blockSignals(True)
        for name in (SOURCE_HANTEK, SOURCE_HANTEK_SIM):
            index = self.hw_cb.findText(name)
            if index >= 0 and name != current:
                self.hw_cb.removeItem(index)
        self.hw_cb.blockSignals(False)

    def _sync_source_checks(self):
        current = self.hw_cb.currentText()
        if hasattr(self, "_src_group"):
            for act in self._src_group.actions():
                act.setChecked(act.text() == current or (
                    act.text() == "Hantek 1008C" and is_hantek_source(current)
                ))

    def select_input_source(self, name):
        """Select a core source, or route a Hantek name to the Hantek plugin."""
        from plugin_sources import HANTEK_PLUGIN_ID, resolve_source_name

        resolved = resolve_source_name(name)
        if not resolved:
            return False
        if is_hantek_source(resolved):
            record = self.plugin_host.get(HANTEK_PLUGIN_ID)
            if record is None or record.error:
                self._status = "Hantek 1008C plugin is not available."
                self._refresh_status()
                return False
            if not record.enabled:
                self.plugin_host.set_enabled(HANTEK_PLUGIN_ID, True)
            self._note_plugin_use(HANTEK_PLUGIN_ID)
            self._ensure_source_item(resolved)
        elif resolved not in SOURCES and self.hw_cb.findText(resolved) < 0:
            self._status = f"Unknown input source: {name}"
            self._refresh_status()
            return False
        if self.hw_cb.currentText() != resolved:
            self.hw_cb.setCurrentText(resolved)
        else:
            self._apply_source_channel_mode(resolved)
            self._sync_source_checks()
        self._qs.setValue("input_source", self.hw_cb.currentText())
        return is_hantek_source(self.hw_cb.currentText()) or self.hw_cb.currentText() == resolved

    def _restore_input_source(self):
        saved = self._qs.value("input_source", "")
        if isinstance(saved, str) and saved.strip():
            self.select_input_source(saved)

    def _fill_input_source_menu(self):
        from plugin_sources import ordered_plugins

        menu = getattr(self, "_src_menu", None)
        if menu is None:
            return
        menu.clear()
        self._src_group = QActionGroup(self)
        self._src_group.setExclusive(True)
        current = self.hw_cb.currentText()
        for name in SOURCES:
            act = QAction(name, self)
            act.setCheckable(True)
            act.setChecked(name == current)
            self._src_group.addAction(act)
            menu.addAction(act)
            act.triggered.connect(lambda _checked=False, source=name: self.select_input_source(source))
        menu.addSeparator()
        plugins = menu.addMenu("Plugins")
        self._src_plugins_menu = plugins
        for record in ordered_plugins(self.plugin_host.records, self._qs):
            if record.manifest.id == "hantek-1008c":
                hantek = plugins.addMenu("Hantek 1008C")
                for source in record.manifest.device_sources or (SOURCE_HANTEK, SOURCE_HANTEK_SIM):
                    act = QAction(source, self)
                    act.setCheckable(True)
                    act.setChecked(source == current)
                    self._src_group.addAction(act)
                    hantek.addAction(act)
                    act.triggered.connect(lambda _checked=False, chosen=source: self.select_input_source(chosen))
                continue
            act = QAction(record.manifest.name, self)
            act.triggered.connect(
                lambda _checked=False, plugin_id=record.manifest.id: self._choose_plugin_from_input(plugin_id)
            )
            plugins.addAction(act)

    def _open_input_plugins_menu(self):
        from PyQt6.QtWidgets import QMenu
        from plugin_sources import ordered_plugins

        popup = QMenu(self)
        plugins = popup.addMenu("Plugins")
        current = self.hw_cb.currentText()
        for record in ordered_plugins(self.plugin_host.records, self._qs):
            if record.manifest.id == "hantek-1008c":
                hantek = plugins.addMenu("Hantek 1008C")
                for source in record.manifest.device_sources or (SOURCE_HANTEK, SOURCE_HANTEK_SIM):
                    act = hantek.addAction(source)
                    act.setCheckable(True)
                    act.setChecked(source == current)
                    act.triggered.connect(
                        lambda _checked=False, chosen=source: self.select_input_source(chosen)
                    )
                continue
            act = plugins.addAction(record.manifest.name)
            act.triggered.connect(
                lambda _checked=False, plugin_id=record.manifest.id: self._choose_plugin_from_input(plugin_id)
            )
        popup.exec(self.plugins_btn.mapToGlobal(self.plugins_btn.rect().bottomLeft()))

    def _choose_plugin_from_input(self, plugin_id):
        self._note_plugin_use(plugin_id)
        record = self.plugin_host.get(plugin_id)
        if record is None or record.error:
            self._status = "That plugin is not available."
            self._refresh_status()
            return
        if not record.enabled:
            self.plugin_host.set_enabled(plugin_id, True)
            self._sync_plugin_menu()
        if plugin_id == "arduino-bench-verifier":
            self._open_arduino_verifier()
        elif plugin_id == "can-bus":
            self._open_can_plugin()
        elif plugin_id == "battery-starting-charging":
            self._open_battery_test()
        elif plugin_id == "hantek-1008c":
            self.select_input_source(SOURCE_HANTEK)
        else:
            self._status = record.manifest.name
            self._refresh_status()
        self._fill_input_source_menu()

    def _on_hw_changed(self, _text):
        # processEvents() while waiting can deliver another source change.
        # Ignore the nested call; start_acq() below reads the combo again.
        if self._hw_switching:
            return
        self._hw_switching = True
        try:
            was = any(worker.isRunning() for worker in self._all_workers())
            self._shutdown_workers()
            self._wait_workers(1000)
            self._apply_source_channel_mode(self.hw_cb.currentText())
            self._sync_source_checks()
            self._trim_plugin_sources()
            if hasattr(self, "battery_gauge"):
                self.battery_gauge.clear()
                self._reset_battery_protection()
            if was:
                self.start_acq()
        finally:
            self._hw_switching = False

    def push_settings(self, *_args):
        slope_i = min(2, max(0, self.edge_cb.currentIndex()))
        cfg = {
            "sim_signal": self._sim_signal,
            "vdiv": [box.currentText() for box in self.ch_vdiv],
            "coupling": [box.currentText() for box in self.ch_coup],
            "enabled": [box.isChecked() for box in self.ch_en],
            "probe": [PROBE_SCALES[box.currentText()] for box in self.ch_probe],
            "triggersource": self.src_cb.currentText(),
            "triggerslope": ["r", "f", "e"][slope_i],
            "triggerlevel": self.lvl_spin.value(),
            "device_mode": self.mode_cb.currentText(),
            "timebase": self.tb_cb.currentText().replace("/div", "").replace(" ", ""),
        }
        hardware = (
            tuple(cfg["vdiv"]),
            tuple(cfg["coupling"]),
            tuple(cfg["enabled"]),
            cfg["timebase"],
            cfg["device_mode"],
            cfg["triggersource"],
            cfg["triggerslope"],
            round(float(cfg["triggerlevel"]), 4),
        )
        if hardware != getattr(self, "_hardware_sig", None):
            self._hardware_sig = hardware
            self._capture_gen = int(getattr(self, "_capture_gen", 0)) + 1
            self._capture_vdiv = list(cfg["vdiv"])
            # A V/div, coupling, or timebase change must not stitch samples
            # captured on the previous range onto the new one. Trigger-only
            # changes keep the ring.
            scale_changed = (
                getattr(self, "_scale_sig", None) is None
                or hardware[:4] != self._scale_sig
            )
            self._scale_sig = hardware[:4]
            if scale_changed and self._acquisition_running():
                self._reset_ring_buffer()
                self._note_waiting_for_capture()
        # One generation for every worker. The worker must not invent its own,
        # or init plus start_acq leaves applied_gen ahead of the window and
        # every live frame is dropped.
        cfg["capture_gen"] = int(getattr(self, "_capture_gen", 0))
        for worker in self._all_workers():
            worker.update_settings(cfg)

    def start_acq(self):
        recheck = self._battery_run_lockout()
        self.push_settings()
        worker = self.active_worker()
        if worker.isRunning():
            # Stop only paused the worker. Resume the warm session instead of
            # waiting for a teardown that would drop this Run click.
            resume = getattr(worker, "resume", None)
            if resume is not None:
                resume()
            else:
                worker.running = True
            if hasattr(worker, "paused"):
                worker.paused = False
        else:
            # Arm before start() so stop() during thread startup is not undone
            # by run() forcing the flag back on.
            worker.running = True
            if hasattr(worker, "paused"):
                worker.paused = False
            # shutdown() latches _quit/_shutdown. A later Run must clear that
            # before the thread starts, and run() must not clear it again or a
            # shutdown that arrives before run() begins is lost.
            if hasattr(worker, "_quit"):
                worker._quit = False
            if hasattr(worker, "_shutdown"):
                worker._shutdown = False
            worker.start()
        if recheck:
            # Pause stops EP4 battery polls, so Run after a 10% stop starts a
            # short recheck. The next reading either clears the lockout or
            # stops capture again.
            self._battery_recheck = True
            self._status = "Checking scope battery before run…"
            self._refresh_status()
            self._show_run_locked_notice()

    def _capture_is_live(self):
        worker = self.active_worker()
        if not worker.isRunning() or not getattr(worker, "running", False):
            return False
        return not bool(getattr(worker, "paused", False))

    def toggle_run_stop(self):
        if self._capture_is_live():
            self.stop_acq()
        else:
            self.start_acq()

    def _nav_settings(self):
        from nav_keys import load_nav_settings
        return load_nav_settings(self._qs)

    def _nav_accel(self):
        from nav_keys import TapAccelerator
        settings = self._nav_settings()
        accel = getattr(self, "_nav_taps", None)
        if accel is None:
            accel = TapAccelerator()
            self._nav_taps = accel
        accel.quick_tap_ms = settings["quick_tap_ms"]
        accel.accel_factor = settings["accel_factor"]
        accel.accel_max = settings["accel_max"]
        return accel

    def _handle_nav_key(self, key, fine):
        """Zoom or pan a stopped capture. Live capture ignores the arrow keys."""
        if self._capture_is_live() or self._last_traces is None:
            return False
        from nav_keys import zoom_multiplier
        settings = self._nav_settings()
        now_ms = time.monotonic() * 1000.0
        if key == Qt.Key.Key_Up:
            action = "zoom_in"
        elif key == Qt.Key.Key_Down:
            action = "zoom_out"
        elif key == Qt.Key.Key_Left:
            action = "pan_left"
        else:
            action = "pan_right"
        accel = self._nav_accel().multiplier(action, now_ms)
        if action.startswith("zoom"):
            step = settings["zoom_fine_step"] if fine else settings["zoom_step"]
            center = self.view.cursor_time()
            if center is None:
                center = 0.5 * (self.view.time_viewport.t0 + self.view.time_viewport.t1)
            self.view.zoom_at_view(center, zoom_multiplier(action == "zoom_in", step, accel))
            return True
        step = settings["pan_fine_step"] if fine else settings["pan_step"]
        direction = -1.0 if action == "pan_left" else 1.0
        self._nav_pan(direction, step * accel)
        return True

    def _nav_pan(self, direction, step_frac):
        step_frac = max(float(step_frac), 0.0)
        view = self.view
        if view.time_viewport.is_zoomed():
            before = view.time_viewport.t0
            view.pan_view(direction * step_frac * view.time_viewport.span)
            if abs(view.time_viewport.t0 - before) > 1e-15:
                return
        value = int(round(self.pan_slider.value() + direction * step_frac * self.pan_slider.maximum()))
        value = min(max(value, self.pan_slider.minimum()), self.pan_slider.maximum())
        self.pan_slider.setValue(value)

    def _space_belongs_to_editor(self):
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
                return True
            widget = widget.parentWidget()
        return False

    def stop_acq(self):
        self._pending_live_frame = None
        self._battery_recheck = False
        for worker in self._all_workers():
            pause = getattr(worker, "pause", None)
            if pause is not None:
                pause()
            else:
                worker.stop()
        if hasattr(self, "battery_gauge"):
            self.battery_gauge.clear()
        self._reset_battery_protection()
        self._status = "Stopping…"
        self._refresh_status()

    def _shutdown_workers(self):
        self._pending_live_frame = None
        for worker in self._all_workers():
            shutdown = getattr(worker, "shutdown", None)
            if shutdown is not None:
                shutdown()
            else:
                worker.stop()

    def _live_rate_mismatch(self, rate):
        """Drop a live frame whose sample rate belongs to another timebase.

        This unit returns 100000 samples at every depth, so the sample count
        cannot tell a leftover frame from a new one. The rate can.
        """
        source = self.hw_cb.currentText() if hasattr(self, "hw_cb") else ""
        if "Live USB" not in source and "VTO2004" not in source:
            return False
        expected = live_rate_for_timebase(self.tb_cb.currentText())
        if not expected or not rate:
            return False
        # This unit's live frames are 100000 samples. Shorter test frames
        # are not tagged with a hardware timebase rate.
        pending = getattr(self, "_pending_live_n", 0)
        if pending and pending < 100000:
            return False
        return abs(float(rate) - expected) / expected > 0.05

    def _queue_live_frame(self, traces, rate):
        """Keep only the newest live frame so Stop and menus stay reachable."""
        meta = None
        worker = self.sender()
        pop = getattr(worker, "pop_frame_meta", None)
        if callable(pop):
            meta = pop()
        if meta and int(meta.get("gen", self._capture_gen)) != int(self._capture_gen):
            # This frame was captured under a superseded V/div or timebase.
            return
        lengths = [len(v) for v in (traces or {}).values()]
        self._pending_live_n = max(lengths) if lengths else 0
        if self._live_rate_mismatch(rate):
            return
        self._pending_live_frame = (traces, rate, meta)
        if self._live_flush_scheduled:
            return
        self._live_flush_scheduled = True
        QTimer.singleShot(0, self._flush_live_frame)

    def _flush_live_frame(self):
        self._live_flush_scheduled = False
        pending = self._pending_live_frame
        self._pending_live_frame = None
        if pending is None:
            return
        try:
            self.on_frame(pending[0], pending[1])
        except Exception as exc:
            # A display transform must never wedge acquisition or Stop.
            self._status = f"Display error: {exc}"
            self._refresh_status()
        if self._pending_live_frame is not None and not self._live_flush_scheduled:
            self._live_flush_scheduled = True
            QTimer.singleShot(0, self._flush_live_frame)

    def _wait_workers(self, ms):
        """Let acquisition threads exit without freezing the window.

        ``QThread.wait()`` blocks the GUI thread for the whole timeout.
        ``ScopeWorker.stop()`` terminates the active ``sigrok-cli``, so this
        only pumps events until that thread notices.
        """
        app = QApplication.instance()
        deadline = time.monotonic() + (ms / 1000.0)
        workers = self._all_workers()
        while any(worker.isRunning() for worker in workers):
            if time.monotonic() >= deadline:
                break
            if app is not None:
                app.processEvents()
            time.sleep(0.02)
        for worker in workers:
            if not worker.isRunning():
                worker.wait(50)

    def _reset_ring_buffer(self, *_args):
        if hasattr(self, "_ring_group"):
            for act in self._ring_group.actions():
                act.setChecked(act.text() == self.buf_cb.currentText())
        self._ring_buf = {}
        self._ring_fill = {}
        self._ring_rate = 0.0
        self._ring_vdiv = None
        self._ring_dir = tempfile.mkdtemp(prefix="scope_ring_")
        self._pan_follow = True
        self.pan_slider.blockSignals(True)
        self.pan_slider.setValue(1000)
        self.pan_slider.blockSignals(False)
        self.pan_readout.setText("Live")

    def _append_to_ring(self, traces):
        mode = self.buf_cb.currentText() if hasattr(self, "buf_cb") else "100k"
        if mode.startswith("100k"):
            return traces
        cap = 5_000_000 if mode.startswith("5M") else 1_000_000
        if not self._ring_dir:
            self._reset_ring_buffer()
        stitched = {}
        for ch, arr in traces.items():
            arr32 = np.asarray(arr, dtype=np.float32).reshape(-1)
            n_new = int(len(arr32))
            mm = self._ring_buf.get(ch)
            if mm is None or int(getattr(mm, "shape", (0,))[0]) != cap:
                mm_path = os.path.join(self._ring_dir, f"{ch}.dat")
                mm = np.memmap(mm_path, dtype=np.float32, mode="w+", shape=(cap,))
                self._ring_buf[ch] = mm
                self._ring_fill[ch] = 0
            cur_fill = int(self._ring_fill.get(ch, 0))
            if n_new <= 0:
                stitched[ch] = mm[:cur_fill]
                continue
            if n_new >= cap:
                mm[:] = arr32[-cap:]
                cur_fill = cap
            elif cur_fill + n_new <= cap:
                mm[cur_fill:cur_fill + n_new] = arr32
                cur_fill += n_new
            else:
                # The buffer is not always full when a later frame is longer.
                # Enabling another channel can change the live sample count, so
                # drop only the overflow and keep the newest ``cap`` samples.
                overflow = (cur_fill + n_new) - cap
                keep = cur_fill - overflow
                if keep > 0:
                    kept = np.array(mm[overflow:cur_fill], dtype=np.float32, copy=True)
                    mm[:keep] = kept
                mm[cap - n_new:cap] = arr32
                cur_fill = cap
            self._ring_fill[ch] = cur_fill
            stitched[ch] = mm[:cur_fill]
        return stitched

    def _acquisition_running(self):
        worker = self.active_worker()
        return bool(worker is not None and getattr(worker, "running", False))

    def _reset_live_ring(self):
        """Drop the 1M/5M history while a capture is running.

        Paused and stopped captures keep ``_last_traces`` so the timebase
        control can still zoom a frozen record. The live ring is cleared only
        when acquisition is running, so a timebase, sample-rate, or channel
        change cannot stitch old samples onto the new capture.
        """
        if not self._acquisition_running():
            return
        mode = self.buf_cb.currentText() if hasattr(self, "buf_cb") else "100k"
        if mode.startswith("100k"):
            return
        self._reset_ring_buffer()

    def on_frame(self, traces, rate, from_pan=False):
        if not from_pan:
            rate_f = float(rate)
            mode = self.buf_cb.currentText() if hasattr(self, "buf_cb") else "100k"
            # A new sample rate cannot be appended to samples taken at the
            # previous rate. Pan and zoom redisplay with from_pan=True and
            # never reach this reset, so a paused capture stays intact.
            if (not mode.startswith("100k") and self._ring_rate
                    and rate_f != float(self._ring_rate)):
                self._reset_ring_buffer()
            vdiv_now = tuple(box.currentText() for box in self.ch_vdiv)
            if (not mode.startswith("100k") and self._ring_vdiv
                    and vdiv_now != tuple(self._ring_vdiv)):
                self._reset_ring_buffer()
            self._ring_vdiv = vdiv_now
            traces = self._append_to_ring(traces)
            if not mode.startswith("100k"):
                self._ring_rate = rate_f
            self._last_traces = traces
            self._last_rate = float(rate)
            self._shown_capture = self._settings_snapshot()
            if self._status.startswith("Waiting for a capture"):
                self._status = ""
            if self._pan_follow and self.pan_slider.value() != 1000:
                self.pan_slider.blockSignals(True)
                self.pan_slider.setValue(1000)
                self.pan_slider.blockSignals(False)
        enabled = [box.isChecked() for box in self.ch_en]
        mults = [PROBE_SCALES[box.currentText()] for box in self.ch_probe]
        tb_us = timebase_to_us(self._display_timebase())
        pan = self.pan_slider.value() / 1000.0
        self._newest_traces = traces
        self._newest_rate = float(rate)
        origin = "simulated" if self.hw_cb.currentText().startswith("Simulator") or "Sim" in self.hw_cb.currentText() else "hardware"
        channel_tb = None
        if self._view_is_unlocked():
            channel_tb = {
                name: float(self._channel_ms.get(name, ms_per_div_from_label(self._display_timebase()))) * 1000.0
                for name in (f"CH{i}" for i in range(1, self._channel_count + 1))
            }
        stats = self.view.update_traces(
            traces, rate, enabled, mults,
            math_mode=self._math_mode,
            lowpass=self.act_lp.isChecked(),
            hires=self.act_hires.isChecked(),
            timebase_us=tb_us,
            pan_pct=pan,
            channel_timebase_us=channel_tb,
            volts_per_div=self._display_volts_per_div(enabled, mults),
            channel_vdivs=self._channel_metric_vdivs(mults),
            lock_vertical=self._screen_vdiv is not None,
            compare=self._compare_config(),
            math_spec=self._current_math_spec(),
            probe_labels=[box.currentText() for box in self.ch_probe],
            origin=origin,
        )
        self._sync_zoom_overview()
        self._update_math_readout()
        self._paint_secondary_views()
        # HUD and the status bar read this same snapshot. A later zoom or
        # offset redraw must not leave one of them on the previous Vpp.
        self._measure_snapshot = stats
        self._readout = self._format_readout(self._measure_snapshot)
        frames = self.view.decode_and_show_bus(
            traces, rate, enabled, mults,
            timebase_us=tb_us, pan_pct=pan, proto=self._decoder, baud=self._decoder_baud,
        )
        self._bus = self._format_bus(frames)
        self._fill_decoder_table(frames)
        self._update_badge(stats)
        self._publish_compare(self.view._compare_result)
        self._update_meter(stats)
        self._refresh_status()
        return stats

    def _settings_snapshot(self):
        return {
            "timebase": self.tb_cb.currentText(),
            "vdiv": [box.currentText() for box in self.ch_vdiv],
            "rate": float(self._last_rate or 0.0),
            "trigger_mode": self.mode_cb.currentText(),
            "trigger_source": self.src_cb.currentText(),
            "trigger_level": float(self.lvl_spin.value()),
            "trigger_slope": ["r", "f", "e"][min(2, max(0, self.edge_cb.currentIndex()))],
        }

    def _capture_is_pending(self):
        shown = getattr(self, "_shown_capture", None)
        if not shown or not self._acquisition_running():
            return False
        if self._tb_all_locked and shown.get("timebase") != self.tb_cb.currentText():
            return True
        return list(shown.get("vdiv") or []) != [box.currentText() for box in self.ch_vdiv]

    def _display_timebase(self):
        if self._capture_is_pending():
            return self._shown_capture["timebase"]
        return self.tb_cb.currentText()

    def _display_vdivs(self):
        if self._capture_is_pending():
            return list(self._shown_capture.get("vdiv") or [])
        return [box.currentText() for box in self.ch_vdiv]

    def _note_waiting_for_capture(self):
        if not self._acquisition_running():
            return
        shown = getattr(self, "_shown_capture", None) or {}
        held = shown.get("timebase") or "the previous capture"
        mode = self.mode_cb.currentText()
        wait = " Waiting for trigger." if mode in ("Normal", "Single") else ""
        self._status = (
            f"Waiting for a capture at {self.tb_cb.currentText()}. "
            f"Showing the capture taken at {held}.{wait}"
        )
        self._refresh_status()

    def _channel_metric_vdivs(self, probe_mults):
        """Hardware V/div times the probe, in the same volts the metrics use."""
        scales = []
        labels = self._display_vdivs()
        for index, box in enumerate(self.ch_vdiv):
            try:
                label = labels[index] if index < len(labels) else box.currentText()
                hw = hardware_vdiv_volts(label)
            except ValueError:
                hw = 1.0
            probe = 1.0
            if index < len(probe_mults):
                probe = float(probe_mults[index]) or 1.0
            scales.append(max(hw, 1e-6) * probe)
        return scales

    def _display_volts_per_div(self, enabled, probe_mults):
        """Screen volts per division.

        ``Auto`` follows hardware V/div times the probe factor (1 V/div with a
        10X probe is 10 V per division). A toolbar choice zooms the Y axis only
        and does not change the hardware V/div sent to the scope.
        """
        if self._screen_vdiv is not None:
            return self._screen_vdiv
        scales = []
        labels = self._display_vdivs()
        for index, on in enumerate(enabled):
            if not on:
                continue
            try:
                label = labels[index] if index < len(labels) else self.ch_vdiv[index].currentText()
                hw = hardware_vdiv_volts(label)
            except ValueError:
                hw = 1.0
            scales.append(max(hw, 1e-6) * float(probe_mults[index]))
        return max(scales) if scales else 1.0

    def _on_screen_vdiv(self, text):
        if text == "Auto" or text not in DISPLAY_VDIV_BY_LABEL:
            self._screen_vdiv = None
        else:
            self._screen_vdiv = DISPLAY_VDIV_BY_LABEL[text]
        self._redisplay()

    def _reset_screen_vdiv(self):
        self._screen_vdiv = None
        if hasattr(self, "screen_vdiv_cb"):
            self.screen_vdiv_cb.blockSignals(True)
            self.screen_vdiv_cb.setCurrentText("Auto")
            self.screen_vdiv_cb.blockSignals(False)

    def auto_scale(self):
        """Pick a display V/div so the enabled traces fill about half to three quarters of the grid."""
        windows = getattr(self.view, "_channel_windows", {}) or {}
        pieces = []
        for index, name in enumerate(tuple(f"CH{i}" for i in range(1, self._channel_count + 1))):
            window = windows.get(name)
            if window is None or len(window) == 0 or index >= len(self.ch_en) or not self.ch_en[index].isChecked():
                continue
            pieces.append(np.asarray(window, dtype=np.float64))
        if not pieces:
            self._status = "Auto-Scale: no waveform yet"
            self._refresh_status()
            return
        samples = np.concatenate(pieces)
        chosen = choose_display_vdiv(float(np.max(samples) - np.min(samples)))
        if chosen is None:
            self._status = "Auto-Scale: no waveform yet"
            self._refresh_status()
            return
        label = next(text for value, text in DISPLAY_VDIV_STEPS if value == chosen)
        self._screen_vdiv = chosen
        self.screen_vdiv_cb.blockSignals(True)
        self.screen_vdiv_cb.setCurrentText(label)
        self.screen_vdiv_cb.blockSignals(False)
        self._redisplay()
        self._status = f"Auto-Scale: {label}"
        self._refresh_status()

    def _format_readout(self, stats):
        parts = []
        ordered = [name for name in ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8") if name in stats]
        ordered.extend(name for name in stats if name not in ordered)
        for ch in ordered:
            val = stats[ch]
            if not isinstance(val, dict):
                continue
            if val.get("summary"):
                parts.append(val["summary"])
                continue
            if "verdict" in val:
                parts.append(
                    f"{ch}: Match {float(val.get('duty') or 0.0):.1f}% | "
                    f"ErrRMS {format_voltage(val.get('vrms') or 0.0)} | "
                    f"MaxDev {format_voltage(val.get('vpp') or 0.0)}"
                )
            elif "vpp" not in val:
                parts.append(f"{ch}: ---")
            else:
                freq_val = val.get("freq")
                try:
                    freq_ok = freq_val is not None and math.isfinite(float(freq_val)) and float(freq_val) > 0
                except (TypeError, ValueError):
                    freq_ok = False
                freq = f"{float(freq_val):.1f} Hz" if freq_ok else "---"
                # Print the same peak-to-peak string the top readout uses.
                vpp_txt = val.get("PK-PK") or format_voltage(val["vpp"]) or "---"
                parts.append(
                    f"{ch}: {vpp_txt}pp | RMS {format_voltage(val.get('vrms') or 0.0) or '---'} | "
                    f"Duty {float(val.get('duty') or 0.0):.1f}% | {freq}"
                )
        return "   ||   ".join(parts) if parts else "No active channels"

    def _format_bus(self, frames):
        proto = self._decoder
        if proto == "CAN":
            if not frames:
                return "CAN: scanning CH1−CH2 for 500k / 250k / 125k"
            summary = "  ||  ".join(
                f"{fr['baud'] // 1000}k 0x{fr['id']:03X} [{fr['dlc']}] "
                f"{' '.join(f'{b:02X}' for b in fr['data'])} ({'CRC OK' if fr['crc_ok'] else 'CRC ERR'})"
                for fr in frames[:3]
            )
            return f"CAN ({len(frames)}): {summary}"
        if proto == "LIN":
            if not frames:
                return "LIN: scanning CH1 for break + 0x55"
            summary = "  ||  ".join(
                f"{fr['baud']} ID 0x{fr['id']:02X} {' '.join(f'{b:02X}' for b in fr['data'])} "
                f"({'CS OK' if fr['cs_ok'] else 'CS ERR'})"
                for fr in frames[:3]
            )
            return f"LIN ({len(frames)}): {summary}"
        if proto == "UART":
            if not frames:
                return "UART: scanning CH1 for 8N1"
            ascii_str = "".join(item["ascii"] for item in frames[:32])
            return f"UART ({frames[0]['baud']} 8N1, {len(frames)} B): '{ascii_str}'"
        return "Decoder off"

    def _fill_decoder_table(self, frames):
        table = self.decoder_table
        proto = self._decoder
        if proto == "CAN":
            headers = ["Time (s)", "Baud", "ID", "DLC", "Data", "CRC"]
        elif proto == "LIN":
            headers = ["Time (s)", "Baud", "ID", "PID", "Data", "Checksum"]
        elif proto == "UART":
            headers = ["Time (s)", "Baud", "Hex", "ASCII", "", ""]
        else:
            headers = ["Time", "Baud", "ID", "DLC", "Data", "Status"]
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(frames) if proto != "Off" else 0)
        if proto == "Off":
            return
        for row, fr in enumerate(frames):
            if proto == "CAN":
                values = [
                    f"{fr['t_start']:.6f}", str(fr["baud"]), f"0x{fr['id']:03X}", str(fr["dlc"]),
                    " ".join(f"{b:02X}" for b in fr["data"]), "OK" if fr["crc_ok"] else "ERR",
                ]
            elif proto == "LIN":
                values = [
                    f"{fr['t_start']:.6f}", str(fr["baud"]), f"0x{fr['id']:02X}", f"0x{fr['pid']:02X}",
                    " ".join(f"{b:02X}" for b in fr["data"]), "OK" if fr["cs_ok"] else "ERR",
                ]
            else:
                values = [f"{fr['t_start']:.6f}", str(fr["baud"]), f"0x{fr['val']:02X}", fr["ascii"], "", ""]
            for col, text in enumerate(values):
                table.setItem(row, col, QTableWidgetItem(text))
        table.resizeColumnsToContents()

    def _update_meter(self, stats):
        ch1 = stats.get("CH1")
        if not isinstance(ch1, dict) or "vmean" not in ch1:
            return
        mn, mx, avg, cur = self.meter.push_sample(time.monotonic(), ch1, self.meter_param.currentText())
        self.meter_readout.setText(f"Now {cur:.3f}    min {mn:.3f}    max {mx:.3f}    avg {avg:.3f}")

    def _redisplay(self):
        if self._last_traces is not None and self._last_rate:
            self.on_frame(self._last_traces, self._last_rate, from_pan=True)
            return
        if not hasattr(self, "view"):
            return
        span = timebase_to_us(self.tb_cb.currentText()) * 1e-6 * 10.0
        # None keeps the toolbar on Auto and lets the view fit the traces.
        # A chosen screen V/div stays locked to that many volts per division.
        self.view.refresh_references(
            self._compare_config(),
            time_span=span,
            volts_per_div=self._screen_vdiv,
        )
        self._publish_compare(self.view._compare_result)
        self._refresh_status()

    def on_status(self, msg):
        self._status = msg
        self._refresh_status()

    def on_error(self, msg):
        self._status = f"Error: {msg}"
        self._refresh_status()

    def on_battery(self, reading):
        if self.active_worker() is not self.usb_worker:
            self.battery_gauge.clear()
            return
        present = bool(reading.get("present"))
        level = reading.get("level")
        charging = bool(reading.get("charging"))
        self._last_battery = {
            "level": level,
            "charging": charging,
            "present": present,
        }
        self.battery_gauge.set_reading(level, charging, present)
        if charging or not present:
            self._close_battery_dialogs()
            self._battery_recheck = False
            self._battery_lock_notices = 0
        crit = self._battery_crit.update(level, charging, present)
        warn = self._battery_warn.update(level, charging, present)
        if battery_blocks_run(level, charging, present):
            self._stop_capture_for_battery(level)
            if crit:
                self._battery_warn.disarm()
                self._battery_lock_notices = 0
                self._show_battery_dialog("critical", level)
            self._battery_recheck = False
        else:
            self._battery_recheck = False
            if not battery_blocks_run(level, charging, present):
                self._battery_lock_notices = 0
            if warn:
                self._show_battery_dialog("warning", level)
        self._refresh_status()
        self.battery_gauge.raise_()

    def _battery_run_lockout(self):
        if self.active_worker() is not self.usb_worker:
            return False
        reading = self._last_battery
        if not reading:
            return False
        return battery_blocks_run(
            reading.get("level"),
            bool(reading.get("charging")),
            bool(reading.get("present")),
        )

    def _stop_capture_for_battery(self, level):
        """Pause live USB capture without clearing the last battery reading."""
        self._pending_live_frame = None
        worker = self.usb_worker
        pause = getattr(worker, "pause", None)
        if pause is not None:
            pause()
        else:
            worker.running = False
        try:
            pct = int(level)
        except (TypeError, ValueError):
            pct = CRITICAL_PCT
        self._status = (
            f"Stopped: battery at {pct}%. Charge above {CRITICAL_PCT}% or plug in."
        )
        self._refresh_status()

    def _show_run_locked_notice(self):
        if not self._battery_run_lockout():
            return
        if self._battery_lock_notices >= LOCKED_NOTICE_LIMIT:
            self._refresh_status()
            return
        reading = self._last_battery or {}
        level = reading.get("level", CRITICAL_PCT)
        self._battery_lock_notices += 1
        self._show_battery_dialog("locked", level)

    def _reset_battery_protection(self):
        self._battery_warn.reset()
        self._battery_crit.reset()
        self._last_battery = None
        self._battery_recheck = False
        self._battery_lock_notices = 0
        self._close_battery_dialogs()

    def _close_battery_dialogs(self):
        if self._battery_dlg is not None:
            self._battery_dlg.close()
            self._battery_dlg = None
        self._battery_dlg_stage = None

    def _show_battery_dialog(self, stage, level):
        self._close_battery_dialogs()
        box = QMessageBox(self)
        box.setIcon(
            QMessageBox.Icon.Critical if stage == "critical" else QMessageBox.Icon.Warning
        )
        box.setWindowTitle("Scope battery")
        if stage == "critical":
            box.setText(critical_warning_text(level))
        elif stage == "locked":
            box.setText(run_locked_notice_text(level))
        else:
            box.setText(warning_text(level))
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.setModal(False)
        if stage == "critical":
            box.finished.connect(lambda _result: self._battery_crit.dismiss())
        elif stage == "locked":
            box.finished.connect(lambda _result: None)
        else:
            box.finished.connect(lambda _result: self._battery_warn.dismiss())
        box.show()
        self._battery_dlg = box
        self._battery_dlg_stage = stage

    def _refresh_status(self):
        if not hasattr(self, "status_lbl"):
            return
        lock = run_locked_status_text() if self._battery_run_lockout() else ""
        parts = [self._readout, self._bus, self._rulers, self._status, lock]
        self.status_lbl.setText("    |    ".join(part for part in parts if part))

    # ----- view controls ------------------------------------------------
    def _on_tb_slider(self, index):
        self.tb_cb.setCurrentIndex(int(index))

    def _on_tb_combo(self, _text):
        self.tb_slider.blockSignals(True)
        self.tb_slider.setValue(self.tb_cb.currentIndex())
        self.tb_slider.blockSignals(False)
        if not self._tb_all_locked:
            self._apply_display_timebase_to_selection(self.tb_cb.currentText())
            self._refresh_timebase_badges()
            self._redisplay()
            return
        self._sync_channel_ms_to_capture(self.tb_cb.currentText())
        self.push_settings()
        self._reset_live_ring()
        self.view.reset_zoom()
        # The samples on screen belong to the previous timebase. Keep that
        # axis until a frame captured at the new timebase arrives. Moving
        # the axis first drew a 2 ms capture under a 100 us grid.
        if self._acquisition_running() and self._last_traces is not None:
            self._note_waiting_for_capture()
            self._redisplay()
            return
        span = timebase_to_us(self.tb_cb.currentText()) * 1e-6 * 10.0
        # Move the axis to the selected timebase immediately. Leaving the
        # previous range made 1 ms/div open on a 0-1 s axis.
        self.view.setXRange(0.0, span, padding=0)
        self._redisplay()

    def _set_timebase(self, label):
        index = self.tb_cb.findText(label)
        if index < 0:
            return
        self.tb_cb.blockSignals(True)
        self.tb_slider.blockSignals(True)
        self.tb_cb.setCurrentIndex(index)
        self.tb_slider.setValue(index)
        self.tb_cb.blockSignals(False)
        self.tb_slider.blockSignals(False)

    def _on_pan(self, value):
        self._pan_follow = value >= 990
        self.pan_readout.setText("Live" if self._pan_follow else f"{value / 10:.1f}%")
        self._redisplay()

    def _on_trigger_source_changed(self, name):
        self.view.set_trigger_channel(name)
        self.push_settings()

    def _on_level_spin(self, val):
        self.view.set_trigger_level(val)
        self.push_settings()

    def _on_trigger_dragged(self, val):
        self.lvl_spin.blockSignals(True)
        self.lvl_spin.setValue(round(val, 3))
        self.lvl_spin.blockSignals(False)
        self.push_settings()

    def _on_rulers_toggled(self, on):
        self.view.set_rulers_visible(bool(on))
        self.ruler_bar.setVisible(bool(on))
        self._cursors_on = bool(on)
        if on:
            self.view.set_ruler_mode(self.ruler_mode.currentData())
            self._ensure_cursor_times()
            self._sync_linked_time_marks()
        else:
            self._rulers = "Rulers off"
            self._refresh_status()
            self._sync_linked_time_marks()

    def _on_ruler_mode(self, _index=0):
        self.view.set_ruler_mode(self.ruler_mode.currentData())

    def _on_ruler_stay_zoom(self, on):
        self.view.set_stay_with_zoom(bool(on))

    def _place_rulers(self):
        channel = self.ruler_channel.currentText()
        rising = self.ruler_edge.currentText() == "Rising"
        count = int(self.ruler_edges.value())
        if not self.act_rulers.isChecked():
            self.act_rulers.setChecked(True)
        placed = False
        if self._dual_monitor_active():
            placed = self._place_linked_rulers_on_edges(channel, count, rising=rising)
        if not placed:
            placed = self.view.place_rulers_on_edges(channel, count, rising=rising)
            if placed:
                self._cursor_t1 = float(self.view.t1_line.value())
                self._cursor_t2 = float(self.view.t2_line.value())
        if placed:
            self._cursors_on = True
            self._status = f"Rulers on {count} {self.ruler_edge.currentText().lower()} edges of {channel}"
            self._sync_linked_time_marks()
        else:
            self._status = f"Need {count} edges on {channel} to place the rulers"
        self._refresh_status()

    def _on_hires_toggled(self, on):
        if getattr(self, "_hires_toggle_busy", False):
            return
        self._hires_toggle_busy = True
        try:
            self.view.set_hires_display(bool(on))
            # Redraw the cached windows only. A full on_frame() while USB frames
            # are queued can stall the GUI on a 100k–1M sample record.
            if not self.view.redraw_cached_display():
                self._redisplay()
            else:
                self._paint_secondary_views()
        except Exception as exc:
            self._status = f"Display error: {exc}"
            self._refresh_status()
        finally:
            self._hires_toggle_busy = False

    def _trigger_is_off(self):
        mode = self.mode_cb.currentText() if hasattr(self, "mode_cb") else "Off"
        return mode in ("Off", "No Trigger (Free-Run)")

    def _sync_trigger_line(self):
        if hasattr(self, "view"):
            self.view.set_trigger_visible(not self._trigger_is_off())

    def _on_trigger_mode_changed(self, _text=None):
        # Trigger Off only hides the level line and updates device_mode.
        # Keep this slot non-blocking: never wait for USB close/restart here.
        if self._trigger_mode_busy:
            return
        self._trigger_mode_busy = True
        try:
            self._sync_trigger_line()
            if self._trigger_is_off():
                self.view.set_trigger_visible(False)
            self._schedule_trigger_settings()
        finally:
            self._trigger_mode_busy = False

    def _schedule_trigger_settings(self):
        if self._trigger_settings_pending:
            return
        self._trigger_settings_pending = True
        QTimer.singleShot(0, self._apply_trigger_settings)

    def _apply_trigger_settings(self):
        self._trigger_settings_pending = False
        # Copy the combo state onto the workers. The capture thread notices a
        # signature change (Off/Auto omit trigger keys; Normal/Single add them)
        # and restarts on its own thread after the debounce.
        self.push_settings()
        mode = self.mode_cb.currentText()
        if mode == "Off":
            self._status = "Trigger Off — free run"
        else:
            self._status = f"Trigger {mode}"
        self._refresh_status()

    def _on_rulers_moved(self, dv, dt, hz):
        mode = self.ruler_mode.currentData() if hasattr(self, "ruler_mode") else "time"
        if mode in ("180", "720") and dt > 1e-12:
            self._rulers = (
                f"ΔV {dv:.3f}    Δt {dt * 1000:.3f} ms    "
                f"{mode}° over T1–T2    {hz:.1f} Hz"
            )
        else:
            self._rulers = f"ΔV {dv:.3f}    Δt {dt * 1000:.3f} ms    {hz:.1f} Hz"
        self._refresh_status()

    def _on_metrics_changed(self, _checked=False):
        self.view.enabled_metrics = [name for name in METRIC_NAMES if self.metric_checks[name].isChecked()]
        self._redisplay()

    def _set_metric_checks(self, names):
        wanted = set(names)
        for name, box in self.metric_checks.items():
            box.blockSignals(True)
            box.setChecked(name in wanted)
            box.blockSignals(False)
        self.view.enabled_metrics = [name for name in METRIC_NAMES if name in wanted]
        self._redisplay()

    def _set_math(self, mode, redisplay=True):
        self._math_mode = mode if mode in MATH_MODES else "Off"
        spec = spec_from_legacy_mode(self._math_mode)
        if spec is not None:
            spec.enabled = True
            self._math_spec = spec
            self._sync_math_bar_from_spec()
        elif self._math_mode == "Off":
            self._math_spec = MathChannelSpec(enabled=False)
            if hasattr(self, "math_enable"):
                self.math_enable.blockSignals(True)
                self.math_enable.setChecked(False)
                self.math_enable.blockSignals(False)
        for act in self._math_group.actions():
            act.blockSignals(True)
            act.setChecked(act.data() == self._math_mode)
            act.blockSignals(False)
        if self._math_mode != "Off" and self._compare_preset != "Off":
            self._set_compare_preset("Off", redisplay=False)
        if redisplay:
            self._redisplay()

    def _current_math_spec(self):
        if self._compare_preset != "Off":
            return MathChannelSpec(enabled=False)
        if self._math_mode in ("CH1 Duty Cycle %", "CH1 vs REF (Auto-Verify)"):
            return MathChannelSpec(enabled=False)
        spec = getattr(self, "_math_spec", None)
        if spec is not None and spec.enabled:
            return spec
        legacy = spec_from_legacy_mode(self._math_mode)
        if legacy is not None:
            legacy.enabled = True
            return legacy
        return MathChannelSpec(enabled=False)

    def _sync_math_bar_from_spec(self):
        spec = getattr(self, "_math_spec", None) or MathChannelSpec(enabled=False)
        if not hasattr(self, "math_enable"):
            return
        widgets = (
            self.math_enable, self.math_op_cb, self.math_src_a, self.math_src_b,
            self.math_scale, self.math_offset,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.math_enable.setChecked(bool(spec.enabled))
        idx = self.math_op_cb.findData(spec.op)
        if idx >= 0:
            self.math_op_cb.setCurrentIndex(idx)
        if self.math_src_a.findText(spec.source_a) >= 0:
            self.math_src_a.setCurrentText(spec.source_a)
        if spec.source_b and self.math_src_b.findText(spec.source_b) >= 0:
            self.math_src_b.setCurrentText(spec.source_b)
        self.math_scale.setValue(float(spec.scale))
        self.math_offset.setValue(float(spec.offset))
        if spec.unit:
            self.math_unit.setText(spec.unit)
        for widget in widgets:
            widget.blockSignals(False)

    def _on_math_bar_changed(self, *_args):
        if not hasattr(self, "math_enable"):
            return
        spec = MathChannelSpec(
            op=str(self.math_op_cb.currentData() or "diff"),
            source_a=self.math_src_a.currentText(),
            source_b=self.math_src_b.currentText(),
            scale=float(self.math_scale.value()),
            offset=float(self.math_offset.value()),
            unit=self.math_unit.text().strip(),
            enabled=bool(self.math_enable.isChecked()),
        )
        self._math_spec = spec
        if spec.enabled:
            # Keep the legacy menu in a matching preset when the sources are CH1/CH2.
            legacy = {
                ("diff", "CH1", "CH2"): "CH1 - CH2 (Diff)",
                ("sum", "CH1", "CH2"): "CH1 + CH2 (Sum)",
                ("power", "CH1", "CH2"): "CH1 * CH2 (Power W)",
                ("invert", "CH2", "CH2"): "Invert CH2 (-CH2)",
            }.get((spec.op, spec.source_a, spec.source_b if spec.op != "invert" else "CH2"))
            self._math_mode = legacy or "Off"
            if self._compare_preset != "Off":
                self._set_compare_preset("Off", redisplay=False)
        else:
            self._math_mode = "Off"
        for act in self._math_group.actions():
            act.blockSignals(True)
            act.setChecked(act.data() == self._math_mode)
            act.blockSignals(False)
        self._redisplay()

    def _update_math_readout(self):
        if not hasattr(self, "math_readout"):
            return
        result = getattr(self.view, "_math_result", None)
        spec = self._current_math_spec()
        if not spec.enabled:
            self.math_readout.setText("Math off")
            return
        if result is None or not result.ok:
            err = getattr(result, "error", "") if result is not None else "Math unavailable"
            self.math_readout.setText(err or "Math unavailable")
            return
        warn = f" ({'; '.join(result.warnings)})" if result.warnings else ""
        self.math_readout.setText(f"{result.label}  [{result.confidence}]  {result.unit}{warn}")

    def _sync_zoom_overview(self):
        if not hasattr(self, "zoom_overview"):
            return
        frac0, frac1 = self.view.time_viewport.fractions()
        self.zoom_overview.set_fractions(frac0, frac1)
        if hasattr(self, "zoom_slider"):
            factor = self.view.time_viewport.zoom_factor()
            max_factor = self.view.time_viewport.max_zoom_factor()
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(zoom_factor_to_slider(factor, max_factor, self.zoom_slider.maximum()))
            self.zoom_slider.blockSignals(False)
            self.zoom_readout.setText(f"{factor:.1f}x")

    def _on_zoom_slider(self, value):
        max_factor = self.view.time_viewport.max_zoom_factor()
        factor = slider_to_zoom_factor(value, max_factor, self.zoom_slider.maximum())
        self.view.set_zoom_factor(factor)
        self._sync_zoom_overview()

    def _on_overview_window(self, frac0, frac1):
        self.view.set_zoom_fractions(frac0, frac1)
        self._redisplay()

    def _on_viewport_changed(self):
        self._sync_zoom_overview()
        self._redisplay()
        # Redisplay can rescale the time window. Follow after that so T1
        # and T2 land on the window the user is actually looking at.
        self.view.follow_zoom_viewport()

    def _reset_zoom(self):
        # reset_zoom emits viewport_changed, which already redisplays once.
        self.view.reset_zoom()
        self.box_zoom_btn.setChecked(False)
        self._sync_zoom_overview()

    def _reset_layout_offsets(self):
        self.view.reset_channel_offsets()
        self._status = "Channel offsets reset"
        self._refresh_status()

    def _on_layout_changed(self):
        self._status = "Channel layout updated"
        self._refresh_status()

    def _on_channel_activated(self, name):
        self._status = f"Active axis: {name}"
        self._refresh_status()

    def _compare_config(self):
        absolute = bool(getattr(self, "tol_abs_cb", None) and self.tol_abs_cb.isChecked())
        return {
            "preset": self._compare_preset,
            "source_a": self.compare_source_a.currentText() if hasattr(self, "compare_source_a") else "CH1",
            "source_b": self.compare_source_b.currentText() if hasattr(self, "compare_source_b") else "Ref A",
            "tolerance_v": float(self.tol_volts.value()) if absolute else 0.0,
            "tolerance_pct": float(self.tol_percent.value()) if hasattr(self, "tol_percent") else 10.0,
            "show_ref_a": self.show_ref_a.isChecked() if hasattr(self, "show_ref_a") else True,
            "show_ref_b": self.show_ref_b.isChecked() if hasattr(self, "show_ref_b") else True,
        }

    def _set_compare_preset(self, name, redisplay=True):
        """Select a time/voltage compare preset without restarting acquisition."""
        if not isinstance(name, str):
            name = str(getattr(name, "data", lambda: name)() or name)
        if name not in COMPARE_PRESETS:
            name = "Off"
        if self._in_compare_set:
            self._compare_preset = name
            return
        self._in_compare_set = True
        try:
            self._compare_preset = name
            for combo_name in ("compare_preset", "compare_preset_tb"):
                combo = getattr(self, combo_name, None)
                if combo is None:
                    continue
                combo.blockSignals(True)
                combo.setCurrentText(name)
                combo.setToolTip(COMPARE_PRESET_TIPS.get(name, ""))
                combo.blockSignals(False)
            for preset, btn in getattr(self, "_preset_buttons", {}).items():
                btn.blockSignals(True)
                btn.setChecked(preset == name)
                btn.blockSignals(False)
            group = getattr(self, "_compare_group", None)
            if group is not None:
                for act in group.actions():
                    act.blockSignals(True)
                    act.setChecked(act.data() == name)
                    act.blockSignals(False)
            if hasattr(self, "compare_btn"):
                self.compare_btn.blockSignals(True)
                self.compare_btn.setChecked(name != "Off")
                self.compare_btn.blockSignals(False)
            if name != "Off" and self._math_mode != "Off":
                self._math_mode = "Off"
                for act in self._math_group.actions():
                    act.blockSignals(True)
                    act.setChecked(act.data() == "Off")
                    act.blockSignals(False)
        finally:
            self._in_compare_set = False
        if redisplay:
            self._redisplay()

    def _set_compare_sources(self, source_a, source_b):
        for combo, value in ((self.compare_source_a, source_a), (self.compare_source_b, source_b)):
            combo.blockSignals(True)
            if combo.findText(value) >= 0:
                combo.setCurrentText(value)
            combo.blockSignals(False)

    def _on_ref_visible(self, slot, visible):
        self.view.set_ref_visible(slot, bool(visible))
        self._redisplay()

    def _publish_compare(self, result):
        if not hasattr(self, "compare_summary"):
            return
        if result is None:
            if self._compare_preset == "Off":
                self.compare_summary.setText("Comparison is off. Drop a waveform or pick an auto math preset.")
            elif getattr(self.view, "_compare_error", ""):
                self.compare_summary.setText("<p>" + str(self.view._compare_error) + "</p>")
            else:
                self.compare_summary.setText(format_compare_summary(None))
            return
        self.compare_summary.setText(format_compare_summary(result))
        verdict = compare_verdict(result)
        if verdict:
            detail = (
                f"match {verdict['duty']:.0f}% | Δt {format_delta_t(result['shift_s'])} | "
                f"peak {format_voltage(result['aligned_peak_abs_v'])}"
            )
            self._paint_badge(verdict["verdict"], detail)

    def _on_decoder_action(self, act):
        proto, _, baud = str(act.data()).partition("|")
        self._decoder = proto or "Off"
        self._decoder_baud = int(baud) if baud else None
        self._redisplay()

    def _set_decoder(self, proto, baud):
        self._decoder = proto if proto in ("Off", "CAN", "LIN", "UART") else "Off"
        self._decoder_baud = int(baud) if baud else None
        token = _decoder_token(self._decoder, self._decoder_baud)
        fallback = None
        for act in self._dec_group.actions():
            act.blockSignals(True)
            if act.data() == token:
                act.setChecked(True)
            elif act.data() == _decoder_token(self._decoder, None):
                fallback = act
            act.blockSignals(False)
        if not any(act.isChecked() and act.data() == token for act in self._dec_group.actions()):
            if fallback is not None:
                fallback.setChecked(True)

    # ----- guided tests -------------------------------------------------
    def apply_guided_test(self, test: GuidedTest):
        self._active_test = test
        self._sim_signal = test.sim_signal
        self._reset_screen_vdiv()
        for index, ch in enumerate(test.channels):
            self.ch_vdiv[index].blockSignals(True)
            self.ch_coup[index].blockSignals(True)
            self.ch_probe[index].blockSignals(True)
            self._set_channel_enabled(index, ch.enabled, notify=False)
            self._set_combo(self.ch_vdiv[index], ch.vdiv)
            self._set_combo(self.ch_coup[index], ch.coupling)
            self._set_combo(self.ch_probe[index], ch.probe)
            self.ch_label[index].setText(ch.label)
            self.ch_vdiv[index].blockSignals(False)
            self.ch_coup[index].blockSignals(False)
            self.ch_probe[index].blockSignals(False)
        self._set_timebase(test.timebase)
        self._set_combo(self.src_cb, test.trigger.source)
        self.edge_cb.blockSignals(True)
        self.edge_cb.setCurrentIndex({"r": 0, "f": 1, "e": 2}.get(test.trigger.slope, 0))
        self.edge_cb.blockSignals(False)
        self.lvl_spin.blockSignals(True)
        self.lvl_spin.setValue(test.trigger.level)
        self.lvl_spin.blockSignals(False)
        self.view.set_trigger_level(test.trigger.level)
        self._set_combo(self.mode_cb, test.trigger.mode)
        self._sync_trigger_line()
        self._set_compare_preset("Off", redisplay=False)
        self._set_math(test.math, redisplay=False)
        self.view.set_trigger_channel(self.src_cb.currentText())
        self._set_decoder(test.decoder, test.decoder_baud)
        self._set_metric_checks(test.measurements)
        self.guide.setHtml(guide_html(test))
        panels = list(test.panels)
        if self._docks["Test Guide / Hookup"].isVisible() and "Test Guide / Hookup" not in panels:
            panels.append("Test Guide / Hookup")
        self._show_panels(panels)
        ref = self.registry.resolve_reference(test)
        if ref:
            self._apply_reference_file(ref, auto_setup=False)
        else:
            self.view.clear_reference()
            self.ref_notes.setText("This test has no linked reference.")
        self.meter.reset_history()
        self.push_settings()
        self._status = f"Test: {test.title}"
        self._refresh_status()
        self._redisplay()

    def _show_panels(self, names):
        wanted = set(names)
        for name, dock in self._docks.items():
            dock.setVisible(name in wanted)
        for name in names:
            dock = self._docks.get(name)
            if dock is not None:
                dock.raise_()

    def _open_library(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Test Library")
        dlg.resize(780, 480)
        lay = QVBoxLayout(dlg)
        search = QLineEdit()
        search.setPlaceholderText("Search title, category, hookup, or signal")
        lay.addWidget(search)
        body = QHBoxLayout()
        listing = QListWidget()
        detail = QTextBrowser()
        body.addWidget(listing, stretch=1)
        body.addWidget(detail, stretch=2)
        lay.addLayout(body)

        def refill():
            listing.clear()
            for test in self.registry.search(search.text()):
                item = QListWidgetItem(f"{test.title}    —    {test.category}")
                item.setData(Qt.ItemDataRole.UserRole, test.id)
                listing.addItem(item)
            if listing.count():
                listing.setCurrentRow(0)

        def show_current():
            item = listing.currentItem()
            test = self.registry.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            detail.setHtml(guide_html(test) if test else "<p>No matching tests.</p>")

        search.textChanged.connect(lambda _t: refill())
        listing.currentItemChanged.connect(lambda *_a: show_current())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        apply_btn = buttons.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(dlg.reject)

        def apply():
            item = listing.currentItem()
            test = self.registry.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            if test:
                self.apply_guided_test(test)
                dlg.accept()

        apply_btn.clicked.connect(apply)
        listing.itemDoubleClicked.connect(lambda _item: apply())
        lay.addWidget(buttons)
        refill()
        dlg.exec()

    def _save_setup_as_test(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Save Current Setup as Test")
        dlg.resize(520, 460)
        form = QFormLayout(dlg)
        title = QLineEdit(self._active_test.title if self._active_test else "")
        sub = QLineEdit(self._active_test.subcategory if self._active_test else "")
        fields = {}
        form.addRow("Title", title)
        form.addRow("Subcategory", sub)
        for key, label in (
            ("purpose", "Purpose"),
            ("hookup", "Hookup"),
            ("accessories", "Accessories"),
            ("waveform_notes", "Waveform notes"),
            ("diagnosis", "Diagnosis"),
        ):
            box = QTextEdit()
            box.setFixedHeight(48)
            if self._active_test:
                box.setPlainText(getattr(self._active_test.guide, key))
            fields[key] = box
            form.addRow(label, box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted or not title.text().strip():
            return
        channels = [
            ChannelConfig(
                enabled=self.ch_en[i].isChecked(),
                vdiv=self.ch_vdiv[i].currentText(),
                coupling=self.ch_coup[i].currentText(),
                probe=self.ch_probe[i].currentText(),
                label=self.ch_label[i].text().strip(),
            )
            for i in range(4)
        ]
        slope = ["r", "f", "e"][min(2, max(0, self.edge_cb.currentIndex()))]
        test = GuidedTest(
            id=_slug(title.text()),
            category="My Tests",
            subcategory=sub.text().strip(),
            title=title.text().strip(),
            channels=channels,
            timebase=self.tb_cb.currentText(),
            trigger=TriggerConfig(self.src_cb.currentText(), slope, self.lvl_spin.value(), self.mode_cb.currentText()),
            math=self._math_mode,
            decoder=self._decoder,
            decoder_baud=self._decoder_baud,
            measurements=[name for name in METRIC_NAMES if self.metric_checks[name].isChecked()],
            panels=[name for name, dock in self._docks.items() if dock.isVisible()] or ["Test Guide / Hookup"],
            sim_signal=self._sim_signal,
            guide=GuideInfo(**{key: box.toPlainText().strip() for key, box in fields.items()}),
        )
        path = self.registry.save_user_test(test)
        self._rebuild_tests_menu()
        saved = self.registry.get(test.id)
        if saved:
            self.apply_guided_test(saved)
        self._status = f"Saved test {os.path.basename(path)}"
        self._refresh_status()

    # ----- files, notes, reference -------------------------------------
    def new_session(self):
        self.stop_acq()
        self._reset_ring_buffer()
        self.view.clear_reference()
        self.view.reset_zoom()
        self.view.reset_channel_offsets()
        self.meter.reset_history()
        self._active_test = None
        self._sim_signal = "cal"
        self._last_traces = None
        self._last_rate = 0.0
        self._pending_live_frame = None
        self._set_compare_preset("Off", redisplay=False)
        self._set_math("Off", redisplay=False)
        self._set_decoder("Off", None)
        self.decoder_table.setRowCount(0)
        for name in ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8", "MATH", "REF", "REFA", "REFB", "ERR"):
            if name in self.view.curves:
                self.view.curves[name].setData([], [])
        self.guide.setHtml("<p>New session. Select a test or press Run.</p>")
        self.ref_notes.setText("No reference loaded.")
        if hasattr(self, "compare_summary"):
            self.compare_summary.setText("Comparison is off.")
        self._paint_badge("—", "No reference")
        self._readout = "Ready"
        self._bus = "Decoder off"
        self._status = "New session"
        self._refresh_status()
        self.push_settings()

    def _capture_start(self):
        path = _capture_dir(self._qs)
        os.makedirs(path, exist_ok=True)
        return path

    def _open_capture(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Capture", self._capture_start(),
            "Captures (*.npz *.csv *.json);;NumPy (*.npz);;CSV (*.csv);;JSON (*.json)",
        )
        if path:
            self._load_capture(path)

    def _load_capture(self, path):
        self.stop_acq()
        loaded = load_waveform_file(path)
        if loaded is None:
            self._status = "Could not read capture"
            self._refresh_status()
            return
        # BNC captures become the on-screen waveform. Display-unit references
        # (known-good t/y files and plain CSVs) stay overlays.
        names = [name for name in ("CH1", "CH2", "CH3", "CH4") if name in loaded.channels]
        if loaded.units == "bnc" and names:
            if self.apply_settings_cb.isChecked():
                self.apply_file_settings(loaded.scope_settings())
            traces = {name: np.asarray(loaded.channels[name], dtype=np.float64) for name in names}
            self.on_frame(traces, loaded.sample_rate or 1_000_000.0)
            self._status = f"Opened {os.path.basename(path)}"
            self._refresh_status()
            return
        self._load_dropped_waveforms([path])

    def _save_capture(self):
        if not self._last_traces:
            self._status = "Nothing to save"
            self._refresh_status()
            return
        path, selected = QFileDialog.getSaveFileName(
            self, "Save Capture", os.path.join(self._capture_start(), f"capture_{int(time.time())}.npz"),
            "NumPy (*.npz);;CSV (*.csv);;JSON (*.json)",
        )
        if not path:
            return
        selected_l = selected.lower()
        path_l = path.lower()
        if path_l.endswith(".csv") or ("csv" in selected_l and not path_l.endswith((".npz", ".json"))):
            if not path_l.endswith(".csv"):
                path += ".csv"
            write_waveform_csv(path, self._last_traces, self._last_rate, self._capture_settings())
        elif path_l.endswith(".json") or "json" in selected_l:
            if not path_l.endswith(".json"):
                path += ".json"
            write_waveform_json(path, self._last_traces, self._last_rate, self._capture_settings())
        else:
            if not path_l.endswith(".npz"):
                path += ".npz"
            write_waveform_npz(path, self._last_traces, self._last_rate, self._capture_settings())
        self._status = f"Saved {os.path.basename(path)}"
        self._refresh_status()

    def _capture_settings(self):
        """Scope setup written into a capture so a later drop can restore it."""
        slope = ["r", "f", "e"][min(2, max(0, self.edge_cb.currentIndex()))]
        shown = getattr(self, "_shown_capture", None) or {}
        # The samples keep the timebase, V/div and rate they were captured
        # with, including after Stop or a later control change.
        vdivs = list(shown.get("vdiv") or [])
        trigger_matches = bool(shown) and (
            shown.get("trigger_mode") == self.mode_cb.currentText()
            and shown.get("trigger_source") == self.src_cb.currentText()
            and abs(float(shown.get("trigger_level", self.lvl_spin.value())) - float(self.lvl_spin.value())) < 1e-6
        )
        channels = []
        for index in range(4):
            probe = self.ch_probe[index].currentText()
            vdiv = vdivs[index] if index < len(vdivs) else self.ch_vdiv[index].currentText()
            channels.append({
                "name": f"CH{index + 1}",
                "enabled": self.ch_en[index].isChecked(),
                "vdiv": vdiv,
                "coupling": self.ch_coup[index].currentText(),
                "probe": probe,
                "label": self.ch_label[index].text().strip(),
                "probe_factor": float(PROBE_SCALES.get(probe, 1.0)),
            })
        return {
            "sample_rate": float(shown.get("rate") or self._last_rate or 0.0),
            "timebase": shown.get("timebase") or self.tb_cb.currentText(),
            "trigger_mode": self.mode_cb.currentText() if trigger_matches or not shown else shown.get("trigger_mode"),
            "trigger_source": self.src_cb.currentText() if trigger_matches or not shown else shown.get("trigger_source"),
            "trigger_level": float(self.lvl_spin.value() if trigger_matches or not shown else shown.get("trigger_level")),
            "trigger_slope": slope if trigger_matches or not shown else shown.get("trigger_slope", slope),
            "title": self._active_test.title if self._active_test else "capture",
            "notes": self.session_notes.get("notes", ""),
            "customer": self.session_notes.get("customer", ""),
            "vehicle": self.session_notes.get("vehicle", ""),
            "vin": self.session_notes.get("vin", ""),
            "units": "bnc",
            "channels": channels,
            "view_layout": self._current_view_layout("capture view").to_dict(),
        }

    def _save_screenshot(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Screenshot", os.path.join(self._capture_start(), f"scope_{int(time.time())}.png"),
            "PNG (*.png)",
        )
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        self.grab().save(path)
        self._status = f"Saved {os.path.basename(path)}"
        self._refresh_status()

    def _copy_plot(self):
        QApplication.clipboard().setPixmap(self.view.grab())
        self._status = "Plot copied"
        self._refresh_status()

    def _copy_data(self):
        export = getattr(self.view, "_export", {})
        if not export:
            self._status = "No waveform to copy"
            self._refresh_status()
            return
        names = [name for name in ("CH1", "CH2", "CH3", "CH4", "MATH") if name in export]
        t = export[names[0]][0]
        lines = ["time_s," + ",".join(names)]
        limit = min(len(t), 2000)
        for i in range(limit):
            cells = [f"{float(t[i]):.9g}"]
            for name in names:
                series = export[name][1]
                cells.append(f"{float(series[i]):.6g}" if i < len(series) else "")
            lines.append(",".join(cells))
        if len(t) > limit:
            lines.append(f"# truncated {len(t) - limit} rows")
        QApplication.clipboard().setText("\n".join(lines))
        self._status = f"Copied {limit} rows"
        self._refresh_status()

    def _edit_notes(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Notes / Vehicle & Customer Details")
        form = QFormLayout(dlg)
        boxes = {}
        for key, label in (("customer", "Customer"), ("vehicle", "Vehicle"), ("vin", "VIN / RO"), ("notes", "Notes")):
            if key == "notes":
                box = QTextEdit()
                box.setPlainText(self.session_notes.get(key, ""))
                box.setMinimumHeight(80)
            else:
                box = QLineEdit(self.session_notes.get(key, ""))
            boxes[key] = box
            form.addRow(label, box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.session_notes = {
            "customer": boxes["customer"].text().strip(),
            "vehicle": boxes["vehicle"].text().strip(),
            "vin": boxes["vin"].text().strip(),
            "notes": boxes["notes"].toPlainText().strip(),
        }
        self._status = "Notes updated"
        self._refresh_status()

    def _edit_preferences(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Preferences")
        form = QFormLayout(dlg)
        cap = QLineEdit(_capture_dir(self._qs))
        form.addRow("Capture folder", cap)
        nav = self._nav_settings()
        quick = QSpinBox()
        quick.setRange(80, 2000)
        quick.setSuffix(" ms")
        quick.setValue(int(nav["quick_tap_ms"]))
        form.addRow("Quick-tap window", quick)
        zoom_step = QDoubleSpinBox()
        zoom_step.setRange(1.01, 4.0)
        zoom_step.setSingleStep(0.05)
        zoom_step.setValue(nav["zoom_step"])
        form.addRow("Arrow zoom step", zoom_step)
        zoom_fine = QDoubleSpinBox()
        zoom_fine.setRange(1.001, 4.0)
        zoom_fine.setSingleStep(0.01)
        zoom_fine.setDecimals(3)
        zoom_fine.setValue(nav["zoom_fine_step"])
        form.addRow("Shift zoom step", zoom_fine)
        pan_step = QDoubleSpinBox()
        pan_step.setRange(0.5, 50.0)
        pan_step.setSuffix(" %")
        pan_step.setValue(nav["pan_step"] * 100.0)
        form.addRow("Arrow pan step", pan_step)
        pan_fine = QDoubleSpinBox()
        pan_fine.setRange(0.1, 50.0)
        pan_fine.setSuffix(" %")
        pan_fine.setValue(nav["pan_fine_step"] * 100.0)
        form.addRow("Shift pan step", pan_fine)
        accel = QDoubleSpinBox()
        accel.setRange(1.0, 4.0)
        accel.setSingleStep(0.1)
        accel.setValue(nav["accel_factor"])
        form.addRow("Quick-tap acceleration", accel)
        accel_max = QDoubleSpinBox()
        accel_max.setRange(1.0, 32.0)
        accel_max.setSingleStep(0.5)
        accel_max.setValue(nav["accel_max"])
        form.addRow("Max acceleration", accel_max)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if cap.text().strip():
                self._qs.setValue("capture_dir", cap.text().strip())
            from nav_keys import save_nav_settings
            save_nav_settings(self._qs, {
                "quick_tap_ms": quick.value(),
                "zoom_step": zoom_step.value(),
                "zoom_fine_step": zoom_fine.value(),
                "pan_step": pan_step.value() / 100.0,
                "pan_fine_step": pan_fine.value() / 100.0,
                "accel_factor": accel.value(),
                "accel_max": accel_max.value(),
            })
            self._nav_taps = None
            self._status = "Preferences saved"
            self._refresh_status()

    def _show_user_guide(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("User Guide")
        dlg.resize(640, 480)
        lay = QVBoxLayout(dlg)
        browser = QTextBrowser()
        browser.setHtml(_USER_GUIDE)
        lay.addWidget(browser)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        dlg.exec()

    def _show_shortcuts(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Keyboard Shortcuts")
        lay = QVBoxLayout(dlg)
        text = QLabel(
            "Space — Stop and freeze the current frame. Press Space again to resume.\n"
            "Space and the arrow keys do nothing while you are typing in a text or number box.\n"
            "While stopped:\n"
            "Up / Down — Zoom the time axis in or out, centered on the view or the cursor.\n"
            "Left / Right — Pan backward or forward through the captured record.\n"
            "Shift + arrow — Fine step.\n"
            "Quick taps speed up. Slow taps stay one normal step. Holding a key repeats and speeds up the same way.\n"
            "Tools → Preferences sets the quick-tap window, step sizes, and acceleration."
        )
        text.setWordWrap(True)
        lay.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        dlg.exec()

    def _show_about(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("About")
        dlg.resize(460, 380)
        lay = QVBoxLayout(dlg)
        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        path = logo_png_path()
        if os.path.isfile(path):
            pix = QPixmap(path)
            if not pix.isNull():
                logo.setPixmap(pix.scaledToWidth(280, Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(logo)
        title = QLabel(BRAND_NAME)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        lay.addWidget(title)
        tag = QLabel(BRAND_TAGLINE)
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag.setStyleSheet("color: #22D3EE; font-size: 14px; font-weight: bold;")
        lay.addWidget(tag)
        body = QLabel(
            "Diagnostic Oscilloscope\n\n"
            "PyQt6 and PyQtGraph front end for a Micsig VTO2004, a custom STM32 USB CDC scope,\n"
            "and a built-in automotive / HVAC simulator.\n\n"
            "Guided tests load from tests_catalog/ and ~/.config/micsig-scope/my_tests/."
        )
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(body)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        dlg.exec()

    def _save_ref_dialog(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Known-Good Reference",
            os.path.join(self._ref_dir(), f"ref_{int(time.time())}.npz"),
            "Waveform Reference (*.npz)",
        )
        if not path:
            return
        if not path.endswith(".npz"):
            path += ".npz"
        meta = {
            "title": os.path.splitext(os.path.basename(path))[0],
            "notes": self.session_notes.get("notes") or f"Captured at {self.tb_cb.currentText()}",
            "timebase": self.tb_cb.currentText(),
            "vdiv": self.ch_vdiv[0].currentText(),
            "coupling": self.ch_coup[0].currentText(),
            "probe": self.ch_probe[0].currentText(),
            "triggerlevel": f"{self.lvl_spin.value():.3f}",
            "customer": self.session_notes.get("customer", ""),
            "vehicle": self.session_notes.get("vehicle", ""),
            "vin": self.session_notes.get("vin", ""),
            "units": "display",
            "settings_json": dump_settings(self._capture_settings()),
        }
        ok = self.view.save_reference_npz(path, meta=meta)
        self._status = f"Reference saved: {os.path.basename(path)}" if ok else "No CH1 data to save"
        self._refresh_status()

    def _load_ref_dialog(self):
        paths, _selected = QFileDialog.getOpenFileNames(
            self, "Load Reference Waveforms", self._ref_dir(),
            "Waveforms (*.npz *.csv *.json);;NumPy (*.npz);;CSV (*.csv);;JSON (*.json)",
        )
        if paths:
            self._load_dropped_waveforms(paths)

    def _clear_reference(self):
        self.view.clear_reference()
        self.ref_notes.setText("Reference cleared.")
        if hasattr(self, "compare_summary"):
            self.compare_summary.setText(format_compare_summary(None))
        self._paint_badge("—", "No reference")
        self._redisplay()

    def _ref_dir(self):
        path = os.path.join(repo_root(), "references")
        os.makedirs(path, exist_ok=True)
        return path

    def _waveform_paths(self, mime):
        if mime is None or not mime.hasUrls():
            return []
        found = []
        for url in mime.urls():
            path = url.toLocalFile()
            if path and is_waveform_path(path):
                found.append(path)
        return found

    def _drop_target_is_scope(self, obj):
        widget = obj if hasattr(obj, "window") else None
        if widget is None or widget.window() is not self:
            return False
        parent = widget
        while parent is not None and parent is not self:
            if isinstance(parent, QDialog):
                return False
            parent = parent.parentWidget()
        return True

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and QApplication.activeModalWidget() is None:
                if not self._space_belongs_to_editor() and self.isActiveWindow():
                    self.toggle_run_stop()
                    return True
        if etype == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
        ):
            mods = event.modifiers()
            shift_only = mods in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
            if shift_only and QApplication.activeModalWidget() is None:
                if not self._space_belongs_to_editor() and self.isActiveWindow():
                    if self._handle_nav_key(event.key(), bool(mods & Qt.KeyboardModifier.ShiftModifier)):
                        return True
        if etype in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop) and self._drop_target_is_scope(obj):
            paths = self._waveform_paths(event.mimeData())
            if paths:
                event.acceptProposedAction()
                if etype == QEvent.Type.Drop:
                    self._load_dropped_waveforms(paths)
                return True
        if self._handle_drag is not None:
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self._cancel_handle_drag()
                return True
            if etype == QEvent.Type.MouseMove:
                self._update_handle_drag(QCursor.pos())
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._finish_handle_drag()
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime is not None and mime.hasFormat("application/x-micsig-channel"):
            event.acceptProposedAction()
            return
        if self._waveform_paths(mime):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event):
        mime = event.mimeData()
        if mime is not None and mime.hasFormat("application/x-micsig-channel"):
            name = bytes(mime.data("application/x-micsig-channel")).decode("utf-8")
            self._bring_channel_back(name)
            event.acceptProposedAction()
            return
        paths = [path for path in self._waveform_paths(mime) if os.path.isfile(path)]
        if not paths:
            event.ignore()
            return
        self._load_dropped_waveforms(paths)
        event.acceptProposedAction()

    def _show_reference_panel(self):
        dock = self._docks.get("Reference / Auto-Verify")
        if dock is None:
            return
        dock.setVisible(True)
        dock.raise_()

    def apply_file_settings(self, settings):
        """Push file settings onto the controls.

        This does not stop the scope and does not wait. ``push_settings`` only
        updates the worker dictionaries. A running Live USB stream restarts
        itself after its existing debounce once the new command is stable.
        """
        if not settings:
            return
        timebase = settings.get("timebase")
        if timebase and self.tb_cb.findText(str(timebase)) >= 0:
            self._set_timebase(str(timebase))
        mode = settings.get("trigger_mode")
        if str(mode) in ("No Trigger (Free-Run)", "Off"):
            mode = "Off"
        if mode and self.mode_cb.findText(str(mode)) >= 0:
            self.mode_cb.blockSignals(True)
            self.mode_cb.setCurrentText(str(mode))
            self.mode_cb.blockSignals(False)
            self._sync_trigger_line()
        source = settings.get("trigger_source")
        if source and self.src_cb.findText(str(source)) >= 0:
            self._set_combo(self.src_cb, str(source))
        slope = str(settings.get("trigger_slope") or "")
        if slope in ("r", "f", "e"):
            self.edge_cb.blockSignals(True)
            self.edge_cb.setCurrentIndex({"r": 0, "f": 1, "e": 2}[slope])
            self.edge_cb.blockSignals(False)
        if settings.get("trigger_level") not in (None, ""):
            try:
                level = float(settings["trigger_level"])
            except (TypeError, ValueError):
                level = None
            if level is not None:
                self.lvl_spin.blockSignals(True)
                self.lvl_spin.setValue(level)
                self.lvl_spin.blockSignals(False)
                self.view.set_trigger_level(level)
        for ch in settings.get("channels") or []:
            name = str(ch.get("name") or "")
            if name not in ("CH1", "CH2", "CH3", "CH4"):
                continue
            index = int(name[2]) - 1
            if ch.get("vdiv") and self.ch_vdiv[index].findText(str(ch["vdiv"])) >= 0:
                self._set_combo(self.ch_vdiv[index], str(ch["vdiv"]))
            if ch.get("coupling") and self.ch_coup[index].findText(str(ch["coupling"])) >= 0:
                self._set_combo(self.ch_coup[index], str(ch["coupling"]))
            if ch.get("probe") and self.ch_probe[index].findText(str(ch["probe"])) >= 0:
                self._set_combo(self.ch_probe[index], str(ch["probe"]))
            if "label" in ch:
                self.ch_label[index].setText(str(ch.get("label") or ""))
            if "enabled" in ch:
                self._set_channel_enabled(index, bool(ch.get("enabled")), notify=False)
        self.push_settings()

    def _install_loaded_reference(self, slot, loaded):
        factor = PROBE_SCALES.get(self.ch_probe[0].currentText(), 1.0)
        y = loaded.display_y(fallback_factor=factor)
        meta = {
            "title": loaded.title,
            "notes": loaded.notes,
            "timebase": str((loaded.settings or {}).get("timebase") or ""),
            "inferred": "1" if loaded.inferred else "0",
        }
        self.view.store_reference(slot, loaded.t, y, meta, draw=True)
        box = self.show_ref_a if slot == "A" else self.show_ref_b
        box.blockSignals(True)
        box.setChecked(True)
        box.blockSignals(False)
        self.view.set_ref_visible(slot, True)

    def _load_dropped_waveforms(self, paths):
        paths = [path for path in paths if path and os.path.isfile(path) and is_waveform_path(path)]
        if not paths:
            self._status = "No waveform in that drop"
            self._refresh_status()
            return
        extra = ""
        if len(paths) > 2:
            extra = f" (first 2 of {len(paths)})"
            paths = paths[:2]
        loaded = []
        for path in paths:
            item = load_waveform_file(path)
            if item is None:
                self._status = f"Could not read {os.path.basename(path)}"
                self._refresh_status()
                return
            loaded.append(item)
        if self.apply_settings_cb.isChecked():
            self.apply_file_settings(loaded[0].scope_settings())
        layout = (loaded[0].settings or {}).get("view_layout")
        if isinstance(layout, str) and layout.strip():
            try:
                import json
                layout = json.loads(layout)
            except (TypeError, ValueError):
                layout = None
        if isinstance(layout, dict) and layout:
            self._apply_view_layout(layout)
        self._install_loaded_reference("A", loaded[0])
        if len(loaded) == 2:
            self._install_loaded_reference("B", loaded[1])
            self._set_compare_sources("Ref A", "Ref B")
        else:
            self.view.clear_reference_slot("B")
            self._set_compare_sources("CH1", "Ref A")
        self._set_compare_preset("Aligned Voltage Error", redisplay=False)
        self._show_reference_panel()
        if len(loaded) == 2:
            note = f"{loaded[0].title}  vs  {loaded[1].title}"
        else:
            note = loaded[0].title
        if loaded[0].inferred:
            note += "\nTimebase and scale were inferred from the waveform."
        self.ref_notes.setText(note + extra)
        self._status = f"Loaded {len(loaded)} waveform{'s' if len(loaded) != 1 else ''}{extra}"
        self._refresh_status()
        self._redisplay()

    def _apply_reference_file(self, path, auto_setup=True):
        meta = self.view.load_reference_npz(path)
        if not meta:
            self._status = "Invalid reference file"
            self._refresh_status()
            return None
        if self.view._ref_data:
            ref_t, ref_y = self.view._ref_data
            self.view.store_reference("A", ref_t, ref_y, meta, draw=False)
        if auto_setup:
            tb = meta.get("timebase")
            if not tb or self.tb_cb.findText(str(tb)) < 0:
                tb = suggest_timebase(float(meta.get("_span_s", 0.0)))
            self._set_timebase(str(tb))
            vdiv = str(meta.get("vdiv") or "")
            probe = str(meta.get("probe") or "")
            if self.ch_vdiv[0].findText(vdiv) < 0 or self.ch_probe[0].findText(probe) < 0:
                vdiv, probe = suggest_hardware_scale(
                    float(meta.get("_ymin", 0.0)),
                    float(meta.get("_ymax", 1.0)),
                    f"{meta.get('notes', '')} {meta.get('title', '')}",
                )
            self._set_combo(self.ch_vdiv[0], vdiv)
            self._set_combo(self.ch_probe[0], probe)
            coupling = str(meta.get("coupling") or "")
            if coupling in ("DC", "AC", "GND"):
                self._set_combo(self.ch_coup[0], coupling)
            if meta.get("triggerlevel"):
                try:
                    self.lvl_spin.setValue(float(meta["triggerlevel"]))
                except (TypeError, ValueError):
                    pass
            self._set_channel_enabled(0, True, notify=False)
            self.pan_slider.setValue(0)
            self._set_math("CH1 vs REF (Auto-Verify)", redisplay=False)
            self.push_settings()
        span = timebase_to_us(self.tb_cb.currentText()) * 1e-6 * 10.0
        enabled = [box.isChecked() for box in self.ch_en]
        mults = [PROBE_SCALES[box.currentText()] for box in self.ch_probe]
        ref_y = self.view._ref_data[1] if self.view._ref_data else None
        self.view.apply_display_scale(span, self._display_volts_per_div(enabled, mults), ref_y)
        title = meta.get("title", os.path.basename(path))
        notes = meta.get("notes", "")
        self.ref_notes.setText(f"{title}\n{notes}")
        self._status = (
            f"Reference: {title} ({self.tb_cb.currentText()}, "
            f"{self.ch_vdiv[0].currentText()}, {self.ch_probe[0].currentText()})"
        )
        if self._active_test is None:
            self.guide.setHtml(f"<h2>{title}</h2><p>{notes}</p>")
        self._refresh_status()
        self._redisplay()
        return meta

    def _set_channel_enabled(self, index, enabled, notify=True):
        """Keep the toolbar button and the dock checkbox on the same state.

        Both controls call this. Signals are blocked while the pair is written,
        so the two toggled handlers cannot re-enter.
        """
        enabled = bool(enabled)
        box = self.ch_en[index]
        buttons = getattr(self, "_ch_tb_all", None) or getattr(self, "ch_tb", None)
        btn = buttons[index] if buttons and index < len(buttons) else None
        changed = box.isChecked() != enabled or (btn is not None and btn.isChecked() != enabled)
        box.blockSignals(True)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(enabled)
        box.setChecked(enabled)
        box.blockSignals(False)
        if btn is not None:
            btn.blockSignals(False)
            self._paint_channel_button(index)
        if notify and changed:
            self.push_settings()
            # A channel turned on mid-stream starts with an empty ring while
            # the other channels already hold a full buffer. Reset so every
            # active channel stays the same length. Paused captures keep the
            # frozen traces for offline zoom.
            self._reset_live_ring()
            self._redisplay()

    def _paint_channel_button(self, index):
        name = f"CH{index + 1}"
        color = CH_COLORS[name]
        buttons = getattr(self, "_ch_tb_all", None) or self.ch_tb
        btn = buttons[index]
        if btn.isChecked():
            btn.setStyleSheet(
                "QPushButton {"
                f"background: {color}; color: #121417; font-weight: bold;"
                f"border: 1px solid {color}; border-radius: 4px; padding: 3px 7px;"
                "}"
            )
        else:
            btn.setStyleSheet(
                "QPushButton {"
                f"background: #0D1117; color: {color}; font-weight: bold;"
                f"border: 1px solid {color}; border-radius: 4px; padding: 3px 7px;"
                "}"
                "QPushButton:hover { background: #21262D; }"
            )

    def _set_combo(self, combo, text):
        combo.blockSignals(True)
        index = combo.findText(text)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _update_badge(self, stats):
        verify = next((val for val in stats.values() if isinstance(val, dict) and "verdict" in val), None)
        pf = self._active_test.pass_fail if self._active_test else None
        if pf is None and verify is None:
            if self.view._ref_data is not None:
                self._paint_badge("REF", "Reference loaded — choose CH1 vs REF to score it")
            else:
                self._paint_badge("—", "No reference")
            return
        ok = True
        detail = []
        if verify is not None:
            ok = verify["verdict"] == "PASS"
            detail.append(f"match {verify['duty']:.1f}%")
        if pf is not None and pf.min_match_pct is not None:
            match = verify["duty"] if verify else -1
            if match < pf.min_match_pct:
                ok = False
            detail.append(f"need ≥ {pf.min_match_pct:.0f}%")
        ch = stats.get(pf.channel) if pf else None
        if pf and any(getattr(pf, key) is not None for key in ("vpp_min", "vpp_max", "freq_min", "freq_max")):
            if not isinstance(ch, dict):
                ok = False
            else:
                vpp = ch.get("vpp")
                freq = ch.get("freq") or 0.0
                if pf.vpp_min is not None and (vpp is None or vpp < pf.vpp_min):
                    ok = False
                if pf.vpp_max is not None and (vpp is None or vpp > pf.vpp_max):
                    ok = False
                if pf.freq_min is not None and freq < pf.freq_min:
                    ok = False
                if pf.freq_max is not None and freq > pf.freq_max:
                    ok = False
                if isinstance(vpp, float):
                    detail.append(f"{pf.channel} {format_voltage(vpp)}pp @ {freq:.0f} Hz")
        self._paint_badge("PASS" if ok else "FAIL", " | ".join(detail) or "Checked")

    def _paint_badge(self, word, detail=""):
        colors = {"PASS": "#00E676", "FAIL": "#FF5252", "REF": "#58A6FF", "—": "#8B949E"}
        self.badge_word.setText(word)
        self.badge_word.setStyleSheet(
            f"color: {colors.get(word, '#E6EDF3')}; font-size: 22px; font-weight: bold; background: transparent;"
        )
        if detail:
            self.badge_detail.setText(detail)

    def _shutdown_hantek_workers(self):
        for worker in (self.hantek_worker, self.hantek_sim_worker):
            if hasattr(worker, "shutdown"):
                worker.shutdown()

    def _apply_source_channel_mode(self, name):
        count = channel_count_for_source(name)
        self._channel_count = count
        for i in range(8):
            visible = i < count
            if i < len(getattr(self, "_ch_tb_actions", [])):
                self._ch_tb_actions[i].setVisible(visible)
            if i < len(getattr(self, "_ch_tb_all", [])):
                self._ch_tb_all[i].setVisible(visible)
            if i < len(getattr(self, "_tb_ch_actions", [])):
                self._tb_ch_actions[i].setVisible(visible)
            if i < len(getattr(self, "tb_ch", [])):
                self.tb_ch[i].setVisible(visible)
            if i < len(getattr(self, "_ch_row_widgets", [])):
                for widget in self._ch_row_widgets[i]:
                    widget.setVisible(visible)
        self.ch_tb = list(self._ch_tb_all[:count])
        if hasattr(self, "tb_ch") and getattr(self, "_tb_all_locked", True):
            for i, box in enumerate(self.tb_ch):
                box.blockSignals(True)
                box.setChecked(i < count)
                box.blockSignals(False)
        current = self.src_cb.currentText()
        self.src_cb.blockSignals(True)
        self.src_cb.clear()
        self.src_cb.addItems([f"CH{i}" for i in range(1, count + 1)])
        if self.src_cb.findText(current) >= 0:
            self.src_cb.setCurrentText(current)
        else:
            self.src_cb.setCurrentText("CH1")
        self.src_cb.blockSignals(False)
        if count >= 8:
            for i in range(8):
                self._set_channel_enabled(i, True, notify=False)
                self._paint_channel_button(i)
        else:
            for i in range(4, 8):
                self._set_channel_enabled(i, False, notify=False)
            self._set_layout_mode(LAYOUT_OVERLAY)
            self._close_popout()
        self.push_settings()

    def _set_layout_mode(self, mode):
        mode = mode if mode in LAYOUT_MODES else LAYOUT_OVERLAY
        if self._channel_count < 8:
            mode = LAYOUT_OVERLAY
        self._layout_mode = mode
        overlay = mode == LAYOUT_OVERLAY
        view_mode = getattr(self, "_view_mode", MODE_LINKED)
        dual = self._dual_monitor_active()
        show_main = overlay and view_mode == MODE_LINKED and not dual
        self.view.setVisible(show_main)
        self.stacked_view.setVisible(mode == LAYOUT_STACKED)
        self.split_view.setVisible(mode == LAYOUT_SPLIT)
        if hasattr(self, "linked_split_view"):
            self.linked_split_view.setVisible(overlay and view_mode == MODE_LINKED_SPLIT)
        if hasattr(self, "unlocked_view"):
            self.unlocked_view.setVisible(overlay and view_mode == MODE_UNLOCKED)
        if hasattr(self, "main_channel_board"):
            self.main_channel_board.setVisible(overlay and dual and view_mode == MODE_LINKED)
            if overlay and dual and view_mode == MODE_LINKED:
                self.linked_split_view.setVisible(False)
                self.unlocked_view.setVisible(False)
        if hasattr(self, "time_link_bar"):
            self.time_link_bar.setVisible(bool(dual))
        if hasattr(self, "_layout_actions"):
            for name, act in self._layout_actions.items():
                act.setChecked(name == mode)
        self._paint_secondary_views()
        if self._last_traces is not None and overlay:
            self._redisplay()

    def _pop_out_high_channels(self):
        if self._popout is not None:
            self._popout.show()
            self._popout.raise_()
            self._paint_secondary_views()
            return self._popout
        self._popout = PopoutPlotWindow(parent=None)
        self._popout.show()
        self._paint_secondary_views()
        return self._popout

    def _close_popout(self):
        if self._popout is None:
            return
        win = self._popout
        self._popout = None
        win.close()
        win.deleteLater()

    def _apply_monitor_preset(self, preset):
        preset = preset if preset in LAYOUT_PRESETS else PRESET_SINGLE
        if preset == PRESET_SINGLE:
            self._close_popout()
            for dock in self._docks.values():
                dock.setFloating(False)
            return
        if preset == PRESET_DUAL_CONTROLS:
            for name in ("Controls", "Measurements", "Decoder Table"):
                dock = self._docks.get(name)
                if dock is None:
                    continue
                dock.setVisible(True)
                dock.setFloating(True)
            return
        if preset == PRESET_DUAL_SPLIT:
            if self._channel_count >= 8:
                self._set_layout_mode(LAYOUT_SPLIT)
            self._pop_out_high_channels()

    def _paint_secondary_views(self):
        traces = self._newest_traces if self._newest_traces is not None else self._last_traces
        rate = self._newest_rate or self._last_rate
        if not traces or rate <= 0:
            return
        enabled = [box.isChecked() for box in self.ch_en]
        hires = bool(getattr(self, "act_hires", None) and self.act_hires.isChecked())
        if self._layout_mode == LAYOUT_STACKED and self.stacked_view.isVisible() and not self.isMinimized():
            self.stacked_view.draw_traces(traces, enabled, rate, hires=hires)
        if self._layout_mode == LAYOUT_SPLIT and self.split_view.isVisible() and not self.isMinimized():
            self.split_view.draw_traces(traces, enabled, rate, hires=hires)
        pan = self.pan_slider.value() / 1000.0 if hasattr(self, "pan_slider") else 1.0
        offsets = self.view.layout.snapshot() if hasattr(self, "view") else {}
        mults = [PROBE_SCALES[box.currentText()] for box in self.ch_probe]
        refs = {}
        for slot in ("A", "B"):
            item = (getattr(self.view, "_refs", None) or {}).get(slot)
            if item is not None and self.view._ref_visible.get(slot, True):
                refs[slot] = (item[0], item[1])
        main_traces = traces
        main_enabled = enabled
        if self._dual_monitor_active():
            keep = set(channels_on_monitor(self._channel_monitors, 0, count=self._channel_count))
            main_traces = {name: traces[name] for name in keep if name in (traces or {})}
            main_enabled = [
                bool(enabled[i]) and f"CH{i + 1}" in keep
                for i in range(len(enabled))
            ]
        self._refresh_trigger_time(traces, rate)
        if self._cursors_on:
            self._ensure_cursor_times(traces, rate)
        if getattr(self, "_view_mode", MODE_LINKED) == MODE_LINKED_SPLIT and self.linked_split_view.isVisible():
            self.linked_split_view.draw_traces(
                main_traces, main_enabled, rate,
                overview_ms=self._overview_ms,
                detail_ms=self._detail_ms,
                detail_center_frac=self._detail_center_frac,
                pan_frac=pan,
                offsets=offsets,
                probe_mults=mults,
                refs=refs,
            )
        if self._dual_monitor_active():
            self._paint_main_channel_board(traces, enabled, rate, pan, offsets, mults)
        if getattr(self, "_view_mode", MODE_LINKED) == MODE_UNLOCKED and self.unlocked_view.isVisible():
            source_a = self.compare_source_a.currentText() if hasattr(self, "compare_source_a") else "CH1"
            source_b = self.compare_source_b.currentText() if hasattr(self, "compare_source_b") else "Ref A"
            stamp = self._view_is_unlocked()
            if self._compare_preset != "Off":
                from view_layer import compare_needs_unlocked_stamp
                stamp = stamp or compare_needs_unlocked_stamp(
                    source_a, source_b, self._channel_ms, compare_channel="CH1"
                )
            ref_channel = source_a if str(source_a).startswith("CH") else "CH1"
            self.unlocked_view.draw_traces(
                main_traces, main_enabled, rate,
                channel_ms=self._channel_ms,
                pan_frac=pan,
                offsets=offsets,
                probe_mults=mults,
                refs=refs,
                ref_channel=ref_channel,
                unlocked_stamp=stamp,
            )
        pop = self._popout
        if pop is not None and pop.isVisible() and not pop.isMinimized():
            pop.draw_traces(traces, enabled, rate, hires=hires)
        detached = getattr(self, "_channel_window", None)
        if detached is not None and detached.isVisible() and not detached.isMinimized():
            names = channels_on_monitor(
                self._channel_monitors, 1,
                enabled=enabled, count=self._channel_count,
            )
            main_names = channels_on_monitor(
                self._channel_monitors, 0, enabled=enabled, count=self._channel_count
            )
            detached.draw(
                traces, enabled, rate, names, self._channel_ms, self._view_mode,
                self._overview_ms, self._detail_ms, self._detail_center_frac,
                pan, offsets, mults, refs, arrange=self._monitor_arrange,
                main_channel_ms=self._channel_ms,
                main_channels=main_names,
                trigger_t=self._trigger_time,
                trigger_on=self._trigger_marker_on(),
                cursor_t1=self._cursor_t1,
                cursor_t2=self._cursor_t2,
                cursors_on=self._cursors_on,
                unlocked_mode=self._view_is_unlocked(),
            )
        self._sync_linked_time_marks()

    def _dual_monitor_active(self):
        return any(int(v) == 1 for v in getattr(self, "_channel_monitors", {}).values())

    def _second_screen_ok(self):
        return second_monitor_available(simulate=getattr(self, "_simulate_second_screen", False))

    def _on_monitor_preset_combo(self, _index=None):
        key = self.monitor_cb.currentData() or PRESET_ALL_ONE
        self._apply_monitor_channel_preset(str(key))

    def _apply_monitor_channel_preset(self, preset):
        preset = preset if preset in PRESET_LABELS else PRESET_ALL_ONE
        arrange = "side" if preset == PRESET_2_2_SIDE else "stacked"
        self._apply_channel_monitors(
            monitors_for_preset(preset, self._channel_count),
            layout=preset,
            arrange=arrange,
        )

    def _apply_channel_monitors(self, monitors, layout=PRESET_ALL_ONE, arrange="stacked"):
        monitors = normalize_monitors(monitors, self._channel_count)
        wanted_dual = any(int(v) == 1 for v in monitors.values())
        if wanted_dual and not self._second_screen_ok():
            monitors = fallback_monitors(monitors, False)
            layout = PRESET_ALL_ONE
            self._status = "Second monitor not connected. Showing all channels on this screen."
            self._refresh_status()
        self._channel_monitors = monitors
        self._monitor_layout = layout if layout in PRESET_LABELS else PRESET_ALL_ONE
        self._monitor_arrange = "side" if arrange == "side" else "stacked"
        if hasattr(self, "monitor_cb"):
            idx = self.monitor_cb.findData(self._monitor_layout)
            if idx >= 0:
                self.monitor_cb.blockSignals(True)
                self.monitor_cb.setCurrentIndex(idx)
                self.monitor_cb.blockSignals(False)
        for key, act in getattr(self, "_channel_monitor_actions", {}).items():
            act.setChecked(key == self._monitor_layout)
        if self._dual_monitor_active():
            self._ensure_channel_window()
        else:
            self._close_channel_window()
        self._set_layout_mode(self._layout_mode)
        self._paint_secondary_views()

    def _ensure_channel_window(self):
        if self._channel_window is None:
            self._channel_window = DetachedScopeWindow(parent=None)
            self._channel_window.channel_dropped.connect(self._move_channel_to_other_monitor)
            self._channel_window.bring_back_requested.connect(self._bring_channel_back)
            self._channel_window.closed.connect(self._on_channel_window_closed)
            self._channel_window.cursor_moved.connect(self._on_linked_cursor_moved)
            self._channel_window.offset_changed.connect(self._on_pane_offset_changed)
            self._channel_window.handle_drag.connect(self._on_detached_handle_drag)
        place_on_second_screen(self._channel_window, simulate=self._simulate_second_screen)
        self._channel_window.show()
        self._channel_window.raise_()
        return self._channel_window

    def _close_channel_window(self):
        win = getattr(self, "_channel_window", None)
        if win is None:
            return
        self._channel_window = None
        win.close()
        win.deleteLater()

    def _on_channel_window_closed(self):
        if getattr(self, "_channel_window", None) is None:
            return
        self._channel_window = None
        self._channel_monitors = default_monitors(self._channel_count)
        self._monitor_layout = PRESET_ALL_ONE
        self._set_layout_mode(self._layout_mode)

    def _channel_button_menu(self, name, button, pos):
        menu = QMenu(self)
        if int(self._channel_monitors.get(name, 0)) == 1:
            act = menu.addAction("Bring back")
            act.triggered.connect(lambda: self._bring_channel_back(name))
        else:
            act = menu.addAction("Move to other monitor")
            act.triggered.connect(lambda: self._move_channel_to_other_monitor(name))
        menu.exec(button.mapToGlobal(pos))

    def _on_pane_offset_changed(self, name, value):
        drag = self._handle_drag
        if drag is not None and drag.get("cancelled") and str(name) == drag.get("name"):
            self._restore_handle_offset(name, drag["offset"])
            return
        if hasattr(self, "view"):
            self.view.layout.set_offset(str(name), float(value))

    def _on_main_handle_drag(self, phase, name):
        self._on_handle_drag_phase(phase, name, source_monitor=0)

    def _on_board_handle_drag(self, phase, name):
        self._on_handle_drag_phase(phase, name, source_monitor=0)

    def _on_detached_handle_drag(self, phase, name):
        self._on_handle_drag_phase(phase, name, source_monitor=1)

    def _source_window_for_drag(self, source_monitor):
        if int(source_monitor) == 1:
            return getattr(self, "_channel_window", None)
        return self

    def _ensure_drag_chrome(self):
        if self._drag_ghost is None:
            self._drag_ghost = ChannelDragGhost()
        if self._main_drop_preview is None:
            self._main_drop_preview = ChannelDropPreview(self.centralWidget())

    def _on_handle_drag_phase(self, phase, name, source_monitor):
        phase = str(phase)
        if phase == "start":
            self._begin_handle_drag(name, source_monitor)
        elif phase == "move":
            if self._handle_drag is None:
                self._begin_handle_drag(name, source_monitor)
            self._update_handle_drag(QCursor.pos())
        elif phase == "finish":
            self._finish_handle_drag()

    def _begin_handle_drag(self, name, source_monitor):
        name = str(name)
        self._ensure_drag_chrome()
        self._handle_drag = {
            "name": name,
            "source": int(source_monitor),
            "offset": float(self.view.layout.offset(name)),
            "armed": False,
            "cancelled": False,
            "opened_preview": False,
            "dual_before": self._dual_monitor_active(),
        }

    def _update_handle_drag(self, global_pos):
        drag = self._handle_drag
        if drag is None:
            return
        if drag.get("cancelled"):
            self._restore_handle_offset(drag["name"], drag["offset"])
            return
        source = self._source_window_for_drag(drag["source"])
        past = pointer_past_window_edge(source, global_pos, EDGE_THRESHOLD_PX)
        can_switch = self._second_screen_ok()
        armed = bool(past and can_switch)
        drag["armed"] = armed
        if not armed:
            self._hide_drag_preview()
            return
        target = target_monitor_for_drag(drag["source"])
        caption = "Drop on second monitor" if target == 1 else "Drop on main window"
        color = CH_COLORS.get(drag["name"], "#E6EDF3")
        self._drag_ghost.show_for(drag["name"], color, caption, global_pos)
        if target == 1:
            if self._channel_window is None:
                self._ensure_channel_window()
                drag["opened_preview"] = not drag["dual_before"]
            preview = getattr(self._channel_window, "drop_preview", None)
            if preview is None and self._channel_window is not None:
                preview = ChannelDropPreview(self._channel_window.centralWidget())
                self._channel_window.drop_preview = preview
            if preview is not None:
                preview.show_for(drag["name"], caption)
            if self._main_drop_preview is not None:
                self._main_drop_preview.hide()
        else:
            if self._main_drop_preview is not None:
                self._main_drop_preview.show_for(drag["name"], caption)
            preview = getattr(getattr(self, "_channel_window", None), "drop_preview", None)
            if preview is not None:
                preview.hide()

    def _hide_drag_preview(self):
        if self._drag_ghost is not None:
            self._drag_ghost.hide()
        if self._main_drop_preview is not None:
            self._main_drop_preview.hide()
        preview = getattr(getattr(self, "_channel_window", None), "drop_preview", None)
        if preview is not None:
            preview.hide()

    def _restore_handle_offset(self, name, offset):
        self.view.set_channel_offset(name, offset, redraw=True)
        for board in (
            getattr(self, "main_channel_board", None),
            getattr(getattr(self, "_channel_window", None), "board", None),
        ):
            if board is None:
                continue
            pane = board.panes.get(name)
            if pane is not None:
                pane.set_offset(offset)

    def _cancel_handle_drag(self):
        drag = self._handle_drag
        if drag is None:
            return
        drag["cancelled"] = True
        drag["armed"] = False
        self._restore_handle_offset(drag["name"], drag["offset"])
        self._hide_drag_preview()
        if drag.get("opened_preview") and not drag.get("dual_before"):
            self._close_channel_window()
        self._status = f"{drag['name']} stayed on its window"
        self._refresh_status()

    def _finish_handle_drag(self):
        drag = self._handle_drag
        if drag is None:
            return
        if drag.get("cancelled"):
            self._restore_handle_offset(drag["name"], drag["offset"])
            self._handle_drag = None
            self._hide_drag_preview()
            return
        armed = bool(drag.get("armed"))
        name = drag["name"]
        source = int(drag["source"])
        self._hide_drag_preview()
        self._handle_drag = None
        if not armed:
            return
        if source == 0:
            self._move_channel_to_other_monitor(name)
        else:
            self._bring_channel_back(name)

    def _move_channel_to_other_monitor(self, name):
        name = str(name)
        if name not in self._channel_monitors:
            return
        if not self._second_screen_ok():
            self._status = "Second monitor not connected. Showing all channels on this screen."
            self._refresh_status()
            return
        self._channel_monitors[name] = 1
        self._monitor_layout = PRESET_ALL_ONE
        self._ensure_channel_window()
        self._set_layout_mode(self._layout_mode)
        self._paint_secondary_views()

    def _bring_channel_back(self, name):
        name = str(name)
        if name in self._channel_monitors:
            self._channel_monitors[name] = 0
        if not self._dual_monitor_active():
            self._monitor_layout = PRESET_ALL_ONE
            self._close_channel_window()
        self._set_layout_mode(self._layout_mode)
        self._paint_secondary_views()

    def _paint_main_channel_board(self, traces, enabled, rate, pan, offsets, mults):
        names = channels_on_monitor(
            self._channel_monitors, 0, enabled=enabled, count=self._channel_count
        )
        self.main_channel_board.set_arrange(self._monitor_arrange)
        self.main_channel_board.set_channels(names)
        unlocked = self._view_is_unlocked()
        for name in names:
            pane = self.main_channel_board.panes.get(name)
            if pane is None or name not in (traces or {}):
                continue
            idx = int(name[2:]) - 1
            probe = float(mults[idx]) if idx < len(mults) else 1.0
            y = np.asarray(traces[name], dtype=np.float64) * probe
            ms = float(self._channel_ms.get(name, 1.0) or 1.0)
            pane.set_stamp(ms, unlocked=unlocked)
            pane.draw(
                y, rate, ms, pan_frac=pan,
                offset=float((offsets or {}).get(name, 0.0) or 0.0),
            )
            pane.set_time_marks(
                self._trigger_time,
                self._trigger_marker_on(),
                self._cursor_t1,
                self._cursor_t2,
                self._cursors_on,
            )

    def _zero_calibrate_hantek(self):
        if not is_hantek_source(self.hw_cb.currentText()) or self.hw_cb.currentText().startswith("Hantek 1008C (Sim)"):
            self._status = "Zero Calibrate needs a live Hantek 1008C"
            self._refresh_status()
            return
        if not self.hantek_worker.isRunning():
            self.start_acq()
        self.hantek_worker.request_zero_calibrate()
        self._status = "Zero Calibrate: ground every input after warm-up"
        self._refresh_status()

    def _channel_names(self):
        return [f"CH{i}" for i in range(1, int(self._channel_count) + 1)]

    def _selected_tb_channels(self):
        names = []
        for i, box in enumerate(getattr(self, "tb_ch", [])):
            if i < self._channel_count and box.isChecked():
                names.append(f"CH{i + 1}")
        return names

    def _trigger_marker_on(self):
        # The vertical marker is the shared trigger moment on the capture.
        # It stays visible in every window whenever that moment can be found.
        return self._trigger_time is not None

    def _trigger_slope_code(self):
        idx = self.edge_cb.currentIndex() if hasattr(self, "edge_cb") else 0
        return ["r", "f", "e"][min(2, max(0, int(idx)))]

    def _refresh_trigger_time(self, traces, rate):
        traces = traces or {}
        source = self.src_cb.currentText() if hasattr(self, "src_cb") else "CH1"
        y = traces.get(source)
        if y is None:
            self._trigger_time = None
            return
        level = float(self.lvl_spin.value()) if hasattr(self, "lvl_spin") else 1.0
        self._trigger_time = find_trigger_time(y, rate, level, self._trigger_slope_code())

    def _ensure_cursor_times(self, traces=None, rate=None):
        if self._cursor_t1 is not None and self._cursor_t2 is not None:
            return
        traces = traces if traces is not None else (
            self._newest_traces if self._newest_traces is not None else self._last_traces
        )
        rate = rate if rate is not None else (self._newest_rate or self._last_rate)
        if not traces or not rate:
            return
        name = next((n for n in ("CH1", "CH2", "CH3", "CH4") if n in traces), None)
        if name is None:
            return
        y = np.asarray(traces[name], dtype=np.float64).reshape(-1)
        if len(y) < 2:
            return
        ms = float(self._channel_ms.get(name, 1.0) or 1.0)
        pan = self.pan_slider.value() / 1000.0 if hasattr(self, "pan_slider") else 1.0
        t, _sl, _a, _b = slice_samples(y, rate, span_seconds(ms), pan_frac=pan)
        if len(t) < 2:
            span = (len(y) - 1) / float(rate)
            self._cursor_t1 = 0.25 * span
            self._cursor_t2 = 0.75 * span
            return
        t0, t1 = float(t[0]), float(t[-1])
        self._cursor_t1 = t0 + 0.25 * (t1 - t0)
        self._cursor_t2 = t0 + 0.75 * (t1 - t0)

    def _on_linked_cursor_moved(self, which, t1, t2):
        if self._syncing_cursors:
            return
        self._cursor_t1 = float(t1)
        self._cursor_t2 = float(t2)
        self._cursors_on = True
        if hasattr(self, "act_rulers") and not self.act_rulers.isChecked():
            self.act_rulers.setChecked(True)
        dt = abs(self._cursor_t2 - self._cursor_t1)
        hz = (1.0 / dt) if dt > 1e-12 else 0.0
        self._rulers = f"Δt {dt * 1000:.3f} ms    {hz:.1f} Hz"
        self._sync_linked_time_marks()
        self._refresh_status()

    def _place_linked_rulers_on_edges(self, channel, count, rising=True):
        traces = self._newest_traces if self._newest_traces is not None else self._last_traces
        rate = self._newest_rate or self._last_rate
        if not traces or channel not in traces or rate <= 0:
            return False
        y = np.asarray(traces[channel], dtype=np.float64).reshape(-1)
        if len(y) < 8:
            return False
        lo, hi = float(np.min(y)), float(np.max(y))
        span = hi - lo
        if span < 0.05:
            return False
        mid = 0.5 * (hi + lo)
        hyst = max(0.05 * span, 0.02)
        low = y < (mid - hyst)
        high = y > (mid + hyst)
        decisive = np.flatnonzero(low | high)
        if len(decisive) < 2:
            return False
        state_high = high[decisive]
        if rising:
            crossings = decisive[1:][state_high[1:] & ~state_high[:-1]]
        else:
            crossings = decisive[1:][~state_high[1:] & state_high[:-1]]
        count = max(2, min(8, int(count)))
        if len(crossings) < count:
            return False
        self._cursor_t1 = float(crossings[0]) / float(rate)
        self._cursor_t2 = float(crossings[count - 1]) / float(rate)
        return True

    def _window_link_state(self):
        enabled = [box.isChecked() for box in self.ch_en]
        main_names = channels_on_monitor(
            self._channel_monitors, 0, enabled=enabled, count=self._channel_count
        )
        det_names = channels_on_monitor(
            self._channel_monitors, 1, enabled=enabled, count=self._channel_count
        )
        main_ms = window_timebase_values(self._channel_ms, main_names)
        det_ms = window_timebase_values(self._channel_ms, det_names)
        linked = windows_are_time_linked(main_ms, det_ms, unlocked=self._view_is_unlocked())
        return main_names, det_names, linked

    def _apply_time_link_chrome(self):
        if not hasattr(self, "time_link_bar"):
            return
        dual = self._dual_monitor_active()
        self.time_link_bar.setVisible(bool(dual))
        if not dual:
            return
        main_names, _det_names, linked = self._window_link_state()
        self.main_timebase_label.setText(window_timebase_label(self._channel_ms, main_names))
        self.main_link_badge.setText("Time-linked" if linked else "Unlocked")
        self.main_link_badge.setStyleSheet(
            "background: #1F6F3A; color: #D8F5E1; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
            if linked else
            "background: #9E6A03; color: #FFF8C5; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
        )
        unlocked = (not linked) or self._view_is_unlocked()
        self.main_unlocked_badge.setVisible(bool(unlocked))
        if self._cursors_on and self._cursor_t1 is not None and self._cursor_t2 is not None:
            self.main_delta_label.setText(format_cursor_delta(self._cursor_t1, self._cursor_t2))
        else:
            self.main_delta_label.setText("")

    def _sync_linked_time_marks(self):
        self._syncing_cursors = True
        try:
            trigger_on = self._trigger_marker_on()
            t1, t2 = self._cursor_t1, self._cursor_t2
            cursors_on = bool(self._cursors_on and t1 is not None and t2 is not None)
            if hasattr(self, "main_channel_board"):
                self.main_channel_board.set_time_marks(
                    self._trigger_time, trigger_on, t1, t2, cursors_on
                )
            if hasattr(self, "linked_split_view"):
                self.linked_split_view.set_time_marks(
                    self._trigger_time, trigger_on, t1, t2, cursors_on
                )
            if hasattr(self, "unlocked_view"):
                self.unlocked_view.set_time_marks(
                    self._trigger_time, trigger_on, t1, t2, cursors_on
                )
            detached = getattr(self, "_channel_window", None)
            if detached is not None:
                detached.set_time_marks(self._trigger_time, trigger_on, t1, t2, cursors_on)
                if cursors_on:
                    detached.delta_label.setText(format_cursor_delta(t1, t2))
            self._apply_time_link_chrome()
        finally:
            self._syncing_cursors = False

    def _view_is_unlocked(self):
        if getattr(self, "_view_mode", MODE_LINKED) == MODE_UNLOCKED:
            return True
        enabled = {}
        for i, box in enumerate(getattr(self, "ch_en", [])):
            if i < self._channel_count:
                enabled[f"CH{i + 1}"] = box.isChecked()
        if timebases_differ(self._channel_ms, enabled=enabled):
            return True
        return not getattr(self, "_tb_all_locked", True)

    def _sync_channel_ms_to_capture(self, label=None):
        ms = ms_per_div_from_label(label or self.tb_cb.currentText())
        self._channel_ms = snap_channels_together(self._channel_ms, ms, self._channel_names())
        self._overview_ms = ms
        if self._view_mode != MODE_LINKED_SPLIT:
            self._detail_ms = ms

    def _apply_display_timebase_to_selection(self, label):
        ms = ms_per_div_from_label(label)
        selected = self._selected_tb_channels() or self._channel_names()
        self._channel_ms = apply_timebase_to_channels(
            self._channel_ms, selected, ms, self._channel_names()
        )
        if self._view_mode == MODE_LINKED_SPLIT:
            self._detail_ms = ms
        if timebases_differ(self._channel_ms) or not self._tb_all_locked:
            self._set_view_mode(MODE_UNLOCKED if self._view_mode != MODE_LINKED_SPLIT else self._view_mode)

    def _on_tb_all_clicked(self, checked):
        if checked:
            self._lock_all_timebases()
        else:
            self._tb_all_locked = False
            self._refresh_timebase_badges()

    def _on_tb_channel_clicked(self, index):
        box = self.tb_ch[index]
        if self._tb_all_locked:
            self._tb_all_locked = False
            self.tb_all.blockSignals(True)
            self.tb_all.setChecked(False)
            self.tb_all.blockSignals(False)
            for i, other in enumerate(self.tb_ch):
                if i >= self._channel_count:
                    continue
                other.blockSignals(True)
                other.setChecked(i == index)
                other.blockSignals(False)
        elif not any(item.isChecked() for item in self.tb_ch[: self._channel_count]):
            box.blockSignals(True)
            box.setChecked(True)
            box.blockSignals(False)
        self._refresh_timebase_badges()
        if not self._tb_all_locked:
            self._apply_display_timebase_to_selection(self.tb_cb.currentText())
            self._redisplay()

    def _lock_all_timebases(self):
        self._tb_all_locked = True
        if hasattr(self, "tb_all"):
            self.tb_all.blockSignals(True)
            self.tb_all.setChecked(True)
            self.tb_all.blockSignals(False)
        for i, box in enumerate(getattr(self, "tb_ch", [])):
            box.blockSignals(True)
            box.setChecked(i < self._channel_count)
            box.blockSignals(False)
        capture_label = None
        shown = getattr(self, "_shown_capture", None) or {}
        capture_label = shown.get("timebase") or self.tb_cb.currentText()
        if capture_label and self.tb_cb.currentText() != capture_label:
            self._set_timebase(capture_label)
        self._sync_channel_ms_to_capture(capture_label)
        if self._view_mode == MODE_UNLOCKED:
            self._set_view_mode(MODE_LINKED)
        self._refresh_timebase_badges()
        self._redisplay()

    def _sync_timebase_checks(self):
        self._refresh_timebase_badges()

    def _refresh_timebase_badges(self):
        if not hasattr(self, "tb_badges"):
            return
        unlocked = self._view_is_unlocked()
        enabled_ms = {}
        for i, name in enumerate(self._channel_names()):
            if i < len(self.ch_en) and (self.ch_en[i].isChecked() or (i < len(self.tb_ch) and self.tb_ch[i].isChecked())):
                enabled_ms[name] = self._channel_ms.get(name, 1.0)
        differ = timebases_differ(enabled_ms)
        for i, badge in enumerate(self.tb_badges):
            name = f"CH{i + 1}"
            targeted = i < len(getattr(self, "tb_ch", [])) and self.tb_ch[i].isChecked()
            channel_on = i < len(getattr(self, "ch_en", [])) and self.ch_en[i].isChecked()
            show = i < self._channel_count and (targeted or channel_on) and (unlocked or differ)
            if show:
                ms = float(self._channel_ms.get(name, 1.0) or 1.0)
                badge.setText(f"{name}: {format_ms_per_div(ms)}")
                badge.setStyleSheet(
                    f"color: {CH_COLORS[name]}; font-weight: bold; padding: 0 3px;"
                )
                badge.show()
            else:
                badge.hide()
        self.tb_unlocked.setVisible(bool(unlocked or differ))

    def _apply_toolbar_layout(self, layout):
        layout = layout or load_toolbar_layout(self._qs)
        hidden = set(layout.get("hidden") or [])
        for widget in getattr(self, "_toolbar_widgets", {}).values():
            widget.setParent(self)
        self.toolbar.clear()
        for key in layout.get("order") or []:
            widget = self._toolbar_widgets.get(key)
            if widget is None:
                continue
            if key in hidden:
                widget.hide()
                continue
            action = self.toolbar.addWidget(widget)
            action.setVisible(True)
            widget.setVisible(True)
            if key == "channels":
                count = int(getattr(self, "_channel_count", 4))
                for i, btn in enumerate(self._ch_tb_all):
                    btn.setVisible(i < count)
        self.toolbar.addSeparator()
        edit_action = self.toolbar.addWidget(self.edit_toolbar_btn)
        self.edit_toolbar_btn.show()
        self._edit_toolbar_action = edit_action
        if hasattr(self, "tb_toolbar"):
            self.tb_toolbar.setVisible(bool(layout.get("timebase_row", True)))
        if hasattr(self, "monitor_cb"):
            self.monitor_cb.setVisible(bool(layout.get("monitor_control", True)))
        self._toolbar_layout = layout

    def _toolbar_context_menu(self, pos):
        menu = QMenu(self)
        act = menu.addAction("Customize Toolbar…")
        act.triggered.connect(self._customize_toolbar)
        sender = self.sender()
        widget = sender if sender is not None else self.toolbar
        menu.exec(widget.mapToGlobal(pos))

    def _customize_toolbar(self):
        dialog = CustomizeToolbarDialog(self._toolbar_layout, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        layout = dialog.result_layout()
        save_toolbar_layout(self._qs, layout)
        self._apply_toolbar_layout(layout)
        self._status = "Toolbar layout saved on this computer"
        self._refresh_status()

    def _reset_toolbar_layout(self):
        layout = reset_toolbar_layout(self._qs)
        self._apply_toolbar_layout(layout)

    def _toggle_split_view(self, checked=None):
        if checked is None:
            checked = self.split_btn.isChecked()
        self._set_view_mode(MODE_LINKED_SPLIT if checked else MODE_LINKED)

    def _toggle_unlocked_view(self, checked=None):
        if checked is None:
            checked = self.unlocked_btn.isChecked()
        if checked:
            self._tb_all_locked = False
            if hasattr(self, "tb_all"):
                self.tb_all.blockSignals(True)
                self.tb_all.setChecked(False)
                self.tb_all.blockSignals(False)
            self._set_view_mode(MODE_UNLOCKED)
            return
        self._lock_all_timebases()

    def _toggle_compare_from_toolbar(self, checked=None):
        if checked is None:
            checked = self.compare_btn.isChecked()
        self._show_reference_panel()
        if checked:
            refs = getattr(self.view, "_refs", None) or {}
            if not refs:
                self._load_ref_dialog()
            if self._compare_preset == "Off":
                self._set_compare_preset("Aligned Voltage Error")
            return
        self._set_compare_preset("Off")

    def _on_view_mode_combo(self, _index=None):
        if self._view_sync:
            return
        mode = self.view_mode_cb.currentData() or MODE_LINKED
        self._set_view_mode(str(mode))

    def _set_view_mode(self, mode):
        mode = mode if mode in (MODE_LINKED, MODE_LINKED_SPLIT, MODE_UNLOCKED) else MODE_LINKED
        self._view_mode = mode
        if hasattr(self, "view_mode_cb"):
            self._view_sync = True
            idx = self.view_mode_cb.findData(mode)
            if idx >= 0:
                self.view_mode_cb.setCurrentIndex(idx)
            self._view_sync = False
        for name, act in getattr(self, "_view_mode_actions", {}).items():
            act.setChecked(name == mode)
        if hasattr(self, "split_btn"):
            self.split_btn.blockSignals(True)
            self.split_btn.setChecked(mode == MODE_LINKED_SPLIT)
            self.split_btn.blockSignals(False)
        if hasattr(self, "unlocked_btn"):
            self.unlocked_btn.blockSignals(True)
            self.unlocked_btn.setChecked(mode == MODE_UNLOCKED)
            self.unlocked_btn.blockSignals(False)
        if mode == MODE_UNLOCKED:
            self._tb_all_locked = False
            if hasattr(self, "tb_all"):
                self.tb_all.blockSignals(True)
                self.tb_all.setChecked(False)
                self.tb_all.blockSignals(False)
        if mode == MODE_LINKED and self._tb_all_locked:
            self._sync_channel_ms_to_capture()
        if mode == MODE_LINKED_SPLIT:
            capture_ms = ms_per_div_from_label(self._display_timebase())
            if self._overview_ms <= 0:
                self._overview_ms = capture_ms
            if self._detail_ms <= 0 or self._detail_ms >= self._overview_ms:
                self._detail_ms = max(capture_ms / 20.0, 0.001)
        self._set_layout_mode(self._layout_mode)
        self._refresh_timebase_badges()
        self._redisplay()

    def _on_split_detail_center(self, frac):
        self._detail_center_frac = min(max(float(frac), 0.0), 1.0)
        self._paint_secondary_views()

    def _current_view_layout(self, name="Current layout"):
        layout = ViewLayout(
            name=str(name),
            mode=self._view_mode,
            capture_timebase=self.tb_cb.currentText(),
            overview_ms_per_div=float(self._overview_ms),
            detail_ms_per_div=float(self._detail_ms),
            detail_center_frac=float(self._detail_center_frac),
            monitor_layout=str(self._monitor_layout),
            monitor_arrange=str(self._monitor_arrange),
            channel_monitors=dict(self._channel_monitors),
        )
        from view_layer import ChannelView

        for i, ch_name in enumerate(self._channel_names()):
            layout.channels[ch_name] = ChannelView(
                name=ch_name,
                enabled=bool(self.ch_en[i].isChecked()) if i < len(self.ch_en) else True,
                offset=float(self.view.layout.offset(ch_name)),
                unit=str(self.view.layout.unit(ch_name) or "V"),
                ms_per_div=float(self._channel_ms.get(ch_name, self._overview_ms) or 1.0),
            )
        return layout

    def _apply_view_layout(self, layout):
        layout = layout if isinstance(layout, ViewLayout) else ViewLayout.from_dict(layout)
        self._overview_ms = float(layout.overview_ms_per_div)
        self._detail_ms = float(layout.detail_ms_per_div)
        self._detail_center_frac = float(layout.detail_center_frac)
        for i, ch_name in enumerate(self._channel_names()):
            item = layout.channel(ch_name)
            self._channel_ms[ch_name] = float(item.ms_per_div)
            self.view.layout.set_offset(ch_name, float(item.offset))
            self.view.layout.set_unit(ch_name, item.unit)
            if i < len(self.ch_en):
                self._set_channel_enabled(i, bool(item.enabled), notify=False)
        enabled_ms = {
            name: self._channel_ms.get(name, 1.0)
            for i, name in enumerate(self._channel_names())
            if i < len(self.ch_en) and self.ch_en[i].isChecked()
        }
        differ = timebases_differ(enabled_ms)
        self._tb_all_locked = layout.mode != MODE_UNLOCKED and not differ
        if hasattr(self, "tb_all"):
            self.tb_all.blockSignals(True)
            self.tb_all.setChecked(self._tb_all_locked)
            self.tb_all.blockSignals(False)
        self._set_view_mode(layout.mode if layout.mode != MODE_LINKED or not differ else MODE_UNLOCKED)
        monitors = normalize_monitors(layout.channel_monitors, self._channel_count)
        if not any(monitors.values()) and layout.monitor_layout in PRESET_LABELS:
            monitors = monitors_for_preset(layout.monitor_layout, self._channel_count)
        self._apply_channel_monitors(
            monitors,
            layout=layout.monitor_layout or PRESET_ALL_ONE,
            arrange=layout.monitor_arrange or "stacked",
        )
        self._status = f"Loaded view layout: {layout.name}"
        self._refresh_status()

    def _apply_view_preset_path(self, path):
        try:
            layout = load_view_preset(path)
        except (OSError, ValueError) as exc:
            self._status = f"Could not load layout: {exc}"
            self._refresh_status()
            return
        self._apply_view_layout(layout)

    def _save_view_layout(self):
        name, ok = QInputDialog.getText(self, "Save View Layout", "Layout name:")
        if not ok or not str(name).strip():
            return
        layout = self._current_view_layout(str(name).strip())
        path = save_user_layout(layout)
        self._rebuild_views_menu()
        self._status = f"Saved view layout to {path}"
        self._refresh_status()

    def _load_view_layout_dialog(self):
        from PyQt6.QtWidgets import QFileDialog

        path, _filter = QFileDialog.getOpenFileName(
            self, "Load View Layout", "", "View layouts (*.json)"
        )
        if path:
            self._apply_view_preset_path(path)

    def _maybe_show_quick_tip(self):
        tip = tip_for_launch(self._qs)
        if not tip or not hasattr(self, "tips_bar"):
            return
        self.tips_label.setText(tip)
        self.tips_bar.show()

    def _disable_quick_tips(self):
        set_tips_disabled(self._qs, True)
        if hasattr(self, "act_tips"):
            self.act_tips.blockSignals(True)
            self.act_tips.setChecked(True)
            self.act_tips.blockSignals(False)
        self.tips_bar.hide()

    def _on_tips_pref(self, disabled):
        set_tips_disabled(self._qs, bool(disabled))
        if disabled and hasattr(self, "tips_bar"):
            self.tips_bar.hide()

    def _settings_flag(self, key, default=False):
        value = self._qs.value(key, default)
        return value in (True, "true", "1", 1)

    def _panel_widget(self, name):
        widget = self._panel_widgets.get(name)
        if widget is not None:
            return widget
        dock = self._docks.get(name)
        return None if dock is None else dock.widget()

    def _pop_out_panel(self, name, focus=True):
        name = str(name)
        if name not in RIGHT_SIDE_PANELS:
            return None
        existing = self._popped_panels.get(name)
        if existing is not None:
            existing.show()
            if focus:
                existing.raise_()
                existing.activateWindow()
            self._sync_settings_popout_action()
            return existing
        dock = self._docks.get(name)
        widget = self._panel_widget(name)
        if dock is None or widget is None:
            return None
        dock.hide()
        widget.setParent(None)
        win = PoppedPanelWindow(name, parent=None)
        win.set_panel_widget(widget)
        win.dock_requested.connect(self._dock_panel)
        win.keep_on_top_changed.connect(self._on_panel_keep_on_top)
        saved = self._qs.value(panel_key(name, GEOM_KEY))
        if saved is not None:
            win.restoreGeometry(saved)
        placed = rect_on_connected_screen(
            win.geometry(), connected_screen_rects(), primary_screen_rect()
        )
        win.setGeometry(placed)
        win.set_keep_on_top(self._settings_flag(panel_key(name, ONTOP_KEY), False))
        self._popped_panels[name] = win
        hidden = self._settings_flag(panel_key(name, HIDDEN_KEY), False)
        if hidden and not focus:
            win.hide()
        else:
            win.show()
            if focus:
                win.raise_()
                win.activateWindow()
        self._qs.setValue(panel_key(name, POPPED_KEY), True)
        self._qs.setValue(panel_key(name, HIDDEN_KEY), False if focus else hidden)
        self._sync_settings_popout_action()
        return win

    def _dock_panel(self, name):
        name = str(name)
        if self._docking_panel:
            return
        win = self._popped_panels.get(name)
        dock = self._docks.get(name)
        if win is None or dock is None:
            return
        self._docking_panel = True
        try:
            self._qs.setValue(panel_key(name, GEOM_KEY), win.saveGeometry())
            self._qs.setValue(panel_key(name, ONTOP_KEY), win.keep_on_top.isChecked())
            widget = win.take_panel_widget()
            if widget is None:
                widget = self._panel_widget(name)
            if widget is not None:
                dock.setWidget(widget)
                self._panel_widgets[name] = widget
            win._docking = True
            win.close()
            win.deleteLater()
            self._popped_panels.pop(name, None)
            self._qs.setValue(panel_key(name, POPPED_KEY), False)
            self._qs.setValue(panel_key(name, HIDDEN_KEY), False)
            dock.show()
            dock.raise_()
        finally:
            self._docking_panel = False
        self._sync_settings_popout_action()

    def _on_settings_popout_toggled(self, on):
        if on:
            self._pop_out_panel(SETTINGS_PANEL, focus=True)
        elif SETTINGS_PANEL in self._popped_panels:
            self._dock_panel(SETTINGS_PANEL)

    def _toggle_settings_panel_window(self):
        win = self._popped_panels.get(SETTINGS_PANEL)
        if win is None:
            self._pop_out_panel(SETTINGS_PANEL, focus=True)
            return
        if win.isVisible():
            self._qs.setValue(panel_key(SETTINGS_PANEL, GEOM_KEY), win.saveGeometry())
            win.hide()
            self._qs.setValue(panel_key(SETTINGS_PANEL, HIDDEN_KEY), True)
            self.show()
            self.raise_()
            self.activateWindow()
            return
        win.show()
        win.raise_()
        win.activateWindow()
        self._qs.setValue(panel_key(SETTINGS_PANEL, HIDDEN_KEY), False)

    def _on_panel_keep_on_top(self, name, on):
        self._qs.setValue(panel_key(name, ONTOP_KEY), bool(on))

    def _sync_settings_popout_action(self):
        if not hasattr(self, "act_settings_popout"):
            return
        popped = SETTINGS_PANEL in getattr(self, "_popped_panels", {})
        self.act_settings_popout.blockSignals(True)
        self.act_settings_popout.setChecked(popped)
        self.act_settings_popout.blockSignals(False)

    def _save_popped_panels(self):
        for name, win in list(getattr(self, "_popped_panels", {}).items()):
            self._qs.setValue(panel_key(name, POPPED_KEY), True)
            self._qs.setValue(panel_key(name, GEOM_KEY), win.saveGeometry())
            self._qs.setValue(panel_key(name, HIDDEN_KEY), not win.isVisible())
            self._qs.setValue(panel_key(name, ONTOP_KEY), win.keep_on_top.isChecked())

    def _restore_popped_panels(self):
        for name in RIGHT_SIDE_PANELS:
            if self._settings_flag(panel_key(name, POPPED_KEY), False):
                hidden = self._settings_flag(panel_key(name, HIDDEN_KEY), False)
                self._pop_out_panel(name, focus=not hidden)

    def _dock_all_panels(self):
        for name in list(getattr(self, "_popped_panels", {})):
            self._dock_panel(name)
        for name in RIGHT_SIDE_PANELS:
            self._qs.setValue(panel_key(name, POPPED_KEY), False)
            self._qs.setValue(panel_key(name, HIDDEN_KEY), False)

    def _close_popped_panels(self):
        self._save_popped_panels()
        for win in list(getattr(self, "_popped_panels", {}).values()):
            win._docking = True
            win.close()
        self._popped_panels = {}

    def _make_plugin_toolbar_button(self, key, text, slot):
        btn = QPushButton(text)
        btn.setObjectName(key)
        btn.setToolTip("Plugin toolbar entry. Off by default; turn the plugin on in Plugins.")
        btn.clicked.connect(slot)
        return btn

    def _build_plugins_menu(self, menu):
        manage = QAction("Manage Plugins…", self)
        manage.triggered.connect(self._open_plugin_manager)
        menu.addAction(manage)
        menu.addSeparator()
        self.act_plugin_arduino = QAction("Arduino Bench Verifier", self)
        self.act_plugin_arduino.triggered.connect(self._open_arduino_verifier)
        menu.addAction(self.act_plugin_arduino)
        self.act_plugin_can = QAction("CAN Bus", self)
        self.act_plugin_can.triggered.connect(self._open_can_plugin)
        menu.addAction(self.act_plugin_can)
        self.act_plugin_battery = QAction("Battery, Starting & Charging", self)
        self.act_plugin_battery.triggered.connect(self._open_battery_test)
        menu.addAction(self.act_plugin_battery)
        can_math = QAction("CAN-H − CAN-L math", self)
        can_math.triggered.connect(self._apply_can_math_preset)
        menu.addAction(can_math)
        self._sync_plugin_menu()

    def _sync_plugin_menu(self):
        host = getattr(self, "plugin_host", None)
        arduino = host.get("arduino-bench-verifier") if host else None
        can = host.get("can-bus") if host else None
        if hasattr(self, "act_plugin_arduino"):
            self.act_plugin_arduino.setEnabled(bool(arduino and arduino.enabled and not arduino.error))
        if hasattr(self, "act_plugin_can"):
            self.act_plugin_can.setEnabled(bool(can and can.enabled and not can.error))
        battery = host.get("battery-starting-charging") if host else None
        if hasattr(self, "act_plugin_battery"):
            self.act_plugin_battery.setEnabled(bool(battery and battery.enabled and not battery.error))

    def _open_plugin_manager(self):
        from plugin_manager import PluginManagerDialog
        dialog = PluginManagerDialog(self.plugin_host.records, self)
        dialog.plugin_toggled.connect(self._on_plugin_toggled)
        dialog.exec()
        self._sync_plugin_menu()

    def _on_plugin_toggled(self, plugin_id, enabled):
        self.plugin_host.set_enabled(plugin_id, enabled)
        self._sync_plugin_menu()
        self._status = f"{plugin_id} {'on' if enabled else 'off'}"
        self._refresh_status()

    def _plugin_capture(self):
        from plugin_host import capture_from_traces
        traces = self._newest_traces if self._newest_traces is not None else self._last_traces
        rate = self._newest_rate or self._last_rate
        probes = {}
        for i, box in enumerate(getattr(self, "ch_probe", [])):
            probes[f"CH{i + 1}"] = PROBE_SCALES.get(box.currentText(), 1.0)
        return capture_from_traces(traces or {}, rate or 0.0, probes=probes)

    def _open_arduino_verifier(self):
        record = self.plugin_host.get("arduino-bench-verifier")
        if record is None or not record.enabled:
            self._status = "Turn on Arduino Bench Verifier in Plugins → Manage Plugins…"
            self._refresh_status()
            return
        from plugin_panels import ArduinoVerifierDialog
        dialog = ArduinoVerifierDialog(self)
        dialog.profile.currentIndexChanged.connect(lambda _i: self._run_arduino_verifier(dialog))
        dialog.channel.currentIndexChanged.connect(lambda _i: self._run_arduino_verifier(dialog))
        self._run_arduino_verifier(dialog)
        dialog.exec()

    def _run_arduino_verifier(self, dialog):
        result = self.plugin_host.process(
            "arduino-bench-verifier",
            self._plugin_capture(),
            {"profile": dialog.profile.currentData(), "channel": dialog.channel.currentText()},
        )
        self._plugin_result = result
        dialog.show_result(result)
        self._status = f"Bench verifier: {result.get('verdict')}"
        self._refresh_status()

    def _open_can_plugin(self):
        record = self.plugin_host.get("can-bus")
        if record is None or not record.enabled:
            self._status = "Turn on CAN Bus in Plugins → Manage Plugins…"
            self._refresh_status()
            return
        from plugin_panels import CanBusDialog
        result = self.plugin_host.process("can-bus", self._plugin_capture(), {"can_h": "CH1", "can_l": "CH2"})
        self._plugin_result = result
        mask = result.get("mask") or {}
        self.view.show_plugin_overlay(
            result.get("annotations") or [],
            violations=mask.get("violations") or [],
            sample_rate=self._newest_rate or self._last_rate or 1.0,
        )
        dialog = CanBusDialog(self)
        dialog.show_result(result)
        dialog.exec()

    def _open_battery_test(self):
        record = self.plugin_host.get("battery-starting-charging")
        if record is None or not record.enabled:
            self._status = "Turn on Battery, Starting & Charging in Plugins → Manage Plugins…"
            self._refresh_status()
            return
        if record.instance is None:
            from plugin_host import load_plugin
            load_plugin(record)
        from battery_test_dialog import BatteryTestDialog

        def capture():
            traces = self._newest_traces if self._newest_traces is not None else self._last_traces
            rate = self._newest_rate or self._last_rate
            return traces, rate

        dialog = BatteryTestDialog(record.instance, self._qs, capture_fn=capture, parent=self)
        if not dialog.run_intake():
            return
        dialog.exec()

    def _apply_can_math_preset(self):
        record = self.plugin_host.get("can-bus")
        if record is None or not record.enabled:
            self._status = "Turn on CAN Bus in Plugins → Manage Plugins…"
            self._refresh_status()
            return
        self._set_math("CH1 - CH2 (Diff)", redisplay=True)
        self._status = "Math preset: CAN-H − CAN-L (CH1 − CH2)"
        self._refresh_status()

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._save_layout()
        self._close_popout()
        self._close_channel_window()
        self._close_popped_panels()
        self._shutdown_workers()
        self._wait_workers(1500)
        if hasattr(self, "_secondary_timer"):
            self._secondary_timer.stop()
        # PyQtGraph leaves its plot menus as parentless top-level widgets.
        # Close those hidden leftovers so a long session does not keep them.
        app = QApplication.instance()
        if app is not None:
            for widget in list(app.topLevelWidgets()):
                if isinstance(widget, QMenu) and widget.parent() is None and not widget.isVisible():
                    widget.deleteLater()
            app.processEvents()
        event.accept()


def main(argv=None):
    import argparse
    from plugin_host import PluginHost
    from plugin_sources import format_plugin_list

    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(description="Car Computer Electric diagnostic oscilloscope")
    parser.add_argument("--list-plugins", action="store_true", help="List local plugins and exit")
    parser.add_argument("--source", default="", help="Input source name or plugin id, such as hantek-1008c")
    args, _unknown = parser.parse_known_args(argv[1:])
    if args.list_plugins:
        host = PluginHost()
        print(format_plugin_list(host.records))
        return 0
    apply_windows_app_id()
    app = QApplication.instance() or QApplication(argv)
    apply_app_icon(app)
    app.setStyle("Fusion")
    win = OscilloscopeWindow()
    if args.source:
        win.select_input_source(args.source)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

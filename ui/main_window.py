"""Artale EXP Tracker — main control window + compact floating overlay."""

import logging
import sys
import threading
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QPoint, QSize, QTimer, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QPixmap, QRegion
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config.settings import Settings
from core import history
from core.version import APP_VERSION
from core.ocr import do_capture_and_ocr, find_game_window, ocr_status, read_meso_pickups
from core.tracker import Tracker
from ui.styles import DARK_THEME
from ui.themes import THEME_NAMES, get_overlay_stylesheet, get_theme
from ui import icons
from ui.history_window import HistoryWindow
from ui.toggle_switch import ToggleSwitch

def fmt(n: float) -> str:
    if isinstance(n, float):
        return f"{int(n):,}" if n == int(n) else f"{n:,.1f}"
    return f"{int(n):,}"


def fmt_wan(n: float) -> str:
    """Format large numbers: >=1億 → x.xxe, >=1萬 → xxxW, else raw."""
    v = n if isinstance(n, (int, float)) else 0
    av = abs(v)
    if av >= 100_000_000:  # 1e = 1億
        return f"{v / 100_000_000:,.2f}e"
    if av >= 10_000:  # W = 萬
        return f"{v / 10_000:,.1f}W"
    return f"{int(round(v)):,}"


OVERLAY_WIDTH = 470


def _btn_style(color: str, bg: str = "rgba(60,60,70,200)", hover: str = "rgba(80,80,90,220)") -> str:
    return (
        f"QPushButton {{ background: {bg}; color: {color}; font-size: 12px; "
        f"border: 1px solid {color}; border-radius: 4px; padding: 2px 5px; }}"
        f"QPushButton:hover {{ background: {hover}; }}"
    )


IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"


def _set_accessory_mode(on: bool):
    """Accessory apps (no Dock icon) can float windows over another app's full-screen Space."""
    if not IS_MAC:
        return
    try:
        from AppKit import NSApp
        NSApp.setActivationPolicy_(1 if on else 0)  # 1=Accessory, 0=Regular
        if not on:
            NSApp.activateIgnoringOtherApps_(True)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════
#  Compact Floating Overlay
# ═══════════════════════════════════════════════════════
class FloatingOverlay(QWidget):
    """Compact floating HUD. Emits signals to control main window."""

    request_show_settings = pyqtSignal()
    request_stop = pyqtSignal()
    request_pause = pyqtSignal()
    request_reset = pyqtSignal()
    request_history = pyqtSignal()
    request_save = pyqtSignal()

    def __init__(self, tracker=None,
                 theme_name: str = "Dark", show_exp=True, show_gold=True,
                 parent=None):
        super().__init__(parent)
        self._drag_pos: QPoint | None = None
        self._tracker = tracker
        self._theme = get_theme(theme_name)
        self._show_exp = show_exp
        self._show_gold = show_gold
        self._waiting = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setFixedWidth(OVERLAY_WIDTH)
        self.setStyleSheet(get_overlay_stylesheet(theme_name))
        self._build_ui()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(200)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        t = self._theme

        # ── Top control bar ──
        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(3)
        ctrl_row.addStretch()

        def make_btn(text, icon, color, bg="rgba(60,60,70,200)", hover="rgba(80,80,90,220)", tip=""):
            b = QPushButton(text)
            b.setIcon(icon)
            b.setIconSize(QSize(14, 14))
            b.setFixedHeight(26)
            b.setToolTip(tip)
            b.setStyleSheet(_btn_style(color, bg, hover))
            ctrl_row.addWidget(b)
            return b

        make_btn("歷史紀錄", icons.records(), "#f0c040", tip="看歷史紀錄（再按一次關閉）").clicked.connect(
            self.request_history.emit)
        make_btn("設定", icons.settings(), "#f0c040", tip="設定（再按一次關閉）").clicked.connect(
            self.request_show_settings.emit)

        self._pause_btn = make_btn("暫停", icons.pause(), "#9ecbff")
        self._pause_btn.clicked.connect(self.request_pause.emit)
        self.set_paused(False)

        self._reset_btn = make_btn("重置", icons.reset(), "#dddddd",
                                   tip="把目前的數據存成一筆紀錄，歸零後等你按「開始」")
        self._reset_btn.clicked.connect(self.request_reset.emit)

        make_btn("停止", icons.stop(), "#ff6b6b", bg="rgba(70,30,30,200)", hover="rgba(90,40,40,220)",
                 tip="結束追蹤並關閉懸浮框").clicked.connect(self.request_stop.emit)
        make_btn("寫紀錄", icons.save(), "#f0c040",
                 tip="把目前的數據寫進歷史紀錄，不會歸零；之後再按或停止時會更新同一筆").clicked.connect(self.request_save.emit)
        make_btn("截圖", icons.camera(), "#f0c040",
                 tip="截圖懸浮框（存到「下載項目」並複製到剪貼簿）").clicked.connect(self.take_screenshot)
        self._ctrl_height = 26

        layout.addLayout(ctrl_row)

        # ── EXP Section ──
        self._exp_section = QWidget()
        self._exp_section.setStyleSheet("background: transparent;")
        exp_layout = QVBoxLayout(self._exp_section)
        exp_layout.setContentsMargins(0, 0, 0, 0)
        exp_layout.setSpacing(3)

        self._level_label = QLabel("LV.-- | EXP --.--% ")
        self._level_label.setStyleSheet(f"color: {t['accent']}; font-size: 17px; font-weight: bold;")
        exp_layout.addWidget(self._level_label)

        self._paused_label = QLabel("⏸ 已暫停：經驗與時間不計算")
        self._paused_label.setStyleSheet("color: #9ecbff; font-size: 13px; font-weight: bold;")
        self._paused_label.setVisible(False)
        exp_layout.addWidget(self._paused_label)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        lbl = QLabel("EXP/分")
        lbl.setStyleSheet(f"color: {t['muted']}; font-size: 14px;")
        row2.addWidget(lbl)
        self._exp_rate = QLabel("0")
        self._exp_rate.setStyleSheet(f"color: {t['accent']}; font-size: 26px; font-weight: bold;")
        row2.addWidget(self._exp_rate)
        row2.addStretch()
        exp_layout.addLayout(row2)

        self._acc1_label = QLabel("近1分實得: 0")
        self._acc1_label.setStyleSheet(f"color: {t['green']}; font-size: 16px; font-weight: bold;")
        exp_layout.addWidget(self._acc1_label)

        self._acc_label = QLabel("近10分實得: 0  |  近60分實得: 0")
        self._acc_label.setStyleSheet(f"color: {t['green']}; font-size: 16px; font-weight: bold;")
        exp_layout.addWidget(self._acc_label)

        self._proj_label = QLabel("預估 10分: 0  |  60分: 0")
        self._proj_label.setStyleSheet(f"color: {t['green']}; font-size: 13px;")
        exp_layout.addWidget(self._proj_label)

        self._eta_label = QLabel("升級：剩 -- EXP，約 --")
        self._eta_label.setStyleSheet(f"color: {t['orange']}; font-size: 14px;")
        exp_layout.addWidget(self._eta_label)

        self._elapsed_label = QLabel("0分0秒 | 資料: 0")
        self._elapsed_label.setStyleSheet(f"color: {t['muted']}; font-size: 12px;")
        exp_layout.addWidget(self._elapsed_label)

        self._exp_section.setVisible(self._show_exp)
        layout.addWidget(self._exp_section)

        # ── Gold Section ──
        self._gold_section = QWidget()
        self._gold_section.setStyleSheet("background: transparent;")
        gold_layout = QVBoxLayout(self._gold_section)
        gold_layout.setContentsMargins(0, 2, 0, 0)
        gold_layout.setSpacing(2)
        self._gold_label = QLabel("💰 +0")
        self._gold_label.setStyleSheet(f"color: {t['accent']}; font-size: 15px; font-weight: bold;")
        self._gold_label.setWordWrap(False)
        gold_layout.addWidget(self._gold_label)
        self._gold_hint = QLabel("自動讀「已獲得楓幣」訊息累加・僅供參考，可能有誤差")
        self._gold_hint.setStyleSheet(f"color: {t['muted']}; font-size: 11px;")
        gold_layout.addWidget(self._gold_hint)

        self._gold_section.setVisible(self._show_gold)
        layout.addWidget(self._gold_section)

    def set_paused(self, paused: bool, waiting: bool = False):
        if paused:
            self._pause_btn.setText("開始")
            self._pause_btn.setIcon(icons.play())
            self._pause_btn.setStyleSheet(_btn_style("#80ff80", "rgba(30,70,40,220)", "rgba(40,90,50,230)"))
        else:
            self._pause_btn.setText("暫停")
            self._pause_btn.setIcon(icons.pause())
            self._pause_btn.setStyleSheet(_btn_style("#9ecbff"))
        self._waiting = paused and waiting
        if hasattr(self, "_paused_label"):
            self._refresh_paused_label()
            self._paused_label.setVisible(paused)

    def _refresh_paused_label(self, warn: str = ""):
        orange = "color: #ffb347; font-size: 13px; font-weight: bold;"
        blue = "color: #9ecbff; font-size: 13px; font-weight: bold;"
        if warn:
            text, style = warn, orange
        elif self._waiting:
            text, style = "▶ 按「開始」開始計算", blue
        else:
            text, style = "⏸ 已暫停：經驗與時間不計算", blue
        self._paused_label.setText(text)
        self._paused_label.setStyleSheet(style)
        self._paused_label.setWordWrap(True)

    def flash_notice(self, text: str, ms: int = 4000):
        """Show a short message in the status line, then restore it."""
        self._paused_label.setVisible(True)
        self._refresh_paused_label(warn=text)
        QTimer.singleShot(ms, self._restore_paused_label)

    def _restore_paused_label(self):
        self._refresh_paused_label()
        self._paused_label.setVisible(bool(self._tracker and self._tracker.paused))

    def set_sections(self, show_exp: bool, show_gold: bool):
        """Apply the settings' module switches live."""
        self._show_exp, self._show_gold = show_exp, show_gold
        self._exp_section.setVisible(show_exp)
        self._gold_section.setVisible(show_gold)
        self.adjustSize()

    @pyqtSlot()
    def take_screenshot(self):
        """Save the overlay (without the button row) to ~/Downloads and copy it.

        The overlay's background is see-through; captured on its own it would sit on
        Qt's grey window base and look washed out. Paint it on a solid dark base in
        the theme's colour instead, so it looks like it does over the game.
        """
        top = self.layout().contentsMargins().top() + self._ctrl_height + 2
        w, h = self.width(), self.height() - top
        dpr = self.devicePixelRatioF() or 2.0
        pix = QPixmap(int(w * dpr), int(h * dpr))
        pix.setDevicePixelRatio(dpr)
        r, g, b = (int(x) for x in self._theme["bg"].split("(")[1].split(",")[:3])
        pix.fill(QColor(r, g, b))
        self.render(pix, QPoint(0, 0), QRegion(0, top, w, h),
                    QWidget.RenderFlag.DrawChildren)
        folder = Path.home() / "Downloads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"exp_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        ok = pix.save(str(path), "PNG")
        QApplication.clipboard().setPixmap(pix)
        self.flash_notice(f"已截圖：存到「下載項目」{path.name}，也已複製" if ok else "截圖存檔失敗（已複製到剪貼簿）")

    def update_stats(self, stats):
        lv = stats.level if stats.level else "--"
        pct = f"{stats.exp_percent:.2f}" if stats.exp_percent else "--"
        self._level_label.setText(f"LV.{lv} | EXP {pct}%")
        self._exp_rate.setText(fmt_wan(stats.exp_per_min))
        self._update_gold_display(stats)
        if stats.elapsed_seconds >= 3600:
            second = f"近60分實得: {fmt_wan(stats.acc_60min['exp'])}"
        else:  # under an hour the 60-min window is simply everything so far
            second = f"本次累計: {fmt_wan(stats.acc_total['exp'])}"
        self._acc1_label.setText(f"近1分實得: {fmt_wan(stats.acc_1min['exp'])}")
        self._acc_label.setText(f"近10分實得: {fmt_wan(stats.acc_10min['exp'])}  |  {second}")
        self._proj_label.setText(
            f"預估 10分: {fmt_wan(stats.exp_10min)}  |  60分: {fmt_wan(stats.exp_60min)}"
        )
        if stats.exp_remaining > 0:
            self._eta_label.setText(
                f"升級：剩 {fmt_wan(stats.exp_remaining)}，約 {stats.time_to_level}"
            )
        else:
            self._eta_label.setText("升級：剩 --，約 --")
        mins = stats.elapsed_seconds // 60
        secs = stats.elapsed_seconds % 60
        txt = f"📍{self._tracker.main_map() if self._tracker else '未知'} | 計時 {mins}分{secs}秒 | 資料: {stats.data_count}"
        if stats.rejected_count:
            txt += f" | 略過誤讀: {stats.rejected_count}"
        self._elapsed_label.setText(txt)

    @pyqtSlot()
    def _tick(self):
        self._elevate()

    def reset_gold_display(self):
        self._update_gold_display()

    def _update_gold_display(self, stats=None):
        if not self._tracker:
            return
        tr = self._tracker
        earned = tr.gold_earned()
        mins = tr.running_seconds() / 60.0
        rate_min = earned / mins if mins > 0 else 0
        text = f"💰 +{fmt_wan(earned)}"
        if rate_min > 0:
            text += f"｜{fmt_wan(rate_min)}/分｜{fmt_wan(rate_min * 60)}/時"
        self._gold_label.setText(text)
        self._gold_hint.setText(f"自動讀取 {tr.meso.count} 筆・僅供參考，可能有誤差")

    def show_at_top_left(self):
        self.move(10, 40)
        self.show()
        self._elevate()

    def _elevate(self):
        if IS_WIN:
            # Keep all our windows out of screen captures, so the overlay can sit on
            # top of the game without ending up in the image we read.
            from core.backend_win import exclude_from_capture
            for w in QApplication.topLevelWidgets():
                if w.isVisible() and not w.property("_no_capture"):
                    exclude_from_capture(int(w.winId()))
                    w.setProperty("_no_capture", True)
            return
        if not IS_MAC:
            return
        try:
            from AppKit import NSApp, NSFloatingWindowLevel, NSPanel
            for w in NSApp.windows():
                w.setLevel_(NSFloatingWindowLevel + 100)
                w.setHidesOnDeactivate_(False)
                # canJoinAllSpaces | stationary | ignoresCycle | fullScreenAuxiliary
                w.setCollectionBehavior_(1 << 0 | 1 << 4 | 1 << 6 | 1 << 8)
                if w.isKindOfClass_(NSPanel):
                    # NonactivatingPanel: clicking the HUD won't pull you out of the game's Space
                    w.setStyleMask_(w.styleMask() | (1 << 7))
                if w.isVisible():
                    w.orderFrontRegardless()
        except Exception:
            pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


# ═══════════════════════════════════════════════════════
#  Main Control Window
# ═══════════════════════════════════════════════════════
class MainWindow(QMainWindow):
    _meso_sampled = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self._meso_sampled.connect(self._on_meso_sampled)
        self._meso_busy = False
        self._ocr_ticks = 0
        self._history_win = None
        self.settings = Settings()
        self.tracker = Tracker()
        self._is_capturing = False
        self._overlay: FloatingOverlay | None = None
        self._drag_pos: QPoint | None = None

        self._setup_window()
        self._build_ui()
        self.setStyleSheet(DARK_THEME)
        self.setFixedHeight(self.sizeHint().height())
        self._setup_timers()

        pos = self.settings.get("window_pos")
        if pos:
            # Validate position is within a visible screen
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                x, y = pos["x"], pos["y"]
                if geo.contains(x, y):
                    self.move(x, y)
                else:
                    self.move(100, 100)

    def _setup_window(self):
        self.setWindowTitle("Artale EXP Tracker")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setFixedWidth(380)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Title + close
        title_row = QHBoxLayout()
        title = QLabel("Artale EXP Tracker")
        title.setObjectName("titleLabel")
        title_row.addWidget(title)
        title_row.addStretch()
        close_btn = QPushButton("X")
        close_btn.setObjectName("compactToggle")
        close_btn.setFixedSize(24, 24)
        close_btn.clicked.connect(self.close)
        title_row.addWidget(close_btn)
        layout.addLayout(title_row)

        # Game status
        self._game_label = QLabel("遊戲：偵測中...")
        self._game_label.setStyleSheet("color: #808080; font-size: 11px;")
        layout.addWidget(self._game_label)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._start_btn = QPushButton("開始追蹤")
        self._start_btn.setObjectName("startBtn")
        self._start_btn.clicked.connect(self._on_start)
        btn_row.addWidget(self._start_btn)
        self._stop_btn = QPushButton("停止")
        self._stop_btn.setObjectName("resetBtn")
        self._stop_btn.clicked.connect(self._on_stop)
        self._stop_btn.setEnabled(False)
        btn_row.addWidget(self._stop_btn)
        hist_btn = QPushButton("歷史紀錄")
        hist_btn.setObjectName("resetBtn")
        hist_btn.clicked.connect(self._show_history)
        btn_row.addWidget(hist_btn)
        layout.addLayout(btn_row)

        # Status
        self._status_label = QLabel("按「開始追蹤」會彈出懸浮框")
        self._status_label.setStyleSheet("color: #a0a0a0; font-size: 11px;")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        # ── Module toggles ──
        toggle_row1 = QHBoxLayout()
        toggle_row1.setSpacing(12)
        self._chk_exp = ToggleSwitch("經驗追蹤", self.settings.get("mod_exp", True))
        self._chk_gold = ToggleSwitch("金幣追蹤", self.settings.get("mod_gold", True))
        toggle_row1.addWidget(self._chk_exp)
        toggle_row1.addWidget(self._chk_gold)
        self._chk_exp.toggled.connect(self._apply_live_settings)
        self._chk_gold.toggled.connect(self._apply_live_settings)
        toggle_row1.addStretch()
        layout.addLayout(toggle_row1)

        # Theme selector
        theme_row = QHBoxLayout()
        theme_lbl = QLabel("背景主題：")
        theme_lbl.setStyleSheet("color: #a0a0a0; font-size: 11px;")
        self._theme_combo = QComboBox()
        self._theme_combo.addItems(THEME_NAMES)
        saved_theme = self.settings.get("theme", "Dark")
        idx = THEME_NAMES.index(saved_theme) if saved_theme in THEME_NAMES else 0
        self._theme_combo.setCurrentIndex(idx)
        theme_row.addWidget(theme_lbl)
        theme_row.addWidget(self._theme_combo)
        self._theme_combo.currentIndexChanged.connect(self._apply_live_settings)
        theme_row.addStretch()
        layout.addLayout(theme_row)

        # Diagnostics: a zip of what the app sees, for bug reports
        diag_row = QHBoxLayout()
        diag_btn = QPushButton("匯出診斷資料")
        diag_btn.setObjectName("resetBtn")
        diag_btn.setToolTip("遊戲數字讀不到時按這裡，把產生的檔案傳給開發者")
        diag_btn.clicked.connect(self._export_diagnostics)
        diag_row.addWidget(diag_btn)
        diag_hint = QLabel("讀不到數字時，開著遊戲按這裡")
        diag_hint.setStyleSheet("color: #808080; font-size: 11px;")
        diag_row.addWidget(diag_hint)
        diag_row.addStretch()
        layout.addLayout(diag_row)

        # Credits footer (plain text)
        footer = QLabel(f"v{APP_VERSION} · Made by @hsuanhsu")
        footer.setStyleSheet("color: #6c7080; font-size: 10px; padding-top: 4px;")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(footer)

    def _setup_timers(self):
        self._capture_timer = QTimer(self)
        interval = self.settings.get("ocr_interval", 5) * 1000
        self._capture_timer.setInterval(interval)
        self._capture_timer.timeout.connect(self._do_ocr_tick)

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(1000)
        self._ui_timer.timeout.connect(self._refresh_overlay)

        self._meso_timer = QTimer(self)
        # Windows OCR is slower; read pickups less often there so EXP reads aren't delayed
        self._meso_timer.setInterval(2000 if IS_WIN else 1200)
        self._meso_timer.timeout.connect(self._sample_meso)

        self._game_timer = QTimer(self)
        self._game_timer.setInterval(3000)
        self._game_timer.timeout.connect(self._check_game)
        self._game_timer.start()
        self._check_game()

    @pyqtSlot()
    def _check_game(self):
        game = find_game_window()
        problem = ocr_status()
        if game and problem:
            self._game_label.setText(f"遊戲：已偵測｜⚠ {problem}")
            self._game_label.setStyleSheet("color: #ffb347; font-size: 11px;")
            self._game_label.setWordWrap(True)
            if not self._is_capturing:
                self._start_btn.setEnabled(True)
        elif game:
            self._game_label.setText("遊戲：已偵測 MapleStory Worlds")
            self._game_label.setStyleSheet("color: #80ff80; font-size: 11px;")
            if not self._is_capturing:
                self._start_btn.setEnabled(True)
        else:
            self._game_label.setText("遊戲：未偵測（請開啟遊戲）")
            self._game_label.setStyleSheet("color: #ff8080; font-size: 11px;")
            if not self._is_capturing:
                self._start_btn.setEnabled(False)
            else:
                self._start_btn.setEnabled(True)

    @pyqtSlot()
    def _on_start(self):
        if self._is_capturing:
            # Settings opened from the overlay: apply changes and go back to the overlay
            self._return_to_overlay()
            return
        game = find_game_window()
        if not game:
            self._status_label.setText("找不到遊戲視窗！")
            return

        use_exp, use_gold, theme = self._save_choices()

        self._is_capturing = True
        self.tracker.reset()
        self.tracker.start()
        self.tracker.pause()  # wait for the overlay's ▶ 開始

        # Hide main window and drop the Dock icon first: only an accessory app's
        # windows can appear inside another app's full-screen Space.
        self.hide()
        _set_accessory_mode(True)
        self._make_overlay(theme, use_exp, use_gold)

        self._start_btn.setText("返回懸浮框")
        self._stop_btn.setEnabled(True)
        self._status_label.setText("懸浮框已開啟，按「▶ 開始」開始計算")
        self._ocr_ticks = 0
        self._ui_timer.start()

    def _save_choices(self) -> tuple[bool, bool, str]:
        use_exp = self._chk_exp.isChecked()
        use_gold = self._chk_gold.isChecked()
        theme = self._theme_combo.currentText()
        self.settings.set("mod_exp", use_exp)
        self.settings.set("mod_gold", use_gold)
        self.settings.set("theme", theme)
        self.settings.save()
        return use_exp, use_gold, theme

    def _make_overlay(self, theme: str, use_exp: bool, use_gold: bool, pos=None):
        self._overlay_theme = theme
        self._overlay = FloatingOverlay(
            tracker=self.tracker, theme_name=theme,
            show_exp=use_exp, show_gold=use_gold,
        )
        self._overlay.request_show_settings.connect(self._show_settings)
        self._overlay.request_stop.connect(self._on_stop)
        self._overlay.request_pause.connect(self._on_toggle_pause)
        self._overlay.request_reset.connect(self._on_reset)
        self._overlay.request_history.connect(self._show_history)
        self._overlay.request_save.connect(self._on_save_now)
        self._overlay.set_paused(self.tracker.paused, waiting=self._waiting_for_first_start())
        if pos is None:
            self._overlay.show_at_top_left()
        else:
            self._overlay.move(pos)
            self._overlay.show()
            self._overlay._elevate()
        self._refresh_overlay()

    def _place_beside_overlay(self, win):
        """Put a window next to the overlay (right side, else left, else below) so they don't overlap."""
        if not self._overlay or not self._overlay.isVisible():
            return
        ov = self._overlay.frameGeometry()
        screen = (self._overlay.screen() or QApplication.primaryScreen()).availableGeometry()
        w, h, gap = win.width(), win.height(), 8
        x = ov.right() + gap
        if x + w > screen.right():
            x = ov.left() - gap - w
        y = ov.top()
        if x < screen.left():  # no room on either side: go below the overlay
            x, y = ov.left(), ov.bottom() + gap
        x = max(screen.left(), min(x, screen.right() - w))
        y = max(screen.top(), min(y, screen.bottom() - h))
        win.move(x, y)

    def _waiting_for_first_start(self) -> bool:
        return self.tracker.paused and self.tracker.running_seconds() < 1 and not self.tracker.snapshots

    def _return_to_overlay(self, hide_settings: bool = True):
        """Apply the settings (theme, modules) to the running session and hide this window."""
        use_exp, use_gold, theme = self._save_choices()
        pos = None
        if self._overlay:
            pos = self._overlay.pos()
            self._overlay.close()
        self._make_overlay(theme, use_exp, use_gold, pos)
        if not self.tracker.paused:
            self._capture_timer.start() if use_exp else self._capture_timer.stop()
            self._meso_timer.start() if use_gold else self._meso_timer.stop()
        if hide_settings:
            self.hide()

    @pyqtSlot()
    def _show_settings(self):
        """Overlay ⚙ button: toggle the settings window."""
        if self.isVisible():
            self.hide()
            return
        self._place_beside_overlay(self)
        self.show()
        self.raise_()
        self.activateWindow()

    @pyqtSlot()
    def _on_toggle_pause(self):
        if not self._is_capturing:
            return
        if self.tracker.paused:
            self.tracker.resume()
            if self._chk_gold.isChecked():
                self._meso_timer.start()
            if self._chk_exp.isChecked():
                self._capture_timer.start()
                self._do_ocr_tick()  # take the new baseline right away
            self._status_label.setText("追蹤中...")
        else:
            self.tracker.pause()
            self._capture_timer.stop()
            self._meso_timer.stop()
            self._status_label.setText("已暫停")
        if self._overlay:
            self._overlay.set_paused(self.tracker.paused)

    @pyqtSlot()
    def _on_reset(self):
        """Save the current numbers as a record, clear everything and wait for ▶ 開始."""
        if not self._is_capturing:
            return
        self._save_session()
        self.tracker.reset(keep_context=True)
        self._ocr_ticks = 0
        self.tracker.start()
        self.tracker.pause()
        self._capture_timer.stop()
        self._meso_timer.stop()
        self._status_label.setText("已重置，按「▶ 開始」重新計算")
        if self._overlay:
            self._overlay.set_paused(True, waiting=True)
            self._overlay.reset_gold_display()
            self._refresh_overlay()

    @pyqtSlot()
    def _on_save_now(self):
        """寫紀錄: write the numbers so far into the history and keep going (running or
        paused, nothing is reset). Writing again (or 停止/重置 later) updates the same
        row rather than adding another."""
        if not self._is_capturing or not self._overlay:
            return
        rec = self.tracker.session_summary()
        if rec["exp_gained"] <= 0 and rec["gold_earned"] <= 0:
            self._overlay.flash_notice("還沒有數據可以寫入")
            return
        history.upsert(rec)
        self._overlay.flash_notice(f"已寫入歷史紀錄（{datetime.now().strftime('%H:%M')}），數據照常累計")
        if self._history_win and self._history_win.isVisible():
            self._history_win.reload()

    def _apply_live_settings(self, *_):
        """Settings changed while tracking: apply them to the overlay right away."""
        use_exp, use_gold, theme = self._save_choices()
        if not self._is_capturing or not self._overlay:
            return
        if theme != self._overlay_theme:
            self._return_to_overlay(hide_settings=False)
            return
        self._overlay.set_sections(use_exp, use_gold)
        if not self.tracker.paused:
            self._capture_timer.start() if use_exp else self._capture_timer.stop()
            self._meso_timer.start() if use_gold else self._meso_timer.stop()

    def _split_on_map_change(self, new_map: str):
        """Moved to another map: close this record and start a fresh one for the new map."""
        self._save_session()
        self.tracker.reset(keep_context=True)
        self.tracker.current_map = new_map
        self.tracker.start()
        self._status_label.setText(f"換到 {new_map}，開始新的紀錄")
        if self._overlay:
            self._refresh_overlay()

    @pyqtSlot()
    def _on_stop(self):
        if self._is_capturing:
            self._save_session()
        self._meso_timer.stop()
        self._capture_timer.stop()
        self._ui_timer.stop()
        self._is_capturing = False

        if self._overlay:
            self._overlay.close()
            self._overlay = None

        self._start_btn.setText("開始追蹤")
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._status_label.setText("已停止")
        _set_accessory_mode(False)
        self.show()  # bring back main window

    @pyqtSlot()
    def _sample_meso(self):
        """Read the pickup-message column in a worker thread (OCR takes ~0.2s)."""
        if self._meso_busy or self.tracker.paused:
            return
        self._meso_busy = True

        def work():
            amounts = None
            try:
                game = find_game_window()
                if game:
                    amounts = read_meso_pickups(game)
            except Exception as e:  # never let the worker die silently
                logging.getLogger(__name__).error("Meso sampling failed: %s", e)
            self._meso_sampled.emit(amounts)

        threading.Thread(target=work, daemon=True).start()

    @pyqtSlot(object)
    def _on_meso_sampled(self, amounts):
        self._meso_busy = False
        if amounts is not None and self._is_capturing:
            self.tracker.add_meso_sample(amounts)

    def _save_session(self):
        """Append the current session to the history log if it has anything worth keeping."""
        try:
            rec = self.tracker.session_summary()
        except Exception:
            return
        if rec["duration_s"] >= 60 and (rec["exp_gained"] > 0 or rec["gold_earned"] > 0):
            history.upsert(rec)

    @pyqtSlot()
    def _export_diagnostics(self):
        if not find_game_window():
            self._status_label.setText("找不到遊戲視窗：請先開啟遊戲再按「匯出診斷資料」")
            return
        self._status_label.setText("正在匯出診斷資料…（約 5 秒）")
        QApplication.processEvents()
        try:
            from core.diagnose import export
            path = export()
            self._status_label.setText(
                f"已存到「下載項目」：{path.name}\n裡面的遊戲截圖可能有角色名稱，傳送前可先確認")
        except Exception as e:
            self._status_label.setText(f"匯出失敗：{e}")
        self.setFixedHeight(self.sizeHint().height())  # room for the two-line message

    @pyqtSlot()
    def _show_history(self):
        """Toggle the records window."""
        if self._history_win is not None and self._history_win.isVisible():
            self._history_win.close()
            return
        if self._history_win is None:
            self._history_win = HistoryWindow()
        self._history_win.reload()
        self._place_beside_overlay(self._history_win)
        self._history_win.show()
        self._history_win.raise_()
        self._history_win.activateWindow()

    @pyqtSlot()
    def _do_ocr_tick(self):
        read_map = self._ocr_ticks % 2 == 0  # minimap + job every ~10s
        self._ocr_ticks += 1
        result, game_info = do_capture_and_ocr(read_map=read_map)
        if game_info is not None and read_map and game_info.get("on_screen", True):
            self.tracker.note_job(game_info.get("job"))
            new_map = self.tracker.note_map(game_info.get("map"))
            if new_map:
                self._split_on_map_change(new_map)
                return  # next tick takes the baseline on the new map
        if game_info is None:
            self._status_label.setText("遊戲視窗消失了...")
            return
        if not game_info.get("on_screen", True):
            self._status_label.setText("遊戲不在目前畫面，暫停讀取...")
            return
        if result and result.exp_current is not None:
            self.tracker.add_reading(result)
            self._status_label.setText(
                f"LV.{result.level or '?'} EXP={fmt(result.exp_current)} [{result.exp_percent}%]"
            )
        else:
            self._status_label.setText("狀態列被遮住，等待恢復...")

    @pyqtSlot()
    def _refresh_overlay(self):
        if not self._overlay:
            return
        stats = self.tracker.calculate_stats()
        self._overlay.update_stats(stats)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def closeEvent(self, event):
        if self._is_capturing:
            self._save_session()
            self._is_capturing = False
        self._meso_timer.stop()
        pos = self.pos()
        self.settings.set("window_pos", {"x": pos.x(), "y": pos.y()})
        self.settings.save()
        self._capture_timer.stop()
        self._ui_timer.stop()
        self._game_timer.stop()
        if self._overlay:
            self._overlay.close()
        if self._history_win:
            self._history_win.close()
        event.accept()
        QApplication.quit()

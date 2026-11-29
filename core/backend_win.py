"""Windows backend: find the game window (pywin32), capture it (mss), OCR (Windows.Media.Ocr).

Windows OCR needs the language's OCR component installed. English is normally present;
Traditional Chinese (for map names, job and meso messages) comes with the
"中文(台灣)" language pack (Settings → Time & language → Language).
"""

import asyncio
import concurrent.futures
import ctypes
import logging
import os
import tempfile
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

try:
    import mss
    import mss.tools
    import win32gui
    import win32process
    AVAILABLE = True
except ImportError:  # pragma: no cover
    AVAILABLE = False
    logger.warning("pywin32 / mss not available")

# Height of the bottom status bar as a fraction of the window height. Generous on
# Windows: the UI scale depends on resolution and display scaling, and reading a
# taller strip costs little (only "LV" / "EXP ...%" patterns are used).
STATUS_BAR_FRAC = 0.2

# Windows OCR misses small text (a 1280x720 game window has ~11px letters).
# Images are enlarged as if the window were this tall before reading.
OCR_TARGET_HEIGHT = 2160

_TITLE_KEYS = ("MapleStory", "maplestory", "MAPLESTORY")


# ── window ──────────────────────────────────────────────────────────────────

def find_game_window() -> dict | None:
    """Client area of the MapleStory Worlds window, in physical screen pixels."""
    if not AVAILABLE:
        return None
    me = os.getpid()
    found = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd) or ""
        if not any(k in title for k in _TITLE_KEYS):
            return True
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            pid = None
        if pid == me:
            return True
        found.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(visit, None)
    except Exception as e:
        logger.error("EnumWindows failed: %s", e)
        return None

    for hwnd in found:
        try:
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            x, y = win32gui.ClientToScreen(hwnd, (0, 0))
        except Exception:
            continue
        w, h = right - left, bottom - top
        if w < 200 or h < 200:
            continue
        return {"x": x, "y": y, "w": w, "h": h, "on_screen": _in_front(hwnd), "id": hwnd}
    return None


def _in_front(hwnd) -> bool:
    """The game is what's being looked at: not minimised, and it (or one of our own
    windows) is the foreground window. Otherwise a capture would grab whatever covers it."""
    try:
        if win32gui.IsIconic(hwnd):
            return False
        fg = win32gui.GetForegroundWindow()
        if fg == hwnd:
            return True
        _, pid = win32process.GetWindowThreadProcessId(fg)
        return pid == os.getpid()
    except Exception:
        return True


def capture_window(game: dict) -> str | None:
    """Screenshot the game's client area. Our own windows are excluded from captures
    (see exclude_from_capture), so the overlay can sit on top. Returns a temp PNG path."""
    if not AVAILABLE:
        return None
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        path = tmp.name
    try:
        with mss.mss() as sct:
            shot = sct.grab({"left": game["x"], "top": game["y"], "width": game["w"], "height": game["h"]})
            mss.tools.to_png(shot.rgb, shot.size, output=path)
        return path
    except Exception as e:
        logger.error("Screen capture failed: %s", e)
        Path(path).unlink(missing_ok=True)
        return None


def exclude_from_capture(win_id: int):
    """Hide one of our windows from screen captures (Windows 10 2004+), so the overlay
    never ends up in the image we read."""
    try:
        WDA_EXCLUDEFROMCAPTURE = 0x11
        ctypes.windll.user32.SetWindowDisplayAffinity(int(win_id), WDA_EXCLUDEFROMCAPTURE)
    except Exception as e:
        logger.debug("SetWindowDisplayAffinity failed: %s", e)


# ── OCR ─────────────────────────────────────────────────────────────────────
# WinRT calls run on one dedicated worker thread (MTA), never on Qt's UI thread.

_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="winocr")
_engines: dict[bool, object] = {}
_status: str | None = None


def _init_worker():
    try:
        from winrt.runtime import MTA, init_apartment  # pywinrt >= 2
        init_apartment(MTA)
    except Exception:
        pass


_pool.submit(_init_worker)


def _engine(chinese: bool):
    global _status
    if chinese in _engines:
        return _engines[chinese]
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    tags = ["zh-Hant-TW", "zh-TW", "zh-Hant", "zh-HK"] if chinese else ["en-US", "en-GB", "en"]
    engine = None
    for tag in tags:
        try:
            lang = Language(tag)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
                if engine:
                    break
        except Exception:
            continue
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
        if chinese:
            _status = "沒有安裝繁體中文的文字辨識，地圖、職業、楓幣可能讀不到（請安裝「中文(台灣)」語言套件）"
    _engines[chinese] = engine
    return engine


async def _recognize(engine, path: str):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage import FileAccessMode, StorageFile

    file = await StorageFile.get_file_from_path_async(path)
    stream = await file.open_async(FileAccessMode.READ)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    return await engine.recognize_async(bitmap)


def _ocr_lines(engine, path: str):
    """(text, (x0, y0, x1, y1) in pixels) per line for one image file."""
    result = asyncio.run(_recognize(engine, str(Path(path).resolve())))
    out = []
    for line in result.lines:
        words = list(line.words)
        if not words:
            continue
        x0 = min(w.bounding_rect.x for w in words)
        y0 = min(w.bounding_rect.y for w in words)
        x1 = max(w.bounding_rect.x + w.bounding_rect.width for w in words)
        y1 = max(w.bounding_rect.y + w.bounding_rect.height for w in words)
        out.append((line.text, (x0, y0, x1, y1)))
    return out


def _ocr_in_worker(image_path: str, chinese: bool):
    from winrt.windows.media.ocr import OcrEngine

    engine = _engine(chinese)
    if engine is None:
        return []
    limit = int(OcrEngine.max_image_dimension or 2600) - 50
    raw = []  # (text, pixel box in the original image)
    with Image.open(image_path) as im:
        im = im.convert("RGB")
        W, H = im.size
        if H > limit:  # very tall: shrink (rare; crops are short)
            f = limit / H
            im = im.resize((max(1, int(W * f)), limit), Image.LANCZOS)
        else:
            f = 1.0
        w, h = im.size
        # Wide images (an enlarged status bar) are read in overlapping tiles rather
        # than shrunk back down, which would undo the enlargement.
        overlap = min(300, limit // 4)
        x = 0
        while True:
            x1 = min(w, x + limit)
            tile = im if (x == 0 and x1 == w) else im.crop((x, 0, x1, h))
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as t:
                tmp = t.name
            try:
                tile.save(tmp)
                for text, (a, b, c, d) in _ocr_lines(engine, tmp):
                    raw.append((text, ((a + x) / f, b / f, (c + x) / f, d / f)))
            finally:
                Path(tmp).unlink(missing_ok=True)
            if x1 >= w:
                break
            x = x1 - overlap

    out, seen = [], []
    for text, (x0, y0, x1, y1) in raw:
        # the same line read twice in an overlap: keep the first
        if any(text == s and abs(y0 - sy) < 4 and abs(x0 - sx) < 40 for s, sx, sy in seen):
            continue
        seen.append((text, x0, y0))
        if chinese:
            # Windows OCR puts spaces between CJK characters; drop those
            text = "".join(
                ch for i, ch in enumerate(text)
                if not (ch == " " and 0 < i < len(text) - 1 and _cjk(text[i - 1]) and _cjk(text[i + 1]))
            )
        out.append((text, (x0 / W, y0 / H, x1 / W, y1 / H)))
    return out


def _cjk(ch: str) -> bool:
    return "一" <= ch <= "鿿"


_pending = 0
_pending_lock = __import__("threading").Lock()


def _done(_fut):
    global _pending
    with _pending_lock:
        _pending -= 1


def ocr(image_path: str, chinese: bool, low_priority: bool = False):
    """OCR a whole image. Returns (text, (x0, y0, x1, y1)) per line, box normalised, top-left origin.

    All reads share one worker thread. A low-priority read (pickup messages) is skipped,
    returning None, whenever other reads are queued, so it can never pile up in front
    of the EXP reading.
    """
    global _pending
    with _pending_lock:
        if low_priority and _pending > 0:
            return None
        _pending += 1
    try:
        fut = _pool.submit(_ocr_in_worker, image_path, chinese)
    except Exception:
        with _pending_lock:
            _pending -= 1
        raise
    fut.add_done_callback(_done)
    try:
        return fut.result(timeout=15)
    except Exception as e:
        logger.error("Windows OCR failed: %s", e)
        return []


def ocr_status() -> str | None:
    """A problem with OCR that the user should know about, or None."""
    return _status

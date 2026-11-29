"""macOS backend: find the game window (Quartz), capture it (screencapture), OCR (Vision)."""

import logging
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    import Quartz
    import Vision
    from Foundation import NSURL
    AVAILABLE = True
except ImportError:  # pragma: no cover
    AVAILABLE = False
    logger.warning("macOS Vision framework not available")

# Height of the bottom status bar as a fraction of the window height
# (100pt on a ~950pt tall window)
STATUS_BAR_FRAC = 100 / 949

# Small captures (non-Retina screens, small game windows) are enlarged as if the
# window were this tall before reading. A Retina capture is already ~1900px tall.
OCR_TARGET_HEIGHT = 1400


def find_game_window() -> dict | None:
    """Find the MapleStory Worlds window. on_screen is False when it's in another Space."""
    if not AVAILABLE:
        return None
    # On-screen first (game visible now); then all windows, so a game running in
    # its own full-screen Space is still detected while you're on another desktop.
    for option, on_screen in (
        (Quartz.kCGWindowListOptionOnScreenOnly, True),
        (Quartz.kCGWindowListOptionAll, False),
    ):
        windows = Quartz.CGWindowListCopyWindowInfo(option, Quartz.kCGNullWindowID) or []
        for w in windows:
            owner = w.get("kCGWindowOwnerName", "") or ""
            title = w.get("kCGWindowName", "") or ""
            bounds = w.get("kCGWindowBounds", {})
            if "MapleStory" not in owner and "MapleStory" not in title:
                continue
            if w.get("kCGWindowLayer", 0) != 0:
                continue  # skip menus / helper overlays
            width, height = int(bounds.get("Width", 0)), int(bounds.get("Height", 0))
            if width < 200 or height < 200:
                continue
            return {
                "x": int(bounds.get("X", 0)),
                "y": int(bounds.get("Y", 0)),
                "w": width,
                "h": height,
                "on_screen": on_screen,
                "id": int(w.get("kCGWindowNumber", 0)),
            }
    return None


def capture_window(game: dict) -> str | None:
    """Screenshot just the game window (our overlay is excluded). Returns a temp PNG path."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
    attempts = []
    if game.get("id"):
        attempts.append(["screencapture", "-l", str(game["id"]), "-o", "-x", "-t", "png", tmp_path])
    attempts.append(["screencapture", "-R", f'{game["x"]},{game["y"]},{game["w"]},{game["h"]}',
                     "-x", "-t", "png", tmp_path])
    for cmd in attempts:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=5)
            if r.returncode == 0 and Path(tmp_path).exists() and Path(tmp_path).stat().st_size > 0:
                return tmp_path
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.error("Screen capture failed: %s", e)
    Path(tmp_path).unlink(missing_ok=True)
    return None


def ocr(image_path: str, chinese: bool, low_priority: bool = False) -> list[tuple[str, tuple[float, float, float, float]]]:
    """OCR a whole image. Returns (text, (x0, y0, x1, y1)) per line, box normalised, top-left origin."""
    if not AVAILABLE:
        return []
    source = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(image_path), None)
    if source is None:
        return []
    cg_image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    if cg_image is None:
        return []

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)
    if chinese:
        request.setRecognitionLanguages_(["zh-Hant", "en-US"])

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_image, None)
    success, error = handler.performRequests_error_([request], None)
    if not success:
        logger.error("Vision OCR failed: %s", error)
        return []

    out = []
    for obs in request.results() or []:
        cand = obs.topCandidates_(1)
        if not cand:
            continue
        b = obs.boundingBox()  # normalised, bottom-left origin
        out.append((cand[0].string(), (b.origin.x, 1.0 - b.origin.y - b.size.height,
                                       b.origin.x + b.size.width, 1.0 - b.origin.y)))
    return out


def ocr_status() -> str | None:
    """A problem with OCR that the user should know about, or None."""
    return None if AVAILABLE else "找不到 macOS 文字辨識（Vision）"

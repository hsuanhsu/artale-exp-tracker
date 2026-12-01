import logging
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from core.exp_table import EXP_TO_NEXT, guess_level_from_exp

if sys.platform == "win32":
    from core import backend_win as backend
else:
    from core import backend_mac as backend

logger = logging.getLogger(__name__)


@dataclass
class OCRResult:
    level: int | None = None
    exp_current: int | None = None
    exp_percent: float | None = None
    exp_total: int | None = None
    exp_remaining: int | None = None
    hp_current: int | None = None
    hp_max: int | None = None
    mp_current: int | None = None
    mp_max: int | None = None
    raw_text: str = ""
    level_guessed: bool = False
    exp_candidates: list = field(default_factory=list)  # other ways to read EXP/%


def find_game_window() -> dict | None:
    """The MapleStory Worlds window: x, y, w, h, on_screen, id."""
    return backend.find_game_window()


def capture_game_window(game: dict) -> str | None:
    """Screenshot just the game window. Returns a temp PNG path (caller deletes)."""
    return backend.capture_window(game)


def capture_game_statusbar() -> tuple[str | None, dict | None]:
    """Auto-detect the game window and capture it.

    Returns: (image_path, game_window_info) — path is a temp PNG file.
    """
    game = find_game_window()
    if game is None:
        return None, None
    if not game.get("on_screen", True):
        return None, game
    path = capture_game_window(game)
    return (path, game) if path else (None, None)


def vision_lines(image_path: str, roi: tuple[float, float, float, float] | None = None,
                 chinese: bool = False, with_boxes: bool = False, enlarge: bool = True,
                 low_priority: bool = False) -> list | None:
    """OCR an image (optionally a region of it) and return (text, y_from_top) per line.

    roi is (x, y, w, h) normalised, measured from the TOP-left of the image.
    y_from_top is normalised to the whole image, so lines can be ordered top to bottom.
    With with_boxes, each line also carries (x0, y0, x1, y1) normalised to the whole image.
    """
    rx, ry, rw, rh = roi or (0.0, 0.0, 1.0, 1.0)
    crop_path = None
    with Image.open(image_path) as im:
        W, H = im.size
        # Small game windows mean small letters: enlarge before reading
        factor = min(4.0, getattr(backend, "OCR_TARGET_HEIGHT", 0) / max(1, H)) if enlarge else 1.0
        if roi or factor > 1.05:
            # Crop ourselves (more reliable than an OCR engine's region-of-interest option)
            box = (int(rx * W), int(ry * H), int((rx + rw) * W), int((ry + rh) * H))
            part = im.crop(box)
            if factor > 1.05:
                part = part.convert("RGB").resize(
                    (max(1, int(part.width * factor)), max(1, int(part.height * factor))), Image.LANCZOS)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                crop_path = tmp.name
            part.save(crop_path)
            image_path = crop_path
    try:
        raw = backend.ocr(image_path, chinese, low_priority=low_priority)
    finally:
        if crop_path:
            Path(crop_path).unlink(missing_ok=True)

    if raw is None:  # skipped: the OCR worker was busy with more important reads
        return None
    lines = []
    for text, (x0, y0, x1, y1) in raw:
        y_mid = ry + (y0 + y1) / 2 * rh
        if with_boxes:
            box = (rx + x0 * rw, ry + y0 * rh, rx + x1 * rw, ry + y1 * rh)
            lines.append((text, y_mid, box))
        else:
            lines.append((text, y_mid))
    lines.sort(key=lambda it: it[1])
    return lines


def status_bar_roi(game: dict) -> tuple[float, float, float, float]:
    frac = min(1.0, backend.STATUS_BAR_FRAC)
    return (0.0, 1.0 - frac, 1.0, frac)


def ocr_status() -> str | None:
    """A problem with text recognition that the user should know about, or None."""
    return backend.ocr_status()


# Meso pickup lines: "已獲得楓幣 (+438)". The text is faded and drawn over the game
# scene, so OCR slips are common: 楓→根/枫, 幣→彤/币, "+"→"1", a row split in two.
_MESO_CHARS = "楓枫根幣币弊帶幤敝彤碸"
_NOT_MESO = ("經驗", "驗值", "經", "驗", "值", "其他", "道具", "道身", "其心")
# "(" then the "+" (often misread: "-", "€", "1"…) then the amount
_MESO_AMOUNT = re.compile(r"[\(（]\s*([+＋]|1(?=\d)|[^\d\s\)）])?\s*(\d[\d,]{0,8})\s*[\)）]?")
_MAP_SKIP = ("小地圖", "小地图", "地圖", "地图", "WORLD", "世界")


def _is_minimap_chrome(text: str) -> bool:
    """The minimap's own header/buttons ("小地圖", "WORLD"), also when OCR only
    catches part of it (Windows read "小地圖" as "小地")."""
    t = text.replace(" ", "")
    up = t.upper()
    return (t.startswith("小地") or any(s in t for s in _MAP_SKIP)
            or "WOR" in up or "WOF" in up or "ORLD" in up)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _merge_rows(lines: list) -> list[tuple[str, float]]:
    """Join pieces OCR returned separately for the same text row (left to right)."""
    rows: list[list] = []
    for ln in sorted(lines, key=lambda ln: ln[1]):
        x = ln[2][0] if len(ln) == 3 else 0.0
        if rows and abs(rows[-1][0] - ln[1]) < 0.012:
            rows[-1][1].append((x, ln[0]))
        else:
            rows.append([ln[1], [(x, ln[0])]])
    return [("".join(t for _, t in sorted(parts)), y) for y, parts in rows]


_AMOUNT_BEFORE_PAREN = re.compile(r"(\d[\d,]{0,8})\s*[\)）]")


def parse_meso_row(text: str) -> tuple[str, int | None]:
    """Classify one pickup-message row and read its amount.

    Returns (kind, amount) with kind "skip" (an EXP or item line), "meso" (looks like a
    meso pickup) or "other". OCR of this faded text is rough: 楓幣 may be missing or
    garbled, "(" and "+" may be dropped ("已彳 438 )"), so the rules are loose, while
    EXP/item lines are recognised by their own words and always skipped.
    """
    clean = text.replace(" ", "")
    if any(k in clean for k in _NOT_MESO):
        return "skip", None
    has_meso_char = any(c in clean for c in _MESO_CHARS)
    says_got = any(c in clean for c in "已獲得")
    if not (has_meso_char or says_got):
        return "other", None
    amount = None
    m = _MESO_AMOUNT.search(clean)
    if m and (has_meso_char or m.group(1) in ("+", "＋")):
        amount = m.group(2)
    elif not m and "(" not in clean and "（" not in clean:
        # "( +" lost entirely, ")" kept ("已彳 438 )"). If there IS a "(" but no clean
        # amount after it, the digits are garbled ("( + 一 4 8 )"): leave it unread so
        # another image treatment can supply it.
        m2 = _AMOUNT_BEFORE_PAREN.search(clean)
        if m2:
            amount = m2.group(1)
    if amount is not None:
        try:
            value = int(amount.replace(",", ""))
        except ValueError:
            value = 0
        if 0 < value <= 5_000_000:
            return "meso", value
    return "meso", None


def parse_meso_lines(lines: list) -> list[int]:
    """Meso pickup amounts from '已獲得楓幣 (+107)' lines, ordered top (oldest) to bottom (newest).
    `lines` may carry boxes (vision_lines with_boxes=True) so split rows can be joined."""
    out = []
    for text, _y in _merge_rows(lines):
        kind, amount = parse_meso_row(text)
        if kind == "meso" and amount is not None:
            out.append(amount)
    return out


# ── "only read when the screen changed" ──────────────────────────────────────
# OCR is the slow part (especially on Windows). Most of the time the status bar and
# the pickup messages look exactly like they did a moment ago, so a cheap thumbnail
# comparison decides whether a new OCR read is needed at all.

def region_fingerprint(path: str, roi, size=(192, 64)) -> list[int]:
    with Image.open(path) as im:
        W, H = im.size
        x, y, w, h = roi
        box = (int(x * W), int(y * H), int((x + w) * W), int((y + h) * H))
        return list(im.crop(box).convert("L").resize(size, Image.BILINEAR).tobytes())


def same_picture(a: list[int] | None, b: list[int] | None, max_diff: int = 40) -> bool:
    """True if no spot of the thumbnail changed noticeably.

    Judged by the LARGEST per-pixel difference, not the average: a couple of changed
    digits or one new message line is a small part of the area, and an average
    hides it (that made v1.3.4 keep reusing a stale EXP number on macOS).
    """
    if not a or not b or len(a) != len(b):
        return False
    return max(abs(p - q) for p, q in zip(a, b)) < max_diff


class _Remember:
    """The last fingerprint of a screen region and what was read from it."""

    def __init__(self):
        self.fp: list[int] | None = None
        self.value = None

    def get(self, fp):
        return self.value if self.value is not None and same_picture(fp, self.fp) else None

    def put(self, fp, value):
        self.fp, self.value = fp, value


_meso_memory = _Remember()
_job_memory = _Remember()

# Status bar text (LV, job, HP/MP, EXP) sits in the bottom strip of the window: compare
# only that strip, so monsters walking past above it don't count as a change
STATUS_TEXT_STRIP = (0.0, 0.92, 1.0, 0.08)

def count_meso_like_rows(lines: list) -> int:
    """Rows that look like a meso pickup ("…獲得楓幣 (+N)") whether or not the amount
    was readable: says 獲得 / has a meso-like character, and isn't an EXP or item line."""
    n = 0
    for text, _y in _merge_rows(lines):
        clean = text.replace(" ", "")
        if any(k in clean for k in _NOT_MESO):
            continue
        if any(c in clean for c in _MESO_CHARS) or "獲" in clean or "得" in clean:
            n += 1
    return n


MESO_ROI_X = 0.65  # pickup messages are right-aligned on the right side of the screen
MESO_ROI_TOP = 0.25


MESO_DEBUG: list = []  # raw OCR text per variant from the last read (for self-test / diagnostics)


def read_meso_lines_best(path: str, game: dict) -> list[int] | None:
    """Read the pickup-message area, trying a few image treatments in order and stopping
    at the first that finds pickups. The messages are light, semi-transparent text over
    the game scene:
      boosted  - contrast stretched (reads best on both macOS and Windows)
      inverted - boosted, then inverted: dark text on a light background
      plain    - as captured
    Reads are low priority: returns None if they were skipped because the OCR worker
    was busy (Windows), so EXP reading is never delayed by pickups.
    """
    from PIL import ImageOps
    bar = status_bar_roi(game)[3]
    roi = (MESO_ROI_X, MESO_ROI_TOP, 1.0 - MESO_ROI_X, 1.0 - bar - MESO_ROI_TOP)
    MESO_DEBUG.clear()
    with Image.open(path) as im:
        W, H = im.size
        box = (int(roi[0] * W), int(roi[1] * H), int((roi[0] + roi[2]) * W), int((roi[1] + roi[3]) * H))
        crop = im.crop(box)
        factor = min(4.0, getattr(backend, "OCR_TARGET_HEIGHT", 0) / max(1, H))
        if factor > 1.05:
            crop = crop.resize((int(crop.width * factor), int(crop.height * factor)), Image.LANCZOS)
        boosted = ImageOps.autocontrast(crop.convert("L"), cutoff=2)
        variants = (("boosted", boosted), ("inverted", ImageOps.invert(boosted)), ("plain", crop.convert("RGB")))
    # Each treatment garbles different rows, so combine them row by row: rows are
    # matched by their position, a row takes the first readable amount from any
    # treatment, and a row any treatment reads as an EXP/item line is dropped.
    rows: list[dict] = []
    for name, img in variants:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            img.save(tmp_path)
            lines = vision_lines(tmp_path, chinese=True, with_boxes=True, enlarge=False, low_priority=True)
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        if lines is None:
            MESO_DEBUG.append((name, "skipped (OCR busy)"))
            if not rows:
                return None
            break
        MESO_DEBUG.append((name, [ln[0] for ln in lines]))
        for text, y in _merge_rows(lines):
            kind, amount = parse_meso_row(text)
            if kind == "other":
                continue
            row = next((r for r in rows if abs(r["y"] - y) < 0.02), None)
            if row is None:
                row = {"y": y, "skip": False, "amount": None}
                rows.append(row)
            if kind == "skip":
                row["skip"] = True
            elif row["amount"] is None and amount is not None:
                row["amount"] = amount
        # Done when every pickup-looking row has an amount
        if rows and all(r["skip"] or r["amount"] is not None for r in rows):
            break
    rows.sort(key=lambda r: r["y"])
    return [r["amount"] for r in rows if not r["skip"] and r["amount"] is not None]


def read_meso_pickups(game: dict) -> list[int] | None:
    """Capture the game and read meso pickup messages from the right side of the screen."""
    if not game.get("on_screen", True):
        return None
    path = capture_game_window(game)
    if not path:
        return None
    try:
        bar = status_bar_roi(game)[3]
        fp = region_fingerprint(path, (MESO_ROI_X, MESO_ROI_TOP, 1.0 - MESO_ROI_X, 1.0 - bar - MESO_ROI_TOP))
        cached = _meso_memory.get(fp)
        if cached is not None:
            return list(cached)  # nothing new on screen: same messages as last time
        found = read_meso_lines_best(path, game)
        if found is not None:
            _meso_memory.put(fp, found)
        return found
    finally:
        Path(path).unlink(missing_ok=True)


# Job names (Traditional Chinese), longest first so e.g. 暗影神偷 wins over 神偷
JOBS = sorted([
    "初心者",
    "劍士", "狂戰士", "十字軍", "英雄", "見習騎士", "騎士", "聖騎士", "槍騎兵", "龍騎士", "黑騎士",
    "法師", "火毒巫師", "火毒魔導士", "冰雷巫師", "冰雷魔導士", "大魔導士", "僧侶", "祭司", "主教",
    "烈焰巫師", "寒冰巫師", "烈焰魔導士", "寒冰魔導士", "火毒魔導師", "冰雷魔導師",
    "弓箭手", "獵人", "遊俠", "箭神", "弩弓手", "狙擊手", "神射手",
    "盜賊", "刺客", "暗殺者", "夜使者", "俠盜", "神偷", "暗影神偷",
    "海盜", "打手", "格鬥家", "拳霸", "槍手", "神槍手", "槍神",
], key=len, reverse=True)
_SIMPLIFIED = str.maketrans({"剑": "劍", "战": "戰", "骑": "騎", "师": "師", "导": "導", "侣": "侶",
                             "猎": "獵", "游": "遊", "弩": "弩", "击": "擊", "贼": "賊", "杀": "殺",
                             "侠": "俠", "盗": "盜", "斗": "鬥", "枪": "槍", "军": "軍", "圣": "聖",
                             "龙": "龍", "黑": "黑", "毒": "毒", "雷": "雷", "见": "見", "习": "習"})


_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "U": "0", "u": "0", "D": "0", "Q": "0",
                            "l": "1", "I": "1", "|": "1", "i": "1", "S": "5", "s": "5",
                            "B": "8", "Z": "2", "z": "2", "G": "6", "T": "7"})


_level_cache: dict[bytes, int] = {}


def read_level_box(image_path: str, game: dict) -> tuple[int | None, tuple | None]:
    """Read the level from the orange digit squares next to "LV." (bottom-left).

    The squares are found by colour, only the white digits are kept and enlarged,
    and that alone is read; small windows make the box too small to read otherwise.
    Returns (level, box) with the box normalised to the whole image, or (None, None).
    """
    with Image.open(image_path) as im:
        im = im.convert("RGB")
        W, H = im.size
        # The level box sits in the bottom-left corner of the status bar; searching
        # only there keeps orange things in the game scene (flowers…) out
        left, top = 0, int(H * 0.9)
        region = im.crop((left, top, int(W * 0.12), H))
    rw = region.width
    xs, ys = [], []
    for i, (r, g, b) in enumerate(region.getdata()):
        if r > 190 and 90 < g < 190 and b < 110 and r - b > 120:  # the orange squares
            xs.append(i % rw)
            ys.append(i // rw)
    if len(xs) < 20:
        return None, None
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if (x1 - x0) > rw * 0.8 or (y1 - y0) < 4:
        return None, None
    box = region.crop((max(0, x0 - 2), max(0, y0 - 2), x1 + 3, y1 + 3))
    mask = Image.new("L", box.size, 255)
    mask.putdata([0 if (r > 200 and g > 200 and b > 180) else 255 for r, g, b in box.getdata()])
    from PIL import ImageFilter, ImageOps
    norm = ((left + x0) / W, (top + y0) / H, (left + x1) / W, (top + y1) / H)
    _close_digit_gaps.runs = 0
    mask = _close_digit_gaps(mask)
    n_digits = _close_digit_gaps.runs  # one digit per orange square
    # The digits only change on level-up: same-looking box -> same number, no OCR
    key = mask.resize((48, 16)).point(lambda v: 255 if v > 128 else 0).tobytes()
    if key in _level_cache:
        return _level_cache[key], norm
    # Try a few sizes: OCR engines differ in what digit height they read best
    for target, blur in ((140, 1), (90, 0), (200, 1.5), (60, 0)):
        k = max(1.5, target / max(1, mask.height))
        big = mask.resize((int(mask.width * k), int(mask.height * k)), Image.LANCZOS)
        if blur:
            big = big.filter(ImageFilter.GaussianBlur(blur))
        big = ImageOps.expand(big, border=40, fill=255)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            path = tmp.name
        try:
            big.save(path)
            text = "".join(s for s, _ in vision_lines(path, enlarge=False))
        finally:
            Path(path).unlink(missing_ok=True)
        fixed = "".join(ch for ch in text.translate(_DIGIT_FIX) if not ch.isspace())
        digits = "".join(ch for ch in fixed if ch.isdigit())
        # every character must be a digit, one per square ("9E" for 36 is rejected)
        if digits and digits == fixed and (not n_digits or len(digits) == n_digits) \
                and 1 <= int(digits) <= 200:
            if len(_level_cache) > 50:
                _level_cache.clear()
            _level_cache[key] = int(digits)
            return int(digits), norm
    return None, norm


def _close_digit_gaps(mask: "Image.Image") -> "Image.Image":
    """Each digit sits in its own square, so they are far apart ("3   7"); OCR then
    tends to drop one. Rebuild the image with the digits next to each other."""
    w, h = mask.size
    px = mask.load()
    inked = [any(px[x, y] < 128 for y in range(h)) for x in range(w)]
    runs, start = [], None
    for x, on in enumerate(inked + [False]):
        if on and start is None:
            start = x
        elif not on and start is not None:
            runs.append((start, x))
            start = None
    _close_digit_gaps.runs = len(runs)
    if len(runs) < 2:
        return mask
    gap = max(2, h // 8)
    out = Image.new("L", (sum(b - a for a, b in runs) + gap * (len(runs) + 1), h), 255)
    x = gap
    for a, b in runs:
        out.paste(mask.crop((a, 0, b, h)), (x, 0))
        x += (b - a) + gap
    return out


def parse_job(lines: list, lv_box: tuple | None = None) -> str | None:
    """The job name shown next to the level box in the status bar (e.g. 刺客).

    Read by position, so any job works: the LV box sits at the far left; to its right
    is a short column with the job on top and the character name below. The job is
    the short text line in that column above the LV box's middle. `lines` come from
    vision_lines(..., with_boxes=True); boxes are relative to the whole image.
    Stray strokes OCR picks up from the box border are trimmed ("一烈焰巫師" -> 烈焰巫師).
    """
    boxed = [ln for ln in lines if len(ln) == 3]
    lv = next((ln for ln in boxed if "LV" in ln[0].upper().replace(" ", "") and ln[2][0] < 0.1), None)
    if lv is None and lv_box:
        lv = ("LV", (lv_box[1] + lv_box[3]) / 2, lv_box)  # the orange level squares as anchor

    def short_cjk_line(ln):
        x0, y0, x1, y1 = ln[2]
        return (len(_CJK_RE.findall(ln[0])) >= 2 and x0 < 0.25 and (x1 - x0) < 0.15
                and not any(k in ln[0].upper() for k in ("HP", "MP", "EXP", "LV")))

    cands = [ln for ln in boxed if short_cjk_line(ln)]
    if lv:
        lx0, ly0, lx1, ly1 = lv[2]
        mid, tall = (ly0 + ly1) / 2, (ly1 - ly0)
        cands = [ln for ln in cands
                 if ln[2][0] >= lx1 - 0.01                       # right of the LV box
                 and (ln[2][1] + ln[2][3]) / 2 < mid              # above its middle (name is below)
                 and ln[2][3] > ly0 - tall]                       # but not way above (chat line)
        pick = max(cands, key=lambda ln: ln[2][3], default=None)  # the one nearest the box
    else:
        # No LV box found: the upper of a job/name pair in the same column
        cands.sort(key=lambda ln: ln[1])
        pick = cands[0] if len(cands) >= 2 and abs(cands[0][2][0] - cands[1][2][0]) < 0.02 else None
        if pick is None:
            for ln in cands:  # last resort: a line that is clearly a known job
                if any(j in _clean_job(ln[0]) for j in JOBS):
                    pick = ln
                    break
    if not pick:
        return None
    name = _clean_job(pick[0])
    # Use exactly what's written; the known list never shortens a name ("星光遊俠" stays)
    return name if 2 <= len(name) <= 12 else None


def _clean_job(text: str) -> str:
    """Keep the job as written, e.g. "大魔導士(冰、雷)": Chinese characters plus the
    brackets and 、 some jobs use; drop OCR noise like a leading stroke."""
    t = text.translate(_SIMPLIFIED).replace("（", "(").replace("）", ")").replace(",", "、").replace("，", "、")
    t = "".join(ch for ch in t if _CJK_RE.match(ch) or ch in "()、")
    t = t.lstrip("一丨")
    return t if t.count("(") == t.count(")") else t.replace("(", "").replace(")", "")


def _ocr_text_variants(img: "Image.Image") -> list[str]:
    """OCR one text line in the game's white-with-dark-outline font several ways.

    Keeps only the bright text fill (drops outline and panel), then tries a few
    scales / stroke widths; each variant gets a slightly different (often wrong)
    character, so the caller votes per character.
    """
    from PIL import ImageFilter, ImageOps
    g = img.convert("L")
    # Small screens give tiny letters whose thin strokes vanish when thresholded:
    # bring the line up to the height a Retina capture has (~60px) first.
    if g.height < 60:
        k = 60 / g.height
        g = g.resize((int(g.width * k), 60), Image.LANCZOS)
        thresholds = (215, 230, 240)
    else:
        thresholds = (240, 245)
    out = []
    for th in thresholds:
        for s in (2, 3, 4):
            for thick in (0, 3):
                b = g.point(lambda v, th=th: 0 if v > th else 255)
                if thick:
                    b = b.filter(ImageFilter.MinFilter(thick))
                b = b.resize((b.width * s, b.height * s), Image.NEAREST)
                b = b.filter(ImageFilter.GaussianBlur(s * 0.6))
                b = ImageOps.expand(b, border=40, fill=255)
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                    path = tmp.name
                try:
                    b.save(path)
                    text = "".join(s_ for s_, _ in vision_lines(path, chinese=True, enlarge=False))
                finally:
                    Path(path).unlink(missing_ok=True)
                if text:
                    out.append(text)
    return out


def _normalise_name(text: str) -> str:
    text = text.replace("＜", "<").replace("＞", ">").replace("〈", "<").replace("〉", ">")
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z<>]", "", text)


def vote_text(candidates: list[str]) -> str | None:
    """Per-character majority vote over OCR candidates of the most common length."""
    from collections import Counter
    cands = [c for c in (_normalise_name(x) for x in candidates) if c]
    if not cands:
        return None
    length = Counter(len(c) for c in cands).most_common(1)[0][0]
    same = [c for c in cands if len(c) == length]
    return "".join(Counter(c[i] for c in same).most_common(1)[0][0] for i in range(length))


_map_cache: dict[str, str] = {}


def read_map_name(image_path: str, roi=(0.0, 0.0, 0.35, 0.25)) -> str | None:
    """Read the map name from the minimap header.

    The header shows the region (e.g. 玩具城) and, under it, the actual map
    (e.g. 雲彩露臺<3>). We want the second line. Its stylised font OCRs badly, so the
    line is cropped and read with a multi-variant vote. Results are cached by the raw
    OCR text so the expensive path only runs when the map changes.
    """
    lines = vision_lines(image_path, roi=roi, chinese=True, with_boxes=True)
    lines = [ln for ln in lines if not _is_minimap_chrome(ln[0])]
    region_idx = next((i for i, ln in enumerate(lines) if len(_CJK_RE.findall(ln[0])) >= 2), None)
    if region_idx is None:
        return None
    region = lines[region_idx]
    rx0, ry0, rx1, ry1 = region[2]

    with Image.open(image_path) as im:
        W, H = im.size
        h = (ry1 - ry0) * H  # region line height in pixels
        # The map line sits right under the region line, left-aligned with it
        box = (max(0, int(rx0 * W - 0.4 * h)), int(ry1 * H + 0.4 * h),
               min(W, int(rx0 * W + 12 * h)), min(H, int(ry1 * H + 2.4 * h)))
        crop = im.crop(box).convert("RGB")

    # Cache by what the line looks like, so re-reads on the same map are free
    key = region[0] + "|" + crop.convert("L").resize((96, 16)).point(lambda v: 255 if v > 240 else 0).tobytes().hex()
    if key in _map_cache:
        return _map_cache[key]
    voted = vote_text(_ocr_text_variants(crop))
    name = voted if voted and len(_CJK_RE.findall(voted)) >= 2 else region[0].strip()
    if len(_map_cache) > 200:
        _map_cache.clear()
    _map_cache[key] = name
    return name


def parse_map_name(lines: list[tuple[str, float]]) -> str | None:
    for text, _y in lines:
        name = text.strip()
        if _is_minimap_chrome(name):
            continue
        if len(_CJK_RE.findall(name)) >= 2:
            return name
    return None


_EXP_RUN = re.compile(r'(?:EXP|XP)\.?\s*([\d\s\[|(lI]{1,24}?)[.,](\d{1,2})\s*%')
_EXP_RUN_NOLABEL = re.compile(r'E?X?P\.?\s*(\d{5,12}[\s\[|(lI]*\d{1,3})[.,](\d{1,2})\s*%')
_SEP = "[|(lI"


def _exp_candidates(run: str, frac: str) -> list[tuple[int, float]]:
    """Ways to read the text between "EXP" and the "%" as (current EXP, percent).

    The game shows "EXP 17204[8.83%]", but OCR may turn "[" into "|", "l", "1", or
    drop it and the spaces: "17204|8.83", "172041 8.83", "1720418.83".
    Most likely readings first.
    """
    out = []

    def add(num: str, pct_int: str):
        num = num.replace(" ", "")
        if not num.isdigit() or not pct_int.isdigit() or int(pct_int) > 100:
            return
        if len(pct_int) > 1 and pct_int.startswith("0"):
            return
        out.append((int(num), float(f"{int(pct_int)}.{frac}")))

    run = run.strip()
    seps = [i for i, ch in enumerate(run) if ch in _SEP]
    if seps:
        i = seps[-1]
        add(run[:i], run[i + 1:].strip())
    elif " " in run:
        num, pct_int = run.rsplit(" ", 1)
        num = num.replace(" ", "")
        if len(num) > 1 and num.endswith("1"):
            add(num[:-1], pct_int)      # "[" read as "1"
        add(num, pct_int)
    else:
        for k in (1, 2, 3):              # how many digits belong to the percent
            num, pct_int = run[:-k], run[-k:]
            if len(num) > 1 and num.endswith("1"):
                add(num[:-1], pct_int)  # "1720418.83" -> 17204 [ 8.83
        for k in (1, 2, 3):
            add(run[:-k], run[-k:])     # bracket dropped entirely
    return out


def _parse_exp_a(clean: str, level: int | None, out: list | None = None) -> tuple[int, float] | None:
    m = _EXP_RUN.search(clean) or _EXP_RUN_NOLABEL.search(clean)
    if not m:
        return None
    cands = _exp_candidates(m.group(1), m.group(2))
    if out is not None:
        out.extend(cands)
    if not cands:
        return None
    if level and EXP_TO_NEXT.get(level):
        need = EXP_TO_NEXT[level]
        for cur, pct in cands:
            if cur < need and abs(cur / need * 100 - pct) <= 0.6:
                return cur, pct
    for cur, pct in cands:
        if guess_level_from_exp(cur, pct) is not None:
            return cur, pct
    return cands[0]


def parse_vision_results(texts: list[str], level_hint: int | None = None) -> OCRResult:
    """Parse Vision OCR results into structured data.

    Vision returns each text region separately. Handles multiple formats:

    Format A (status bar with labels):
        ['LV.', 'CapooCat', 'P[4483/5945]', 'MP[1687/4224]', 'EXP 159463281|74.53% ]']

    Format B (EXP bar with current/total):
        ['49,108,681,137', '1,137', '36.94%(1,044,230/2,827,108)']
        → percent=36.94, current=1,044,230, total=2,827,108
    """
    result = OCRResult(raw_text=" | ".join(texts))

    full_text = " ".join(texts)
    # Remove commas in numbers for easier parsing
    clean = full_text.replace(",", "")

    # --- Level ---
    # Try OCR first
    lv_match = re.search(r'LV\.?\s*(\d{1,3})', clean, re.IGNORECASE)
    if lv_match:
        result.level = int(lv_match.group(1))
    text_level = result.level
    if level_hint:
        result.level = level_hint  # from the orange level box (checked against EXP below)

    # --- EXP Format A: "EXP 17204[8.83%]" (the bracket is often misread) ---
    exp_a = _parse_exp_a(clean, result.level, result.exp_candidates)
    if exp_a:
        result.exp_current, result.exp_percent = exp_a
    # The level box is trusted only if it agrees with the EXP number and %
    if level_hint and result.exp_current and result.exp_percent:
        need = EXP_TO_NEXT.get(level_hint)
        if not need or abs(result.exp_current / need * 100 - result.exp_percent) > 0.6:
            result.level = text_level

    # --- EXP Format B: "36.94%(1044230/2827108)" ---
    if result.exp_current is None:
        exp_b = re.search(
            r'(\d{1,3})[.,](\d{1,2})%\s*[\(\[]?\s*(\d+)\s*/\s*(\d+)',
            clean
        )
        if exp_b:
            result.exp_percent = float(f"{exp_b.group(1)}.{exp_b.group(2)}")
            result.exp_current = int(exp_b.group(3))
            result.exp_total = int(exp_b.group(4))
            result.exp_remaining = result.exp_total - result.exp_current

    # --- EXP Format C: "36.94%(1044230|2827108)" with | instead of / ---
    if result.exp_current is None:
        exp_c = re.search(
            r'(\d{1,3})[.,](\d{1,2})%\s*[\(\[]?\s*(\d+)\s*[|]\s*(\d+)',
            clean
        )
        if exp_c:
            result.exp_percent = float(f"{exp_c.group(1)}.{exp_c.group(2)}")
            result.exp_current = int(exp_c.group(3))
            result.exp_total = int(exp_c.group(4))
            result.exp_remaining = result.exp_total - result.exp_current

    # Calculate total/remaining if we have current+percent but not total
    if result.exp_current and result.exp_percent and 0 < result.exp_percent < 100:
        if result.exp_total is None:
            result.exp_total = int(result.exp_current / (result.exp_percent / 100.0))
            result.exp_remaining = result.exp_total - result.exp_current

    # --- HP & MP ---
    # Search MP first (has distinct "M" prefix), then HP (Vision often drops "H")
    mp_match = re.search(r'MP\s*[\[\(]\s*(\d+)\s*/\s*(\d+)', clean)
    if mp_match:
        result.mp_current = int(mp_match.group(1))
        result.mp_max = int(mp_match.group(2))

    # HP: look for "HP[" or just "P[" but NOT "MP["
    # Use negative lookbehind to avoid matching MP
    hp_match = re.search(r'(?<!M)P\s*[\[\(]\s*(\d+)\s*/\s*(\d+)', clean)
    if hp_match:
        result.hp_current = int(hp_match.group(1))
        result.hp_max = int(hp_match.group(2))

    # --- A level that was read must agree with EXP and %: if dropping the last digit
    #     makes it agree, that digit was a misread "[" ---
    if result.level and result.exp_current and result.exp_percent:
        need = EXP_TO_NEXT.get(result.level)
        if need and abs(result.exp_current / need * 100 - result.exp_percent) > 0.6:
            cut = result.exp_current // 10
            if abs(cut / need * 100 - result.exp_percent) <= 0.6:
                result.exp_current = cut
                result.exp_total, result.exp_remaining = need, need - cut

    # --- Guess level from EXP table if OCR didn't read it ---
    if result.level is None and result.exp_current and result.exp_percent:
        result.level = guess_level_from_exp(result.exp_current, result.exp_percent)
        result.level_guessed = result.level is not None

    return result


def do_capture_and_ocr(read_map: bool = False) -> tuple[OCRResult | None, dict | None]:
    """Full pipeline: auto-detect game → capture → Vision OCR of the status bar → parse.

    With read_map=True the minimap title (top-left) is read too and stored in game_info["map"].
    """
    img_path, game_info = capture_game_statusbar()
    if img_path is None:
        return None, game_info

    try:
        level, lv_box = read_level_box(img_path, game_info)
        if read_map:
            game_info["map"] = read_map_name(img_path)
            bx, by, bw, bh = status_bar_roi(game_info)
            job_fp = region_fingerprint(img_path, (0.0, STATUS_TEXT_STRIP[1], 0.3, STATUS_TEXT_STRIP[3]))
            job = _job_memory.get(job_fp)
            if job is None:
                job = parse_job(vision_lines(img_path, roi=(0.0, by, 0.45, bh), chinese=True,
                                             with_boxes=True), lv_box=lv_box)
                if job:
                    _job_memory.put(job_fp, job)
            game_info["job"] = job

        # The status bar is always read: EXP is the core reading, and a few changed
        # digits are too small a change to detect reliably
        texts = [s for s, _ in vision_lines(img_path, roi=status_bar_roi(game_info)) or []]

        if not texts:
            logger.warning("Vision OCR returned no results")
            return None, game_info

        result = parse_vision_results(texts, level_hint=level)

        if result.exp_current and result.exp_percent:
            logger.info(
                "OCR OK: LV=%s EXP=%s [%.2f%%] HP=%s/%s MP=%s/%s",
                result.level, result.exp_current, result.exp_percent,
                result.hp_current, result.hp_max, result.mp_current, result.mp_max,
            )
        else:
            logger.info("OCR partial: %s", result.raw_text[:80])

        return result, game_info

    finally:
        Path(img_path).unlink(missing_ok=True)

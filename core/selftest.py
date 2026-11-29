"""`--selftest`: draw sample game text, run it through this platform's OCR and the
parsers, and report. Used by the Windows build on GitHub Actions to prove the
packaged app can actually read the game's text."""

import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core import ocr

_FONTS = [
    r"C:\Windows\Fonts\msjh.ttc", r"C:\Windows\Fonts\msjhbd.ttc", r"C:\Windows\Fonts\mingliu.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/PingFang.ttc",
]


def _font(size: int):
    for f in _FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def run(require_chinese: bool = False) -> int:
    try:  # Windows consoles default to an English codepage
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    W, H = 1920, 1080
    game = {"x": 0, "y": 0, "w": W, "h": H, "on_screen": True}
    im = Image.new("RGB", (W, H), (110, 85, 60))
    d = ImageDraw.Draw(im)
    f = _font(30)
    # pickup messages on the right
    for i, s in enumerate(["已獲得經驗值 (+130)", "已獲得楓幣 (+107)", "已獲得楓幣 (+93)"]):
        d.text((1450, 620 + i * 46), s, font=f, fill="white")
    # status bar
    bx, by, bw, bh = ocr.status_bar_roi(game)
    top = int(by * H)
    d.rectangle([0, top, W, H], fill=(20, 20, 30))
    d.text((30, top + 25), "LV. 36", font=f, fill="white")
    d.text((220, top + 20), "刺客", font=f, fill="white")
    d.text((800, top + 40), "EXP 17204[8.83%]", font=f, fill="white")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        path = tmp.name
    im.save(path)
    ok = True
    try:
        bar_lines = [s for s, _ in ocr.vision_lines(path, roi=ocr.status_bar_roi(game))]
        print("  raw status bar:", bar_lines)
        status = ocr.parse_vision_results(bar_lines)
        exp_ok = status.exp_current == 17204 and status.exp_percent == 8.83
        print(f"[{'OK' if exp_ok else 'FAIL'}] status bar: level={status.level} exp={status.exp_current} pct={status.exp_percent}")
        ok &= exp_ok

        meso_lines = ocr.vision_lines(path, roi=(0.45, 0.2, 0.55, 0.8 - bh), chinese=True)
        print("  raw messages:", [s for s, _ in meso_lines])
        meso = ocr.parse_meso_lines(meso_lines)
        job = ocr.parse_job(ocr.vision_lines(path, roi=(0.0, by, 0.45, bh), chinese=True, with_boxes=True))
        zh_ok = meso == [107, 93] and job == "刺客"
        print(f"[{'OK' if zh_ok else ('FAIL' if require_chinese else 'WARN')}] chinese: meso={meso} job={job}")
        if require_chinese:
            ok &= zh_ok
        problem = ocr.ocr_status()
        if problem:
            print(f"[WARN] {problem}")
    finally:
        Path(path).unlink(missing_ok=True)
    ok &= _small_window()
    print("SELFTEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def _small_window() -> bool:
    """A 1280x720 window at 100% scaling: ~11px letters, like a real report from Windows."""
    W, H = 1280, 720
    game = {"x": 0, "y": 0, "w": W, "h": H, "on_screen": True}
    im = Image.new("RGB", (W, H), (110, 140, 90))
    d = ImageDraw.Draw(im)
    small = _font(13)
    d.rectangle([0, 668, W, H], fill=(25, 28, 40))
    d.text((12, 685), "LV.", font=_font(18), fill="white")
    d.text((130, 674), "烈焰巫師", font=small, fill="white")
    d.text((345, 676), "HP[953/1250]", font=small, fill="white")
    d.text((510, 676), "MP[2040/3310]", font=small, fill="white")
    d.text((690, 676), "EXP 140157[64.7% ]", font=small, fill="white")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        path = tmp.name
    im.save(path)
    try:
        bx, by, bw, bh = ocr.status_bar_roi(game)
        bar = [s for s, _ in ocr.vision_lines(path, roi=(bx, by, bw, bh))]
        print("  raw small-window status bar:", bar)
        r = ocr.parse_vision_results(bar)
        job = ocr.parse_job(ocr.vision_lines(path, roi=(0.0, by, 0.45, bh), chinese=True, with_boxes=True))
        ok = r.exp_current == 140157 and r.exp_percent == 64.7 and r.level == 37
        print(f"[{'OK' if ok else 'FAIL'}] small window: level={r.level} exp={r.exp_current} pct={r.exp_percent} job={job}")
        return ok
    finally:
        Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(run("--require-chinese" in sys.argv))

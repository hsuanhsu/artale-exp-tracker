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
    """A 1280x720 window at 100% scaling, drawn like the real game: ~11px status bar
    text, the level in orange squares, and faded pickup messages over busy scenery."""
    import random
    W, H = 1280, 720
    game = {"x": 0, "y": 0, "w": W, "h": H, "on_screen": True}
    im = Image.new("RGB", (W, H), (110, 140, 90))
    d = ImageDraw.Draw(im)
    rnd = random.Random(1)
    for _ in range(400):  # blotchy green/brown/cloud scenery behind the messages
        x, y, r = rnd.randint(600, W), rnd.randint(150, 600), rnd.randint(8, 40)
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=rnd.choice([(120, 160, 80), (170, 150, 110), (200, 210, 190), (90, 120, 70)]))
    from PIL import ImageFilter
    im = im.filter(ImageFilter.GaussianBlur(6))  # soft, like the real scenery
    d = ImageDraw.Draw(im)
    small = _font(13)
    # status bar
    d.rectangle([0, 668, W, H], fill=(25, 28, 40))
    d.text((12, 685), "LV.", font=_font(18), fill="white")
    for i, ch in enumerate("37"):  # orange digit squares with bold white digits
        x = 52 + i * 20
        d.rectangle([x, 682, x + 17, 706], fill=(235, 130, 40))
        d.text((x + 4, 684), ch, font=_font(17), fill="white", stroke_width=1, stroke_fill="white")
    d.text((130, 674), "烈焰巫師", font=small, fill="white")
    d.text((130, 694), "丟系鬼", font=small, fill="white")
    d.text((345, 676), "HP[953/1250]", font=small, fill="white")
    d.text((510, 676), "MP[2040/3310]", font=small, fill="white")
    d.text((690, 676), "EXP 140157[64.7% ]", font=small, fill="white")
    # faded pickup messages (light grey with a darker outline, like the game)
    for i, s in enumerate(["已獲得楓幣 (+438)", "已獲得其他道具 (石塊)", "已獲得楓幣 (+432)", "已獲得楓幣 (+353)"]):
        d.text((1080, 400 + i * 22), s, font=small, fill=(225, 225, 225), stroke_width=1, stroke_fill=(120, 120, 120))
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        path = tmp.name
    im.save(path)
    try:
        level, lv_box = ocr.read_level_box(path, game)
        bx, by, bw, bh = ocr.status_bar_roi(game)
        bar = [s for s, _ in ocr.vision_lines(path, roi=(bx, by, bw, bh))]
        print("  raw small-window status bar:", bar)
        r = ocr.parse_vision_results(bar, level_hint=level)
        job = ocr.parse_job(ocr.vision_lines(path, roi=(0.0, by, 0.45, bh), chinese=True, with_boxes=True),
                            lv_box=lv_box)
        meso = ocr.read_meso_lines_best(path, game)
        ok_exp = r.exp_current == 140157 and r.exp_percent == 64.7
        ok_lv = level == 37
        # all three pickups found (the item line skipped), most amounts exact
        ok_meso = len(meso) == 3 and sum(a == b for a, b in zip(meso, [438, 432, 353])) >= 2
        print(f"[{'OK' if ok_exp else 'FAIL'}] small window EXP: exp={r.exp_current} pct={r.exp_percent}")
        print(f"[{'OK' if ok_lv else 'FAIL'}] small window level box: {level}")
        print(f"[{'OK' if ok_meso else 'FAIL'}] small window faded pickups: {meso}")
        if not ok_meso:
            for name, texts in ocr.MESO_DEBUG:
                print(f"    {name}: {texts}")
        print(f"[{'OK' if job == '烈焰巫師' else 'WARN'}] small window job: {job}")
        return ok_exp and ok_lv and ok_meso
    finally:
        Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(run("--require-chinese" in sys.argv))

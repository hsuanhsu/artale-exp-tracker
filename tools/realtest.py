"""Run the full reading pipeline on real game screenshots and compare with known values.

The screenshots are NOT in this repository (they show character names and chat).
Keep them in a folder next to it, by default ../artale-exp-tracker_相關測試資料, laid out
as in CASES below, then run:

    .venv/bin/python tools/realtest.py [screenshot-folder]

Uses this computer's OCR (Vision on macOS); a "-" expectation is not checked.
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from core import backend_mac as bm  # noqa: E402
from core import backend_win as bw  # noqa: E402
from core import ocr as o  # noqa: E402

# name, file, crop to the game's client area (or None), platform, expected values
CASES = [
    ("mac Retina Lv.36", "mac/截圖 2026-11-29 下午4.33.49.png", (0, 66, 3024, 1964), "mac",
     dict(level=36, exp=154599, pct=79.34, job="刺客", map="-", meso=[142])),
    ("mac Lv.144 (diagnostics)", "mac/artale-diagnose_20261201_203619/game.png", None, "mac",
     dict(level=144, exp=17764245, pct=16.61, job="大魔導士(冰、雷)", map="中央路2", meso=[])),
    ("win full screen", "win/messageImage_1795962275302.jpg", (0, 23, 1919, 1031), "win",
     dict(level=40, exp="-", pct="-", job="烈焰巫師", map="石巨人寺院2", meso=[438, 432, 353, 422])),
    ("win 1280x720 (diagnostics)", "win/artale-diagnose_20261129_213649/game.png", None, "win",
     dict(level=37, exp=140157, pct=64.7, job="烈焰巫師", map="石巨人寺院2", meso=[])),
]


def main(folder: Path) -> int:
    failures = 0
    for name, rel, crop, plat, expected in CASES:
        src = folder / rel
        if not src.exists():
            print(f"== {name}: missing {src}")
            continue
        im = Image.open(src).convert("RGB")
        if crop:
            im = im.crop(crop)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            path = tmp.name
        im.save(path)
        o.backend.STATUS_BAR_FRAC = (bm if plat == "mac" else bw).STATUS_BAR_FRAC
        game = {"x": 0, "y": 0, "w": im.width, "h": im.height, "on_screen": True}
        o._map_cache.clear()
        o._level_cache.clear()
        t = time.time()
        lv, box = o.read_level_box(path, game)
        bar = [s for s, _ in o.vision_lines(path, roi=o.status_bar_roi(game)) or []]
        r = o.parse_vision_results(bar, level_hint=lv)
        bx, by, bw_, bh = o.status_bar_roi(game)
        job = o.parse_job(o.vision_lines(path, roi=(0, by, 0.45, bh), chinese=True, with_boxes=True), lv_box=box)
        got = dict(level=r.level, exp=r.exp_current, pct=r.exp_percent, job=job,
                   map=o.read_map_name(path), meso=o.read_meso_lines_best(path, game))
        Path(path).unlink(missing_ok=True)
        print(f"== {name}  ({time.time() - t:.1f}s)")
        for k, v in got.items():
            e = expected[k]
            mark = "  " if e == "-" else ("OK" if v == e else "XX")
            failures += mark == "XX"
            print(f"  [{mark}] {k:5} got={v!r}  expected={e!r}")
    print("ALL OK" if not failures else f"{failures} MISMATCH(ES)")
    return 1 if failures else 0


if __name__ == "__main__":
    default = Path(__file__).resolve().parent.parent.parent / "artale-exp-tracker_相關測試資料"
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else default))

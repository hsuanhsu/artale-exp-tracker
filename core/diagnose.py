"""「匯出診斷資料」: save what the app sees and reads right now, so a problem on
someone else's computer can be debugged from a single zip file.

The zip goes to Downloads and contains:
  game.png  - the captured game window (may show the character name: check before sending)
  info.txt  - platform, window size, OCR status, the raw OCR text per screen region,
              and what was parsed from it
"""

import platform
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from core import ocr
from core.version import APP_VERSION


def _region_report(path: str, name: str, roi, chinese: bool) -> list[str]:
    import time
    t0 = time.perf_counter()
    lines = ocr.vision_lines(path, roi=roi, chinese=chinese) or []
    ms = (time.perf_counter() - t0) * 1000
    out = [f"[{name}] roi={tuple(round(v, 3) for v in roi)} chinese={chinese} lines={len(lines)} ({ms:.0f} ms)"]
    out += [f"    y={y:.3f}  {text!r}" for text, y in lines]
    return out


def export(out_dir: Path | None = None) -> Path:
    out_dir = out_dir or (Path.home() / "Downloads")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = out_dir / f"artale-diagnose_{stamp}.zip"

    info = [
        f"Artale EXP Tracker v{APP_VERSION}",
        f"time: {stamp}",
        f"platform: {sys.platform} / {platform.platform()} / python {platform.python_version()}",
        f"ocr status: {ocr.ocr_status() or 'ok'}",
    ]
    try:
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            for s in app.screens():
                g = s.geometry()
                info.append(f"screen: {s.name()} {g.width()}x{g.height()} scale={s.devicePixelRatio()}")
    except Exception:
        pass

    game = ocr.find_game_window()
    info.append(f"game window: {game}")
    img = None
    if game:
        img = ocr.capture_game_window(game)
    info.append(f"capture: {'ok' if img else 'FAILED'}")

    with tempfile.TemporaryDirectory() as tmp:
        if img:
            try:
                from PIL import Image
                with Image.open(img) as im:
                    info.append(f"capture size: {im.size[0]}x{im.size[1]}")
                shutil.copy(img, Path(tmp) / "game.png")

                bx, by, bw, bh = ocr.status_bar_roi(game)
                info.append("")
                info += _region_report(img, "status bar", (bx, by, bw, bh), False)
                info += _region_report(img, "bottom 35% (wide)", (0.0, 0.65, 1.0, 0.35), False)
                info += _region_report(img, "job", (0.0, by, 0.45, bh), True)
                info += _region_report(img, "minimap", (0.0, 0.0, 0.35, 0.25), True)
                info += _region_report(img, "pickup messages", (0.45, 0.2, 0.55, 0.8 - bh), True)

                bar = [s for s, _ in ocr.vision_lines(img, roi=(bx, by, bw, bh))]
                r = ocr.parse_vision_results(bar, level_hint=ocr.read_level_box(img, game)[0])
                info += ["", f"parsed status bar: level={r.level} exp={r.exp_current} pct={r.exp_percent} "
                             f"guessed={r.level_guessed} candidates={r.exp_candidates}"]
                info.append(f"parsed map: {ocr.read_map_name(img)}")
                lv, lv_box = ocr.read_level_box(img, game)
                info.append(f"level box: {lv} at {lv_box}")
                import time
                t0 = time.perf_counter()
                meso = ocr.read_meso_lines_best(img, game)
                info.append(f"pickups: {meso} ({(time.perf_counter() - t0) * 1000:.0f} ms) {ocr.MESO_DEBUG}")
                bx2, by2, bw2, bh2 = ocr.status_bar_roi(game)
                info.append("parsed job: " + str(ocr.parse_job(
                    ocr.vision_lines(img, roi=(0.0, by2, 0.45, bh2), chinese=True, with_boxes=True), lv_box=lv_box)))
            except Exception as e:
                info.append(f"ERROR while reading: {e!r}")
            finally:
                Path(img).unlink(missing_ok=True)

        (Path(tmp) / "info.txt").write_text("\n".join(info) + "\n", encoding="utf-8")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for f in Path(tmp).iterdir():
                z.write(f, f.name)
    return zip_path

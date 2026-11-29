# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Windows build (built on GitHub Actions, see .github/workflows)."""

from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=collect_submodules('winrt') + ['win32gui', 'win32process', 'mss', 'mss.windows'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'scipy', 'pandas', 'pytest', 'objc', 'Quartz', 'Vision', 'AppKit'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure, a.zipped_data)

# One-file build: the zip contains just "Artale EXP Tracker.exe"
# (it unpacks itself to a temp folder at launch, so start-up takes a few seconds)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Artale EXP Tracker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    icon='assets/AppIcon.ico',
)

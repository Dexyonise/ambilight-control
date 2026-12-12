# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec — Ambilight Control (onedir, portable)
# Generar:  pyinstaller AmbilightControl.spec
# Requiere: Windows + dependencias instaladas en el entorno de build.

import sys
from pathlib import Path

block_cipher = None
ROOT = Path(SPECPATH)

a = Analysis(
    ['main.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / 'assets'), 'assets'),
    ],
    hiddenimports=[
        'PyQt6.QtCore',
        'PyQt6.QtGui',
        'PyQt6.QtWidgets',
        'mss',
        'serial',
        'serial.tools',
        'serial.tools.list_ports',
        'hid',
        'core',
        'core.monitors',
        'core.log_file',
        'core.win_process_group',
        'winreg',
        'core.device',
        'core.engine',
        'core.rust_core',
        'core.profiles',
        'core.protocol',
        'core.app_paths',
        'ui',
        'ui.main_window',
        'ui.preview_widget',
        'ui.styles',
        'ui.dialogs',
        'ui.tab_logs',
        'ui.tab_main',
        'ui.tab_profiles',
        'ui.zone_selector',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'scipy',
        'pandas',
        'cv2',
        'opencv',
        'PIL',
        'Pillow',
        'dxcam',          # opcional; captura principal es mss+GDI
        'comtypes',
        'IPython',
        'notebook',
        'pytest',
        'numpy',          # el motor (captura/colores) es core-ambilight.exe (Rust)
        'psutil',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ambilight-control',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # sin ventana de consola
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / 'assets' / 'icon.ico') if (ROOT / 'assets' / 'icon.ico').exists() else None,
    version=str(ROOT / 'version_info.txt'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='ambilight-control',
)

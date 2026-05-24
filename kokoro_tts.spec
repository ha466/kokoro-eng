# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Kokoro TTS desktop app.
#
# Usage (from this directory):
#   pip install -r requirements.txt
#   pip install pywebview pyinstaller
#   pyinstaller --clean --noconfirm kokoro_tts.spec
#
# Output: dist/KokoroTTS/KokoroTTS.exe   (folder build, recommended)
#
# Notes:
# - Folder build is preferred because the bundle is large (~2 GB).
#   A one-file build is technically possible but startup is much slower.
# - Heavy ML deps (torch, kokoro, misaki, transformers) are collected
#   in full to avoid runtime "missing module" errors.

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
)

block_cipher = None

datas = [("static", "static")]
binaries = []
hiddenimports = []

# Collect ML / TTS packages (datas + binaries + hidden submodules).
for pkg in (
    "kokoro",
    "misaki",
    "torch",
    "torchaudio",
    "transformers",
    "tokenizers",
    "soundfile",
    "num2words",
    "phonemizer",      # used by misaki for some languages
    "espeakng_loader", # bundled espeak data on some platforms
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print(f"[spec] skipping {pkg}: {e}")

# uvicorn and its protocol implementations are loaded dynamically.
hiddenimports += collect_submodules("uvicorn")
hiddenimports += [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan.on",
    "h11",
    "anyio",
    "starlette",
    "starlette.routing",
    "fastapi",
]

a = Analysis(
    ["desktop_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Keep build size sane — drop things we never use.
        "matplotlib",
        "tkinter",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "notebook",
        "jupyter",
        "IPython",
        "pandas",
        "scipy.spatial.cKDTree",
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
    name="KokoroTTS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,         # set to True if you want a debug terminal
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,             # add an .ico path here if you have one
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="KokoroTTS",
)

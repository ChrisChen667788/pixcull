# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for PixCull.app.

Build:
    cd pixcull
    .venv/bin/pyinstaller app/pixcull.spec --noconfirm

Output:
    dist/PixCull.app           the bundle (rename / move to /Applications)
    dist/PixCull/              onefolder dist if you prefer that layout

This spec uses ``--onedir`` mode (Contents/Resources holds the
package). One-file mode would balloon startup to 30+ seconds because
PyInstaller has to extract a 2 GB archive on every launch.

Bundle assumptions:
* Apple silicon arm64. Cross-compile to x86_64 by passing
  ``--target-arch x86_64`` at the CLI; or use a universal2 build via
  ``--target-arch universal2`` (requires universal Python).
* Models are NOT bundled — they download to ~/Library/Application
  Support/PixCull/model_cache on first run. Bundling them would push
  the .app to ~8 GB. See app/launcher.py:run_first_setup.
"""

from pathlib import Path
import os
import sys

block_cipher = None

# Resolve project root from the spec file's location. PyInstaller's
# SPEC_PATH is the directory containing this file.
# SPECPATH is set by PyInstaller to the dir containing this spec file.
# Our spec lives at pixcull/app/pixcull.spec, so SPECPATH == pixcull/app
# and SPECPATH/.. == project root (pixcull/).
SPEC = Path(SPECPATH).resolve()  # type: ignore[name-defined]

# v2.22 — single-source the bundle version from pyproject.toml.  The
# spec used to hardcode CFBundleVersion "4.0.0" while pyproject said
# 2.19.0 (2030Q3 audit) — a notarized .app would have shipped with a
# version string from a different universe.
import tomllib
import runpy
with open(SPEC.parent / "pyproject.toml", "rb") as _f:
    _PIXCULL_VERSION = tomllib.load(_f)["project"]["version"]
PROJECT = SPEC.parent              # pixcull/
_BUILD = runpy.run_path(str(PROJECT / "pixcull" / "product_version.py"))["ProductVersion"].parse(_PIXCULL_VERSION)
PACKAGE = PROJECT / "pixcull"
SCRIPTS = PROJECT / "scripts"
MODELS = PROJECT / "models"

# Data files to ship inside the bundle. Each tuple is (source, dest_dir).
datas = [
    # Web demo source (launcher subprocess imports these)
    (str(SCRIPTS), "scripts"),
    # Pixcull package — not in site-packages, added explicitly so
    # PyInstaller can pick up scene_templates.yaml etc.
    (str(PACKAGE), "pixcull"),
    # Pre-trained V2.1 axis rescorers — small (~1 MB total), worth
    # bundling so day-1 users get learned scoring out of the box.
]
if MODELS.exists():
    datas.append((str(MODELS), "models"))

# Hidden imports for modules PyInstaller's static analysis misses.
# These are typically lazy-imports, plugin-style imports, or things
# referenced via getattr / importlib.
hiddenimports = [
    # Our own lazy-imported modules
    "pixcull.scoring.rescorer",
    "pixcull.scoring.axis_rescorer",
    "pixcull.scoring.vlm_judge",
    "pixcull.scoring.meta_judge",
    "pixcull.scoring.rubric",
    "pixcull.scoring.rubric_decompose",
    "pixcull.detectors.face",          # lazy-imported on demand
    # Heavy 3rd-party packages with dynamic imports
    "transformers.models.clip.modeling_clip",
    "transformers.models.dinov2.modeling_dinov2",
    "rembg.bg",
    "pyiqa.archs",
    "pyiqa.metrics",
    # mlx-vlm fans out by model id
    "mlx_vlm.models.qwen3_vl",
    # OpenAI client used by meta-judge
    "openai",
    # macOS menu bar UI
    "rumps",
    "objc",
    "Foundation",
    "AppKit",
    # cgi used by serve_demo (deprecated but bundled in 3.12 stdlib)
    "cgi",
    "email.parser",
]

# Collect all submodules + data for these heavyweight packages — their
# import graphs are dynamic and PyInstaller's analysis misses pieces.
from PyInstaller.utils.hooks import collect_all, copy_metadata

# Packages that read their own dist-info at import time
# (importlib.metadata.version("name")). PyInstaller doesn't bundle
# *.dist-info by default, so these crash with PackageNotFoundError
# even though the code itself was bundled correctly.
for pkg in (
    "pymatting",        # rembg dependency — caused the V7.1 crash
    "rembg",            # uses version() for the CLI tagline
    "pyiqa",            # reads version in metric registration
    "timm",             # version() in __init__
    "huggingface_hub",  # version() for user-agent header
    "transformers",     # version() for user-agent + model card
    "tokenizers",       # ditto
    "torch",            # __version__ from metadata in some paths
    "openai",           # version() for the SDK user-agent
    "openai_clip",      # original openai/CLIP package
    "clip",             # also expose under bare name (some forks)
    "mlx",              # version() reads from metadata
    "mlx_lm",
    "mlx_vlm",
    "rumps",
):
    try:
        datas += copy_metadata(pkg)
    except Exception as e:
        print(f"warn: copy_metadata({pkg!r}) skipped: {e}")

collect_packages = [
    "torch",
    "torchvision",
    "transformers",
    "huggingface_hub",
    "tokenizers",
    "safetensors",
    "rembg",
    "onnxruntime",
    "pyiqa",
    "mlx",
    "mlx_lm",
    "mlx_vlm",
    "pixcull",
    "pandas",
    "sklearn",
    "rumps",
    "openai",
    # V7.1: data-file packages PyInstaller's static analysis misses.
    # `clip` ships bpe_simple_vocab_16e6.txt.gz that pyiqa's clipiqa /
    # laion_aes need at runtime — without it the pipeline crashes with
    # FileNotFoundError on the very first scored image.
    "clip",
    "facexlib",     # used by pyiqa for face-region IQA metrics
    "timm",         # backbone library for several pyiqa metrics
    "scipy",        # canon detector uses scipy.ndimage.sobel
    "pymatting",    # rembg matting backend
    "skimage",      # rembg + several CV utilities
    "PIL",          # Pillow — sometimes missed via static analysis
]
for pkg in collect_packages:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        hiddenimports += h
    except Exception as e:
        print(f"warn: collect_all({pkg!r}) skipped: {e}")

a = Analysis(
    ["launcher.py"],
    pathex=[str(PROJECT), str(SPEC)],
    binaries=[],
    datas=datas,
    hiddenimports=list(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Exclude obvious bloat we don't need
    excludes=[
        "matplotlib.tests",
        "scipy.tests",
        "tensorflow",         # we don't use TF
        "tests",
        "PyQt5", "PyQt6", "PySide2", "PySide6",  # no Qt UI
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
    name="PixCull",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                      # UPX often breaks signed dylibs on macOS
    console=False,                  # no Terminal window when launched
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,               # take system default (arm64 on M-series)
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PixCull",
)

# macOS bundle wrapper. Without this PyInstaller produces a folder; the
# BUNDLE step wraps it as a real .app.
app = BUNDLE(
    coll,
    name="PixCull.app",
    icon=str(SPEC / "PixCull.icns") if (SPEC / "PixCull.icns").exists() else None,
    bundle_identifier="dev.pixcull.app",
    info_plist={
        "CFBundleName": "PixCull",
        "CFBundleDisplayName": "PixCull",
        "CFBundleVersion": _BUILD.mac_build,
        "CFBundleShortVersionString": _BUILD.number,
        "PixCullPackageVersion": _BUILD.raw,
        "CFBundleIdentifier": "dev.pixcull.app",
        # Apple silicon only by default — flip if targeting Intel
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        # Camera-related photo files — request implicit Photos access
        # if the user picks an iCloud Photos album folder. We never
        # actually use the Photos API; this just keeps Finder /
        # Sandbox from blocking reads on Photos library symlinks.
        "NSPhotoLibraryUsageDescription":
            "PixCull reads photos from folders you point it at. "
            "Nothing is uploaded — analysis runs locally.",
        "NSDocumentsFolderUsageDescription":
            "PixCull reads photos from folders you select.",
        "NSDownloadsFolderUsageDescription":
            "PixCull reads photos from folders you select.",
        "LSApplicationCategoryType": "public.app-category.photography",
    },
)

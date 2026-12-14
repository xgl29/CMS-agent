# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata
import sys

root = Path(SPECPATH)
if sys.platform != "win32" or sys.maxsize <= 2**32:
    raise SystemExit("Use 64-bit Python on Windows for the native build.")

datas = [(str(root / "app" / "static"), "app/static"), (str(root / "assets" / "fonts"), "fonts")]
datas += [(str(root / "src"), "src")]
for package in ("matplotlib", "docx", "tzdata", "webview", "pythonnet", "clr_loader"):
    datas += collect_data_files(package)
for package in ("numpy", "scipy", "pandas", "fastapi", "starlette", "pydantic", "webview"):
    datas += copy_metadata("pywebview" if package == "webview" else package)

hidden = [
    "matplotlib.backends.backend_agg", "uvicorn.logging", "uvicorn.protocols.http.h11_impl",
    "uvicorn.lifespan.on", "uvicorn.lifespan.off", "uvicorn.loops.asyncio",
    "anyio._backends._asyncio", "openpyxl", "xlrd", "pandas", "python_multipart", "python_multipart.multipart",
    "webview.platforms.winforms", "webview.platforms.edgechromium", "clr", "pythonnet", "clr_loader",
]
hidden += collect_submodules("scipy", filter=lambda name: ".tests" not in name)
binaries = collect_dynamic_libs("webview") + collect_dynamic_libs("pythonnet") + collect_dynamic_libs("clr_loader")
analysis = Analysis(
    [str(root / "launch_workbench.py")],
    pathex=[str(root), str(root / "src")],
    binaries=binaries, datas=datas, hiddenimports=hidden,
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True, name="CMS_Diagnosis_Workbench",
    debug=False, strip=False, upx=False, console=False, disable_windowed_traceback=False,
    contents_directory="_internal",
)
package = COLLECT(
    exe, analysis.binaries, analysis.datas, name="CMS_Diagnosis_Workbench", strip=False, upx=False,
)

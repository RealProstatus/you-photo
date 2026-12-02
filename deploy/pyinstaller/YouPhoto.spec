"""Build the standalone desktop entry point for Windows."""

from pathlib import Path
import sys

project = Path(SPECPATH).resolve().parents[1]
windows_imports = ["win32com.client", "win32timezone"] if sys.platform == "win32" else []
analysis = Analysis(
    [str(project / "desktop" / "main.py")],
    pathex=[str(project)],
    binaries=[],
    datas=[],
    hiddenimports=windows_imports,
    excludes=[],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="YouPhoto",
    console=False,
)

# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

project_root = Path.cwd()
tools_root = project_root / "FERRAMENTAS - TRADUZIR - RENPY"
datas = []
if tools_root.is_dir():
    force_language = tools_root / "force_language.rpy"
    if force_language.is_file():
        datas.append((str(force_language), "FERRAMENTAS - TRADUZIR - RENPY"))
    for folder in tools_root.glob("UnRen-forall-*"):
        if folder.is_dir() and (folder / "UnRen-forall.bat").is_file():
            datas.append((str(folder), str(Path("FERRAMENTAS - TRADUZIR - RENPY") / folder.name)))

a = Analysis(
    [str(project_root / "qt_preview.py")],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[str(project_root / "hooks")],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="InterfaceTradutoresPreview",
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="InterfaceTradutoresPreview",
)

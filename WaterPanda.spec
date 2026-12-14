# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path


project_root = Path(SPECPATH)

# Keep full-resolution originals in source. Stage only the large animation
# sheets as WebP with lossless transparency for the Windows distribution.
from PIL import Image
packed = project_root/'build'/'textures'
packed.mkdir(parents=True, exist_ok=True)
textures=[]
for path in (project_root/'assets').iterdir():
    if not path.is_file() or path.name.startswith('rig_walk_') or path.name=='walk_rig_motion.json':
        continue
    if path.suffix=='.png' and path.name.startswith(('pack_', 'scene_')):
        target=packed/(path.stem+'.webp')
        with Image.open(path) as image:
            image.save(target,quality=95,method=4,alpha_quality=100)
        path=target
    textures.append((str(path),'assets'))

analysis = Analysis(
    [str(project_root / "Start_Water_Puppy.pyw")],
    pathex=[str(project_root)],
    binaries=[],
    datas=textures,
    hiddenimports=["PIL.WebPImagePlugin"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="WaterPanda",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    contents_directory=".",
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(project_root / "assets" / "panda.ico"),
)

bundle = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="WaterPanda",
)

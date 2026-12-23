# -*- mode: python ; coding: utf-8 -*-
# Gera dist/SyntraStudio/SyntraStudio.exe (modo pasta: abre mais rápido que onefile
# e não dispara tantos falsos positivos de antivírus).
# Uso: pyinstaller --noconfirm packaging/windows/syntra-studio.spec
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent

# Núcleo do OpenRGB embutido (gerado em native/out pelo build) e suas DLLs
NATIVE = ROOT / "native" / "out"
native_bins = [(str(p), ".") for p in sorted(NATIVE.glob("*.dll"))] + [(str(p), ".") for p in sorted(NATIVE.glob("*.so"))]
if not native_bins:
    print("AVISO: native/out vazio; o app será gerado sem o OpenRGB embutido")

a = Analysis(
    [str(ROOT / "packaging" / "windows" / "launcher.py")],
    pathex=[str(ROOT)],
    # Sensores/fans: LibreHardwareMonitorLib (.NET) em _internal/lhm
    binaries=native_bins + [(str(p), "lhm") for p in sorted((ROOT / "native" / "third_party" / "lhm").glob("*.dll"))],
    datas=[(str(ROOT / "syntra_studio" / "assets"), "syntra_studio/assets"),
           (str(ROOT / "syntra_studio" / "devices" / "ucal_pro.json"), "syntra_studio/devices"),
           (str(ROOT / "syntra_studio" / "devices" / "corsair_detectors.json"), "syntra_studio/devices")] +
          [(str(p), "chroma") for p in (NATIVE / "chroma").glob("RzChromaSDK64.dll")],
    hiddenimports=["clr", "pythonnet", "clr_loader", "serial", "serial.tools.list_ports",
                   "serial.tools.list_ports_windows", "PySide6.QtMultimedia", "segno"],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtPdf"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SyntraStudio",
    console=False,
    uac_admin=True,  # sempre como administrador (RAM, placa-mãe e fans precisam; o Windows pede ao abrir)
    icon=str(ROOT / "packaging" / "windows" / "icon.ico"),
    version=str(ROOT / "build" / "version_info.txt") if (ROOT / "build" / "version_info.txt").exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="SyntraStudio")

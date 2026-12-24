"""Baixa o código do OpenRGB numa versão travada (verificada por SHA-256)
e aplica os pequenos ajustes necessários para rodar como DLL.

Uso: python native/fetch_openrgb.py
Resultado: native/third_party/OpenRGB/

Modificações (GPL: documentadas aqui e no README):
  1. wmi/wmi.cpp: a conexão WMI deixava de ser feita num inicializador
     estático. Numa DLL isso roda dentro do "loader lock" do Windows e trava
     o processo (COM não pode ser usado durante o carregamento). A ponte
     chama Wmi::init() explicitamente em prisma_orgb_init().
  2. wmi/wmi.cpp: aceita RPC_E_TOO_LATE em CoInitializeSecurity (o processo
     hospedeiro, ex. Qt/Python, pode já ter configurado a segurança COM).
"""

from __future__ import annotations

import hashlib
import io
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

from patch_commander_xt import PATCHES as COMMANDER_XT_PATCHES

VERSION = "release_1.1"
URL = f"https://gitlab.com/CalcProgrammer1/OpenRGB/-/archive/{VERSION}/OpenRGB-{VERSION}.tar.gz"
SHA256 = "5983cd8daf5fd0d56c83e3d0699bdb7429a69702d7147f8883a27c252dcc367d"

PATCHES = [
    (
        "wmi/wmi.cpp",
        "HRESULT WmiInit = Wmi::init();",
        "/* Prisma RGB: inicialização movida para prisma_orgb_init() (não pode rodar no carregamento da DLL) */",
    ),
    (
        "wmi/wmi.cpp",
        """        nullptr                      // Reserved
    );

    if (FAILED(hres))""",
        """        nullptr                      // Reserved
    );

    if (FAILED(hres) && hres != RPC_E_TOO_LATE)""",
    ),
    *COMMANDER_XT_PATCHES,
]
PATCH_VERSION = "2"

DEST = Path(__file__).resolve().parent / "third_party" / "OpenRGB"
STAMP = DEST / ".prisma-version"


def main() -> int:
    stamp = f"{SHA256} patches-{PATCH_VERSION}"
    if STAMP.exists() and STAMP.read_text().strip() == stamp:
        print(f"OpenRGB {VERSION} já está em {DEST}")
        return 0
    print(f"Baixando OpenRGB {VERSION}…")
    req = urllib.request.Request(URL, headers={"User-Agent": "prisma-rgb-build"})
    data = urllib.request.urlopen(req, timeout=300).read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        print(f"SHA-256 inesperado: {digest}", file=sys.stderr)
        return 1
    if DEST.exists():
        shutil.rmtree(DEST)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        root = tar.getmembers()[0].name.split("/")[0]
        tmp = DEST.parent / root
        if hasattr(tarfile, "data_filter"):
            tar.extractall(DEST.parent, filter="data")
        else:  # Python < 3.12
            tar.extractall(DEST.parent)
    tmp.rename(DEST)
    apply_patches()
    STAMP.write_text(stamp)
    print(f"OK: {DEST}")
    return 0


def apply_patches() -> None:
    for rel, old, new in PATCHES:
        path = DEST / rel
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
        if text.count(old) != 1:
            raise SystemExit(f"patch não se aplica em {rel}: trecho não encontrado (o OpenRGB mudou?)")
        path.write_text(text.replace(old, new), encoding="utf-8", errors="surrogateescape")
        print(f"patch aplicado: {rel}")


if __name__ == "__main__":
    sys.exit(main())

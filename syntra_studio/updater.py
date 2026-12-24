"""Atualização automática via GitHub Releases.

Fluxo: consulta a última release publicada, compara com a versão instalada,
baixa o instalador (SyntraStudio-Setup-x.y.z.exe) e o executa em modo silencioso.
O instalador fecha o app, substitui os arquivos e o abre de novo.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

REPO = "MorfyLabs/SyntraStudio"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
ASSET_PATTERN = re.compile(r"^SyntraStudio-Setup-.*\.exe$", re.IGNORECASE)
USER_AGENT = "syntra-studio-updater"
MAX_HOPS = 4  # o projeto pode mudar de nome no GitHub: o endereço antigo redireciona para o novo


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    page_url: str
    asset_name: str | None
    asset_url: str | None
    asset_size: int = 0


def parse_version(value: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3). Partes não numéricas (ex.: '-dev') são ignoradas."""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", value)
    if not m:
        return (0,)
    parts = tuple(int(x) for x in m.group(1).split("."))
    while len(parts) > 1 and parts[-1] == 0:
        parts = parts[:-1]
    return parts


def is_newer(remote: str, local: str = __version__) -> bool:
    return parse_version(remote) > parse_version(local)


def parse_release(data: dict) -> Release:
    asset = next((a for a in data.get("assets", []) if ASSET_PATTERN.match(a.get("name", ""))), None)
    return Release(
        version=str(data.get("tag_name", "")).lstrip("vV"),
        notes=data.get("body") or "",
        page_url=data.get("html_url") or RELEASES_PAGE,
        asset_name=asset["name"] if asset else None,
        asset_url=asset["browser_download_url"] if asset else None,
        asset_size=int(asset.get("size", 0)) if asset else 0,
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - devolve a resposta 302 em vez de segui-la
        return None


def fetch_latest_without_api(timeout: float = 10.0) -> Release | None:
    """Descobre a última release sem a API do GitHub (que limita a 60 consultas por hora por IP).

    ``github.com/<repo>/releases/latest`` redireciona para ``.../releases/tag/vX.Y.Z``: o número vem do redirecionamento
    e o instalador tem nome e endereço previsíveis (``SyntraStudio-Setup-X.Y.Z.exe``). Sem notas nem tamanho do arquivo.
    """
    opener = urllib.request.build_opener(_NoRedirect)
    url, m = RELEASES_PAGE, None
    for _ in range(MAX_HOPS):
        try:
            opener.open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout).close()
            return None                               # sem redirecionamento: não há release publicada
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code not in (301, 302, 303, 307, 308):
                raise                                 # recusou (limite, falha do site): não é "sem versão nova"
            url = urllib.parse.urljoin(url, exc.headers.get("Location", ""))
        if not url.startswith("https://github.com/"):
            break
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/releases/tag/([^/?#]+)", url)
        if m:
            break                                     # senão o projeto mudou de nome: segue o endereço novo
    if not m:
        raise RuntimeError("o GitHub não informou a última versão")
    tag = urllib.parse.unquote(m.group(2))
    version = tag.lstrip("vV")
    name = f"SyntraStudio-Setup-{version}.exe"
    base = f"https://github.com/{m.group(1)}/releases"
    return Release(version=version, notes="", page_url=f"{base}/tag/{tag}", asset_name=name,
                   asset_url=f"{base}/download/{tag}/{name}")


def fetch_latest(timeout: float = 10.0) -> Release | None:
    """Retorna a última release, ou None se não houver nenhuma publicada.

    Se a API do GitHub recusar (403/429: limite de consultas por IP, comum em rede compartilhada), usa o caminho sem API.
    """
    req = urllib.request.Request(API_LATEST, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code in (403, 429):
            return fetch_latest_without_api(timeout)
        raise
    return parse_release(data)


def check_for_update(timeout: float = 10.0) -> Release | None:
    """Retorna a release se for mais nova que a versão instalada."""
    rel = fetch_latest(timeout)
    if rel and is_newer(rel.version):
        return rel
    return None


def download(release: Release, progress: Callable[[int, int], None] | None = None) -> Path:
    if not release.asset_url or not release.asset_name:
        raise RuntimeError("a release não tem instalador para Windows")
    dest = Path(tempfile.gettempdir()) / "syntra-studio-update" / release.asset_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(release.asset_url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or release.asset_size or 0)
        done = 0
        while chunk := resp.read(256 * 1024):
            fh.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    expected = release.asset_size or total             # sem a API não há tamanho: vale o Content-Length da resposta
    if expected and tmp.stat().st_size != expected:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("download incompleto, tente de novo")
    os.replace(tmp, dest)
    return dest


def can_self_update() -> bool:
    """Só a versão instalada pelo instalador (exe congelado no Windows) se atualiza sozinha."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def launch_installer(installer: Path) -> None:
    """Inicia o instalador em modo silencioso; quem chama deve encerrar o app logo depois."""
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
        creationflags=flags if sys.platform == "win32" else 0,
        close_fds=True,
    )

"""Fotos dos aparelhos: a oficial da Razer (pelo código USB) ou uma que a pessoa escolher.

Sem foto, vale o desenho de ``art.py``. A foto da Razer é baixada uma vez para o cache do usuário; baixar,
decodificar e recortar acontece fora da thread da interface.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog, QMenu, QWidget

from ..config import config_dir
from .razer_images import IMAGES

log = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
INDEX_AGE = 24 * 3600.0  # a lista de fotos do GitHub é consultada no máximo uma vez por dia (limite de 60 por hora por IP)
RETRY_AGE = 3600.0       # a consulta falhou: tenta de novo só depois de uma hora
MAX_SIDE = 480  # o card mostra no máximo isso, mesmo em tela com zoom
# "HID: \\?\hid#vid_1532&pid_024e&..." (USB) e "...VID&00021532_PID&..." (Bluetooth)
_RAZER = re.compile(r"vid(?:_|&[0-9a-f]{4})1532[&_]pid[_&]([0-9a-f]{4})", re.I)


def cache_dir() -> Path:
    d = config_dir() / "devices"
    d.mkdir(parents=True, exist_ok=True)
    return d


LIBRARY = Path(__file__).resolve().parent.parent / "assets" / "devices"  # fotos enviadas pelo GitHub


def name_key(name: str) -> str:
    """"Nollie 8CH", "nollie-8ch" e "NOLLIE_8CH" são o mesmo aparelho."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower())


IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
# A mesma pasta, direto do GitHub: foto enviada lá aparece na próxima busca de aparelhos, sem versão nova.
ONLINE = "https://api.github.com/repos/MorfyLabs/SyntraStudio/contents/syntra_studio/assets/devices"
ONLINE_FILES = "https://raw.githubusercontent.com/MorfyLabs/SyntraStudio/"


_board: str | None = None


def board_name() -> str:
    """Fabricante e modelo da placa-mãe, como a BIOS informa (ex.: "ASRock B450M Pro4")."""
    global _board
    if _board is None:
        _board = ""
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
                _board = " ".join(str(winreg.QueryValueEx(key, v)[0]) for v in ("BaseBoardManufacturer", "BaseBoardProduct"))
        except (ImportError, OSError):
            pass
    return _board


def match_photo(files, links, name: str, location: str = "", board: str | None = None) -> str:
    """O arquivo da biblioteca para o aparelho: pelos vínculos ou pelo nome do arquivo.

    Vínculos: "usb:VVVV:PPPP" (código USB), "nome:..." (nome igual), "contem:..." (parte do nome) e
    "placa:..." (parte do modelo da placa-mãe do PC). Com "+" todas as partes precisam valer:
    "contem:ASRock+placa:B450M Pro4".
    """
    key = name_key(name)
    if not key:
        return ""
    where = location.lower()

    def matches(rule) -> bool:
        return all(one(part) for part in str(rule).split("+"))

    def one(rule) -> bool:
        kind, _, value = str(rule).partition(":")
        if kind == "placa":
            wanted = name_key(value)
            return bool(wanted) and wanted in name_key(board_name() if board is None else board)
        if kind == "usb":
            vid, _, pid = value.lower().partition(":")
            return f"vid_{vid}&pid_{pid}" in where
        wanted = name_key(value)
        return bool(wanted) and (wanted == key if kind == "nome" else kind == "contem" and wanted in key)

    for file, rules in (links.items() if isinstance(links, dict) else ()):
        if file in files and isinstance(rules, list) and any(matches(r) for r in rules):
            return file
    for file in sorted(files):
        stem = Path(file)
        if stem.suffix.lower() in IMAGE_TYPES and name_key(stem.stem) == key:
            return file
    return ""


def library_photo(name: str, location: str = "") -> str:
    """A foto da biblioteca que veio junto com o app."""
    if not LIBRARY.is_dir():
        return ""
    try:
        links = json.loads((LIBRARY / "vinculos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        links = {}
    found = match_photo({f.name for f in LIBRARY.iterdir()}, links, name, location)
    return str(LIBRARY / found) if found else ""


def _fetch(url: str, headers: dict | None = None) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "SyntraStudio", **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - endereços fixos (GitHub do Syntra)
        data = r.read(MAX_BYTES + 1)
        etag = r.headers.get("ETag") or ""
    if len(data) > MAX_BYTES:
        raise ValueError("arquivo grande demais")
    return data, etag


def _fetch_file(entry: dict) -> bytes:
    """Baixa e confere o conteúdo: o servidor pode entregar a versão antiga por alguns minutos."""
    data, _ = _fetch(entry["url"])
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != entry["sha"]:
        raise ValueError("o arquivo ainda não atualizou no GitHub")
    return data


def _cached(file: str, entry: dict) -> Path:
    return cache_dir() / f"lib_{entry['sha']}{Path(file).suffix.lower()}"


def _listing(data: bytes) -> dict:
    files = {}
    for item in json.loads(data):
        name, sha, url = (str(item.get(k) or "") for k in ("name", "sha", "download_url"))
        if (item.get("type") == "file" and url.startswith(ONLINE_FILES) and re.fullmatch(r"[0-9a-f]{40}", sha)
                and not any(bad in name for bad in ("/", "\\", ".."))):
            files[name] = {"sha": sha, "url": url}
    return files


def razer_pid(location: str) -> int | None:
    m = _RAZER.search(location or "")
    return int(m.group(1), 16) if m else None


def trim(img: QImage) -> QImage:
    """Tira a sobra transparente em volta do produto, para ele ocupar o card."""
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h, stride = img.width(), img.height(), img.bytesPerLine()
    data = bytes(img.constBits())
    solid = bytes(1 if a > 12 else 0 for a in range(256))
    left, right, top, bottom = w, -1, h, -1
    for y in range(h):
        row = data[y * stride + 3:y * stride + w * 4:4].translate(solid)  # só o canal alfa
        first = row.find(1)
        if first < 0:
            continue
        left, right = min(left, first), max(right, row.rfind(1))
        top, bottom = min(top, y), y
    if right < 0:
        return img
    return img.copy(left, top, right - left + 1, bottom - top + 1)


def prepare(img: QImage) -> QImage:
    if img.isNull():
        return img
    if max(img.width(), img.height()) > MAX_SIDE * 2:
        img = img.scaled(MAX_SIDE * 2, MAX_SIDE * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    img = trim(img)
    if max(img.width(), img.height()) > MAX_SIDE:
        img = img.scaled(MAX_SIDE, MAX_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


class DevicePhotos(QObject):
    """Entrega a foto de cada aparelho; avisa por ``loaded`` quando uma fica pronta.

    A escolha fica em ``ui.json`` (``devices[id]["photo"]``): vazio = automática, "off" = desenho,
    ou o caminho da cópia de uma imagem escolhida.
    """

    loaded = Signal(str)

    def __init__(self, prefs) -> None:
        super().__init__()
        self.prefs = prefs
        log.info("placa-mãe: %s", board_name() or "não informada")  # para ligar a foto pelo modelo
        self.pids: dict[str, int] = {}  # id do aparelho -> código Razer que tem foto
        self.online = False  # o app liga ao abrir; os testes ficam sem rede
        self._devices: dict[str, tuple[str, str]] = {}  # id -> (nome, local), para procurar de novo
        self._index = self._read_index()
        self._syncing = False
        self._again = False
        self.library: dict[str, str] = {}  # id do aparelho -> foto da biblioteca do Syntra
        self._images: dict[str, QImage] = {}
        self._busy: dict[str, set[str]] = {}  # foto carregando -> aparelhos esperando por ela
        self._closed = False
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="foto")

    def register(self, dev_id: str, name: str, location: str) -> None:
        pid = razer_pid(location)
        if pid in IMAGES:
            self.pids[dev_id] = pid
        if self._devices.get(dev_id) == (name, location):
            return
        with self._lock:
            self._devices[dev_id] = (name, location)
        self._resolve(dev_id, name, location)
        if pid is not None:
            log.info("foto de %s: Razer 1532:%04X %s", name, pid, "" if pid in IMAGES else "(sem foto na lista)")
        online = self._online_match(name, location)
        if online and not _cached(*online).exists():
            self.refresh()

    # -- biblioteca -------------------------------------------------------------
    def _read_index(self) -> dict:
        try:
            index = json.loads((cache_dir() / "biblioteca.json").read_text(encoding="utf-8"))
            return index if isinstance(index.get("files"), dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def _online_match(self, name: str, location: str) -> tuple[str, dict] | None:
        files = self._index.get("files", {})
        found = match_photo(files, self._index.get("links", {}), name, location)
        return (found, files[found]) if found else None

    def _resolve(self, dev_id: str, name: str, location: str) -> bool:
        """Escolhe a foto da biblioteca (a do GitHub, se já baixada); True quando mudou."""
        online = self._online_match(name, location)
        if online and _cached(*online).exists():
            found, source = str(_cached(*online)), f"GitHub ({online[0]})"
        else:
            found = library_photo(name, location)
            source = f"biblioteca ({Path(found).name})"
        with self._lock:
            if found == self.library.get(dev_id, ""):
                return False
            if found:
                self.library[dev_id] = found
            else:
                self.library.pop(dev_id, None)
        if found:
            log.info("foto de %s: %s", name, source)
        return True

    def refresh(self) -> None:
        """Consulta a pasta do GitHub em segundo plano (no máximo uma vez por dia; ver ``_index_due``)."""
        if not self.online or self._closed:
            return
        with self._lock:
            if self._syncing:
                self._again = True
                return
            self._syncing = True
        self._pool.submit(self._sync)

    def _sync(self) -> None:
        while True:
            try:
                self._update_index()
            except Exception as exc:  # sem internet ou limite do GitHub: vale o que já está guardado
                log.info("biblioteca de fotos no GitHub indisponível: %s", exc)
            with self._lock:
                devices = dict(self._devices)
            for dev_id, (name, location) in devices.items():
                try:
                    online = self._online_match(name, location)
                    if online and not _cached(*online).exists():
                        self._save_photo(*online)
                    if self._resolve(dev_id, name, location):
                        self.loaded.emit(dev_id)
                except Exception as exc:
                    log.info("foto de %s não baixou: %s", name, exc)
            with self._lock:
                if not self._again:
                    self._syncing = False
                    return
                self._again = False

    def _index_due(self, now: float) -> bool:
        """Já passou um dia da última consulta (ou uma hora da última falha)? Data no futuro = relógio mudou."""
        def fresh(key: str, limit: float) -> bool:
            at = self._index.get(key)
            return isinstance(at, (int, float)) and 0 <= now - at < limit

        return not fresh("checked", INDEX_AGE) and not fresh("failed", RETRY_AGE)

    def _write_index(self) -> None:
        (cache_dir() / "biblioteca.json").write_text(json.dumps(self._index), encoding="utf-8")

    def _update_index(self) -> None:
        now = time.time()
        if not self._index_due(now):
            return
        try:
            self._fetch_index(now)
        except Exception:
            self._index = {**self._index, "failed": now}
            self._write_index()
            raise

    def _fetch_index(self, now: float) -> None:
        old = self._index
        try:
            data, etag = _fetch(ONLINE, {"If-None-Match": old["etag"]} if old.get("etag") else None)
        except urllib.error.HTTPError as exc:
            if exc.code == 304:  # nada mudou
                self._index = {**old, "checked": now, "failed": None}
                self._write_index()
                return
            raise
        files = _listing(data)
        links, entry = {}, files.get("vinculos.json")
        if entry:
            if entry["sha"] == old.get("files", {}).get("vinculos.json", {}).get("sha"):
                links = old.get("links", {})
            else:
                links = json.loads(_fetch_file(entry).decode("utf-8-sig"))
        self._index = {"etag": etag, "files": files, "links": links, "checked": now}
        self._write_index()

    def _save_photo(self, file: str, entry: dict) -> None:
        data = _fetch_file(entry)
        if QImage.fromData(data).isNull():
            raise ValueError("a resposta não é uma imagem")
        target = _cached(file, entry)
        part = target.with_name(target.name + ".part")
        part.write_bytes(data)
        part.replace(target)

    def choice(self, dev_id: str) -> str:
        return str(self.prefs.devices.get(dev_id, {}).get("photo") or "")

    def image(self, dev_id: str) -> QImage | None:
        """A foto pronta, ou ``None`` (sem foto, ou ainda carregando: o card mostra o desenho)."""
        choice = self.choice(dev_id)
        if choice == "off":
            return None
        path = choice or self.library.get(dev_id, "")
        key = path or (f"razer:{self.pids[dev_id]:04x}" if dev_id in self.pids else "")
        if not key:
            return None
        with self._lock:
            img = self._images.get(key)
            if img is not None:
                return None if img.isNull() else img
            if key in self._busy:
                self._busy[key].add(dev_id)
                return None
            if self._closed:
                return None
            self._busy[key] = {dev_id}
        self._pool.submit(self._load, dev_id, key, path, self.pids.get(dev_id))
        return None

    def _load(self, dev_id: str, key: str, path: str, pid: int | None) -> None:
        img = QImage()
        try:
            if path:
                img = QImage(path)
            else:
                f = cache_dir() / f"razer_{pid:04x}.png"
                if not f.exists():
                    self._download(IMAGES[pid], f)
                if f.exists():
                    img = QImage(str(f))
            img = prepare(img)
        except Exception as exc:  # pragma: no cover - disco/rede
            log.info("foto %s indisponível: %s", key, exc)
        finally:
            with self._lock:
                self._images[key] = img  # nula = sem foto: não tenta de novo nesta sessão
                waiting = self._busy.pop(key, {dev_id})
        for waiter in waiting:
            self.loaded.emit(waiter)

    def _download(self, url: str, target: Path) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": "SyntraStudio"})
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - endereços fixos nos servidores da Razer
            data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or QImage.fromData(data).isNull():
            raise ValueError("a resposta não é uma imagem")
        part = target.with_suffix(".part")
        part.write_bytes(data)
        part.replace(target)

    # -- escolha da pessoa ------------------------------------------------------
    def set_custom(self, dev_id: str, source: str) -> bool:
        """Guarda uma cópia da imagem escolhida (o original pode mudar de lugar)."""
        img = prepare(QImage(source))
        if img.isNull():
            return False
        target = cache_dir() / f"foto_{hashlib.sha1(dev_id.encode('utf-8')).hexdigest()[:12]}.png"
        if not img.save(str(target), "PNG"):
            return False
        with self._lock:
            self._images.pop(str(target), None)
        self.prefs.set_device(dev_id, photo=str(target))
        self.loaded.emit(dev_id)
        return True

    def has_automatic(self, dev_id: str) -> bool:
        return dev_id in self.library or dev_id in self.pids

    def set_choice(self, dev_id: str, choice: str) -> None:
        """"" volta à automática; "off" fica com o desenho."""
        self.prefs.set_device(dev_id, photo=choice)
        self.loaded.emit(dev_id)

    def stop(self) -> None:
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)


def pick_photo(win, dev_id: str, parent: QWidget) -> None:
    path, _ = QFileDialog.getOpenFileName(parent, "Foto do aparelho", "",
                                          "Imagens (*.png *.jpg *.jpeg *.webp *.bmp)")
    if not path:
        return
    if win.photos.set_custom(dev_id, path):
        win.save_prefs()
    else:
        win.toast("Não consegui ler essa imagem.", "error")


def photo_menu(win, dev_id: str, parent: QWidget, pos: QPoint) -> None:
    """Menu da foto do aparelho: escolher uma imagem, voltar à da Razer ou ficar com o desenho."""
    def choose(value: str) -> None:
        win.photos.set_choice(dev_id, value)
        win.save_prefs()

    choice, official = win.photos.choice(dev_id), win.photos.has_automatic(dev_id)
    menu = QMenu(parent)
    menu.addAction("Escolher uma foto…", lambda: pick_photo(win, dev_id, parent))
    if official and choice:
        menu.addAction("Usar a foto automática", lambda: choose(""))
    if choice != "off" and (choice or official):
        menu.addAction("Usar o desenho", lambda: choose("off" if official else ""))
    menu.exec(pos)

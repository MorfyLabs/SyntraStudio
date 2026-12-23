"""Ponte do Syntra Mobile: o celular abre uma página servida pelo PC, na rede local (sem Qt).

Como o celular entra:

1. A pessoa liga o Syntra Mobile em Ajustes > Integrações; aparecem o endereço, um PIN de 6 dígitos e um QR code.
2. O celular abre o endereço, manda o PIN uma vez e recebe uma chave própria (guardada aqui só como hash).
3. Daí em diante cada pedido leva a chave no cabeçalho ``Authorization``.

A ponte não sabe o que os comandos fazem: ela só autentica e repassa ``state``/``action``/``assets``/``image`` para
quem a criou.

Segurança: só aceita endereços de rede local; confere o cabeçalho ``Host`` (um site malicioso não consegue apontar
um nome próprio para o PC); não usa cookies; errar o PIN 5 vezes troca o PIN e trava o pareamento por 1 minuto.
É HTTP sem criptografia: serve para a rede de casa, não para rede pública.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .config import read_json, write_json

log = logging.getLogger(__name__)

DEFAULT_PORT = 37900
WEB_DIR = Path(__file__).resolve().parent / "assets" / "mobile"
STATIC = {  # só estes arquivos são servidos
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon.png": ("../icon.png", "image/png"),
}
MAX_BODY = 64 * 1024
MAX_PHONES = 10
PIN_TRIES = 5
PIN_LOCK = 60.0


class ActionError(Exception):
    """Pedido que não dá para atender; a mensagem vai para o celular."""


def lan_addresses() -> list[str]:
    """IPv4 de rede local deste PC (o da rota principal primeiro)."""
    found: list[str] = []
    try:  # não envia nada: só pergunta ao sistema por qual endereço sairia
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    out: list[str] = []
    for ip in found:
        addr = ipaddress.ip_address(ip)
        if addr.is_private and not addr.is_loopback and not addr.is_link_local and ip not in out:
            out.append(ip)
    return out


def _local_client(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return addr.is_private or addr.is_loopback or addr.is_link_local


def _host_allowed(header: str) -> bool:
    """O navegador tem de ter chamado o PC pelo IP local (ou pelo nome dele), não por um domínio qualquer."""
    try:
        name = (urlsplit(f"//{header}").hostname or "").lower()
    except ValueError:
        return False
    if not name:
        return False
    own = socket.gethostname().lower()
    if name in ("localhost", own, f"{own}.local"):
        return True
    return _local_client(name)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Pairing:
    """PIN atual e celulares já pareados (arquivo ``mobile.json``)."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        raw = (read_json(path) or {}).get("phones")
        self.phones: list[dict] = [p for p in raw if isinstance(p, dict) and p.get("hash")] if isinstance(raw, list) else []
        self.failures = 0
        self.locked_until = 0.0
        self.pin = ""
        self.new_pin()

    def new_pin(self) -> str:
        self.pin = f"{secrets.randbelow(1_000_000):06d}"
        return self.pin

    def pair(self, pin: str, name: str) -> str:
        with self._lock:
            wait = self.locked_until - self.clock()
            if wait > 0:
                raise ActionError(f"Muitas tentativas. Espere {int(wait) + 1} s e use o PIN novo que aparece no PC.")
            if not hmac.compare_digest(str(pin).encode(), self.pin.encode()):
                self.failures += 1
                if self.failures >= PIN_TRIES:
                    self.failures = 0
                    self.locked_until = self.clock() + PIN_LOCK
                    self.new_pin()
                raise ActionError("PIN incorreto. Confira o que aparece no PC.")
            self.failures = 0
            token = secrets.token_urlsafe(32)
            self.phones.append({"name": str(name or "Celular")[:40], "hash": _digest(token), "added": time.time()})
            del self.phones[:-MAX_PHONES]
            self._save()
            self.new_pin()  # cada PIN pareia um celular só
            return token

    def valid(self, token: str) -> bool:
        if not token:
            return False
        digest = _digest(token)
        return any(hmac.compare_digest(digest, str(p["hash"])) for p in list(self.phones))

    def forget_all(self) -> None:
        with self._lock:
            self.phones = []
            self._save()
            self.new_pin()

    def _save(self) -> None:
        try:
            write_json(self.path, {"phones": self.phones}, ensure_ascii=False)
        except OSError as exc:
            log.warning("não salvou os celulares pareados: %s", exc)


class MobileServer:
    """Servidor HTTP da ponte. ``state(visão)`` e ``action(nome, argumentos)`` são chamados das threads do servidor."""

    def __init__(self, pairing: Pairing, state: Callable[[str], dict], action: Callable[[str, dict], str],
                 port: int = DEFAULT_PORT, host: str = "0.0.0.0", web_dir: Path = WEB_DIR,
                 assets: Callable[[], dict] = dict, image: Callable[[str], bytes | None] = lambda _key: None,
                 screen: Callable[[int], tuple[int, bytes] | None] = lambda _since: None) -> None:
        self.pairing = pairing
        self.state = state
        self.action = action
        self.assets = assets  # ícones, temas e fundo (o mesmo desenho do PC)
        self.image = image    # fotos dos aparelhos e miniaturas dos efeitos, em PNG
        self.screen = screen  # controle total: a janela do PC em JPEG (None = não mudou)
        self.port = port
        self.host = host
        self.web_dir = web_dir
        self.last_seen = -1e9  # último pedido autenticado (relógio monotônico)
        self._httpd: ThreadingHTTPServer | None = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def urls(self) -> list[str]:
        return [f"http://{ip}:{self.port}/" for ip in lan_addresses()]

    def start(self) -> None:
        if self._httpd is not None:
            return
        handler = type("Handler", (_Handler,), {"owner": self})
        httpd = _Server((self.host, self.port), handler)
        self.port = httpd.server_address[1]
        self._httpd = httpd
        threading.Thread(target=httpd.serve_forever, name="syntra-mobile", daemon=True).start()
        log.info("Syntra Mobile ouvindo na porta %s", self.port)

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
            log.info("Syntra Mobile desligado")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False  # um pedido esperando a janela não pode segurar o fechamento do app
    allow_reuse_address = False


class _Handler(BaseHTTPRequestHandler):
    owner: MobileServer
    timeout = 15
    server_version = "SyntraMobile"
    sys_version = ""

    def log_message(self, *_args) -> None:  # sem uma linha no registro a cada consulta do celular
        pass

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; "
                         "style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _refused(self) -> bool:
        if _local_client(self.client_address[0]) and _host_allowed(self.headers.get("Host", "")):
            return False
        self._json(403, {"ok": False, "message": "Só funciona pela rede local."})
        return True

    def _authorized(self) -> bool:
        kind, _, token = self.headers.get("Authorization", "").partition(" ")
        if kind == "Bearer" and self.owner.pairing.valid(token.strip()):
            self.owner.last_seen = time.monotonic()
            return True
        self._json(401, {"ok": False, "message": "Celular não pareado."})
        return False

    def _call(self, fn: Callable[[], dict]) -> None:
        try:
            self._json(200, fn())
        except ActionError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
        except TimeoutError:
            self._json(503, {"ok": False, "message": "O Syntra no PC está ocupado. Tente de novo."})
        except Exception:  # noqa: BLE001
            log.exception("Syntra Mobile: falha em %s", self.path.split("?")[0])
            self._json(500, {"ok": False, "message": "O PC não conseguiu fazer isso (veja o registro do Syntra)."})

    def do_GET(self) -> None:  # noqa: N802
        if self._refused():
            return
        url = urlsplit(self.path)
        if url.path == "/api/state":
            if self._authorized():
                view = parse_qs(url.query).get("view", ["home"])[0]
                self._call(lambda: self.owner.state(view))
            return
        if url.path == "/api/assets":
            if self._authorized():
                self._call(self.owner.assets)
            return
        if url.path == "/api/image":
            if self._authorized():
                self._image(parse_qs(url.query).get("id", [""])[0])
            return
        if url.path == "/api/screen":
            if self._authorized():
                self._screen(parse_qs(url.query).get("since", ["0"])[0])
            return
        entry = STATIC.get(url.path)
        if entry is None:
            self._json(404, {"ok": False, "message": "Não existe."})
            return
        try:
            body = (self.owner.web_dir / entry[0]).read_bytes()
        except OSError:
            self._json(404, {"ok": False, "message": "Arquivo da página não encontrado."})
            return
        self._send(200, body, entry[1])

    def _screen(self, since: str) -> None:
        def reply() -> None:
            frame = self.owner.screen(int(since) if since.isdigit() and len(since) < 18 else 0)
            if frame is None:
                self._send(204, b"", "image/jpeg")
            else:
                self._send(200, frame[1], "image/jpeg", {"X-Frame": str(frame[0])})
        try:
            reply()
        except ActionError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
        except TimeoutError:
            self._json(503, {"ok": False, "message": "O Syntra no PC está ocupado. Tente de novo."})
        except ConnectionError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("Syntra Mobile: falha na tela remota")
            self._json(500, {"ok": False, "message": "O PC não conseguiu mostrar a tela."})

    def _image(self, key: str) -> None:
        try:
            data = self.owner.image(key)
        except Exception:  # noqa: BLE001
            log.debug("imagem %s falhou", key, exc_info=True)
            data = None
        if data is None:
            self._json(404, {"ok": False, "message": "Sem imagem."})
        else:
            self._send(200, data, "image/png")

    def _body(self) -> dict | None:
        # exigir JSON faz o navegador barrar pedidos vindos de outros sites (preflight que nunca é aceito)
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return None
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 <= size <= MAX_BODY:
                return None
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def do_POST(self) -> None:  # noqa: N802
        if self._refused():
            return
        path = urlsplit(self.path).path
        if path not in ("/api/pair", "/api/action"):
            self._json(404, {"ok": False, "message": "Não existe."})
            return
        if path == "/api/action" and not self._authorized():
            return
        data = self._body()
        if data is None:
            self._json(400, {"ok": False, "message": "Pedido inválido."})
            return
        if path == "/api/pair":
            self._call(lambda: {"ok": True, "token": self.owner.pairing.pair(data.get("pin", ""), data.get("name", ""))})
            return
        args = data.get("args")
        self._call(lambda: {"ok": True, "message": self.owner.action(str(data.get("action", "")),
                                                                     args if isinstance(args, dict) else {})})

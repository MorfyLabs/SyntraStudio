"""Sincronização do Redragon Ucal Pro com a memória do teclado.

A memória do teclado é a fonte da verdade do que está gravado; o que a pessoa edita na tela é rascunho.
Este módulo mora na janela (a página do aparelho é recriada a cada visita) e guarda, por teclado:

* o último estado lido de verdade (``UcalState``) e quando foi lido;
* os rascunhos por efeito e se a pessoa mexeu nesta sessão;
* a fase da operação (lendo, gravando, conferindo, falhas...), da qual sai o estado mostrado.

Regras (fluxos de sincronização do projeto):

* ler é sempre só leitura; nada é gravado sem ``save()`` (o botão explícito da página);
* na conexão o que o teclado tem vale mais que a configuração local antiga, mas nunca sobrescreve em silêncio
  um rascunho que a pessoa fez nesta sessão;
* "Sincronizado" só aparece quando o rascunho codifica exatamente o que a leitura devolveu (mesma codificação
  da gravação: ``ucal.draft_signature`` x ``UcalState.signature``);
* depois de gravar, o teclado é lido de volta e comparado antes de mostrar sucesso;
* o que não dá para representar (modo desconhecido, teclado não identificado) não vira valor inventado:
  o estado é "Recurso não suportado" e as configurações ficam como estavam;
* o teclado é relido (só leitura) quando a lista de dispositivos é refeita, a página abre, a janela volta ao primeiro
  plano ou o Windows avisa que algo USB mudou, com no máximo uma leitura a cada poucos segundos: assim o que a pessoa
  mudou com Fn + teclas aparece na tela sem nenhuma leitura em segundo plano;
* "Desconectado" só aparece com evidência: o Windows deixou de listar o teclado. Uma leitura que falha sozinha é
  "Falha de leitura".
"""

from __future__ import annotations

import dataclasses
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from ..color import RGB
from ..devices import ucal
from ..effects import EffectState
from .editor import mode_info, preview_frame

log = logging.getLogger(__name__)

# Estados mostrados (os da especificação de sincronização)
DISCONNECTED = "disconnected"
CONNECTED = "connected"
READING = "reading"
SYNCED = "synced"
PENDING = "pending"
SAVING = "saving"
VERIFYING = "verifying"
READ_FAILED = "read_failed"
SAVE_FAILED = "save_failed"
UNSUPPORTED = "unsupported"
_READY = "ready"  # há um estado lido: aparece Sincronizado ou Alterações pendentes, conforme o rascunho

REFRESH_MIN_INTERVAL = 4.0  # s entre releituras de rotina (página aberta, janela ativada, USB mudou)

TITLES = {
    DISCONNECTED: "Desconectado",
    CONNECTED: "Conectado",
    READING: "Lendo memória",
    SYNCED: "Sincronizado",
    PENDING: "Alterações pendentes",
    SAVING: "Gravando",
    VERIFYING: "Verificando gravação",
    READ_FAILED: "Falha de leitura",
    SAVE_FAILED: "Falha de gravação",
    UNSUPPORTED: "Recurso não suportado",
}
TONES = {DISCONNECTED: "muted", CONNECTED: "info", READING: "info", SYNCED: "ok", PENDING: "warn", SAVING: "info",
         VERIFYING: "info", READ_FAILED: "error", SAVE_FAILED: "error", UNSUPPORTED: "muted"}


@dataclass(frozen=True)
class EffectDraft:
    """Valores de um efeito nativo que a pessoa editou e ainda não gravou."""

    brightness: float
    speed: float
    color_slot: int
    palette: tuple[str, ...]


@dataclass
class SyncRecord:
    phase: str = CONNECTED
    snapshot: ucal.UcalState | None = None
    error: str = ""
    read_at: float = 0.0
    drafts: dict[int, EffectDraft] = field(default_factory=dict)
    loaded_for: int | None = None   # efeito dono do brilho/velocidade/cor/paleta que estão nas configurações
    edited: bool = False            # a pessoa mexeu e não gravou: a leitura não sobrescreve
    fingerprint: str | None = None  # configurações como a última sincronização/edição deixou
    token: int = 0                  # respostas de rodadas antigas (ou de outro objeto de teclado) são descartadas
    busy_device: object | None = None
    checked_at: float = 0.0         # quando a última leitura foi pedida (relógio monotônico), para espaçar as de rotina


@dataclass(frozen=True)
class SyncInfo:
    state: str
    title: str
    detail: str
    tone: str
    can_save: bool
    can_read: bool
    busy: bool  # gravando ou conferindo: o editor não aceita edição


def selection(device, settings) -> tuple[str, int | None]:
    """O que as configurações pedem: efeito nativo, imagem por tecla, efeito do app (vira imagem) ou cor única."""
    info = mode_info(device, settings.mode)
    if info["hw"]:
        effect = str(info["effect"])
        if effect.startswith("native_"):
            return "native", int(effect.removeprefix("native_"))
        return "global", None
    if info["effect"] == "custom":
        return "custom", None
    return "image", None


def fingerprint(settings) -> str:
    return json.dumps(dataclasses.asdict(settings), sort_keys=True, default=str)


def _sentence(text: str) -> str:
    """Mensagem de erro como frase: maiúscula no começo e ponto no fim."""
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def effect_name(state: ucal.UcalState) -> str:
    if state.is_custom:
        return "imagem por tecla"
    return ucal.NATIVE_EFFECTS[state.effect][0] if state.is_native else f"modo {state.effect}"


def _read_once(device) -> ucal.UcalState:
    """Identifica o teclado, se ainda não foi, e lê a memória (só leitura)."""
    if not getattr(device, "macro_supported", False):
        device.probe_macro_support()
        if not device.macro_supported:
            if device.signature is None:  # nem a identidade chegou: falha de comunicação, não modelo diferente
                raise OSError(device.macro_status)
            raise PermissionError(device.macro_status)
    return device.read_state()


def _follow_port(device, first: OSError) -> bool:
    """Depois de uma falha de comunicação, confere a lista de dispositivos do Windows.

    * o teclado não aparece nela: ``UcalAusente`` (essa é a evidência de desconexão);
    * aparece em outro caminho (outra porta USB): o transporte passa a usá-lo e devolve ``True`` para tentar de novo;
    * aparece no mesmo caminho, ou não dá para conferir: a falha é só uma falha de leitura (``False``)."""
    try:
        path = ucal.locate()
    except Exception as exc:  # fora do Windows ou lista indisponível: sem evidência
        log.debug("Ucal Pro: lista de dispositivos USB indisponível: %s", exc)
        return False
    if path is None:
        raise ucal.UcalAusente("O teclado não aparece mais na lista de dispositivos USB do Windows.") from first
    retarget = getattr(device.io, "retarget", None)
    if retarget is None or path == getattr(device.io, "path", path):
        return False
    log.info("Ucal Pro: o teclado voltou em outra porta USB; passando a usar o novo caminho")
    retarget(path)
    return True


def read_job(device) -> ucal.UcalState:
    """Leitura de hardware (roda no worker): só leitura. Se a comunicação falhar, vê se o teclado saiu da lista do
    Windows ou voltou em outra porta antes de desistir."""
    try:
        return _read_once(device)
    except PermissionError:
        raise
    except OSError as first:
        if not _follow_port(device, first):
            raise
        return _read_once(device)


class UcalSync:
    """Estado de sincronização de cada Ucal, na janela. ``notify(id, values)`` avisa a página que está aberta."""

    def __init__(self, win, notify: Callable[[str, bool], None] | None = None,
                 rebuild: Callable[[str], None] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.win = win
        self._notify = notify
        self._rebuild = rebuild  # o teclado acabou de ser identificado: a página precisa nascer de novo
        self.clock = clock
        self._records: dict[str, SyncRecord] = {}
        self._rechecking = False  # uma conferência da lista USB por vez
        self._missed = False      # o USB mudou com a janela escondida: conferir quando ela voltar

    # ------------------------------------------------------------------ consulta
    def record(self, device) -> SyncRecord:
        return self._records.setdefault(device.id, SyncRecord())

    def _settings(self, device):
        return self.win.manager.settings(device)

    def state(self, device) -> str:
        rec = self.record(device)
        if rec.phase == _READY:
            return PENDING if self.differs(device) else SYNCED
        return rec.phase

    def differs(self, device) -> bool:
        """O rascunho é diferente do que o teclado tem? Sem leitura não dá para dizer que está igual."""
        rec = self.record(device)
        snap = rec.snapshot
        if snap is None:
            return True
        settings = self._settings(device)
        kind, effect = selection(device, settings)
        if kind == "native":
            if snap.effect != effect or effect not in ucal.NATIVE_EFFECTS:
                return True
            return self._draft_signature(effect, settings, snap) != snap.signature(effect)
        if kind in ("custom", "image"):
            if not snap.is_custom:
                return True
            frame = preview_frame(settings, device, 0.0, EffectState(), self.win.manager.canvas)
            return not device.image_matches(frame.get(0) or [], snap.per_key)
        return True

    @staticmethod
    def _palette_of(effect: int, palette_hex, snap: ucal.UcalState | None) -> tuple[RGB, ...] | None:
        """Paleta do rascunho; sem as 7 cores, vale a que o teclado tem (a gravação também não a tocaria)."""
        if effect not in ucal.USER_COLOR_EFFECTS:
            return None
        if len(palette_hex) == ucal.PALETTE_SLOTS:
            return tuple(RGB.from_hex(c) for c in palette_hex)
        return snap.palettes.get(effect) if snap is not None else None

    def _draft_signature(self, effect: int, settings, snap: ucal.UcalState) -> tuple:
        return ucal.draft_signature(effect, settings.brightness, settings.speed, settings.color_slot,
                                    self._palette_of(effect, settings.palette, snap))

    def info(self, device) -> SyncInfo:
        rec = self.record(device)
        state = self.state(device)
        busy = rec.phase in (SAVING, VERIFYING)
        when = time.strftime("%H:%M:%S", time.localtime(rec.read_at)) if rec.read_at else ""
        snap = rec.snapshot
        if state == SYNCED:
            kind, _ = selection(device, self._settings(device))
            what = ("A imagem por tecla que aparece é a que está gravada" if kind in ("custom", "image")
                    else "O que aparece aqui é o que está gravado no teclado")
            detail = f"{what} (lido às {when}). A prévia é aproximada: o efeito roda no firmware do teclado."
        elif state == PENDING:
            now = f" No teclado agora: {effect_name(snap)}." if snap is not None else ""
            detail = ("Nada foi enviado ao teclado ainda. Clique em Gravar na memória do teclado quando terminar; "
                      f"depois o Syntra lê de volta para conferir.{now}")
        elif state == READING:
            detail = "Só leitura: nada está sendo gravado no teclado."
        elif state == SAVING:
            detail = "Gravando na memória do controlador. Não desconecte o teclado."
        elif state == VERIFYING:
            detail = "Lendo de volta o que o teclado guardou para conferir."
        elif state == READ_FAILED:
            detail = (f"{_sentence(rec.error)} O que aparece é o rascunho local, não o que está no teclado. "
                      "Clique em Ler do teclado para tentar de novo.")
        elif state == SAVE_FAILED:
            detail = f"{_sentence(rec.error)} As alterações continuam em rascunho; nada foi dado como gravado."
        elif state == UNSUPPORTED:
            detail = rec.error or getattr(device, "macro_status", "")
        elif state == DISCONNECTED:
            detail = ("O Windows não lista mais o teclado. Reconecte-o: o Syntra lê a memória sozinho quando ele "
                      "voltar (ou clique em Ler do teclado). O que aparece é o rascunho local, não o que está no teclado.")
        else:
            detail = "Teclado identificado; a memória ainda não foi lida."
        supported = bool(getattr(device, "macro_supported", False))
        can_read = not busy and rec.phase != READING  # sem identidade, ler tenta identificar o teclado de novo
        if not supported:  # teclado não identificado: só o modo legado de cor única, sem leitura nem conferência
            can_save = rec.edited and not busy
        elif state in (PENDING, SAVE_FAILED):
            can_save = not busy and snap is not None
        elif state == UNSUPPORTED:
            can_save = rec.edited and snap is not None and not busy
        else:
            can_save = False
        return SyncInfo(state, TITLES[state], detail, TONES[state], can_save, can_read, busy)

    def palette_note(self, device) -> str:
        """Aviso quando o teclado não tem cores gravadas para o efeito escolhido (não inventamos cores)."""
        settings = self._settings(device)
        kind, effect = selection(device, settings)
        if kind != "native" or effect not in ucal.USER_COLOR_EFFECTS or len(settings.palette) != ucal.PALETTE_SLOTS:
            return ""
        if any(RGB.from_hex(c) != RGB(0, 0, 0) for c in settings.palette):
            return ""
        return ("O teclado não tem cores gravadas para este efeito. Escolha as cores, ou use as cores padrão, "
                "e grave na memória.")

    # ------------------------------------------------------------------ ciclo de vida
    def on_scan(self, devices) -> None:
        """A busca de dispositivos terminou: cada Ucal achado é identificado e lido (só leitura)."""
        seen = set()
        for device in devices:
            if getattr(device, "kind", "") != "ucal":
                continue
            seen.add(device.id)
            rec = self.record(device)
            rec.busy_device = None
            rec.token += 1  # respostas pendentes do objeto antigo não valem mais
            if rec.phase in (SAVING, VERIFYING):
                rec.phase = CONNECTED
            self.read(device, "busca de dispositivos")
        for dev_id, rec in self._records.items():
            if dev_id not in seen and rec.phase != DISCONNECTED:
                rec.phase, rec.token = DISCONNECTED, rec.token + 1
                rec.busy_device = None

    def attach(self, device) -> None:
        """A página do teclado abriu: confere se as configurações mudaram por fora (perfil, Todos...) e, se faz
        alguns segundos que o teclado não é lido, lê de novo (o que está nele pode ter mudado com Fn + teclas)."""
        rec = self.record(device)
        self._external_change(device, rec)
        self.refresh(device, "página aberta")

    def _external_change(self, device, rec: SyncRecord) -> None:
        """Perfil, "Todos" e afins mexem nas configurações sem passar pela página: isso também é rascunho."""
        settings = self._settings(device)
        fp = fingerprint(settings)
        if rec.fingerprint is not None and fp != rec.fingerprint:
            rec.edited = True
            kind, effect = selection(device, settings)
            rec.loaded_for = effect if kind == "native" else None
        rec.fingerprint = fp

    def read(self, device, reason: str = "", discard: bool = False, quiet: bool = False) -> None:
        """Lê a memória do teclado (só leitura). ``discard`` abandona o rascunho e passa a valer o que o teclado tem.

        ``quiet``: releitura de rotina de um teclado que já está lido. O estado só muda se o teclado mudou ou se a
        leitura falhar; sem isso, "Lendo memória" piscaria a cada vez que a pessoa volta à janela."""
        rec = self.record(device)
        if rec.phase in (SAVING, VERIFYING):
            return
        if quiet and rec.busy_device is device:
            return  # já há uma leitura a caminho
        if rec.phase == READING and rec.busy_device is device and not discard:
            return
        if discard:
            rec.edited = False
            rec.drafts.clear()
        else:
            self._external_change(device, rec)
        quiet = quiet and rec.phase == _READY and rec.snapshot is not None
        rec.token += 1
        token = rec.token
        rec.checked_at = self.clock()
        rec.busy_device = device
        log.log(logging.DEBUG if quiet else logging.INFO, "Ucal Pro: lendo a memória do teclado (%s)",
                reason or "pedido")
        if not quiet:
            rec.phase, rec.error = READING, ""
            self._changed(device)
        identified = bool(getattr(device, "macro_supported", False))

        def done(state, exc) -> None:
            if not self._alive(device, rec, token):
                return
            rec.busy_device = None
            if exc is not None:
                self._read_failed(device, rec, exc)
                return
            rec.snapshot, rec.read_at = state, time.time()
            settings = self._settings(device)
            live = getattr(getattr(self.win.manager, "config", None), "ucal_live", False)
            if rec.edited or live:  # rascunho desta sessão ou modo ao vivo: o teclado não sobrescreve
                rec.phase, rec.error = _READY, ""
                self._changed(device)
            else:
                changed = self._adopt(device, rec, settings, state)
                self._changed(device, values=changed or not quiet)
            if not identified and getattr(device, "macro_supported", False) and self._rebuild is not None:
                self._rebuild(device.id)  # só agora o teclado foi identificado: macros e calibração dependem disso

        self.win.worker.submit(lambda: read_job(device), done)

    def _read_failed(self, device, rec: SyncRecord, exc: BaseException) -> None:
        """A leitura falhou. Desconectado só com evidência (o Windows não lista o teclado); modelo diferente é
        "não suportado"; qualquer outra falha é só falha de leitura."""
        if isinstance(exc, ucal.UcalAusente):
            rec.phase, rec.error = DISCONNECTED, str(exc)
            log.info("Ucal Pro: %s", exc)
        elif isinstance(exc, PermissionError):
            rec.phase, rec.error = UNSUPPORTED, str(exc)
            log.info("Ucal Pro: %s", exc)
        else:
            rec.phase, rec.error = READ_FAILED, str(exc) or exc.__class__.__name__
            log.warning("Ucal Pro: falha ao ler a memória: %s", rec.error)
        self._changed(device)

    # ------------------------------------------------------------------ releitura de rotina e reconexão
    def refresh(self, device, reason: str) -> None:
        """Relê o teclado sem alarde (só leitura): ao abrir a página, ao voltar à janela, quando o USB mudou.

        No máximo uma a cada ``REFRESH_MIN_INTERVAL`` s e nunca durante uma gravação. Rascunho não é sobrescrito: a
        leitura só atualiza o que se sabe do teclado (o "No teclado agora" da página)."""
        rec = self.record(device)
        if rec.phase in (SAVING, VERIFYING, READING) or rec.busy_device is device:
            return
        if getattr(device, "live", False) and rec.snapshot is not None:
            return  # ao vivo, cada leitura interromperia as cores
        if not getattr(device, "macro_supported", False) and getattr(device, "signature", None) is not None:
            return  # o controlador respondeu e não é o K673WB-RGB-PRO: reler não muda isso
        if self.clock() - rec.checked_at < REFRESH_MIN_INTERVAL:
            return
        self.read(device, reason, quiet=True)

    def on_activate(self) -> None:
        """A janela voltou ao primeiro plano. Com a página do Ucal aberta, relê o teclado: a pessoa pode ter mexido
        nele com Fn + teclas. Se o USB mudou enquanto a janela estava escondida, confere isso primeiro."""
        if self._missed:
            self._missed = False
            self.recheck()
            return
        win = self.win
        device = getattr(getattr(win, "device_page", None), "device", None)
        if device is None or getattr(device, "kind", "") != "ucal" or getattr(win, "current", "") != f"dev:{device.id}":
            return
        if any(d is device for d in win.devices):
            self.refresh(device, "janela ativada")

    def _window_hidden(self) -> bool:
        win = self.win
        visible, minimized = getattr(win, "isVisible", None), getattr(win, "isMinimized", None)
        return bool((visible is not None and not visible()) or (minimized is not None and minimized()))

    def recheck(self) -> None:
        """A lista de dispositivos USB mudou (WM_DEVICECHANGE): vê se o Ucal saiu, voltou ou acabou de ser ligado.

        Só enumera os dispositivos HID no worker; "Desconectado" exige que o Windows deixe de listar o teclado."""
        win = self.win
        if self._rechecking or getattr(win, "_suspended", False):
            return
        if self._window_hidden():
            self._missed = True  # ninguém está olhando: confere quando a janela voltar
            return
        self._rechecking = True

        def done(path, exc) -> None:
            self._rechecking = False
            if exc is not None:
                log.debug("Ucal Pro: não foi possível conferir a lista de dispositivos USB: %s", exc)
                return  # sem evidência, nada muda
            keyboards = [d for d in win.devices if getattr(d, "kind", "") == "ucal"]
            if path is None:
                for device in keyboards:
                    self._gone(device)
            elif keyboards:
                for device in keyboards:
                    self._back(device)
            else:
                self._appeared()

        win.worker.submit(ucal.locate, done)

    def _gone(self, device) -> None:
        """O Windows não lista mais o teclado."""
        rec = self.record(device)
        if rec.phase in (SAVING, VERIFYING, DISCONNECTED):
            return  # gravando: o resultado da própria gravação é que vale
        rec.token += 1  # uma leitura em andamento já não vale
        rec.phase, rec.error, rec.busy_device = DISCONNECTED, "", None
        log.info("Ucal Pro: o teclado saiu da lista de dispositivos USB")
        self._changed(device)

    def _back(self, device) -> None:
        """O teclado está na lista: relê o que ainda não está lido (voltou, ou o USB mudou à toa)."""
        rec = self.record(device)
        if rec.phase in (SAVING, VERIFYING, READING):
            return
        if not getattr(device, "macro_supported", False) and getattr(device, "signature", None) is not None:
            return
        if rec.phase == _READY:
            self.refresh(device, "lista de dispositivos USB mudou")
        else:
            self.read(device, "teclado conectado")

    def _appeared(self) -> None:
        """O teclado está na lista e o Syntra não tinha nenhum Ucal: ele foi ligado com o app aberto."""
        win = self.win
        add = getattr(getattr(win, "manager", None), "add_ucal", None)
        if add is None or getattr(win, "scanning", False):
            return  # uma busca em andamento também procura o teclado

        def done(device, exc) -> None:
            if exc is not None:
                log.warning("Ucal Pro: falha ao procurar o teclado recém-ligado: %s", exc)
                return
            if device is None:
                return
            log.info("Ucal Pro: teclado ligado com o app aberto")
            win.device_list_changed(win.manager.devices)

        win.worker.submit(add, done)

    def _alive(self, device, rec: SyncRecord, token: int) -> bool:
        return rec.token == token and any(d is device for d in self.win.devices)

    # ------------------------------------------------------------------ adoção do que o teclado tem
    def _adopt(self, device, rec: SyncRecord, settings, state: ucal.UcalState) -> bool:
        """Passa o estado lido para as configurações; o que não dá para representar não é inventado.

        Devolve se as configurações mudaram (a página só precisa redesenhar o editor nesse caso)."""
        offered = {e.id for e in device.hardware_effects()}
        before = fingerprint(settings)
        if state.is_native and f"native_{state.effect}" in offered:
            settings.mode = f"hw:native_{state.effect}"
            rec.drafts.clear()
            self._load_effect(rec, settings, state.effect, use_drafts=False)
            rec.loaded_for = state.effect
        elif state.is_custom:
            settings.mode = "sw:custom"
            settings.custom = [c.to_hex() for c in device.colors_from_slots(state.per_key)]
            settings.brightness = 1.0  # a imagem por tecla guarda as cores finais: não há brilho a aplicar por cima
            rec.drafts.clear()
            rec.loaded_for = None
        else:
            rec.phase = UNSUPPORTED
            rec.error = (f"O teclado está no modo {state.effect}, que o Syntra Studio ainda não reconhece. "
                         "As configurações da tela não foram alteradas.")
            rec.fingerprint = fingerprint(settings)
            return False
        rec.phase, rec.error, rec.edited = _READY, "", False
        rec.fingerprint = fingerprint(settings)
        changed = rec.fingerprint != before
        if changed:
            self.win.mark_profile_dirty()  # o perfil escolhido não descreve mais este teclado
            self.win._save_timer.start()
        return changed

    def _load_effect(self, rec: SyncRecord, settings, effect: int, use_drafts: bool) -> None:
        """Traz para as configurações os valores de um efeito: o rascunho dele ou, sem rascunho, os do teclado."""
        _name, offset, has_color = ucal.NATIVE_EFFECTS[effect]
        draft = rec.drafts.get(effect) if use_drafts else None
        snap = rec.snapshot
        if draft is not None:
            settings.brightness, settings.speed, settings.color_slot = draft.brightness, draft.speed, draft.color_slot
            settings.palette = list(draft.palette)
        elif snap is not None and effect in snap.effects:
            stored = snap.effects[effect]
            settings.brightness = stored.brightness / ucal.LEVEL_MAX
            if effect not in (0, 1):
                settings.speed = max(0.1, float(stored.speed))
            if has_color:
                settings.color_slot = min(stored.color, ucal.MULTICOLOR_SLOT)
            if effect in ucal.USER_COLOR_EFFECTS and effect in snap.palettes:
                settings.palette = [c.to_hex() for c in snap.palettes[effect]]
        if effect in ucal.USER_COLOR_EFFECTS and len(settings.palette) == ucal.PALETTE_SLOTS:
            slot = int(settings.color_slot)
            active = settings.palette[slot] if 0 <= slot < len(settings.palette) else settings.palette[0]
            settings.colors = [active, *settings.colors[1:2]]

    # ------------------------------------------------------------------ edição
    def edited(self, device) -> None:
        """A pessoa mexeu no rascunho. Trocar de efeito guarda o que estava editado e traz os valores do novo."""
        rec = self.record(device)
        if rec.phase in (SAVING, VERIFYING):
            return
        settings = self._settings(device)
        rec.edited = True
        values = self._follow_selection(device, rec, settings)
        if rec.phase in (SAVE_FAILED, UNSUPPORTED) and rec.snapshot is not None and getattr(
                device, "macro_supported", False):
            rec.phase, rec.error = _READY, ""
        rec.fingerprint = fingerprint(settings)
        self._changed(device, values=values)

    def _follow_selection(self, device, rec: SyncRecord, settings) -> bool:
        kind, effect = selection(device, settings)
        if kind == "native":
            if rec.loaded_for == effect:
                return False
            if rec.loaded_for is not None:
                self._stash(rec, settings, rec.loaded_for)
            self._load_effect(rec, settings, effect, use_drafts=True)
            rec.loaded_for = effect
            return True
        if rec.loaded_for is not None:
            self._stash(rec, settings, rec.loaded_for)
            rec.loaded_for = None
        return False

    def _stash(self, rec: SyncRecord, settings, effect: int) -> None:
        """Guarda os valores do efeito que está saindo, se forem diferentes dos que o teclado tem."""
        draft = EffectDraft(float(settings.brightness), float(settings.speed), int(settings.color_slot),
                            tuple(settings.palette))
        snap = rec.snapshot
        if snap is not None and effect in ucal.NATIVE_EFFECTS:
            mine = ucal.draft_signature(effect, draft.brightness, draft.speed, draft.color_slot,
                                        self._palette_of(effect, draft.palette, snap))
            if mine == snap.signature(effect):
                rec.drafts.pop(effect, None)
                return
        rec.drafts[effect] = draft

    # ------------------------------------------------------------------ gravação (só pelo botão)
    def save(self, device) -> None:
        """Grava o rascunho na memória do teclado, lê de volta e só então mostra sucesso."""
        rec = self.record(device)
        info = self.info(device)
        if not info.can_save or rec.phase in (SAVING, VERIFYING, READING):
            return
        settings = self._settings(device)
        job, success = self._job(device, settings)
        rec.token += 1
        token = rec.token
        rec.phase, rec.error, rec.busy_device = SAVING, "", device
        log.info("Ucal Pro: gravando na memória do teclado (%s)", settings.mode)
        self._changed(device)

        def done(_result, exc) -> None:
            if not self._alive(device, rec, token):
                return
            if exc is not None:
                rec.error = str(exc) or exc.__class__.__name__
                log.warning("Ucal Pro: falha ao gravar: %s", rec.error)
                self._failed(device, rec, token)
                return
            if not getattr(device, "macro_supported", False):  # modo legado: o teclado não deixa conferir
                rec.phase, rec.edited, rec.busy_device = UNSUPPORTED, False, None
                rec.error = getattr(device, "macro_status", "")
                self.win.toast(f"{success} A leitura não está disponível neste teclado, então não foi conferida.")
                self._changed(device)
                return
            self._verify(device, rec, token, success)

        self.win.worker.submit(job, done)

    def _failed(self, device, rec: SyncRecord, token: int) -> None:
        """A gravação falhou: avisa e relê o teclado (sem adotar) para o estado mostrado ser o verdadeiro."""
        rec.phase, rec.busy_device = SAVE_FAILED, None
        self.win.toast(f"Falha ao gravar no Ucal Pro: {rec.error}", "error")
        self._changed(device)

        def refreshed(state, exc) -> None:
            if exc is None and self._alive(device, rec, token):
                rec.snapshot, rec.read_at = state, time.time()
                self._changed(device)

        if getattr(device, "macro_supported", False):
            self.win.worker.submit(device.read_state, refreshed)

    def _verify(self, device, rec: SyncRecord, token: int, success: str) -> None:
        rec.phase = VERIFYING
        self._changed(device)

        def done(state, exc) -> None:
            if not self._alive(device, rec, token):
                return
            rec.busy_device = None
            if exc is not None:
                rec.phase = SAVE_FAILED
                rec.error = f"A gravação foi enviada, mas o teclado não pôde ser lido de volta ({exc})."
                self.win.toast("Gravado, mas não foi possível conferir a leitura do teclado.", "error")
                self._changed(device)
                return
            rec.snapshot, rec.read_at = state, time.time()
            rec.phase, rec.error = _READY, ""
            if self.differs(device):
                rec.phase = SAVE_FAILED
                rec.error = "O teclado devolveu valores diferentes dos gravados."
                self.win.toast("O teclado não confirmou a gravação.", "error")
            else:
                rec.edited = False
                rec.drafts.clear()
                self.win.toast(success)
            rec.fingerprint = fingerprint(self._settings(device))
            self._changed(device)

        self.win.worker.submit(device.read_state, done)

    def _job(self, device, settings) -> tuple[Callable[[], object], str]:
        info = mode_info(device, settings.mode)
        if info["hw"] and info["effect"] == "global":
            color = RGB.from_hex((list(settings.colors) or ["#ffffff"])[0])
            return (lambda: device.store_global(color)), "Cor única gravada na memória do Ucal Pro."
        if info["hw"]:
            effect_id = int(str(info["effect"]).removeprefix("native_"))
            color = RGB.from_hex((list(settings.colors) or ["#ffffff"])[0]) if info["colors"] else None
            palette = ([RGB.from_hex(c) for c in settings.palette]
                       if len(settings.palette) == getattr(device, "palette_slots", 0) and info["colors"] else None)
            slot = int(settings.color_slot) if palette is not None else None
            brightness, speed = float(settings.brightness), float(settings.speed)
            return ((lambda: device.store_native_effect(effect_id, color, brightness=brightness, speed=speed,
                                                        palette=palette, color_slot=slot)),
                    f"Modo RGB nativo {info['name']} gravado e conferido na memória do Ucal Pro.")
        frame = preview_frame(settings, device, 0.0, EffectState(), self.win.manager.canvas)
        if info["effect"] == "custom":
            return (lambda: device.store_custom_frame(frame)), "Personalização por tecla gravada e conferida."
        return (lambda: device.store_frame(frame)), "Imagem estática do efeito gravada e conferida."

    # ------------------------------------------------------------------ aviso à tela
    def _changed(self, device, values: bool = False) -> None:
        if self._notify is not None:
            try:
                self._notify(device.id, values)
            except Exception:  # a tela nunca derruba o fluxo de hardware
                log.exception("Ucal Pro: falha ao atualizar a tela de sincronização")

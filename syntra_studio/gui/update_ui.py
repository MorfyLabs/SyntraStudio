"""Verificação e instalação de atualizações na interface."""

from __future__ import annotations

import logging
import threading
import webbrowser

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .. import updater
from .dialogs import Dialog
from .home_page import Bar
from .widgets import label

log = logging.getLogger(__name__)


class _DownloadDialog(Dialog):
    """Progresso no visual do app, dentro da janela (sem botão e o Esc não fecha: o download é curto)."""

    card_width = 380
    dismissable = False

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.title = label("Baixando atualização", "h2")
        self.note = label("0%", "muted", wrap=True)
        self.bar = Bar()
        for w in (self.title, self.note, self.bar):
            lay.addWidget(w)
        theme = getattr(parent, "theme_widget", None)
        if theme:
            theme(self.bar)

    def set_percent(self, pct: int) -> None:
        self.bar.set_share(pct / 100)
        self.note.setText(f"{pct}%")

    def installing(self) -> None:
        self.title.setText("Instalando")
        self.note.setText("O Syntra Studio vai reabrir sozinho.")
        self.bar.set_share(1.0)


class UpdateController(QObject):
    _found = Signal(object, bool)      # Release | None, silencioso
    _failed = Signal(str, bool)        # mensagem, silencioso
    _progress = Signal(int, int)
    _downloaded = Signal(object)       # Path
    _download_failed = Signal(str)
    failure = Signal(str, str)         # título, detalhe (a janela mostra como aviso)
    available = Signal(object, bool)   # Release | None, pedido pelo usuário (não silencioso)

    def __init__(self, parent: QWidget, config, save_config, quit_app) -> None:
        super().__init__(parent)
        self.parent_widget = parent
        self.config = config
        self.save_config = save_config
        self.quit_app = quit_app
        self._busy = False
        self.release = None  # atualização encontrada (aparece no sino)
        self._dialog: _DownloadDialog | None = None
        self._found.connect(self._on_found)
        self._failed.connect(self._on_failed)
        self._progress.connect(self._on_progress)
        self._downloaded.connect(self._on_downloaded)
        self._download_failed.connect(self._on_download_failed)

    # -- verificação -------------------------------------------------------
    def check(self, silent: bool) -> None:
        """silent=True: checagem automática, só incomoda se houver novidade."""
        if self._busy:
            return
        self._busy = True

        def work() -> None:
            try:
                rel = updater.check_for_update()
                log.info("verificação de atualização: %s", f"nova versão {rel.version}" if rel else "nenhuma")
                self._found.emit(rel, silent)
            except Exception as exc:
                log.info("falha ao verificar atualizações: %s", exc)
                self._failed.emit(str(exc), silent)

        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _on_failed(self, msg: str, silent: bool) -> None:
        self._busy = False
        if not silent:
            self.failure.emit("Não foi possível verificar atualizações", msg)

    def _on_found(self, release, silent: bool) -> None:
        """A janela mostra o resultado no sino; aqui só guardamos e avisamos."""
        self._busy = False
        if release is not None and silent and self.config.skipped_version == release.version:
            release = None
        self.release = release
        self.available.emit(release, not silent)

    def can_install(self, release) -> bool:
        return bool(updater.can_self_update() and release.asset_url)

    def install(self, release) -> None:
        if self.can_install(release):
            self._start_download(release)
        else:
            webbrowser.open(release.page_url)

    def skip(self, release) -> None:
        self.config.skipped_version = release.version
        self.save_config()
        self.release = None
        self.available.emit(None, False)

    # -- download e instalação ----------------------------------------------
    def _start_download(self, release) -> None:
        self._busy = True
        dlg = _DownloadDialog(self.parent_widget)
        dlg.show()
        self._dialog = dlg

        def work() -> None:
            try:
                path = updater.download(release, lambda d, t: self._progress.emit(d, t))
                self._downloaded.emit(path)
            except Exception as exc:
                log.warning("falha no download: %s", exc)
                self._download_failed.emit(str(exc))

        threading.Thread(target=work, name="update-download", daemon=True).start()

    def _on_progress(self, done: int, total: int) -> None:
        if self._dialog and total:
            self._dialog.set_percent(min(100, done * 100 // total))

    def _on_download_failed(self, msg: str) -> None:
        self._busy = False
        if self._dialog:
            self._dialog.close()
        self.failure.emit("Falha ao baixar a atualização", msg)

    def _on_downloaded(self, path) -> None:
        if self._dialog:
            self._dialog.installing()
        try:
            updater.launch_installer(path)
        except Exception as exc:
            self._busy = False
            if self._dialog:
                self._dialog.close()
            self.failure.emit("Não foi possível iniciar o instalador", str(exc))
            return
        self.quit_app()

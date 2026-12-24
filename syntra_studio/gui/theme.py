"""Temas do Syntra Studio ("mesa de luz"): superfícies calmas, foco nas faixas de luz.

Escuro: grafite azulado, sem preto puro. Claro: cinza-papel frio com
superfícies brancas. Um único destaque (lilás/roxo) para seleção e ações.
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen, QPolygonF

DISPLAY_FONT = "Segoe UI"
TEXT_FONT = "Segoe UI"


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str        # fundo da janela e da lateral
    surface: str   # seções
    raised: str    # controles, linhas selecionadas
    line: str
    text: str
    muted: str
    faint: str
    accent: str
    on_accent: str
    ok: str
    warn: str
    error: str
    amber: str = "#ffb020"
    flat: bool = False  # Dark e Light: superfícies lisas, sem vidro nem brilho
    fill: str = "#43209F"   # preenchimento das seleções (texto branco por cima)
    fill2: str = "#7E28D2"

    @property
    def dark(self) -> bool:
        return self.name != "light"

    def tint(self, alpha: float, color: str | None = None) -> str:
        c = QColor(color or self.accent)
        return f"rgba({c.red()},{c.green()},{c.blue()},{round(alpha * 255)})"


SYNTRA = Palette("syntra", bg="#0A0B1E", surface="#121431", raised="#191C42", line="#2B2F63", text="#E9EBFF",
                 muted="#9AA0CC", faint="#8389B8", accent="#35D6FF", on_accent="#04121A",
                 ok="#4DFFA6", warn="#FFB020", error="#FF5D5D", amber="#B14DFF")
DARK = Palette("black", bg="#0C0E17", surface="#131624", raised="#1B1F31", line="#272D47", text="#ECEEF8",
               muted="#9AA1BD", faint="#8088A6", accent="#22D3EE", on_accent="#04121A",
               ok="#3FCF8E", warn="#E5A019", error="#EF5F5F", amber="#9577F7", flat=True,
               fill="#0E7C99", fill2="#6346C9")
LIGHT = Palette("light", bg="#F3F6FC", surface="#FFFFFF", raised="#EDF2FA", line="#DBE2F1", text="#161A2E",
                muted="#555D7A", faint="#666E8A", accent="#08809F", on_accent="#FFFFFF",
                ok="#16845A", warn="#B26D00", error="#C62828", amber="#7447D6", flat=True,
                fill="#097B99", fill2="#6D43CF")


def resolve(choice: str) -> Palette:
    return {"black": DARK, "light": LIGHT}.get(choice, SYNTRA)


def system_reduce_motion() -> bool:
    """True quando o Windows está com "Efeitos de animação" desligado."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return not enabled.value
    except Exception:
        pass
    return False


def display_font(px: int, weight: QFont.Weight = QFont.DemiBold) -> QFont:
    f = QFont(DISPLAY_FONT)
    f.setFamilies([DISPLAY_FONT, "Segoe UI"])
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def qpalette(p: Palette) -> QPalette:
    pal = QPalette()
    for role, value in (
        (QPalette.Window, p.bg), (QPalette.WindowText, p.text), (QPalette.Base, p.raised),
        (QPalette.AlternateBase, p.surface), (QPalette.Text, p.text), (QPalette.Button, p.raised),
        (QPalette.ButtonText, p.text), (QPalette.Highlight, p.accent), (QPalette.HighlightedText, p.on_accent),
        (QPalette.ToolTipBase, p.raised), (QPalette.ToolTipText, p.text), (QPalette.PlaceholderText, p.faint),
        (QPalette.Link, p.accent),
    ):
        pal.setColor(role, QColor(value))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor(p.faint))
    return pal


def _chevron(p: Palette) -> str:
    """Seta das listas: o stylesheet só aceita arquivo, então ela é desenhada uma vez na pasta temporária."""
    folder = Path(tempfile.gettempdir()) / "syntra-studio-ui"
    path = folder / f"chevron-{p.name}.png"
    try:
        if not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            img = QImage(32, 32, QImage.Format_ARGB32)
            img.fill(0)
            g = QPainter(img)
            g.setRenderHint(QPainter.Antialiasing)
            g.setPen(QPen(QColor(p.text), 3.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.drawPolyline(QPolygonF([QPointF(7, 12), QPointF(16, 21), QPointF(25, 12)]))
            g.end()
            img.save(str(path))
    except OSError:
        return ""
    return path.as_posix()


def stylesheet(p: Palette) -> str:
    t = p.tint
    glass_bg = "rgba(30,34,92,112)" if p.dark else "rgba(255,255,255,185)"
    field_bg = "rgba(18,21,60,175)" if p.dark else "rgba(255,255,255,220)"
    edge = "rgba(124,134,232,78)" if p.dark else "rgba(112,112,192,92)"
    hover = "rgba(120,92,230,72)" if p.dark else "rgba(120,92,230,40)"
    slider = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3D7BFF, stop:1 #B14DFF)"
    knob = "#A24BFF"
    if p.flat:
        glass_bg, field_bg, edge, hover = p.surface, p.raised, p.line, p.raised
        slider = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p.accent}, stop:.55 {p.accent}, stop:1 {p.amber})"
        knob = p.accent
    chevron = _chevron(p)
    arrow = f"image: url({chevron});" if chevron else ""
    return f"""
* {{ font-family: '{TEXT_FONT}'; font-size: 14px; color: {p.text}; }}
QMainWindow, QDialog, QMessageBox, QInputDialog {{ background: {p.bg}; }}
QWidget#clear, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollArea {{ border: none; }}
QWidget#titleBar, QFrame#sidebar, QFrame#strip {{ background: transparent; border: none; }}
QFrame#sidebar QPushButton#nav, QFrame#sidebar QPushButton#navHero, QFrame#sidebar QPushButton#nav:hover,
QFrame#sidebar QPushButton#navHero:hover, QFrame#sidebar QPushButton#nav:checked, QFrame#sidebar QPushButton#navHero:checked,
QFrame#sidebar QPushButton#nav:focus, QFrame#sidebar QPushButton#navHero:focus {{
    background: transparent; border: none; padding: 0; }}
QFrame#sidebar QPushButton#nav {{ min-height: 62px; max-height: 62px; }}
QFrame#sidebar QPushButton#navHero {{ min-height: 72px; max-height: 72px; }}
QLabel#diamond {{ color: {p.amber}; font-size: 11px; }}
QFrame#section {{ background: {glass_bg}; border: 1px solid {edge}; border-radius: 18px; }}
QFrame#row {{ background: transparent; border: none; border-top: 1px solid {edge}; }}
QFrame#row[first="true"] {{ border-top: none; }}
QFrame#zoneEditor {{ background: {glass_bg}; border: 1px solid {edge}; border-radius: 14px; }}
QFrame#popup {{ background: {p.surface}; border: 1px solid {p.line}; border-radius: 14px; }}
QFrame#line {{ background: {edge}; min-height: 1px; max-height: 1px; border: none; }}

QLabel {{ background: transparent; }}
QLabel#brand {{ font-family: '{DISPLAY_FONT}', 'Segoe UI'; font-size: 16px; font-weight: 600; letter-spacing: 7px; }}
QLabel#h1 {{ font-family: '{DISPLAY_FONT}'; font-size: 28px; font-weight: 700; }}
QLabel#h2 {{ font-family: '{DISPLAY_FONT}'; font-size: 17px; font-weight: 700; }}
QLabel#devTitle {{ font-family: '{DISPLAY_FONT}'; font-size: 20px; font-weight: 700; }}
QLabel#rowTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#keycap {{ background: {field_bg}; border: 1px solid {edge}; border-radius: 10px; padding: 8px 22px;
    min-width: 92px; font-size: 13px; font-weight: 600; qproperty-alignment: AlignCenter; }}
QLabel#lead {{ color: {p.muted}; font-size: 15px; }}
QLabel#field {{ color: {p.muted}; font-size: 13px; }}
QLabel#muted {{ color: {p.muted}; font-size: 13px; }}
QLabel#small {{ color: {p.muted}; font-size: 12px; }}
QLabel#tempValue {{ color: {p.accent}; font-size: 26px; font-weight: 600; font-family: '{DISPLAY_FONT}', 'Segoe UI'; }}
QLabel#value {{ color: {p.accent}; font-size: 13px; font-family: Consolas; }}
QLabel#channel {{ color: {p.accent}; font-size: 14px; font-weight: 600; font-family: Consolas; }}
QLabel#warn {{ color: {p.warn}; font-size: 12px; }}
QLabel#error {{ color: {p.error}; font-size: 12px; }}
QLabel#toast {{ background: {p.raised}; color: {p.text}; border: 1px solid {p.line}; border-radius: 12px; padding: 12px 18px 12px 44px; font-size: 13px; font-weight: 600; }}

QPushButton {{ background: transparent; border: 1px solid transparent; color: {p.text}; border-radius: 12px; padding: 8px 18px; font-size: 13px; font-weight: 600; }}
QPushButton:hover {{ border: 1px solid transparent; background: transparent; }}
QPushButton:pressed {{ background: transparent; }}
QPushButton:focus {{ border: 2px solid transparent; padding: 7px 17px; }}
QPushButton:disabled {{ color: {p.faint}; border: 1px solid transparent; background: transparent; }}
QPushButton#primary {{ background: transparent; color: #FFFFFF; border: 1px solid transparent; font-weight: 700; padding: 10px 22px; }}
QPushButton#primary:hover {{ background: transparent; }}
QPushButton#primary:pressed {{ background: transparent; }}
QPushButton#primary:disabled {{ background: transparent; color: {p.faint}; }}
QPushButton#primary:focus {{ border: 2px solid transparent; padding: 9px 21px; }}
QPushButton#quiet {{ background: transparent; border: 1px solid transparent; color: {p.text}; font-weight: 600; }}
QPushButton#quiet:hover {{ color: {p.text}; border: 1px solid transparent; background: transparent; }}
QPushButton#quiet:focus {{ border: 2px solid transparent; padding: 7px 17px; }}
QPushButton#icon {{ background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 0; }}
QPushButton#icon:hover {{ background: {hover}; border: 1px solid {edge}; }}
QPushButton#icon:focus {{ border: 2px solid {p.accent}; }}
QPushButton#titleBtn, QPushButton#closeBtn {{ background: transparent; border: none; border-radius: 12px; padding: 0;
    min-width: 48px; max-width: 48px; min-height: 48px; max-height: 48px; }}
QPushButton#titleBtn:hover {{ background: {hover}; }}
QPushButton#closeBtn:hover {{ background: #C42B1C; }}
QPushButton#profileBtn {{ background: transparent; border: none; padding: 0; min-width: 244px; max-width: 244px;
    min-height: 44px; max-height: 44px; }}
QPushButton#chip {{ background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 6px 13px; font-size: 13px; font-weight: 600; }}
QPushButton#chip:hover {{ border: 1px solid transparent; }}
QPushButton#chip:checked {{ background: transparent; border: 1px solid transparent; color: #FFFFFF; }}
QPushButton#chip:focus {{ border: 2px solid transparent; padding: 5px 12px; }}
QPushButton#square {{ background: {glass_bg}; border: 1px solid {edge}; border-radius: 12px; padding: 0; font-size: 18px; color: {p.text}; }}
QPushButton#square:hover {{ border: 1px solid {p.amber}; background: {hover}; }}
QPushButton#square:disabled {{ color: {p.faint}; }}
QLabel#navGroup {{ color: {p.faint}; font-size: 11px; font-weight: 700; letter-spacing: 2px; }}
QFrame#conflict {{ background: {p.tint(.14, p.warn)}; border: 1px solid {p.tint(.5, p.warn)}; border-radius: 14px; }}

QFrame#vibeCard {{ background: {field_bg}; border: 1px solid {edge}; border-radius: 16px; }}
QFrame#vibeCard[on="true"] {{ border: 1px solid {p.accent}; }}
QComboBox, QLineEdit, QSpinBox {{ background: {field_bg}; border: 1px solid {edge}; border-radius: 12px; padding: 7px 12px; font-size: 13px; }}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border: 1px solid {p.tint(.6, p.amber)}; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border: 2px solid {p.accent}; padding: 6px 11px; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {{ color: {p.faint}; }}
QComboBox::drop-down {{ border: none; width: 34px; }}
QComboBox::down-arrow {{ {arrow} width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.line}; border-radius: 8px; padding: 4px; outline: 0;
    selection-background-color: {t(.16)}; selection-color: {p.text}; }}
QLineEdit#title {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 2px 6px;
    font-family: '{DISPLAY_FONT}', 'Segoe UI'; font-size: 20px; font-weight: 700; }}
QLineEdit#title:hover {{ border: 1px solid {p.line}; }}
QLineEdit#title:focus {{ border: 2px solid {p.accent}; padding: 1px 5px; }}
QLineEdit#inline {{ background: transparent; border: 1px solid transparent; padding: 4px 6px; font-size: 14px; }}
QLineEdit#inline:hover {{ border: 1px solid {p.line}; }}
QLineEdit#inline:focus {{ border: 2px solid {p.accent}; padding: 3px 5px; background: {p.raised}; }}

QSlider {{ min-height: 24px; }}
QSlider::groove:horizontal {{ height: 6px; background: {edge}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {slider}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: #FFFFFF; border: 3px solid {knob}; width: 12px; height: 12px; margin: -7px 0; border-radius: 9px; }}
QSlider::handle:horizontal:focus {{ background: {p.accent}; }}
QSlider::sub-page:horizontal:disabled {{ background: {p.faint}; }}
QSlider::handle:horizontal:disabled {{ border: 3px solid {p.faint}; }}

QSlider#eqBand:vertical {{ min-height: 320px; min-width: 24px; }}
QSlider#eqBand::groove:vertical {{ width: 8px; background: {edge}; border-radius: 4px; }}
QSlider#eqBand::add-page:vertical, QSlider#eqBand::sub-page:vertical {{ background: transparent; }}
QSlider#eqBand::handle:vertical {{ background: #FFFFFF; border: 3px solid {knob}; height: 12px; width: 12px; margin: 0 -5px; border-radius: 9px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {edge}; border-radius: 3px; min-height: 32px; }}
QScrollBar:horizontal {{ height: 0; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; width: 0; height: 0; }}
QToolTip {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.line}; border-radius: 8px; padding: 5px 8px; font-size: 12px; }}
QMenu {{ background: {p.surface}; border: 1px solid {p.line}; border-radius: 12px; padding: 5px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; font-size: 13px; }}
QMenu::item:selected {{ background: {t(.14)}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: {p.line}; margin: 4px 6px; }}
{_round5_rules(p)}
{_sync_rules(p)}
"""


def _sync_rules(p: Palette) -> str:
    """Pílula com o estado de sincronização do teclado (Ucal): mesmo desenho da pílula do ROUND5, uma cor por tom."""
    t = p.tint
    rules = [f"QLabel#syncPill {{ background: {p.raised}; border: 1px solid {p.line}; border-radius: 11px; "
             f"padding: 3px 12px; color: {p.muted}; font-size: 12px; font-weight: 600; }}"]
    for tone, color in (("ok", p.ok), ("warn", p.warn), ("error", p.error), ("info", p.accent)):
        rules.append(f'QLabel#syncPill[tone="{tone}"] {{ background: {t(.16, color)}; border: 1px solid {t(.6, color)}; '
                     f"color: {color}; }}")
    return "\n".join(rules)


def _round5_rules(p: Palette) -> str:
    """Estilo da página ROUND5 (``Round5Page``, ``objectName="round5Page"``). Os seletores genéricos (abas, lista,
    caixa de marcação) ficam presos a ela para não mudar as demais telas."""
    t = p.tint
    screen_bg = "#05080D"
    return f"""
QFrame#r5Header {{ background: {p.surface}; border: 1px solid {t(.65, p.line)}; border-radius: 16px; }}
QLabel#r5Dot {{ background: {p.warn}; border-radius: 6px; }}
QLabel#r5Dot[state="ok"] {{ background: {p.ok}; }}
QLabel#r5Dot[state="error"] {{ background: {p.error}; }}
QLabel#r5Chip {{ background: {p.raised}; border: 1px solid {t(.65, p.line)}; border-radius: 10px; padding: 3px 10px;
    color: {p.muted}; font-size: 12px; }}
QLabel#r5Pill {{ background: {p.raised}; border: 1px solid {p.line}; border-radius: 11px; padding: 3px 12px;
    color: {p.muted}; font-size: 12px; font-weight: 600; }}
QLabel#r5Pill[state="live"] {{ background: {t(.16, p.ok)}; border: 1px solid {t(.6, p.ok)}; color: {p.ok}; }}
QLabel#r5Pill[state="paused"] {{ background: {t(.16, p.warn)}; border: 1px solid {t(.6, p.warn)}; color: {p.warn}; }}
QLabel#r5Screen {{ background: {screen_bg}; border: 1px solid {t(.45)}; border-radius: 14px; padding: 6px;
    color: {p.muted}; font-size: 14px; }}
QLabel#r5Field {{ color: {p.text}; font-size: 13px; font-weight: 600; }}
QLabel#r5Badge {{ background: {t(.2)}; border: 1px solid {t(.6)}; border-radius: 8px; padding: 1px 8px;
    color: {p.accent}; font-size: 10px; font-weight: 700; letter-spacing: 1px; }}
QLabel#r5Badge[kind="gif"], QLabel#r5Badge[kind="lcd"] {{ background: {t(.2, p.amber)}; border: 1px solid {t(.6, p.amber)};
    color: {p.amber}; }}
QLabel#r5Badge[kind="video"] {{ background: {t(.2, p.warn)}; border: 1px solid {t(.6, p.warn)}; color: {p.warn}; }}
QFrame#r5Tile {{ background: {p.raised}; border: 1px solid {t(.65, p.line)}; border-radius: 14px; }}
QFrame#r5Empty {{ background: {p.raised}; border: 1px dashed {t(.8, p.line)}; border-radius: 14px; }}
QWidget#round5Page QLabel#tempValue {{ font-size: 22px; }}

QWidget#round5Page QTabWidget::pane {{ border: none; background: transparent; }}
QWidget#round5Page QTabWidget::tab-bar {{ alignment: left; }}
QWidget#round5Page QTabBar {{ background: transparent; }}
QWidget#round5Page QTabBar::tab {{ background: {p.surface}; border: 1px solid {t(.65, p.line)}; border-radius: 10px;
    padding: 8px 20px; margin: 0 8px 12px 0; color: {p.muted}; font-size: 14px; }}
QWidget#round5Page QTabBar::tab:hover {{ border: 1px solid {t(.55)}; color: {p.text}; }}
QWidget#round5Page QTabBar::tab:selected {{ background: {t(.14)}; border: 1px solid {p.accent}; color: {p.text};
    font-weight: 600; }}

QWidget#round5Page QCheckBox {{ spacing: 10px; font-size: 13px; }}
QWidget#round5Page QCheckBox::indicator, QWidget#round5Page QListView::indicator {{ width: 16px; height: 16px;
    border-radius: 5px; border: 1px solid {p.faint}; background: {p.raised}; }}
QWidget#round5Page QCheckBox::indicator:hover {{ border: 1px solid {p.accent}; }}
QWidget#round5Page QCheckBox::indicator:checked, QWidget#round5Page QListView::indicator:checked {{
    background: {p.accent}; border: 1px solid {p.accent}; }}
QWidget#round5Page QCheckBox::indicator:disabled {{ border: 1px solid {p.line}; background: {p.surface}; }}

QListWidget#pickList {{ background: {p.raised}; border: 1px solid {t(.65, p.line)}; border-radius: 12px;
    padding: 6px; outline: 0; }}
QListWidget#pickList::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget#pickList::item:hover {{ background: {t(.08)}; }}
QListWidget#pickList::item:selected {{ background: {t(.18)}; color: {p.text}; }}
QWidget#round5Page QListWidget {{ background: {p.raised}; border: 1px solid {t(.65, p.line)}; border-radius: 12px;
    padding: 4px; outline: 0; }}
QWidget#round5Page QListWidget::item {{ padding: 6px 8px; border-radius: 8px; }}
QWidget#round5Page QListWidget::item:hover {{ background: {t(.08)}; }}
QWidget#round5Page QListWidget::item:selected {{ background: {t(.18)}; color: {p.text}; }}
QWidget#round5Page QListWidget#r5Library {{ background: transparent; border: none; padding: 0; }}
QWidget#round5Page QListWidget#r5Themes {{ background: transparent; border: none; padding: 0; }}
QWidget#round5Page QListWidget#r5Themes::item {{ background: {p.raised}; border: 1px solid {t(.65, p.line)};
    border-radius: 14px; padding: 6px; color: {p.text}; }}
QWidget#round5Page QListWidget#r5Themes::item:hover {{ border: 1px solid {t(.55)}; }}
QWidget#round5Page QListWidget#r5Themes::item:selected {{ background: {t(.14)}; border: 1px solid {p.accent}; }}
QToolButton#r5Tool {{ background: transparent; border: 1px solid transparent; border-radius: 17px; font-weight: 600;
    padding: 6px 4px; color: {p.text}; font-size: 12px; }}
QToolButton#r5Tool:hover {{ border: 1px solid transparent; background: transparent; }}
QPushButton#r5BgThumb {{ background: {screen_bg}; border: 1px dashed {t(.8, p.line)}; border-radius: 10px;
    color: {p.muted}; font-size: 22px; }}
QPushButton#r5BgThumb:hover {{ border: 1px solid {p.accent}; }}
"""

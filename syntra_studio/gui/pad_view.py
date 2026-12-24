"""Desenho ao vivo do controle (DualSense, Xbox Series e genérico), em escala, com QPainter.

Coordenadas de desenho fixas em 1000 x 640, escaladas para o tamanho do widget. Os corpos são curvas
de Bézier da metade direita espelhadas. O que está apertado acende com o gradiente do Syntra; gatilhos e
analógicos mostram a porcentagem. Com correção de drift ligada, o analógico mostra também a posição crua
(anel vazado) além da corrigida.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QWidget

from .widgets import ThemedWidget

W, H = 1000.0, 640.0

PS_COLORS = {"north": "#3DDC97", "east": "#FF5D73", "south": "#6FA8FF", "west": "#FF8AD8"}
XB_FACE = {"north": ("Y", "#FFC83D"), "east": ("B", "#FF5D5D"), "south": ("A", "#5BD67A"), "west": ("X", "#4DA3FF")}
FACE_OFF = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}

# metade direita do contorno (início no topo central), espelhada para a esquerda
PS_HALF = [((580, 126), (700, 122), (770, 128)), ((830, 134), (858, 165), (862, 215)),
           ((868, 330), (880, 470), (884, 560)), ((888, 610), (850, 628), (820, 618)),
           ((790, 606), (760, 520), (718, 462)), ((680, 430), (590, 432), (500, 432))]
XB_HALF = [((600, 120), (700, 112), (772, 120)), ((824, 126), (852, 158), (856, 205)),
           ((862, 300), (872, 420), (884, 500)), ((896, 575), (872, 614), (828, 612)),
           ((788, 608), (762, 576), (740, 548)), ((706, 512), (610, 504), (500, 504))]


PADS_DIR = Path(__file__).resolve().parent.parent / "assets" / "pads"


def svg_path(d: str) -> QPainterPath:
    """Caminho SVG simples (M, L, Q, H, V, Z absolutos) -> QPainterPath."""
    path = QPainterPath()
    tokens = re.findall(r"[MLQHVZ]|-?\d*\.?\d+", d)
    i, cmd, x, y = 0, "", 0.0, 0.0
    while i < len(tokens):
        t = tokens[i]
        if t in "MLQHVZ":
            cmd = t
            i += 1
            if cmd == "Z":
                path.closeSubpath()
            continue
        if cmd in "ML":
            x, y = float(tokens[i]), float(tokens[i + 1])
            (path.moveTo if cmd == "M" else path.lineTo)(x, y)
            i += 2
            cmd = "L" if cmd == "M" else cmd
        elif cmd == "Q":
            cx, cy, x, y = (float(v) for v in tokens[i:i + 4])
            path.quadTo(cx, cy, x, y)
            i += 4
        elif cmd == "H":
            x = float(t)
            path.lineTo(x, y)
            i += 1
        elif cmd == "V":
            y = float(t)
            path.lineTo(x, y)
            i += 1
        else:
            i += 1
    return path


_SVG: dict[str, object] = {}


def pad_svg(name: str):
    """QSvgRenderer do desenho do controle (assets/pads), ou None se faltar."""
    if name not in _SVG:
        try:
            from PySide6.QtSvg import QSvgRenderer

            r = QSvgRenderer(str(PADS_DIR / f"{name}.svg"))
            _SVG[name] = r if r.isValid() else None
        except Exception:  # noqa: BLE001
            _SVG[name] = None
    return _SVG[name]


# Desenhos em assets/pads (coordenadas do próprio SVG): recorte do controle e as peças que acendem
XB_SVG = {  # controle-xbox-preto-v2: tudo dentro de translate(120 100) scale(.76); coordenadas internas
    "inner": (120, 100, 0.76), "crop": (50, 198, 900, 630), "sw": 4.0, "letter_px": 42,
    "bumpers": {"l1": "M193 279Q224 205 321 207Q342 204 355 221L360 227Q254 231 195 275Z",
                "r1": "M815 279Q788 210 692 208Q669 206 658 216Q648 230 632 230L628 227Q743 231 794 274Z"},
    "trig_x": {"l": (215, 340), "r": (660, 785)}, "trig_y": 226,
    "sticks": {"l": (269, 376), "r": (619, 507)}, "well_bg": (67, "#474B50"), "well": 59, "cap": (49.0, 34.0),
    "travel": 12.0, "colors": ("#171B20", "#101319", "#44494F", "#646A72", "#292E35"),
    "dpad_xbox": (384, 516),
    "circles": {"north": (728, 315, 32), "west": (668, 373, 32), "east": (788, 376, 32), "south": (728, 434, 32),
                "select": (435, 372, 20), "start": (565, 372, 20), "home": (500, 283, 34)},
    "letters": {"north": "Y", "west": "X", "east": "B", "south": "A"},
    "icons": {"select": "M425 369V363H438V368M432 368H444V379H432Z", "start": "M556 366H574M556 372H574M556 378H574",
              "home": "M475 260Q487 261 500 271Q513 261 525 260L510 278Q526 298 528 308Q512 287 500 281Q488 287 "
                      "472 308Q474 294 490 278Z"},
    "fill": "#3E424B", "stroke": "#292D37",
}
PS_SVG = {
    "crop": (118, 190, 505, 362), "stroke": "#303342", "fill": "#F4F5FA", "sw": 2.7,
    "bumpers": {"l1": "M185 230V218Q213 197 248 205L254 223Z", "r1": "M487 222L490 206Q525 198 554 217L559 234Z"},
    "trig_x": {"l": (190, 250), "r": (490, 550)}, "trig_y": 214,
    "sticks": {"l": (292, 370), "r": (447, 370)}, "well": 35, "cap": (27.0, 21.0), "travel": 8.0,
    "colors": ("#414652", "#B8BBCA", "#606574", "#303543", "#777C8A"), "letter_px": 8,
    "dpad_paths": {
        "up": "M204 259Q215 252 226 259Q236 264 229 280L217 292Q202 283 202 272Z",
        "down": "M204 337Q215 344 227 337Q236 331 229 316L217 304Q201 313 202 326Z",
        "left": "M178 285Q170 297 177 309Q184 318 199 310L211 298Q199 282 186 283Z",
        "right": "M255 285Q263 297 256 309Q249 318 234 310L222 298Q234 282 247 283Z"},
    "circles": {"north": (529, 261, 18), "west": (492, 298, 18), "east": (566, 298, 18), "south": (529, 335, 18)},
    "touchpad": "M279 212Q370 202 459 212Q464 212 463 218L451 287Q447 309 426 312Q370 318 312 312Q292 310 287 289"
                "L276 219Q275 213 279 212Z",
    "pills": {"select": (251, 234, -9, (255, 244)), "start": (479, 234, 9, (483, 244))},
    "mute": (357, 391, 26, 8),
}


def mirror_path(half, top: float) -> QPainterPath:
    path = QPainterPath(QPointF(500, top))
    for c1, c2, end in half:
        path.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*end))
    pts = [(500, top)] + [pt for seg in half for pt in seg]
    back = [(1000 - x, y) for x, y in reversed(pts)]
    for i in range(1, len(back), 3):
        path.cubicTo(QPointF(*back[i]), QPointF(*back[i + 1]), QPointF(*back[i + 2]))
    path.closeSubpath()
    return path


# ------------------------------------------------------------------------- controle pela foto real (GameSir G7 Pro)
_PHOTO = Path(__file__).resolve().parents[1] / "assets" / "devices" / "gamesir-g7.png"
# coordenadas em pixels da foto (456x320)
_G7_STICKS = {"l": ((111.5, 59.5), (111.5, 70.0)), "r": ((287.0, 123.5), (287.0, 134.0))}   # (capa, poço)
_G7_CAP = (28.0, 27.0)
_G7_ROUND = {"south": (344.4, 98.5, 14.8, 14.0), "east": (375.2, 70.4, 14.7, 14.2),     # (x, y, rx, ry) medidos na
             "west": (313.8, 69.8, 14.7, 14.2), "north": (344.5, 42.1, 14.5, 14.1),     # foto ampliada
             "select": (173.4, 34.8, 9.9, 8.9), "start": (282.4, 34.8, 9.9, 8.9), "home": (228.0, 46.9, 17.2, 15.2)}
_G7_DPAD = (166.6, 134.4, 32.6, 30.6)
_G7_PILLS = {"share": (215.3, 74.0, 25.2, 13.0), "m": (215.0, 160.5, 26.0, 14.0)}
_G7_DPAD_ANGLE = {"right": 0, "up": 90, "left": 180, "down": 270}
# de costas (385x274): a esquerda da imagem é o lado direito do controle. Travas, pás e contatos ficam parados.
_PHOTO_BACK = _PHOTO.parent.parent / "gamesir-g7-costas.png"
_G7_BACK_MINI = {"R5": ((114.7, 32.2), (115.6, 25.0), (119.4, 18.9), (126.7, 15.6), (135.6, 15.0), (142.2, 17.8), (144.7, 22.2), (144.4, 30.0), (140.0, 32.4), (128.9, 32.9), (117.8, 33.9)),
                    "L5": ((241.1, 21.7), (243.9, 17.2), (250.0, 15.6), (260.6, 16.1), (267.8, 21.1), (269.7, 26.7), (270.0, 32.2), (266.1, 33.9), (258.3, 32.8), (247.2, 31.7), (241.4, 30.6))}
_G7_FRONT_BUMPERS = {"l1": ((70, 22), (80, 12), (95, 5), (112, .5), (140, 0), (151, 3), (140, 5.5), (120, 8), (100, 12), (82, 18)),
                     "r1": ((386, 22), (377, 12), (362, 5), (345, .5), (315, 0), (302, 3), (315, 5.5), (335, 8), (355, 12),
                            (374, 18))}
_G7_BACK_TRIGGERS = {"r": ((52.8, 37.2), (60.0, 31.3), (73.3, 23.7), (76.7, 22.7), (102.2, 23.8), (113.6, 29.1), (114.2, 33.3), (111.1, 40.0), (105.6, 50.0), (100.0, 60.6), (94.4, 71.1), (89.4, 73.8), (73.3, 74.9), (62.2, 74.2), (58.3, 70.9), (54.4, 60.0), (52.4, 46.7)),
                     "l": ((271.7, 29.1), (277.2, 24.4), (282.8, 23.3), (308.3, 22.0), (321.7, 26.7), (331.7, 32.2), (334.3, 37.8), (333.4, 50.0), (331.2, 62.2), (327.2, 71.7), (320.6, 74.4), (300.6, 74.4), (291.7, 71.1), (283.9, 60.0), (277.2, 48.9), (272.8, 37.8))}


# pás (L4/R4) e mini botões (L5/R5): o XInput não informa, então só ficam contornados (sem acender)
_G7_PADDLES = {"R4": ((90.0, 137.5), (97.0, 133.5), (105.0, 132.8), (110.0, 135.5), (114.0, 145.0), (117.5, 153.0), (117.5, 158.0), (111.0, 164.0), (102.0, 174.0), (94.0, 181.0), (87.0, 186.0), (81.0, 186.5), (75.0, 182.0), (72.5, 174.0), (73.0, 165.0), (77.0, 158.0), (83.0, 147.0)),
               "L4": ((275.0, 134.5), (280.0, 133.0), (290.0, 135.5), (298.0, 141.0), (304.0, 151.0), (310.0, 162.0), (312.5, 170.0), (311.5, 179.0), (307.0, 186.0), (300.0, 188.0), (292.0, 182.0), (280.0, 168.0), (270.0, 160.0), (267.0, 154.0), (270.0, 148.0), (273.0, 140.0))}


def _contour(points) -> QPainterPath:
    """Contorno fechado e arredondado passando pelos pontos medidos na foto."""
    pts = [QPointF(*p) for p in points]
    path = QPainterPath((pts[-1] + pts[0]) / 2)
    for i, point in enumerate(pts):
        path.quadTo(point, (point + pts[(i + 1) % len(pts)]) / 2)
    path.closeSubpath()
    return path


def photo_model(pad) -> str | None:
    """Qual controle tem a foto real animada. Só o G7 Pro: outro modelo ficaria com os botões no lugar errado."""
    return "g7pro" if pad.family == "xbox" and re.search(r"G7[\s_-]*Pro", pad.name, re.I) else None


@lru_cache(maxsize=1)
def _g7_pieces() -> tuple[QImage, dict[str, QImage]] | None:
    """A foto com os dois analógicos retirados (poço pintado) e a capa de cada um recortada."""
    photo = QImage(str(_PHOTO)).convertToFormat(QImage.Format_ARGB32_Premultiplied)
    if photo.isNull():
        return None
    base = photo.copy()
    caps = {}
    rx, ry = _G7_CAP
    g = QPainter(base)
    g.setRenderHint(QPainter.Antialiasing)
    for side, (cap, well) in _G7_STICKS.items():
        cut = QImage(int(2 * rx), int(2 * ry), QImage.Format_ARGB32_Premultiplied)
        cut.fill(0)
        c = QPainter(cut)
        c.setRenderHint(QPainter.Antialiasing)
        c.setBrush(QBrush(photo.copy(int(cap[0] - rx), int(cap[1] - ry), cut.width(), cut.height())))
        c.setPen(Qt.NoPen)
        c.drawEllipse(QRectF(0, 0, 2 * rx, 2 * ry))
        c.end()
        caps[side] = cut
        hole = QRadialGradient(QPointF(*well), 30)
        hole.setColorAt(0, QColor("#030304"))
        hole.setColorAt(.75, QColor("#0d0b0e"))
        hole.setColorAt(1, QColor("#2a2025"))
        g.setPen(Qt.NoPen)
        g.setBrush(hole)
        g.drawEllipse(QPointF(*well), 29.0, 29.0)
        # a parte de cima da capa passa do poço: cobre com o mesmo escuro
        g.drawEllipse(QPointF(*cap), rx + .5, ry + .5)
    g.end()
    return base, caps


@lru_cache(maxsize=1)
def _g7_back() -> QImage:
    return QImage(str(_PHOTO_BACK))


class PadView(QWidget, ThemedWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.setMinimumHeight(560)
        self.pad = None
        self.state = None
        self.raw = None
        self.light: QColor | None = None
        self.players: int | None = None
        self.mute: int | None = None
        self.vib = (0.0, 0.0)  # motores (esq., dir.) vibrando agora
        self.battery = None    # só no desenho por foto (entre os dois controles)

    def set_pad(self, pad, state=None, raw=None, light: QColor | None = None, players: int | None = None,
                mute: int | None = None) -> None:
        self.pad = pad
        self.state = state if state is not None else (pad.state if pad is not None else None)
        self.raw = raw
        self.light, self.players, self.mute = light, players, mute
        self.update()

    def set_battery(self, gauge) -> None:
        """Bateria desenhada entre os dois controles (usa as cores e o texto do medidor das outras páginas)."""
        found = (gauge.level, gauge.charging, gauge.text(), gauge.tone(100 if gauge.level is None else gauge.level))
        if found != self.battery:
            self.battery = found
            self.update()

    def _photo_battery(self, g: QPainter, center: QPointF) -> None:
        if self.battery is None:
            return
        level, charging, text, tone = self.battery
        level = 100 if level is None and charging else level
        body = QRectF(center.x() - 34, center.y() - 17, 62, 34)
        g.setPen(QPen(QColor(self.palette_.muted), 2.5))
        g.setBrush(Qt.NoBrush)
        g.drawRoundedRect(body, 8, 8)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(self.palette_.muted))
        g.drawRoundedRect(QRectF(body.right() + 3, center.y() - 7, 5, 14), 2, 2)
        if level:
            g.setBrush(QColor(tone))
            g.drawRoundedRect(QRectF(body.left() + 4, body.top() + 4, (body.width() - 8) * level / 100,
                                     body.height() - 8), 4, 4)
        size = 23 if text.endswith("%") else 17                    # "Sem leitura" precisa caber entre as fotos
        self._text(g, QRectF(center.x() - 60, body.bottom() + 6, 120, 30), text, size, self.palette_.text)

    # ================================================================== peças comuns
    def _grad(self, r: QRectF) -> QLinearGradient:
        p = self.palette_
        g = QLinearGradient(r.topLeft(), r.topRight())
        g.setColorAt(0, QColor(p.accent))
        g.setColorAt(1, QColor(p.amber))
        return g

    def _font(self, g: QPainter, px: int, bold: bool = True) -> None:
        f = QFont(self.font())
        f.setPixelSize(px)
        f.setBold(bold)
        g.setFont(f)

    def _text(self, g: QPainter, r: QRectF, text: str, px: int = 18, color=None, align=Qt.AlignCenter,
              bold: bool = True) -> None:
        self._font(g, px, bold)
        g.setPen(QColor(color) if color else QColor(self.palette_.text))
        g.drawText(r, align, text)

    def _button(self, g: QPainter, r: QRectF, on: bool, base: str = "#12161C", rim: str = "#3A434F",
                radius: float | None = None) -> None:
        """Botão com volume: degradê de cima para baixo, aro e brilho; aceso = gradiente do Syntra."""
        rad = min(r.width(), r.height()) / 2 if radius is None else radius
        if on:
            g.setPen(QPen(QColor("#FFFFFF"), 2))
            g.setBrush(self._grad(r))
        else:
            fill = QLinearGradient(r.topLeft(), r.bottomLeft())
            c = QColor(base)
            fill.setColorAt(0, c.lighter(150))
            fill.setColorAt(1, c)
            g.setPen(QPen(QColor(rim), 1.6))
            g.setBrush(fill)
        g.drawRoundedRect(r, rad, rad)

    def _trigger(self, g: QPainter, r: QRectF, value: float, name: str, left: bool) -> None:
        """Gatilho de verdade (peça curva atrás do ombro) enchendo de cima para baixo, com a % em cima."""
        p = self.palette_
        path = QPainterPath()
        k = 26
        if left:
            path.moveTo(r.left() + k, r.top())
            path.lineTo(r.right() - 10, r.top() + 6)
            path.quadTo(r.right(), r.top() + 8, r.right(), r.top() + 22)
            path.lineTo(r.right(), r.bottom())
            path.lineTo(r.left(), r.bottom())
            path.lineTo(r.left(), r.top() + k)
            path.quadTo(r.left(), r.top(), r.left() + k, r.top())
        else:
            path.moveTo(r.right() - k, r.top())
            path.lineTo(r.left() + 10, r.top() + 6)
            path.quadTo(r.left(), r.top() + 8, r.left(), r.top() + 22)
            path.lineTo(r.left(), r.bottom())
            path.lineTo(r.right(), r.bottom())
            path.lineTo(r.right(), r.top() + k)
            path.quadTo(r.right(), r.top(), r.right() - k, r.top())
        path.closeSubpath()
        shade = QLinearGradient(r.topLeft(), r.bottomLeft())
        shade.setColorAt(0, QColor("#3A424D"))
        shade.setColorAt(1, QColor("#1A1F26"))
        g.setPen(QPen(QColor("#4C5663"), 1.6))
        g.setBrush(shade)
        g.drawPath(path)
        if value > 0.004:
            g.save()
            g.setClipPath(path)
            vis = r.height() * 0.62  # parte que aparece acima do corpo do controle
            fill = QRectF(r.left(), r.top(), r.width(), vis * value)
            grad = QLinearGradient(fill.topLeft(), fill.topRight())
            grad.setColorAt(0, QColor(p.accent))
            grad.setColorAt(1, QColor(p.amber))
            g.setPen(Qt.NoPen)
            g.setBrush(grad)
            g.drawRect(fill)
            g.restore()
        chip = QRectF(r.center().x() - 62, r.top() - 40, 124, 32)
        g.setPen(QPen(QColor(p.tint(.6, p.accent)), 1.5))
        g.setBrush(self._grad(chip) if value > 0.004 else QColor(p.bg))
        g.drawRoundedRect(chip, 16, 16)
        self._text(g, chip, f"{name}  {round(value * 100)}%", 17, "#FFFFFF")

    def _bumper(self, g: QPainter, r: QRectF, on: bool, text: str, left: bool) -> None:
        """L1/R1 (LB/RB): faixa curva no ombro."""
        path = QPainterPath()
        if left:
            path.moveTo(r.right(), r.top() + 8)
            path.cubicTo(QPointF(r.left() + r.width() * .45, r.top() - 6), QPointF(r.left() + 6, r.top() + 2),
                         QPointF(r.left() - 4, r.bottom()))
            path.lineTo(r.right(), r.bottom() - 4)
        else:
            path.moveTo(r.left(), r.top() + 8)
            path.cubicTo(QPointF(r.left() + r.width() * .55, r.top() - 6), QPointF(r.right() - 6, r.top() + 2),
                         QPointF(r.right() + 4, r.bottom()))
            path.lineTo(r.left(), r.bottom() - 4)
        path.closeSubpath()
        if on:
            g.setPen(QPen(QColor("#FFFFFF"), 2))
            g.setBrush(self._grad(r))
        else:
            sh = QLinearGradient(r.topLeft(), r.bottomLeft())
            sh.setColorAt(0, QColor("#4A535F"))
            sh.setColorAt(1, QColor("#20262E"))
            g.setPen(QPen(QColor("#5A6470"), 1.5))
            g.setBrush(sh)
        g.drawPath(path)
        if text:
            self._text(g, r.adjusted(0, 4, 0, 0), text, 15, "#FFFFFF" if on else "#C9D2DC")

    def _stick(self, g: QPainter, c: QPointF, x: float, y: float, pressed: bool, name: str,
               rx: float | None = None, ry: float | None = None, light_shell: bool = False) -> None:
        """Poço + capa emborrachada que se desloca; marcador da direção; % de inclinação embaixo."""
        p = self.palette_
        well = 64
        g.setPen(QPen(QColor(0, 0, 0, 120), 2))
        wg = QRadialGradient(c, well)
        wg.setColorAt(0, QColor("#05070A"))
        wg.setColorAt(1, QColor("#1D232B") if not light_shell else QColor("#9AA5B1"))
        g.setBrush(wg)
        g.drawEllipse(c, well, well)
        # marcas de fundo (alcance)
        g.setPen(QPen(QColor(255, 255, 255, 28), 1, Qt.DashLine))
        g.setBrush(Qt.NoBrush)
        g.drawEllipse(c, well - 12, well - 12)
        travel = well - 24
        if rx is not None and (abs(rx - x) > 0.01 or abs(ry - y) > 0.01):  # posição crua (antes da correção)
            raw = QPointF(c.x() + rx * travel, c.y() + ry * travel)
            g.setPen(QPen(QColor("#FFB020"), 2, Qt.DotLine))
            g.drawEllipse(raw, 9, 9)
        cap = QPointF(c.x() + x * travel * 0.55, c.y() + y * travel * 0.55)
        mag = min(1.0, math.hypot(x, y))
        # capa
        g.setPen(QPen(QColor("#FFFFFF") if pressed else QColor("#56606C"), 2.2))
        cg = QRadialGradient(QPointF(cap.x() - 10, cap.y() - 12), 52)
        if pressed:
            cg.setColorAt(0, QColor(p.accent))
            cg.setColorAt(1, QColor(p.amber))
        else:
            cg.setColorAt(0, QColor("#3B434E"))
            cg.setColorAt(1, QColor("#14181E"))
        g.setBrush(cg)
        g.drawEllipse(cap, 42, 42)
        g.setPen(QPen(QColor(255, 255, 255, 40), 1.4))
        g.setBrush(Qt.NoBrush)
        g.drawEllipse(cap, 32, 32)
        # ponto da direção (posição real dentro do curso)
        dot = QPointF(c.x() + x * travel, c.y() + y * travel)
        dr = QRectF(dot.x() - 9, dot.y() - 9, 18, 18)
        g.setPen(QPen(QColor("#FFFFFF"), 1.6))
        g.setBrush(self._grad(dr) if mag > 0.02 else QColor("#5A6470"))
        g.drawEllipse(dr)
        chip = QRectF(c.x() - 54, c.y() + well + 8, 108, 26)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(0, 0, 0, 140))
        g.drawRoundedRect(chip, 13, 13)
        self._text(g, chip, f"{name}  {round(mag * 100)}%", 15, "#FFFFFF")

    # ================================================================== desenho
    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        photo = self.pad is not None and photo_model(self.pad) is not None and _g7_pieces() is not None
        high = 500.0 if photo else H          # as duas fotos são mais baixas: encostam no topo, sem vão em cima
        scale = min(self.width() / W, self.height() / high)
        g.translate((self.width() - W * scale) / 2, 0 if photo else (self.height() - H * scale) / 2)
        g.scale(scale, scale)
        if self.pad is None or self.state is None:
            self._text(g, QRectF(0, 0, W, H), "Controle desconectado", 24, self.palette_.muted)
            return
        vl, vr = self.vib
        if vl or vr:  # tremida do controle inteiro + ondas na empunhadura de cada motor
            import time as _t

            t = _t.monotonic()
            amp = 2 + 5 * max(vl, vr)
            g.translate(math.sin(t * 97) * amp, math.cos(t * 83) * amp * .6)
            for side, val in ((-1, vl), (1, vr)):
                if val <= 0:
                    continue
                cx = 500 + side * 330
                for i in range(3):
                    ph = (t * 3 + i / 3) % 1
                    col = QColor(self.palette_.accent if side < 0 else self.palette_.amber)
                    col.setAlpha(int(220 * (1 - ph) * min(1.0, .4 + val)))
                    g.setPen(QPen(col, 4, Qt.SolidLine, Qt.RoundCap))
                    g.setBrush(Qt.NoBrush)
                    rad = 40 + ph * 70
                    start = 120 if side < 0 else -60
                    g.drawArc(QRectF(cx - rad, 520 - rad, 2 * rad, 2 * rad), start * 16, 120 * 16)
        fam = self.pad.family
        if photo_model(self.pad) and _g7_pieces() is not None:
            self._photo_g7(g)
        elif fam in ("ps5", "ps4") and pad_svg("dualsense") is not None:
            self._svg_pad(g, "dualsense", PS_SVG)
        elif fam == "xbox" and pad_svg("xbox") is not None:
            self._svg_pad(g, "xbox", XB_SVG)
        elif fam in ("ps5", "ps4"):
            self._dualsense(g)
        else:
            self._xbox(g, generic=fam == "generic")

    # ------------------------------------------------------------------ foto real do G7 Pro
    def _photo_g7(self, g: QPainter) -> None:
        """De frente: analógicos, botões e LB/RB na borda de cima (LT/RT ficam no desenho de costas). O M e o Share não
        chegam pelo XInput: ficam parados."""
        s, b, raw = self.state, self.state.buttons, self.raw
        base, caps = _g7_pieces()
        k = 440 / base.width()          # frente à esquerda, costas à direita, bateria no meio
        ox, oy = 0.0, 110.0

        g.save()
        g.translate(ox, oy)
        g.scale(k, k)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        g.drawImage(0, 0, base)
        accent = QColor(self.palette_.accent)

        def fill(alpha_: int) -> QColor:
            c = QColor(accent)
            c.setAlpha(alpha_)
            return c

        lit_pen = QPen(QColor("#FFFFFF"), 1.4)
        for key, points in _G7_FRONT_BUMPERS.items():               # LB e RB aparecem na borda de cima
            if key in b:
                g.setPen(lit_pen)
                g.setBrush(fill(215))
                g.drawPath(_contour(points))
        for key, (x, y, rx, ry) in _G7_ROUND.items():
            if key in b:
                c = QPointF(x, y)
                g.setPen(QPen(fill(90), 3.0))                       # halo encostado na borda
                g.setBrush(Qt.NoBrush)
                g.drawEllipse(c, rx + 1.8, ry + 1.8)
                g.setPen(lit_pen)
                g.setBrush(fill(170))
                g.drawEllipse(c, rx, ry)
        for key, (x, y, w, h) in _G7_PILLS.items():   # Share e M: sem sinal no XInput, só acendem se ele existir
            g.setPen(lit_pen if key in b else QPen(QColor(255, 255, 255, 110), .8))
            g.setBrush(fill(170) if key in b else Qt.NoBrush)
            g.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
        cx, cy, rx, ry = _G7_DPAD
        disc = QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry)
        for key, angle in _G7_DPAD_ANGLE.items():
            if key in b:
                path = QPainterPath(QPointF(cx, cy))                 # fatia do disco, rente à borda
                path.arcTo(disc, angle - 42, 84)
                path.closeSubpath()
                g.setPen(lit_pen)
                g.setBrush(fill(170))
                g.drawPath(path)

        travel = 10.0
        rx_, ry_ = _G7_CAP
        for side, key, x, y in (("l", "l3", s.lx, s.ly), ("r", "r3", s.rx, s.ry)):
            (ccx, ccy), _well = _G7_STICKS[side]
            pressed = key in b
            squash = .92 if pressed else 1.0
            c = QPointF(ccx + x * travel, ccy + y * travel + (2.0 if pressed else 0))
            mag = min(1.0, math.hypot(x, y))
            g.drawImage(QRectF(c.x() - rx_ * squash, c.y() - ry_ * squash, 2 * rx_ * squash, 2 * ry_ * squash), caps[side])
            if pressed or mag > .06:
                g.setPen(QPen(QColor("#FFFFFF") if pressed else fill(220), 2.0))
                g.setBrush(fill(110) if pressed else Qt.NoBrush)
                g.drawEllipse(c, rx_ * squash, ry_ * squash)
            if raw is not None:
                rxv, ryv = (raw.lx, raw.ly) if side == "l" else (raw.rx, raw.ry)
                if abs(rxv - x) > .01 or abs(ryv - y) > .01:       # posição crua, antes da correção de drift
                    g.setPen(QPen(QColor("#FFB020"), 1.4, Qt.DotLine))
                    g.setBrush(Qt.NoBrush)
                    g.drawEllipse(QPointF(ccx + rxv * travel, ccy + ryv * travel), 5, 5)
        g.restore()
        for side, name, x, y, at in (("l", "L", s.lx, s.ly, (50.0, 62.0)), ("r", "R", s.rx, s.ry, (349.0, 134.0))):
            chip = QRectF(max(2.0, ox + at[0] * k - 58), oy + at[1] * k - 17, 116, 34)
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(0, 0, 0, 175))
            g.drawRoundedRect(chip, 17, 17)
            self._text(g, chip, f"{name}  {round(min(1.0, math.hypot(x, y)) * 100)}%", 21, "#FFFFFF")

        for name, key, x in (("LB", "l1", 112.0), ("RB", "r1", 344.0)):     # nomes em cima das peças, na frente
            on = key in b
            chip = QRectF(ox + x * k - 29, oy - 40, 58, 34)
            g.setPen(QPen(QColor("#FFFFFF" if on else self.palette_.line), 1.5))
            g.setBrush(self._grad(chip) if on else QColor(0, 0, 0, 185))
            g.drawRoundedRect(chip, 17, 17)
            self._text(g, chip, name, 20, "#FFFFFF")
        self._photo_g7_back(g, QRectF(562, 124, 436, 436 * 274 / 385))
        self._photo_battery(g, QPointF(490, 270))
        for r, text in ((QRectF(ox, 462, 440, 30), "Frente"), (QRectF(562, 462, 436, 30), "Costas")):
            self._text(g, r, text, 22, self.palette_.muted)

    def _photo_g7_back(self, g: QPainter, target: QRectF) -> None:
        """De costas: LT/RT enchem de cima para baixo conforme o aperto, com a % em cima; L4/R4/L5/R5 contornados."""
        photo = _g7_back()
        if photo.isNull():
            return
        s, b = self.state, self.state.buttons
        g.save()
        g.translate(target.topLeft())
        g.scale(target.width() / photo.width(), target.height() / photo.height())
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        g.drawImage(0, 0, photo)
        accent = QColor(self.palette_.accent)

        for side, value in (("l", s.lt), ("r", s.rt)):
            if value > .004:
                path = _contour(_G7_BACK_TRIGGERS[side])
                box = path.boundingRect()
                g.save()
                g.setClipPath(path)
                color = QColor(accent)
                color.setAlpha(170)
                g.fillRect(QRectF(box.left(), box.top(), box.width(), box.height() * min(1.0, value)), color)
                g.restore()
                g.setPen(QPen(QColor("#FFFFFF"), 1.4))
                g.setBrush(Qt.NoBrush)
                g.drawPath(path)
        for name, points in (*_G7_PADDLES.items(), *_G7_BACK_MINI.items()):
            on = name.lower() in b
            g.setPen(QPen(QColor("#FFFFFF"), 1.6) if on else QPen(QColor(255, 255, 255, 190), 1.4, Qt.DashLine))
            color = QColor(accent)
            color.setAlpha(190)
            g.setBrush(color if on else Qt.NoBrush)
            g.drawPath(_contour(points))
        g.restore()
        for name, points in (*_G7_PADDLES.items(), *_G7_BACK_MINI.items()):
            box = _contour(points).boundingRect()
            chip = QRectF(target.left() + box.center().x() * target.width() / photo.width() - 29,
                          target.top() + box.bottom() * target.height() / photo.height() + 4, 58, 30)
            g.setPen(QPen(QColor(self.palette_.line), 1.5))
            g.setBrush(QColor(0, 0, 0, 185))
            g.drawRoundedRect(chip, 15, 15)
            self._text(g, chip, name, 20, "#FFFFFF")
        # visto de trás, o lado esquerdo do controle fica à direita da foto
        for name, value, x in (("LT", s.lt, 308.0), ("RT", s.rt, 77.0)):
            chip = QRectF(target.left() + x * target.width() / photo.width() - 62, target.top() - 44, 124, 34)
            g.setPen(QPen(QColor(self.palette_.tint(.6, self.palette_.accent)), 1.5))
            g.setBrush(self._grad(chip) if value > .004 else QColor(self.palette_.bg))
            g.drawRoundedRect(chip, 17, 17)
            self._text(g, chip, f"{name}  {round(value * 100)}%", 21, "#FFFFFF")

    # ------------------------------------------------------------------ desenho a partir do SVG
    def _svg_pad(self, g: QPainter, name: str, spec: dict) -> None:
        """Desenho do SVG idêntico, com as peças ao vivo por cima nas mesmas coordenadas."""
        s, b, raw = self.state, self.state.buttons, self.raw
        cx0, cy0, cw, ch = spec["crop"]
        target = QRectF(150, 122, 700, 500)
        k = min(target.width() / cw, target.height() / ch)
        ox = target.left() + (target.width() - cw * k) / 2
        oy = target.top() + (target.height() - ch * k) / 2

        def m(x: float, y: float) -> QPointF:
            return QPointF(ox + (x - cx0) * k, oy + (y - cy0) * k)

        ps = name == "dualsense"
        # gatilhos atrás dos ombros (a parte de baixo some atrás do desenho)
        for side, val, label_ in (("l", s.lt, "L2" if ps else "LT"), ("r", s.rt, "R2" if ps else "RT")):
            x1, x2 = spec["trig_x"][side]
            a, bt = m(x1, spec["trig_y"]), m(x2, spec["trig_y"])
            top = max(52.0, a.y() - 58)
            self._trigger(g, QRectF(a.x(), top, bt.x() - a.x(), a.y() - top + 44), val, label_, side == "l")  # pé escondido atrás do corpo
        g.save()
        g.translate(ox, oy)
        g.scale(k, k)
        g.translate(-cx0, -cy0)
        r = pad_svg(name)
        ix, iy, isc = spec.get("inner", (0, 0, 1.0))
        g.save()  # o SVG inteiro está em coordenadas externas; as peças, nas internas
        g.scale(1 / isc, 1 / isc)
        g.translate(-ix, -iy)
        r.render(g, r.viewBoxF())
        g.restore()
        sw = spec["sw"]
        stroke = QColor(spec["stroke"])
        hot_pen = QPen(QColor("#FFFFFF"), sw * 1.4)

        def hot(rect: QRectF):
            return self._grad(rect)

        # ombros
        for key, d in spec["bumpers"].items():
            if key in b:
                path = svg_path(d)
                g.setPen(hot_pen)
                g.setBrush(hot(path.boundingRect()))
                g.drawPath(path)
        # touchpad + barra de luz
        if ps:
            tp = svg_path(spec["touchpad"])
            if "touch" in b:
                g.setPen(hot_pen)
                g.setBrush(hot(tp.boundingRect()))
                g.drawPath(tp)
            light = self.light or QColor(self.palette_.accent)
            for side in (-1, 1):
                strip = QPainterPath(QPointF(370 + side * 95, 214))
                strip.quadTo(QPointF(370 + side * 90, 260), QPointF(370 + side * 83, 293))
                glow = QColor(light)
                glow.setAlpha(90)
                g.setBrush(Qt.NoBrush)
                g.setPen(QPen(glow, 9, Qt.SolidLine, Qt.RoundCap))
                g.drawPath(strip)
                g.setPen(QPen(light, 3.5, Qt.SolidLine, Qt.RoundCap))
                g.drawPath(strip)
            for touch in (s.touch, getattr(s, "touch2", None)):
                if touch is not None:
                    dot = QPointF(286 + touch[0] * 168, 218 + touch[1] * 88)
                    g.setPen(QPen(QColor("#FFFFFF"), 2))
                    g.setBrush(hot(QRectF(dot.x() - 8, dot.y() - 8, 16, 16)))
                    g.drawEllipse(dot, 8, 8)
            lit = {1: [2], 2: [1, 3], 3: [0, 2, 4], 4: [0, 1, 3, 4], 5: [0, 1, 2, 3, 4]}.get(self.players or 0, [])
            g.setPen(Qt.NoPen)
            for i in lit:
                g.setBrush(QColor("#FFFFFF"))
                g.drawRoundedRect(QRectF(356 + i * 6.5, 321, 4, 2), 1, 1)
            for key, (x, y, ang, (px, py)) in spec["pills"].items():
                if key in b:
                    g.save()
                    g.translate(px, py)
                    g.rotate(ang)
                    g.translate(-px, -py)
                    g.setPen(hot_pen)
                    g.setBrush(hot(QRectF(x, y, 9, 20)))
                    g.drawRoundedRect(QRectF(x, y, 9, 20), 4, 4)
                    g.restore()
            mx, my, mw, mh = spec["mute"]
            mr = QRectF(mx, my, mw, mh)
            if self.mute in (1, 2):
                g.setPen(Qt.NoPen)
                g.setBrush(QColor(255, 120, 40, 120))
                g.drawRoundedRect(mr.adjusted(-4, -4, 4, 4), 8, 8)
                g.setBrush(QColor("#FF8A3D"))
                g.drawRoundedRect(mr, 4, 4)
            if "mute" in b:
                g.setPen(hot_pen)
                g.setBrush(hot(mr))
                g.drawRoundedRect(mr, 4, 4)
            # botão PS entre os analógicos
            on = "home" in b
            g.setPen(QPen(QColor("#FFFFFF") if on else stroke, sw * .8))
            g.setBrush(hot(QRectF(359, 361, 22, 22)) if on else QColor(spec["fill"]))
            g.drawEllipse(QPointF(370, 372), 10, 10)
            self._font(g, 8, True)
            g.setPen(QColor("#FFFFFF") if on else stroke)
            g.drawText(QRectF(360, 366, 20, 12), Qt.AlignCenter, "PS")
            if getattr(self.pad, "edge", False):
                for key, rr in (("fn_l", QRectF(318, 410, 18, 8)), ("fn_r", QRectF(404, 410, 18, 8)),
                                ("paddle_l", QRectF(150, 470, 26, 10)), ("paddle_r", QRectF(564, 470, 26, 10))):
                    on = key in b
                    g.setPen(hot_pen if on else QPen(stroke, sw * .8))
                    g.setBrush(hot(rr) if on else QColor(spec["fill"]))
                    g.drawRoundedRect(rr, rr.height() / 2, rr.height() / 2)
        # direcional
        if "dpad_paths" in spec:
            for key, d in spec["dpad_paths"].items():
                if key in b:
                    path = svg_path(d)
                    g.setPen(hot_pen)
                    g.setBrush(hot(path.boundingRect()))
                    g.drawPath(path)
        if "dpad_xbox" in spec:
            self._xbox_dpad_svg(g, QPointF(*spec["dpad_xbox"]), b)
        for key, (x, y, w, h) in spec.get("dpad", {}).items():
            if key in b:
                g.setPen(Qt.NoPen)
                g.setBrush(hot(QRectF(x, y, w, h)))
                g.drawRect(QRectF(x, y, w, h).adjusted(sw / 2, sw / 2, -sw / 2, -sw / 2))
        # botões redondos
        for key, (x, y, rad) in spec["circles"].items():
            on = key in b
            if not on:
                continue
            g.setPen(hot_pen)
            g.setBrush(hot(QRectF(x - rad, y - rad, 2 * rad, 2 * rad)))
            g.drawEllipse(QPointF(x, y), rad, rad)
            letter = spec.get("letters", {}).get(key)
            icon = spec.get("icons", {}).get(key)
            if letter:
                self._font(g, spec["letter_px"], True)
                g.setPen(QColor("#FFFFFF"))
                g.drawText(QRectF(x - rad, y - rad, 2 * rad, 2 * rad), Qt.AlignCenter, letter)
            elif icon:
                path = svg_path(icon)
                g.setPen(QPen(QColor("#FFFFFF"), 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                g.setBrush(QColor("#FFFFFF") if key == "home" else Qt.NoBrush)
                g.drawPath(path)
            elif ps and key in FACE_OFF:
                self._ps_symbol(g, QRectF(x - rad, y - rad, 2 * rad, 2 * rad), key, QColor("#FFFFFF"))
        # analógicos: a capa se desloca dentro do poço do SVG
        well = spec["well"]
        cap1, cap2 = spec["cap"]
        travel = spec["travel"]
        chips = []
        for side, (x, y) in spec["sticks"].items():
            sx, sy = (s.lx, s.ly) if side == "l" else (s.rx, s.ry)
            pressed = ("l3" if side == "l" else "r3") in b
            c = QPointF(x, y)
            well_fill, well_stroke, cap_fill, cap_stroke, ring = spec["colors"]
            if "well_bg" in spec:
                g.setPen(Qt.NoPen)
                g.setBrush(QColor(spec["well_bg"][1]))
                g.drawEllipse(c, spec["well_bg"][0], spec["well_bg"][0])
            g.setPen(QPen(QColor(well_stroke), sw))
            g.setBrush(QColor(well_fill))
            g.drawEllipse(c, well, well)
            if raw is not None:
                rx, ry = (raw.lx, raw.ly) if side == "l" else (raw.rx, raw.ry)
                if abs(rx - sx) > 0.01 or abs(ry - sy) > 0.01:
                    g.setPen(QPen(QColor("#FFB020"), sw, Qt.DotLine))
                    g.setBrush(Qt.NoBrush)
                    g.drawEllipse(QPointF(x + rx * travel * 2.2, y + ry * travel * 2.2), well * .3, well * .3)
            cap = QPointF(x + sx * travel, y + sy * travel)
            g.setPen(QPen(QColor("#FFFFFF") if pressed else QColor(cap_stroke), sw))
            g.setBrush(hot(QRectF(cap.x() - cap1, cap.y() - cap1, 2 * cap1, 2 * cap1)) if pressed
                       else QColor(cap_fill))
            g.drawEllipse(cap, cap1, cap1)
            g.setPen(QPen(QColor("#FFFFFF") if pressed else QColor(ring), sw))
            g.setBrush(Qt.NoBrush)
            g.drawEllipse(cap, cap2, cap2)
            mag = min(1.0, math.hypot(sx, sy))
            if mag > 0.02:
                dot = QPointF(x + sx * (well - cap2 * .4), y + sy * (well - cap2 * .4))
                rr = well * .14
                g.setPen(QPen(QColor("#FFFFFF"), sw * .7))
                g.setBrush(hot(QRectF(dot.x() - rr, dot.y() - rr, 2 * rr, 2 * rr)))
                g.drawEllipse(dot, rr, rr)
            chips.append((m(x - well if side == "l" else x + well, y), side, mag))
        g.restore()
        for at, side, mag in chips:  # ao lado do analógico (embaixo ficaria em cima do direcional)
            text = side.upper()
            chip = QRectF(at.x() - 108 if side == "l" else at.x() + 8, at.y() - 12, 100, 24)
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(0, 0, 0, 150))
            g.drawRoundedRect(chip, 12, 12)
            self._text(g, chip, f"{text}  {round(mag * 100)}%", 14, "#FFFFFF")

    def _xbox_dpad_svg(self, g: QPainter, c: QPointF, b: set[str]) -> None:
        """Direcional do Xbox Series (coordenadas internas do SVG): disco facetado e cruz em relevo."""
        # disco de base com aro e brilho em cima
        g.setPen(QPen(QColor("#0B0E13"), 4))
        base = QRadialGradient(QPointF(c.x(), c.y() - 30), 90)
        base.setColorAt(0, QColor("#2A3039"))
        base.setColorAt(1, QColor("#0E1116"))
        g.setBrush(base)
        g.drawEllipse(c, 76, 76)
        g.setPen(QPen(QColor(255, 255, 255, 26), 2.5))
        g.setBrush(Qt.NoBrush)
        g.drawArc(QRectF(c.x() - 70, c.y() - 70, 140, 140), 30 * 16, 120 * 16)
        # facetas (o prato côncavo do Series)
        g.setPen(QPen(QColor(255, 255, 255, 14), 2))
        for ang in (45, 135, 225, 315):
            rad = math.radians(ang)
            g.drawLine(QPointF(c.x() + math.cos(rad) * 30, c.y() + math.sin(rad) * 30),
                       QPointF(c.x() + math.cos(rad) * 70, c.y() + math.sin(rad) * 70))
        # sombra da cruz
        arm_w, arm_l = 44.0, 58.0
        cross = QPainterPath()
        cross.setFillRule(Qt.WindingFill)
        cross.addRoundedRect(QRectF(c.x() - arm_w / 2, c.y() - arm_l, arm_w, 2 * arm_l), 9, 9)
        cross.addRoundedRect(QRectF(c.x() - arm_l, c.y() - arm_w / 2, 2 * arm_l, arm_w), 9, 9)
        cross = cross.simplified()
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(0, 0, 0, 120))
        g.drawPath(cross.translated(0, 5))
        body = QLinearGradient(QPointF(c.x(), c.y() - arm_l), QPointF(c.x(), c.y() + arm_l))
        body.setColorAt(0, QColor("#6A717D"))
        body.setColorAt(0.5, QColor("#4A505A"))
        body.setColorAt(1, QColor("#343941"))
        g.setPen(QPen(QColor("#1A1E25"), 3))
        g.setBrush(body)
        g.drawPath(cross)
        # braço apertado
        arms = {"up": QRectF(c.x() - arm_w / 2, c.y() - arm_l, arm_w, arm_l - arm_w / 2),
                "down": QRectF(c.x() - arm_w / 2, c.y() + arm_w / 2, arm_w, arm_l - arm_w / 2),
                "left": QRectF(c.x() - arm_l, c.y() - arm_w / 2, arm_l - arm_w / 2, arm_w),
                "right": QRectF(c.x() + arm_w / 2, c.y() - arm_w / 2, arm_l - arm_w / 2, arm_w)}
        for key, r in arms.items():
            if key in b:
                clip = QPainterPath()
                clip.addRect(r.adjusted(-2, -2, 2, 2))
                g.setPen(Qt.NoPen)
                g.setBrush(self._grad(r))
                g.drawPath(cross.intersected(clip))
        g.setPen(QPen(QColor("#1A1E25"), 3))
        g.setBrush(Qt.NoBrush)
        g.drawPath(cross)
        # brilho na borda de cima dos braços e cavidade no centro
        g.setPen(QPen(QColor(255, 255, 255, 60), 2.5, Qt.SolidLine, Qt.RoundCap))
        g.drawLine(QPointF(c.x() - arm_w / 2 + 8, c.y() - arm_l + 4), QPointF(c.x() + arm_w / 2 - 8, c.y() - arm_l + 4))
        g.drawLine(QPointF(c.x() - arm_l + 8, c.y() - arm_w / 2 + 4), QPointF(c.x() - arm_w / 2, c.y() - arm_w / 2 + 4))
        g.drawLine(QPointF(c.x() + arm_w / 2, c.y() - arm_w / 2 + 4), QPointF(c.x() + arm_l - 8, c.y() - arm_w / 2 + 4))
        dim = QRadialGradient(QPointF(c.x(), c.y() + 4), 18)
        dim.setColorAt(0, QColor("#2D323A"))
        dim.setColorAt(1, QColor("#4A505A"))
        g.setPen(Qt.NoPen)
        g.setBrush(dim)
        g.drawEllipse(c, 15, 15)
        # setinhas
        for key, ang in (("up", 0), ("right", 90), ("down", 180), ("left", 270)):
            g.save()
            g.translate(c)
            g.rotate(ang)
            tri = QPainterPath(QPointF(0, -arm_l + 12))
            tri.lineTo(8, -arm_l + 24)
            tri.lineTo(-8, -arm_l + 24)
            tri.closeSubpath()
            g.setBrush(QColor("#FFFFFF") if key in b else QColor(255, 255, 255, 70))
            g.drawPath(tri)
            g.restore()

    # ------------------------------------------------------------------ DualSense
    def _dualsense(self, g: QPainter) -> None:
        s, b = self.state, self.state.buttons
        raw = self.raw
        self._trigger(g, QRectF(205, 46, 140, 84), s.lt, "L2", True)
        self._trigger(g, QRectF(655, 46, 140, 84), s.rt, "R2", False)
        body = mirror_path(PS_HALF, 127)
        shell = QLinearGradient(0, 120, 0, 630)
        shell.setColorAt(0, QColor("#F4F6F9"))
        shell.setColorAt(0.6, QColor("#DCE2E8"))
        shell.setColorAt(1, QColor("#B4BEC9"))
        g.setPen(QPen(QColor("#7D8894"), 2))
        g.setBrush(shell)
        g.drawPath(body)
        self._bumper(g, QRectF(196, 100, 150, 30), "l1" in b, "L1", True)
        self._bumper(g, QRectF(654, 100, 150, 30), "r1" in b, "R1", False)
        # faixa central escura: desce dos lados do touchpad, abraça os analógicos e segue pela parte de dentro das empunhaduras
        band = QPainterPath(QPointF(346, 120))
        band.cubicTo(QPointF(350, 200), QPointF(356, 252), QPointF(372, 282))
        band.cubicTo(QPointF(330, 330), QPointF(262, 400), QPointF(236, 470))
        band.cubicTo(QPointF(214, 530), QPointF(200, 590), QPointF(186, 650))
        band.lineTo(814, 650)
        band.cubicTo(QPointF(800, 590), QPointF(786, 530), QPointF(764, 470))
        band.cubicTo(QPointF(738, 400), QPointF(670, 330), QPointF(628, 282))
        band.cubicTo(QPointF(644, 252), QPointF(650, 200), QPointF(654, 120))
        band.closeSubpath()
        dark = QLinearGradient(0, 260, 0, 630)
        dark.setColorAt(0, QColor("#232A34"))
        dark.setColorAt(1, QColor("#0B0E12"))
        g.setPen(Qt.NoPen)
        g.setBrush(dark)
        g.drawPath(body.intersected(band))
        # touchpad claro, ocupando o topo entre as faixas de luz
        tp = QPainterPath(QPointF(352, 129))
        tp.lineTo(648, 129)
        tp.cubicTo(QPointF(646, 200), QPointF(640, 250), QPointF(618, 270))
        tp.quadTo(QPointF(610, 278), QPointF(596, 278))
        tp.lineTo(404, 278)
        tp.quadTo(QPointF(390, 278), QPointF(382, 270))
        tp.cubicTo(QPointF(360, 250), QPointF(354, 200), QPointF(352, 129))
        on = "touch" in b
        tg = QLinearGradient(0, 129, 0, 278)
        tg.setColorAt(0, QColor("#FBFCFD"))
        tg.setColorAt(1, QColor("#E3E8ED"))
        g.setPen(QPen(QColor("#FFFFFF") if on else QColor("#A9B3BE"), 2 if on else 1.4))
        g.setBrush(self._grad(QRectF(352, 129, 296, 149)) if on else tg)
        g.drawPath(tp)
        light = self.light or QColor(self.palette_.accent)
        for side in (-1, 1):
            strip = QPainterPath(QPointF(500 + side * 152, 134))
            strip.cubicTo(QPointF(500 + side * 150, 205), QPointF(500 + side * 142, 252), QPointF(500 + side * 118, 276))
            glow = QColor(light)
            glow.setAlpha(80)
            g.setBrush(Qt.NoBrush)
            g.setPen(QPen(glow, 12, Qt.SolidLine, Qt.RoundCap))
            g.drawPath(strip)
            g.setPen(QPen(light, 4, Qt.SolidLine, Qt.RoundCap))
            g.drawPath(strip)
        for touch in (s.touch, getattr(s, "touch2", None)):
            if touch is None:
                continue
            x, y = touch
            dot = QPointF(380 + x * 240, 140 + y * 126)
            g.setPen(QPen(QColor("#FFFFFF"), 2))
            g.setBrush(self._grad(QRectF(dot.x() - 13, dot.y() - 13, 26, 26)))
            g.drawEllipse(dot, 13, 13)
        # LEDs de jogador (logo abaixo do touchpad)
        lit = {0: [], 1: [2], 2: [1, 3], 3: [0, 2, 4], 4: [0, 1, 3, 4], 5: [0, 1, 2, 3, 4]}.get(self.players or 0, [])
        for i in range(5):
            r = QRectF(472 + i * 12, 288, 7, 3)
            g.setPen(Qt.NoPen)
            g.setBrush(QColor("#FFFFFF") if i in lit else QColor("#3A424D"))
            g.drawRoundedRect(r, 1.5, 1.5)
        # Create / Options: pílulas finas nos cantos do touchpad
        for name, cx, ang in (("select", 326, -14), ("start", 674, 14)):
            g.save()
            g.translate(cx, 168)
            g.rotate(ang)
            self._button(g, QRectF(-7, -19, 14, 38), name in b, base="#C7CED6", rim="#8C96A2", radius=7)
            g.restore()
        self._ps_dpad(g, QPointF(267, 262), b)
        for name, color in PS_COLORS.items():
            dx, dy = FACE_OFF[name]
            r = QRectF(733 + dx * 56 - 26, 262 + dy * 56 - 26, 52, 52)
            on = name in b
            if on:
                g.setPen(Qt.NoPen)
                halo = QColor(color)
                halo.setAlpha(90)
                g.setBrush(halo)
                g.drawEllipse(r.center(), 33, 33)
            self._button(g, r, on, base="#E9EDF1", rim="#8C96A2")
            self._ps_symbol(g, r, name, QColor("#FFFFFF") if on else QColor("#7A8592"))
        # alto-falante, analógicos, PS e mudo
        g.setPen(Qt.NoPen)
        g.setBrush(QColor("#05070A"))
        for row, n in ((0, 5), (1, 4)):
            for i in range(n):
                g.drawEllipse(QPointF(500 - (n - 1) * 6 + i * 12, 318 + row * 9), 2.2, 2.2)
        self._stick(g, QPointF(379, 365), s.lx, s.ly, "l3" in b, "L", raw.lx if raw else None, raw.ly if raw else None)
        self._stick(g, QPointF(621, 365), s.rx, s.ry, "r3" in b, "R", raw.rx if raw else None, raw.ry if raw else None)
        r = QRectF(482, 352, 36, 36)
        self._button(g, r, "home" in b, base="#1E242C", rim="#6B7480")
        self._ps_logo(g, r.center(), QColor("#FFFFFF") if "home" in b else QColor("#C7D0DA"))
        mute_r = QRectF(478, 400, 44, 11)
        if self.mute in (1, 2):
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(255, 120, 40, 120))
            g.drawRoundedRect(mute_r.adjusted(-5, -5, 5, 5), 10, 10)
        self._button(g, mute_r, "mute" in b, base="#E57A2E" if self.mute in (1, 2) else "#1E242C",
                     rim="#6B7480", radius=5.5)
        if getattr(self.pad, "edge", False):
            self._button(g, QRectF(262, 418, 46, 18), "fn_l" in b, radius=9)
            self._button(g, QRectF(692, 418, 46, 18), "fn_r" in b, radius=9)
            self._text(g, QRectF(262, 418, 46, 18), "Fn", 11, "#C9D2DC")
            self._text(g, QRectF(692, 418, 46, 18), "Fn", 11, "#C9D2DC")
            self._button(g, QRectF(150, 540, 66, 26), "paddle_l" in b, radius=13)
            self._button(g, QRectF(784, 540, 66, 26), "paddle_r" in b, radius=13)
            self._text(g, QRectF(150, 540, 66, 26), "Pá", 12, "#C9D2DC")
            self._text(g, QRectF(784, 540, 66, 26), "Pá", 12, "#C9D2DC")

    def _ps_dpad(self, g: QPainter, c: QPointF, b: set[str]) -> None:
        """D-pad do DualSense: quatro setas separadas, apontando para o centro."""
        for name, ang in (("up", 0), ("right", 90), ("down", 180), ("left", 270)):
            g.save()
            g.translate(c)
            g.rotate(ang)
            arm = QPainterPath(QPointF(-18, -64))
            arm.lineTo(18, -64)
            arm.quadTo(22, -64, 22, -60)
            arm.lineTo(22, -26)
            arm.lineTo(0, -8)
            arm.lineTo(-22, -26)
            arm.lineTo(-22, -60)
            arm.quadTo(-22, -64, -18, -64)
            on = name in b
            if on:
                g.setPen(QPen(QColor("#FFFFFF"), 2))
                g.setBrush(self._grad(QRectF(-22, -64, 44, 56)))
            else:
                sh = QLinearGradient(0, -64, 0, -8)
                sh.setColorAt(0, QColor("#3A424D"))
                sh.setColorAt(1, QColor("#161A20"))
                g.setPen(QPen(QColor("#6B7480"), 1.5))
                g.setBrush(sh)
            g.drawPath(arm)
            tri = QPainterPath(QPointF(0, -52))
            tri.lineTo(7, -42)
            tri.lineTo(-7, -42)
            tri.closeSubpath()
            g.setPen(Qt.NoPen)
            g.setBrush(QColor("#FFFFFF") if on else QColor("#8C96A2"))
            g.drawPath(tri)
            g.restore()

    @staticmethod
    def _ps_symbol(g: QPainter, r: QRectF, name: str, color: QColor) -> None:
        c = r.center()
        k = r.width() * 0.22
        g.setPen(QPen(color, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        g.setBrush(Qt.NoBrush)
        if name == "north":
            path = QPainterPath(QPointF(c.x(), c.y() - k * 1.1))
            path.lineTo(c.x() + k * 1.05, c.y() + k * 0.75)
            path.lineTo(c.x() - k * 1.05, c.y() + k * 0.75)
            path.closeSubpath()
            g.drawPath(path)
        elif name == "east":
            g.drawEllipse(c, k, k)
        elif name == "south":
            g.drawLine(QPointF(c.x() - k, c.y() - k), QPointF(c.x() + k, c.y() + k))
            g.drawLine(QPointF(c.x() + k, c.y() - k), QPointF(c.x() - k, c.y() + k))
        else:
            g.drawRect(QRectF(c.x() - k * 0.9, c.y() - k * 0.9, k * 1.8, k * 1.8))

    def _ps_logo(self, g: QPainter, c: QPointF, color: QColor) -> None:
        self._text(g, QRectF(c.x() - 20, c.y() - 12, 40, 24), "PS", 14, color.name())

    # ------------------------------------------------------------------ Xbox Series (e genérico)
    def _xbox(self, g: QPainter, generic: bool) -> None:
        s, b = self.state, self.state.buttons
        raw = self.raw
        self._trigger(g, QRectF(205, 44, 150, 84), s.lt, "Gatilho E" if generic else "LT", True)
        self._trigger(g, QRectF(645, 44, 150, 84), s.rt, "Gatilho D" if generic else "RT", False)
        body = mirror_path(XB_HALF, 122)
        shell = QLinearGradient(0, 110, 0, 620)
        shell.setColorAt(0, QColor("#353C46"))
        shell.setColorAt(0.5, QColor("#242A32"))
        shell.setColorAt(1, QColor("#15191E"))
        g.setPen(QPen(QColor("#5A6470"), 2))
        g.setBrush(shell)
        g.drawPath(body)
        self._bumper(g, QRectF(176, 98, 200, 30), "l1" in b, "" if generic else "LB", True)
        self._bumper(g, QRectF(624, 98, 200, 30), "r1" in b, "" if generic else "RB", False)
        gloss = QPainterPath()
        gloss.addEllipse(QRectF(230, 116, 540, 140))
        gl = QLinearGradient(0, 116, 0, 256)
        gl.setColorAt(0, QColor(255, 255, 255, 24))
        gl.setColorAt(1, QColor(255, 255, 255, 0))
        g.setPen(Qt.NoPen)
        g.setBrush(gl)
        g.drawPath(gloss.intersected(body))
        # emendas das empunhaduras (parte texturizada)
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(QColor(255, 255, 255, 34), 1.6))
        for sx in (-1, 1):
            seam = QPainterPath(QPointF(500 + sx * 300, 330))
            seam.cubicTo(QPointF(500 + sx * 312, 420), QPointF(500 + sx * 320, 520), QPointF(500 + sx * 300, 600))
            g.drawPath(seam)
            inner = QPainterPath(QPointF(500 + sx * 246, 520))
            inner.cubicTo(QPointF(500 + sx * 262, 560), QPointF(500 + sx * 280, 590), QPointF(500 + sx * 300, 606))
            g.drawPath(inner)
        self._stick(g, QPointF(283, 258), s.lx, s.ly, "l3" in b, "L", raw.lx if raw else None, raw.ly if raw else None)
        self._xb_dpad(g, QPointF(380, 392), b)
        self._stick(g, QPointF(620, 392), s.rx, s.ry, "r3" in b, "R", raw.rx if raw else None, raw.ry if raw else None)
        if generic:
            pressed = set(s.raw_buttons)
            count = max(12, max(pressed, default=0))
            for i in range(count):
                r = QRectF(640 + (i % 4) * 48, 186 + (i // 4) * 48, 40, 40)
                self._button(g, r, (i + 1) in pressed, base="#1A1F26", rim="#6B7480")
                self._text(g, r, str(i + 1), 14, "#FFFFFF" if (i + 1) in pressed else "#C9D2DC")
            return
        for name, (sym, color) in XB_FACE.items():
            dx, dy = FACE_OFF[name]
            r = QRectF(716 + dx * 54 - 25, 258 + dy * 54 - 25, 50, 50)
            on = name in b
            self._button(g, r, on, base="#15191F", rim="#7A8592")
            self._text(g, r, sym, 22, "#FFFFFF" if on else color)
        # View, Menu e Share
        for name, cx in (("select", 442), ("start", 558)):
            r = QRectF(cx - 15, 240, 30, 30)
            on = name in b
            self._button(g, r, on, base="#15191F", rim="#7A8592")
            g.setPen(QPen(QColor("#FFFFFF") if on else QColor("#C9D2DC"), 1.8))
            g.setBrush(Qt.NoBrush)
            if name == "select":
                g.drawRoundedRect(QRectF(cx - 7, 249, 10, 8), 1.5, 1.5)
                g.drawRoundedRect(QRectF(cx - 3, 253, 10, 8), 1.5, 1.5)
            else:
                for dy in (-5, 0, 5):
                    g.drawLine(QPointF(cx - 7, 255 + dy), QPointF(cx + 7, 255 + dy))
        share = QRectF(484, 284, 32, 18)
        on = "share" in b
        self._button(g, share, on, base="#15191F", rim="#7A8592", radius=9)
        g.setPen(QPen(QColor("#FFFFFF") if on else QColor("#C9D2DC"), 1.5))
        g.drawLine(QPointF(500, 288), QPointF(500, 296))
        g.drawLine(QPointF(495, 292), QPointF(500, 288))
        g.drawLine(QPointF(505, 292), QPointF(500, 288))
        # botão Xbox, logo abaixo da borda de cima
        r = QRectF(470, 150, 60, 60)
        on = "home" in b
        if on:
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(255, 255, 255, 60))
            g.drawEllipse(r.center(), 40, 40)
        self._button(g, r, on, base="#1B2027", rim="#C8D2DC")
        c = r.center()
        col = QColor("#FFFFFF") if on else QColor("#DCE3EA")
        g.setPen(QPen(col, 2.2))
        g.setBrush(Qt.NoBrush)
        g.drawEllipse(c, 17, 17)
        for sx in (-1, 1):
            arc = QPainterPath(QPointF(c.x() + sx * 12, c.y() - 11))
            arc.quadTo(QPointF(c.x(), c.y() - 2), QPointF(c.x() - sx * 12, c.y() + 11))
            g.drawPath(arc)

    def _xb_dpad(self, g: QPainter, c: QPointF, b: set[str]) -> None:
        """D-pad do Xbox Series: disco facetado com a cruz em relevo."""
        disc = QRadialGradient(c, 52)
        disc.setColorAt(0, QColor("#2C333C"))
        disc.setColorAt(1, QColor("#0F1216"))
        g.setPen(QPen(QColor("#56606C"), 1.6))
        g.setBrush(disc)
        g.drawEllipse(c, 50, 50)
        for name, ang in (("up", 0), ("right", 90), ("down", 180), ("left", 270)):
            g.save()
            g.translate(c)
            g.rotate(ang)
            arm = QPainterPath()
            arm.addRoundedRect(QRectF(-15, -44, 30, 36), 5, 5)
            on = name in b
            if on:
                g.setPen(QPen(QColor("#FFFFFF"), 1.8))
                g.setBrush(self._grad(QRectF(-15, -44, 30, 36)))
            else:
                sh = QLinearGradient(0, -44, 0, -8)
                sh.setColorAt(0, QColor("#4A535E"))
                sh.setColorAt(1, QColor("#20262D"))
                g.setPen(QPen(QColor("#6B7480"), 1.2))
                g.setBrush(sh)
            g.drawPath(arm)
            g.restore()
        g.setPen(Qt.NoPen)
        g.setBrush(QColor("#20262D"))
        g.drawRect(QRectF(c.x() - 14, c.y() - 14, 28, 28))


class MotionView(QWidget, ThemedWidget):
    """Giroscópio e acelerômetro do PlayStation: nível de bolha (inclinação) e barras de rotação (°/s)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.setMinimumHeight(150)
        self.gyro = (0.0, 0.0, 0.0)
        self.accel = (0.0, 1.0, 0.0)

    def set_motion(self, gyro, accel) -> None:
        self.gyro = gyro or (0.0, 0.0, 0.0)
        self.accel = accel or (0.0, 1.0, 0.0)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from .. import gamepad as gp

        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        # nível de bolha
        r = min(h - 30, 120) / 2
        c = QPointF(r + 6, h / 2 - 8)
        g.setPen(QPen(QColor(p.tint(.8, p.line)), 2))
        g.setBrush(QColor(p.raised))
        g.drawEllipse(c, r, r)
        g.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
        g.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        roll, pitch = gp.tilt(self.accel)
        bx = max(-1.0, min(1.0, roll / 60)) * (r - 12)
        by = max(-1.0, min(1.0, pitch / 60)) * (r - 12)
        dot = QPointF(c.x() + bx, c.y() + by)
        g.setPen(QPen(QColor("#FFFFFF"), 2))
        grad = QLinearGradient(QPointF(dot.x() - 11, 0), QPointF(dot.x() + 11, 0))
        grad.setColorAt(0, QColor(p.accent))
        grad.setColorAt(1, QColor(p.amber))
        g.setBrush(grad)
        g.drawEllipse(dot, 11, 11)
        f = QFont(self.font())
        f.setPixelSize(12)
        g.setFont(f)
        g.setPen(QColor(p.muted))
        g.drawText(QRectF(c.x() - r - 6, h - 22, 2 * r + 12, 18), Qt.AlignCenter,
                   f"Inclinação {roll:+.0f}° / {pitch:+.0f}°")
        # barras do giroscópio
        x0 = 2 * r + 40
        w = max(80.0, self.width() - x0 - 90)
        for i, (name, v) in enumerate(zip(("X (arfagem)", "Y (guinada)", "Z (rolagem)"), self.gyro)):
            y = 14 + i * 40
            g.setPen(QColor(p.muted))
            g.drawText(QRectF(x0, y, w, 16), Qt.AlignLeft | Qt.AlignVCenter, name)
            g.setPen(QColor(p.text))
            g.drawText(QRectF(x0 + w + 8, y + 14, 82, 18), Qt.AlignLeft | Qt.AlignVCenter, f"{v:+.0f} °/s")
            track = QRectF(x0, y + 18, w, 12)
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(p.raised))
            g.drawRoundedRect(track, 6, 6)
            frac = max(-1.0, min(1.0, v / 500))
            mid = track.center().x()
            bar = QRectF(min(mid, mid + frac * w / 2), track.top(), abs(frac) * w / 2, track.height())
            bg = QLinearGradient(track.topLeft(), track.topRight())
            bg.setColorAt(0, QColor(p.accent))
            bg.setColorAt(1, QColor(p.amber))
            g.setBrush(bg)
            g.drawRoundedRect(bar, 6, 6)
            g.setPen(QPen(QColor(p.tint(.6, p.text)), 1))
            g.drawLine(QPointF(mid, track.top() - 2), QPointF(mid, track.bottom() + 2))
        g.end()

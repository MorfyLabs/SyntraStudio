"""A águia e o letreiro da AORUS, traçados sobre a imagem que o dono da placa enviou, para os cartões das luzes dela.

AORUS e a águia são marcas da Gigabyte; aqui só identificam a luz da própria placa de quem usa o app."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF, QTransform

_EAGLE = (
    # cabeça e asas
    ((1322, 57), (1345, 62), (1362, 90), (1357, 110), (1318, 212), (1314, 142), (1300, 128), (1283, 136), (380, 1045),
     (385, 700), (350, 674), (290, 650), (238, 648), (362, 592), (318, 568), (262, 548), (172, 538), (137, 540),
     (294, 470), (256, 456), (200, 447), (320, 395), (700, 235), (900, 155), (1060, 96), (1155, 122), (1288, 66)),
    # o olho (vazado)
    ((970, 198), (1153, 123), (1068, 222)),
    # a garra de baixo
    ((793, 660), (701, 941), (752, 976), (1112, 784), (1010, 743), (1032, 733), (1173, 709), (1239, 803), (690, 1251),
     (676, 1249), (590, 1194), (505, 1128), (442, 1078), (461, 991), (500, 954)),
)
_NAME = (
    ((25, 298), (275, 93), (390, 93), (320, 298), (228, 298), (262, 262), (272, 240), (186, 240), (128, 298)),   # A
    ((312, 112), (288, 195), (210, 194)),
    ((455, 94), (612, 93), (626, 101), (545, 291), (522, 298), (370, 298), (356, 282), (432, 108)),             # O
    ((482, 112), (562, 112), (505, 278), (420, 278)),
    ((642, 96), (843, 94), (859, 107), (816, 196), (788, 214), (756, 219), (790, 274), (838, 298), (775, 298),
     (724, 215), (668, 214), (691, 193), (766, 193), (799, 114), (668, 113)),                                   # R
    ((650, 135), (710, 135), (640, 298), (589, 298)),
    ((868, 95), (973, 95), (910, 276), (988, 276), (1048, 112), (1016, 96), (1116, 95), (1042, 288), (1020, 298),
     (862, 298), (845, 282), (913, 112)),                                                                       # U
    ((1150, 96), (1366, 93), (1340, 115), (1180, 115), (1162, 190), (1286, 192), (1301, 208), (1271, 281),
     (1246, 298), (1052, 298), (1086, 278), (1222, 278), (1240, 215), (1116, 215), (1100, 200), (1130, 112)),   # S
)


def _path(shapes) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for points in shapes:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        path.closeSubpath()
    return path


def _fit(shapes, box: QRectF) -> QPainterPath:
    path = _path(shapes)
    bounds = path.boundingRect()
    k = min(box.width() / bounds.width(), box.height() / bounds.height())
    move = QTransform().translate(box.center().x(), box.center().y()).scale(k, k).translate(
        -bounds.center().x(), -bounds.center().y())
    return move.map(path)


def eagle(box: QRectF) -> QPainterPath:
    """A águia centrada em ``box``, sem distorcer."""
    return _fit(_EAGLE, box)


def name(box: QRectF) -> QPainterPath:
    """O letreiro AORUS centrado em ``box``."""
    return _fit(_NAME, box)

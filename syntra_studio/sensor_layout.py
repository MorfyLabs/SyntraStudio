"""Modelo persistente e operações do layout do painel de sensores."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

GROUP_PREFIX = "@group:"


def normalize_layout(raw: dict | None, available: list[str]) -> dict:
    """Completa o layout sem apagar preferências de componentes temporariamente ausentes."""
    layout = deepcopy(raw) if isinstance(raw, dict) else {}
    components = layout.get("components")
    if not isinstance(components, dict):
        components = {}
    layout["components"] = {
        str(k): dict(v) if isinstance(v, dict) else {}
        for k, v in components.items()
    }
    for hardware in available:
        layout["components"].setdefault(str(hardware), {})

    groups = layout.get("groups")
    if not isinstance(groups, dict):
        groups = {}
    normalized_groups = {}
    for gid, value in groups.items():
        if not isinstance(value, dict):
            continue
        members = []
        for item in value.get("components", []) or []:
            item = str(item)
            if item not in members:
                members.append(item)
        if len(members) < 2:
            continue
        normalized_groups[str(gid)] = {
            "name": str(value.get("name") or "Grupo de sensores"),
            "components": members,
            "collapsed": bool(value.get("collapsed", False)),
            "span": _span(value.get("span", 1)),
        }
    layout["groups"] = normalized_groups

    assigned = {
        item
        for group in normalized_groups.values()
        for item in group["components"]
    }
    order = []
    for item in layout.get("order", []) or []:
        item = str(item)
        if item in normalized_groups or (item in available and item not in assigned):
            if item not in order:
                order.append(item)
    for gid in normalized_groups:
        if gid not in order:
            order.append(gid)
    for item in available:
        if item not in assigned and item not in order:
            order.append(item)
    layout["order"] = order
    return layout


def _span(value) -> int:
    try:
        return max(1, min(3, int(value)))
    except (TypeError, ValueError):
        return 1


def entries(layout: dict, available: list[str]) -> list[str]:
    return list(normalize_layout(layout, available)["order"])


def components_for(layout: dict, entry_id: str) -> list[str]:
    if entry_id in (layout.get("groups") or {}):
        return list(layout["groups"][entry_id]["components"])
    if entry_id in (layout.get("components") or {}):
        return [entry_id]
    return []


def entry_settings(layout: dict, entry_id: str) -> dict:
    if entry_id in (layout.get("groups") or {}):
        return layout["groups"][entry_id]
    return (layout.get("components") or {}).setdefault(entry_id, {})


def merge_entries(layout: dict, source_id: str, target_id: str, group_id: str | None = None) -> str:
    """Combina dois cartões/agrupamentos em um único cartão mantendo as cores individuais."""
    if source_id == target_id:
        return target_id
    order = layout.setdefault("order", [])
    groups = layout.setdefault("groups", {})
    source = components_for(layout, source_id)
    target = components_for(layout, target_id)
    if not source or not target:
        return target_id
    members = list(dict.fromkeys(target + source))
    if len(members) < 2:
        return target_id
    indexes = [order.index(x) for x in (source_id, target_id) if x in order]
    insert_at = min(indexes) if indexes else len(order)
    old_spans = [
        _span(entry_settings(layout, x).get("span", 1))
        for x in (source_id, target_id)
        if x in order
    ]
    for old in (source_id, target_id):
        if old in order:
            order.remove(old)
        groups.pop(old, None)
    gid = group_id or f"{GROUP_PREFIX}{uuid4().hex[:10]}"
    groups[gid] = {
        "name": "Grupo de sensores",
        "components": members,
        "collapsed": False,
        "span": max(old_spans, default=1),
    }
    order.insert(min(insert_at, len(order)), gid)
    return gid


def split_group(layout: dict, group_id: str) -> list[str]:
    """Separa um grupo em cartões independentes na mesma posição do painel."""
    groups = layout.setdefault("groups", {})
    group = groups.pop(group_id, None)
    if not group:
        return []
    members = list(dict.fromkeys(str(x) for x in group.get("components", [])))
    order = layout.setdefault("order", [])
    index = order.index(group_id) if group_id in order else len(order)
    if group_id in order:
        order.remove(group_id)
    for offset, item in enumerate(members):
        if item not in order:
            order.insert(min(index + offset, len(order)), item)
    return members


def add_to_group(layout: dict, component: str, group_id: str) -> None:
    groups = layout.setdefault("groups", {})
    group = groups.get(group_id)
    if not group or component in group.get("components", []):
        return
    group.setdefault("components", []).append(component)
    if component in layout.setdefault("order", []):
        layout["order"].remove(component)


def set_card_span(layout: dict, entry_id: str, span: int) -> None:
    entry_settings(layout, entry_id)["span"] = _span(span)


def set_card_collapsed(layout: dict, entry_id: str, collapsed: bool) -> None:
    entry_settings(layout, entry_id)["collapsed"] = bool(collapsed)


def move_entry(layout: dict, entry_id: str, delta: int) -> None:
    order = layout.setdefault("order", [])
    try:
        index = order.index(entry_id)
    except ValueError:
        return
    item = order.pop(index)
    target = max(0, min(len(order), index + int(delta)))
    order.insert(target, item)


def set_component_color(layout: dict, component: str, color: str | None) -> None:
    settings = layout.setdefault("components", {}).setdefault(component, {})
    if color:
        settings["color"] = str(color)
    else:
        settings.pop("color", None)


def set_group_name(layout: dict, group_id: str, name: str) -> None:
    if group_id in layout.get("groups", {}) and name.strip():
        layout["groups"][group_id]["name"] = name.strip()


# -- um sensor mudado de cartão ----------------------------------------------
NEW_CARD_PREFIX = "@card:"


def moved_sensors(layout) -> dict[str, str]:
    raw = (layout or {}).get("moved") if isinstance(layout, dict) else None
    return {str(k): str(v) for k, v in raw.items() if v} if isinstance(raw, dict) else {}


def set_sensor_home(layout: dict, sensor_id: str, target: str | None) -> None:
    """Mostra o sensor no cartão ``target``; ``None`` devolve ao componente de onde ele é."""
    moved = moved_sensors(layout)
    if target is None:
        moved.pop(sensor_id, None)
    else:
        moved[sensor_id] = target
    layout["moved"] = moved


def new_card_id() -> str:
    return f"{NEW_CARD_PREFIX}{uuid4().hex[:8]}"


def apply_moves(groups: dict[str, list], layout) -> dict[str, list]:
    """``{componente: [(id, ...)]}`` já com os sensores mudados de lugar; cartão que ficou vazio some."""
    moved = moved_sensors(layout)
    out = {hardware: [] for hardware in groups}
    for hardware, items in groups.items():
        for item in items:
            out.setdefault(moved.get(item[0], hardware), []).append(item)
    return {hardware: items for hardware, items in out.items() if items}

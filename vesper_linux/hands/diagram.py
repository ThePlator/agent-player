"""Turn boxes and arrows into an Excalidraw diagram the agent can paste in one go.

Excalidraw reads its own clipboard format ({"type": "excalidraw/clipboard", "elements": [...]}) when
you paste, so a whole diagram arrives at once: boxes laid out in layers, labels inside them, arrows
bound to the boxes so they follow when a box is moved.
"""

from __future__ import annotations

import json
import random
import time

BOX_H, GAP_MAIN, GAP_SIDE = 80, 140, 60


def _base(kind: str, eid: str, x: float, y: float, w: float, h: float) -> dict:
    return {"id": eid, "type": kind, "x": x, "y": y, "width": w, "height": h, "angle": 0,
            "strokeColor": "#1e1e1e", "backgroundColor": "transparent", "fillStyle": "solid", "strokeWidth": 2,
            "strokeStyle": "solid", "roughness": 1, "opacity": 100, "groupIds": [], "frameId": None,
            "roundness": None, "seed": random.randint(1, 2**31), "version": 1, "versionNonce": random.randint(1, 2**31),
            "isDeleted": False, "boundElements": [], "updated": int(time.time() * 1000), "link": None, "locked": False}


def _layers(names: list[str], edges: list[tuple[int, int]]) -> list[int]:
    """Each box's layer: its longest path from a box nothing points to (cycles are cut)."""
    layer = [0] * len(names)
    for _ in range(len(names)):
        changed = False
        for a, b in edges:
            if a != b and layer[b] < layer[a] + 1 and layer[a] + 1 < len(names):
                layer[b], changed = layer[a] + 1, True
        if not changed:
            break
    return layer


def build(boxes: list[str], arrows: list, direction: str = "right", colors: dict | None = None) -> tuple[str, int, int]:
    """(clipboard JSON, boxes drawn, arrows drawn). arrows: [{"from": name, "to": name, "label"?: text}] or [from, to(, label)]."""
    names = []
    for b in boxes:
        b = str(b).strip()
        if b and b not in names:
            names.append(b)
    index = {n.lower(): i for i, n in enumerate(names)}
    edges, labels = [], []
    for a in arrows or []:
        if isinstance(a, dict):
            src, dst, label = a.get("from"), a.get("to"), a.get("label") or ""
        elif isinstance(a, (list, tuple)) and len(a) >= 2:
            src, dst, label = a[0], a[1], (a[2] if len(a) > 2 else "")
        else:
            continue
        for n in (str(src).strip(), str(dst).strip()):
            if n and n.lower() not in index:
                index[n.lower()] = len(names)
                names.append(n)
        edges.append((index[str(src).strip().lower()], index[str(dst).strip().lower()]))
        labels.append(str(label))
    if not names:
        raise ValueError("No boxes to draw.")
    down = direction.lower().startswith(("down", "top", "vert"))
    layer = _layers(names, edges)
    width = [max(170, 11 * len(n) + 50) for n in names]
    slots: dict[int, list[int]] = {}
    for i, l in enumerate(layer):
        slots.setdefault(l, []).append(i)
    pos = {}
    col_w = {l: max(width[i] for i in ids) for l, ids in slots.items()}
    main = 0.0
    for l in sorted(slots):
        ids = slots[l]
        span = sum((width[i] if down else BOX_H) for i in ids) + GAP_SIDE * (len(ids) - 1)
        side = -span / 2
        for i in ids:
            if down:
                pos[i] = (side, main)
                side += width[i] + GAP_SIDE
            else:
                pos[i] = (main + (col_w[l] - width[i]) / 2, side)
                side += BOX_H + GAP_SIDE
        main += (BOX_H if down else col_w[l]) + GAP_MAIN
    colors = {str(k).lower(): v for k, v in (colors or {}).items()}
    elements, box_ids = [], []
    for i, name in enumerate(names):
        bid, tid = f"box{i}", f"txt{i}"
        x, y = pos[i]
        rect = _base("rectangle", bid, x, y, width[i], BOX_H)
        rect["roundness"] = {"type": 3}
        rect["backgroundColor"] = colors.get(name.lower(), "#a5d8ff")
        rect["boundElements"] = [{"type": "text", "id": tid}]
        text = _base("text", tid, x + 10, y + BOX_H / 2 - 12, width[i] - 20, 25)
        text.update({"text": name, "originalText": name, "fontSize": 20, "fontFamily": 5, "textAlign": "center",
                     "verticalAlign": "middle", "containerId": bid, "autoResize": True, "lineHeight": 1.25})
        elements += [rect, text]
        box_ids.append(bid)
    for k, ((a, b), label) in enumerate(zip(edges, labels)):
        (ax, ay), (bx, by) = pos[a], pos[b]
        if down:
            sx, sy = ax + width[a] / 2, ay + BOX_H + 6
            ex, ey = bx + width[b] / 2, by - 6
        else:
            sx, sy = ax + width[a] + 6, ay + BOX_H / 2
            ex, ey = bx - 6, by + BOX_H / 2
        aid = f"arrow{k}"
        arrow = _base("arrow", aid, sx, sy, abs(ex - sx), abs(ey - sy))
        arrow.update({"points": [[0, 0], [ex - sx, ey - sy]], "lastCommittedPoint": None, "startArrowhead": None,
                      "endArrowhead": "arrow", "elbowed": False, "roundness": {"type": 2},
                      "startBinding": {"elementId": box_ids[a], "focus": 0, "gap": 6},
                      "endBinding": {"elementId": box_ids[b], "focus": 0, "gap": 6}})
        for e in elements:
            if e["id"] in (box_ids[a], box_ids[b]):
                e["boundElements"].append({"type": "arrow", "id": aid})
        elements.append(arrow)
        if label:
            lid = f"label{k}"
            arrow["boundElements"] = [{"type": "text", "id": lid}]
            t = _base("text", lid, (sx + ex) / 2 - 50, (sy + ey) / 2 - 12, 100, 25)
            t.update({"text": label, "originalText": label, "fontSize": 16, "fontFamily": 5, "textAlign": "center",
                      "verticalAlign": "middle", "containerId": aid, "autoResize": True, "lineHeight": 1.25})
            elements.append(t)
    data = {"type": "excalidraw/clipboard", "elements": elements, "files": {}}
    return json.dumps(data), len(names), len(edges)

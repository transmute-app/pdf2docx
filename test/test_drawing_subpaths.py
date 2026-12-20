"""Compound PDF paths keep their geometry without expanding every subpath."""

from random import Random

import pymupdf as fitz
import pytest

from pdf2docx.shape.Path import Path, Segments


def reference_bounds(path, width):
    bounds = fitz.Rect()
    for group in path.items:
        xs, ys = zip(*group.points)
        box = fitz.Rect(round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))
        if not box.get_area():
            box += (-width, -width, width, width)
        bounds |= box
    return bounds


@pytest.mark.parametrize("kind", ["s", "f", "fs"])
@pytest.mark.parametrize("width", [0.0, 0.05, 0.301, 1.25])
def test_compound_bounds_match_native_unions(kind, width):
    rng = Random(163)
    for _ in range(10):
        x, y = rng.uniform(-100, 200), rng.uniform(-10, 500)
        items = [
            ("l", (x, y), (x + 25, y)),
            ("l", (x + 25, y), (x + 25, y + 7)),
            ("l", (x - 25, y), (x - 25, y + 3)),
            ("re", (x + 1, y + 1, x + 2, y + 2), -1),
            ("qu", ((3, 4), (10, 6), (1, 10), (9, 12))),
            ("c", (1, 1), (40, 50), (10, -5), (5, 6)),
            ("l", (5, 6), (5, 7)),
            ("l", (x + 50, y + 60), (x + 50, y + 60)),
        ]
        path = Path({"type": kind, "items": items, "width": width})
        assert path.bbox == reference_bounds(path, width)
        assert len(path.items) == 6
        assert path.is_iso_oriented == all(g.is_iso_oriented for g in path.items)


def test_drawing_stops_classification_after_first_curve(monkeypatch):
    items = [("c", (1, 2), (80, 20), (60, 90), (10, 30))]
    items.extend(("l", (0, y), (10, y)) for y in range(1, 5000))
    calls = []
    original = Segments.__init__

    def count(self, group, close_path):
        calls.append(group)
        original(self, group, close_path)

    monkeypatch.setattr(Segments, "__init__", count)
    path = Path({"type": "s", "width": 0.5, "items": items})
    assert not calls
    assert path.bbox == fitz.Rect(-0.5, 0.5, 80, 4999.5)
    assert not path.is_iso_oriented
    assert not path.is_iso_oriented
    assert calls == [[items[0]]]


def test_lazy_strokes_keep_original_commands_and_close_path():
    items = [("l", (1, 1), (6, 1)), ("l", (6, 1), (6, 4))]
    path = Path({"type": "s", "items": items, "width": 1.5, "closePath": True})
    items.clear()
    shapes = path.to_shapes()
    assert [(s["start"], s["end"]) for s in shapes] == [
        ((1, 1), (6, 1)), ((6, 1), (6, 4)), ((6, 4), (1, 1))
    ]
    assert path.items is path.items
    assert path.to_shapes() == shapes


def test_zero_width_fill_and_empty_drawing_do_not_expand_the_bounds():
    for items in ([], [("l", (2, 3), (2, 5))], [("re", (2, 3, 2, 5), 1)]):
        path = Path({"type": "f", "width": None, "items": items})
        assert path.bbox.is_empty
        assert path.is_iso_oriented


def test_native_points_and_rectangles_from_pymupdf():
    with fitz.open() as doc:
        page = doc.new_page()
        page.draw_line((90, 80), (100, 30), width=0.4)
        page.draw_rect((20, 20, 180, 190), width=1, fill=(0.1, 0.5, 1))
        page.draw_bezier((20, 30), (40, 120), (55, 35), (70, 75))
        for raw in page.get_drawings():
            path = Path(raw)
            assert path.bbox == reference_bounds(path, raw.get("width") or 0)

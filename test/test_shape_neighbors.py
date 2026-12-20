"""Compare the shape sweep to the exact, all-pairs PDF merge rule."""

from random import Random

import pytest

from pdf2docx.common import constants
from pdf2docx.common.Collection import Collection
from pdf2docx.common.share import RectType
from pdf2docx.shape.Shape import Fill, Hyperlink, Stroke
from pdf2docx.shape.Shapes import Shapes


def exhaustive(self, *args, **kwargs):
    def connected(a, b):
        return a.color == b.color and a.bbox.intersects(b.get_expand_bbox(constants.TINY_DIST))

    return self.group(connected)


def merge(values):
    for i, shape in enumerate(values):
        shape.position = i
    return [(s.position, s.store()) for s in Shapes._merge_shapes(values)]


def drawings(seed):
    rng = Random(seed)
    shapes = []
    for _ in range(72):
        x, y = rng.randrange(30), rng.randrange(25)
        dx, dy = rng.randrange(8), rng.randrange(5)
        color = rng.randrange(3)
        shapes.append(Fill({"color": color, "bbox": (x, y, x + dx, y + dy)}))
        if dy == 0:
            shapes.append(Stroke({"start": (x, y), "end": (x + dx, y), "width": 0.4}))
    # Include exact and near-threshold gaps, duplicated bounds, a chain of
    # neighbors and an already determined hyperlink that stays outside it.
    for x in (10, 10, 20.4, 30.9, 41.5, 51.8, 62):
        shapes.append(Fill({"bbox": (x, 40, x + 10, 45)}))
    shapes.append(Hyperlink({"bbox": (10, 40, 35, 45), "uri": "https://example.org/",
                             "type": RectType.HYPERLINK.value}))
    rng.shuffle(shapes)
    return shapes


@pytest.mark.parametrize("seed", range(16))
def test_sweep_matches_exhaustive_group_order_and_geometry(seed, monkeypatch):
    actual = merge(drawings(seed))
    monkeypatch.setattr(Collection, "_group_neighbors", exhaustive)
    assert actual == merge(drawings(seed))


@pytest.mark.parametrize("axis", [0, 1])
def test_disjoint_rules_skip_distant_pairs_on_either_axis(axis, monkeypatch):
    boxes = [(10, y, 110, y + 1) for y in range(0, 900, 3)]
    if axis == 0:
        boxes = [(y0, x0, y1, x1) for x0, y0, x1, y1 in boxes]
    shapes = [Fill({"bbox": box}) for box in boxes]
    original = Collection._group_neighbors
    calls = []

    def grouped(self, fn, chosen, **kwargs):
        def counted(a, b):
            calls.append((a, b))
            return fn(a, b)
        assert chosen == axis
        return original(self, counted, chosen, **kwargs)

    monkeypatch.setattr(Collection, "_group_neighbors", grouped)
    assert Shapes._merge_shapes(shapes) == shapes
    assert not calls

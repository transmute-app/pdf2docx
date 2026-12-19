"""Table classification must survive disk, worker and nested layout restores."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest

from pdf2docx import Converter
from pdf2docx.common.share import BlockType
from pdf2docx.table.TableBlock import TableBlock
from pdf2docx.shape.Shape import Stroke


SAMPLE = Path(__file__).parent / "samples" / "demo-table.pdf"


@pytest.mark.parametrize("worker", [False, True])
def test_restored_tables_still_obey_the_extraction_filter(tmp_path, worker):
    with Converter(SAMPLE) as converter:
        converter.parse()
        expected = converter.pages[0].extract_tables(extract_stream_table=False)
        all_tables = converter.pages[0].extract_tables(extract_stream_table=True)
        assert len(all_tables) > len(expected) > 0
        converter.serialize(tmp_path / "layout.json")

    with Converter(SAMPLE) as restored:
        if worker:
            restored.convert(BytesIO(), multi_processing=True, cpu_count=1)
        else:
            restored.deserialize(tmp_path / "layout.json")
        page = restored.pages[0]
        assert page.extract_tables(extract_stream_table=False) == expected
        assert page.extract_tables(extract_stream_table=True) == all_tables


def test_nested_table_kind_round_trip():
    with Converter(SAMPLE.with_name("demo-table-nested.pdf")) as pdf:
        pdf.parse()
        outer = pdf.pages[0].sections[-1][0].blocks[0]
        outer[1][1].blocks[0].set_stream_table_block()
        data = outer.store()
    restored = TableBlock(data)
    assert restored.is_lattice_table_block
    nested = restored[1][1].blocks[0]
    assert nested.is_stream_table_block
    assert nested.store()["type"] == BlockType.STREAM_TABLE.value


def test_restore_does_not_consume_serialized_geometry():
    with Converter(SAMPLE) as pdf:
        pdf.parse()
        data = pdf.store()
    snapshot = deepcopy(data)
    for _ in range(2):
        with Converter(SAMPLE) as restored:
            restored.restore(data)
            assert data == snapshot


def test_restore_preserves_clipped_rule_endpoints():
    original = Stroke({"width": 1}).update_bbox((55, 120, 540, 121))
    data = original.store()
    assert Stroke(data).store() == data
    # A fresh drawing still needs its bounds calculated from the centerline.
    new = Stroke({"start": [55, 120], "end": [540, 120], "width": 1})
    assert tuple(new.bbox) == (54.5, 119.5, 540.5, 120.5)

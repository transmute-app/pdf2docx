"""The frontier of a dense layout group is bounded by its element count."""

from collections import deque

import pytest

from pdf2docx.common import algorithm


@pytest.mark.parametrize("size", [1, 25, 256])
def test_dense_graph_queues_each_element_once(size, monkeypatch):
    queued = []

    class TrackedQueue(deque):
        def __init__(self, values=()):
            super().__init__(values)
            queued.extend(self)

        def append(self, value):
            queued.append(value)
            super().append(value)

    monkeypatch.setattr(algorithm, "deque", TrackedQueue)
    # Include cycles, self references and repeated edges.
    graph = [list(range(size)) + [i, 0] for i in range(size)]
    assert algorithm.graph_bfs(graph) == [set(range(size))]
    assert queued == list(range(size))


def test_visit_order_preserves_first_discovery_across_ties():
    graph = [[3, 2], [2, 3], [0, 1, 4], [0, 1], [2], [], [7], [6]]
    assert list(algorithm._graph_bfs_from_node(graph, 0)) == [0, 3, 2, 1, 4]
    assert algorithm.graph_bfs(graph) == [{0, 1, 2, 3, 4}, {5}, {6, 7}]
    assert algorithm.graph_bfs([]) == []

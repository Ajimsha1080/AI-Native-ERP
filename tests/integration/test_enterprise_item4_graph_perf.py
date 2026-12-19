"""Tests for Item 4: O(1) edge deduplication in graph_rag.py and fast 20,000-chunk indexing."""

import time
from uuid import uuid4

from packages.rag.graph_rag import GraphRAGEngine, RelationEdge


def test_graph_rag_add_edge_uses_dict_keyed_by_triple():
    engine = GraphRAGEngine()
    tid = f"t-{uuid4().hex[:8]}"
    e1 = RelationEdge(source_id="VENDOR:A", target_id="CONTRACT:C1", relation_type="BOUND_BY", tenant_id=tid)
    e2 = RelationEdge(source_id="VENDOR:A", target_id="CONTRACT:C1", relation_type="BOUND_BY", tenant_id=tid, chunk_id="ch-2")

    saved1 = engine.kg.add_edge(e1)
    saved2 = engine.kg.add_edge(e2)
    assert saved1.id == saved2.id
    assert saved2.weight > 1.0
    assert hasattr(engine.kg, "_edge_keys"), "TenantKnowledgeGraph must maintain an O(1) _edge_keys index"
    assert engine.kg._edge_keys[tid][("VENDOR:A", "CONTRACT:C1", "BOUND_BY")] == saved1.id


def test_graph_rag_20k_chunks_under_60s():
    engine = GraphRAGEngine()
    tid = f"perf-{uuid4().hex[:8]}"
    start = time.perf_counter()
    for i in range(20_000):
        engine.index_chunk(
            chunk_id=f"c-{i}",
            content=f"Vendor Acme{i % 200} issued PO-{1000 + (i % 500)} referencing INV-{2000 + (i % 500)} under MSA-{i % 50} Clause {i % 10}.",
            tenant_id=tid,
        )
    elapsed = time.perf_counter() - start
    assert elapsed < 60.0, f"Indexing 20,000 chunks took {elapsed:.2f}s (target < 60s)"

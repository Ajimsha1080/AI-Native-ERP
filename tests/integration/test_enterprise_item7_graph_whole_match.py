"""Tests for Item 7: graph retrieval matches whole names/identifiers, not substrings."""

from packages.rag.graph_rag import EntityNode, EntityType, GraphRAGEngine


def test_vacation_query_does_not_match_vendor_contract_substring():
    engine = GraphRAGEngine()
    tid = "tenant-item7"
    engine.kg.add_node(
        EntityNode(
            id="VENDOR:DAYBREAK_VACATIONS",
            name="Daybreak Vacations",
            entity_type=EntityType.VENDOR.value,
            tenant_id=tid,
            chunk_ids=["vendor-contract-1"],
        )
    )
    engine.kg.add_node(
        EntityNode(
            id="CONTRACT:MSA-999",
            name="MSA-999",
            entity_type=EntityType.CONTRACT.value,
            tenant_id=tid,
            chunk_ids=["vendor-contract-1"],
        )
    )

    # Short/partial words in a question must NOT match a vendor contract
    assert engine.kg.find_node_by_name("day", tid) is None
    assert engine.kg.find_node_by_name("vacation", tid) is None
    assert engine.kg.find_node_by_name("MSA", tid) is None
    assert engine.kg.find_node_by_name("How many vacation days do I have?", tid) is None

    res = engine.retrieve_graph_context("How many vacation days do I have?", tenant_id=tid)
    assert "vendor-contract-1" not in res.connected_chunk_ids

    # Exact whole name / identifier still matches
    assert engine.kg.find_node_by_name("Daybreak Vacations", tid) is not None
    assert engine.kg.find_node_by_name("MSA-999", tid) is not None

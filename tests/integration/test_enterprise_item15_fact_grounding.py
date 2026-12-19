"""Tests for Item 15: verify_fact_grounding flags EVERY unmatched number."""

from packages.security.guardrails import guardrails


def test_verify_fact_grounding_flags_single_and_short_unmatched_numbers():
    # Single unmatched 2-digit number must be flagged
    res_short = guardrails.verify_fact_grounding(
        {
            "content": "Employees receive 45 vacation days.",
            "evidence": "Employees receive 20 vacation days.",
            "sources": ["policy.pdf"],
        }
    )
    assert res_short["hallucination_flag"] is True
    assert res_short["numeric_facts_verified"] is False
    assert "45" in res_short["unmatched_numbers"]

    # Equivalent formatted numbers ($1,250.00 vs 1250) must be accepted
    res_ok = guardrails.verify_fact_grounding(
        {
            "content": "Total due is $1,250.00.",
            "evidence": "Invoice INV-1 amount 1250.",
            "sources": ["inv.pdf"],
        }
    )
    assert res_ok["hallucination_flag"] is False
    assert res_ok["numeric_facts_verified"] is True
    assert res_ok["unmatched_numbers"] == []

"""Tests for Item 5: Unicode-aware matching in grounding.py, bm25.py, and pipeline.py."""

from packages.rag.bm25 import BM25Retriever
from packages.rag.grounding import (
    Passage,
    check_claims,
    content_words,
    normalize_digits,
    numbers_in,
    split_sentences,
)


def test_unicode_digits_and_danda_sentence_splitting():
    assert normalize_digits("₹१,२५०.५०") == "₹1,250.50"
    assert normalize_digits("١٢٣٤") == "1234"
    assert normalize_digits("௨௦௨௬") == "2026"

    nums_hi = numbers_in("कुल राशि ₹१,२५० है।")
    assert any(float(k) == 1250.0 for k in nums_hi)

    sents = split_sentences("भुगतान ३० दिनों में देय है। देरी पर शुल्क लगेगा।")
    assert len(sents) == 2


def test_unicode_bm25_hindi_tamil_arabic_german_english():
    docs = [
        {"id": "hi", "content": "वार्षिक अवकाश नीति के अनुसार कर्मचारियों को २० दिन की छुट्टी मिलती है।", "tenant_id": "t1"},
        {"id": "ta", "content": "ஆண்டு விடுமுறை கொள்கையின்படி ஊழியர்களுக்கு 20 நாட்கள் விடுமுறை கிடைக்கும்.", "tenant_id": "t1"},
        {"id": "ar", "content": "وفقاً لسياسة الإجازة السنوية يحصل الموظف على ٢٠ يوماً.", "tenant_id": "t1"},
        {"id": "de", "content": "Gemäß der Urlaubsrichtlinie erhalten Beschäftigte 30 Urlaubstage pro Jahr.", "tenant_id": "t1"},
        {"id": "en", "content": "Employees receive 20 annual vacation days per policy.", "tenant_id": "t1"},
    ]
    bm25 = BM25Retriever()
    bm25.index_documents(docs)

    assert bm25.search("अवकाश नीति", top_k=1, tenant_id="t1")[0][0]["id"] == "hi"
    assert bm25.search("விடுமுறை கொள்கையின்படி", top_k=1, tenant_id="t1")[0][0]["id"] == "ta"
    assert bm25.search("الإجازة السنوية", top_k=1, tenant_id="t1")[0][0]["id"] == "ar"
    assert bm25.search("Urlaubsrichtlinie Beschäftigte", top_k=1, tenant_id="t1")[0][0]["id"] == "de"
    assert bm25.search("vacation policy", top_k=1, tenant_id="t1")[0][0]["id"] == "en"


def test_unicode_grounding_accepts_supported_and_rejects_unsupported():
    # Hindi with Devanagari digits (२० == 20)
    hi_p = [Passage(index=1, title="नीति", content="कर्मचारियों को २० दिन की वार्षिक छुट्टी मिलती है।")]
    hi_ok, _ = check_claims("कर्मचारियों को 20 दिन की वार्षिक छुट्टी मिलती है [1]।", hi_p, use_model=False)
    assert hi_ok and hi_ok[0].supported is True
    hi_bad, _ = check_claims("कर्मचारियों को 99 दिन की वार्षिक छुट्टी मिलती है [1]।", hi_p, use_model=False)
    assert hi_bad and hi_bad[0].supported is False

    # German with umlauts
    de_p = [Passage(index=1, title="Richtlinie", content="Beschäftigte erhalten 30 Urlaubstage pro Jahr.")]
    de_ok, _ = check_claims("Beschäftigte erhalten 30 Urlaubstage pro Jahr [1].", de_p, use_model=False)
    assert de_ok and de_ok[0].supported is True
    de_bad, _ = check_claims("Beschäftigte erhalten 90 Urlaubstage pro Jahr [1].", de_p, use_model=False)
    assert de_bad and de_bad[0].supported is False

    # Tamil combining marks preserved
    ta_words = content_words("விடுமுறை கொள்கை 20")
    assert "விடுமுறை" in ta_words
    assert "கொள்கை" in ta_words

    # Arabic supported vs unsupported
    ar_p = [Passage(index=1, title="سياسة", content="يحصل الموظف على ٢٠ يوماً من الإجازة السنوية.")]
    ar_ok, _ = check_claims("يحصل الموظف على 20 يوماً من الإجازة السنوية [1].", ar_p, use_model=False)
    assert ar_ok and ar_ok[0].supported is True
    ar_bad, _ = check_claims("يحصل الموظف على 45 يوماً من الإجازة السنوية [1].", ar_p, use_model=False)
    assert ar_bad and ar_bad[0].supported is False

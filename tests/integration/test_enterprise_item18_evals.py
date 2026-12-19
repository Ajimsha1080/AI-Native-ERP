"""Tests for Item 18: evals/ runner and 20 multilingual samples (offline, no real LLM)."""

from pathlib import Path

from evals.runner import load_samples, run_eval


def test_evals_runner_has_20_samples_and_reports_outcomes():
    samples_path = Path("evals/samples.jsonl")
    samples = load_samples(samples_path)
    assert len(samples) == 20

    report = run_eval(samples_path, use_model=False)
    assert report["total"] == 20
    assert report["use_model"] is False
    assert report["correct"] + report["wrong"] + report["wrongly_refused"] == 20
    assert report["correct"] >= 14, f"Unexpectedly low offline eval score: {report}"
    langs = {r["language"] for r in report["results"]}
    assert {"en", "hi", "ta", "ar", "de"}.issubset(langs)

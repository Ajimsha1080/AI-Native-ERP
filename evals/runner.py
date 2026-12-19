"""
Offline/online RAG evaluation runner.

Reads JSONL samples (id, language, question, expected, should_refuse, sources) and
reports correct, wrong, and wrongly_refused counts. Calls a real LLM ONLY when
`use_model=True` (CLI `--use-model`).
"""

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from packages.rag.grounding import (
    NO_EVIDENCE,
    Passage,
    check_claims,
    extract_answer,
    is_no_evidence,
    normalize_digits,
)


def load_samples(path: Path) -> List[Dict[str, Any]]:
    samples: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            samples.append(json.loads(line))
    return samples


def _answer_sample(sample: Dict[str, Any], passages: List[Passage], use_model: bool) -> str:
    if not use_model:
        return extract_answer(sample["question"], passages)
    from packages.ai.litellm_gateway import litellm_gateway

    context = "\n\n".join(f"[{p.index}] {p.title}\n{p.content}" for p in passages)
    resp = litellm_gateway.completion(
        messages=[
            {
                "role": "system",
                "content": (
                    f"Answer using ONLY the provided sources with [n] citations. "
                    f"If the sources do not answer the question, reply with exactly: {NO_EVIDENCE}."
                ),
            },
            {"role": "user", "content": f"Sources:\n{context}\n\nQuestion: {sample['question']}"},
        ],
        max_tokens=300,
    )
    return (resp.choices[0].message.content or "").strip()


def run_eval(samples_path: Path, use_model: bool = False) -> Dict[str, Any]:
    samples = load_samples(samples_path)
    correct = wrong = wrongly_refused = 0
    results: List[Dict[str, Any]] = []

    for sample in samples:
        passages = [
            Passage(index=i + 1, title=s.get("title", ""), content=s.get("content", ""))
            for i, s in enumerate(sample.get("sources") or [])
        ]
        answer = _answer_sample(sample, passages, use_model=use_model)
        refused = is_no_evidence(answer)
        expected = str(sample.get("expected") or "").strip()
        should_refuse = bool(sample.get("should_refuse", False))

        if should_refuse:
            outcome = "correct" if refused else "wrong"
        elif refused:
            outcome = "wrongly_refused"
        else:
            claims, _ = check_claims(answer, passages, question=sample["question"], use_model=False)
            norm_ans = normalize_digits(answer).lower()
            norm_exp = normalize_digits(expected).lower()
            exp_hit = (not norm_exp) or (norm_exp in norm_ans)
            grounded = bool(claims) and all(c.supported for c in claims)
            outcome = "correct" if (exp_hit and grounded) else "wrong"

        if outcome == "correct":
            correct += 1
        elif outcome == "wrongly_refused":
            wrongly_refused += 1
        else:
            wrong += 1

        results.append({
            "id": sample.get("id"),
            "language": sample.get("language"),
            "outcome": outcome,
            "refused": refused,
            "should_refuse": should_refuse,
            "answer": answer,
        })

    return {
        "total": len(samples),
        "correct": correct,
        "wrong": wrong,
        "wrongly_refused": wrongly_refused,
        "use_model": use_model,
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run RAG evaluation suite.")
    parser.add_argument("--file", default="evals/samples.jsonl", help="Path to JSONL evaluation samples.")
    parser.add_argument("--use-model", action="store_true", help="Explicitly opt in to calling a real LLM.")
    args = parser.parse_args()
    report = run_eval(Path(args.file), use_model=args.use_model)
    print(
        f"Total: {report['total']} | Correct: {report['correct']} | "
        f"Wrong: {report['wrong']} | Wrongly refused: {report['wrongly_refused']}"
    )

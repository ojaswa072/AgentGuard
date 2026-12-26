from typing import Any

from db.models import BenchmarkItem, Run

from .base import EvaluationResult, Evaluator


def _extract_doc_ids(raw: Any) -> set[int]:
    if not isinstance(raw, (list, tuple)):
        return set()
    return {item for item in raw if isinstance(item, int) and not isinstance(item, bool)}


class RetrievalEvaluator(Evaluator):
    """Deterministic evaluator scoring retrieved document IDs against relevant_doc_ids."""

    metric_name = "retrieval_relevance"
    is_llm_judge = False

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        retrieved: set[int] = set()
        for span in run.spans or []:
            if span.span_type != "retrieval":
                continue
            attrs = span.attributes
            if not isinstance(attrs, dict):
                continue
            retrieved.update(_extract_doc_ids(attrs.get("gen_ai.retrieval.doc_ids")))

        relevant = _extract_doc_ids(item.relevant_doc_ids)

        if not relevant and not retrieved:
            score = 1.0
            rationale = "No relevant documents expected and none retrieved"
        elif not relevant and retrieved:
            score = 0.0
            rationale = (
                f"No relevant documents expected, but retrieved {sorted(retrieved)}"
            )
        elif relevant and not retrieved:
            score = 0.0
            rationale = (
                f"No documents retrieved for expected relevant IDs {sorted(relevant)}"
            )
        else:
            overlap = len(retrieved & relevant)
            precision = overlap / len(retrieved)
            recall = overlap / len(relevant)
            score = (precision + recall) / 2
            rationale = (
                f"overlap={overlap}, retrieved={sorted(retrieved)}, "
                f"relevant={sorted(relevant)}, precision={precision:.4f}, recall={recall:.4f}"
            )

        return {
            "metric_name": self.metric_name,
            "score": score,
            "rationale": rationale,
            "is_llm_judge": self.is_llm_judge,
            "judge_model": None,
        }

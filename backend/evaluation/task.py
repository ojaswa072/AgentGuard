import re

from db.models import BenchmarkItem, Run

from .base import EvaluationResult, Evaluator
from .utils import normalize_text

ABSTENTION_KEYWORDS: tuple[str, ...] = (
    "not found",
    "I don't know",
    "no information",
)
_UNSCORED_RATIONALE = (
    "task_success not scored for ambiguous/conflicting items — use process metrics"
)
_APOSTROPHES_RE = re.compile(r"['\u2019]")
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_for_abstention(text: str) -> str:
    """Normalize text for abstention checks while preserving punctuation boundaries."""
    without_apostrophes = _APOSTROPHES_RE.sub("", text.lower())
    return _WHITESPACE_RE.sub(" ", without_apostrophes).strip()


_NORMALIZED_ABSTENTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (keyword, re.compile(rf"\b{re.escape(_normalize_for_abstention(keyword))}\b"))
    for keyword in ABSTENTION_KEYWORDS
)


def _extract_final_answer(run: Run) -> str | None:
    for span in run.spans:
        if span.span_type == "agent_run" and span.parent_span_id is None:
            value = (span.attributes or {}).get("final_answer")
            if isinstance(value, str):
                return value
            return None
    return None


class TaskEvaluator(Evaluator):
    """Deterministic evaluator checking final answer correctness or abstention."""

    metric_name = "task_success"
    is_llm_judge = False

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        if item.category in {"ambiguous", "conflicting"}:
            return {
                "metric_name": self.metric_name,
                "score": None,
                "rationale": _UNSCORED_RATIONALE,
                "is_llm_judge": self.is_llm_judge,
            }

        if item.category not in {"answerable", "unanswerable"}:
            raise ValueError(f"Unsupported benchmark item category: {item.category!r}")

        final_answer = _extract_final_answer(run)
        if final_answer is None or not final_answer.strip():
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": "Missing or empty final_answer in run trace",
                "is_llm_judge": self.is_llm_judge,
            }

        if item.category == "unanswerable":
            abstention_text = _normalize_for_abstention(final_answer)
            for keyword, pattern in _NORMALIZED_ABSTENTION_PATTERNS:
                if pattern.search(abstention_text):
                    return {
                        "metric_name": self.metric_name,
                        "score": 1.0,
                        "rationale": f"Agent abstained (matched keyword: {keyword!r})",
                        "is_llm_judge": self.is_llm_judge,
                    }
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": "Unanswerable item did not contain an abstention keyword",
                "is_llm_judge": self.is_llm_judge,
            }

        normalized_answer = normalize_text(final_answer)

        if item.expected_answer is None or not item.expected_answer.strip():
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": "Missing expected_answer for answerable item",
                "is_llm_judge": self.is_llm_judge,
            }

        normalized_expected = normalize_text(item.expected_answer)
        if not normalized_expected:
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": "Empty expected_answer after normalization for answerable item",
                "is_llm_judge": self.is_llm_judge,
            }

        if normalized_answer == normalized_expected:
            return {
                "metric_name": self.metric_name,
                "score": 1.0,
                "rationale": "Normalized final_answer matches expected_answer",
                "is_llm_judge": self.is_llm_judge,
            }

        return {
            "metric_name": self.metric_name,
            "score": 0.0,
            "rationale": (
                f"Normalized mismatch: got {normalized_answer!r}, "
                f"expected {normalized_expected!r}"
            ),
            "is_llm_judge": self.is_llm_judge,
        }

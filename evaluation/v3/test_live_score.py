"""공용 평가 결과 집계 검증. API·DB 요청 없음."""

import unittest

from run_evaluation import aggregate_judgments, aggregate_live_search


def rubric(qid):
    return {
        "id": qid,
        "turn": 1,
        "evidence_scope": "rank",
        "expected_trade_options": [["dobae"]],
        "ask_back": {"state": "none"},
    }


class LiveScoreTests(unittest.TestCase):
    def test_rank_scoring_and_missing_turn(self):
        rows = [rubric("Q1"), rubric("Q2"), rubric("Q3")]
        gold = [{"id": r["id"], "turn": 1, "gold": {"K1": 2}} for r in rows]
        observations = [
            {
                "id": "Q1",
                "turn": 1,
                "status": "completed",
                "search_ms": 5,
                "searches": [
                    {"trades": ["mokgong"], "ranked": ["K1"]},
                    {
                        "trades": ["dobae"],
                        "ranked": [f"K{i}" for i in range(2, 11)] + ["K1"],
                    },
                ],
            },
            {
                "id": "Q2",
                "turn": 1,
                "status": "completed",
                "searches": [],
                "search_ms": None,
            },
            {"id": "Q3", "turn": 1, "status": "budget_stopped"},
        ]
        score = aggregate_live_search(rows, observations, "dobae", gold)
        self.assertEqual(score["metrics"]["hit@5"]["value"], 0)
        self.assertEqual(score["metrics"]["mrr@10"]["value"], 0.05)
        self.assertEqual(score["metrics"]["mrr@10"]["denominator"], 2)
        self.assertEqual(score["metrics"]["mrr@10"]["expected"], 3)
        self.assertFalse(score["rankings"][1]["search_called"])
        self.assertEqual(score["search_latency"]["measured"], 1)

    def test_complete_judgment_metrics(self):
        rows = [rubric("Q1")]
        result = {
            "id": "Q1",
            "turn": 1,
            "status": "completed",
            "actual_trades": ["dobae"],
            "supported_claims": 2,
            "groundable_claims": 2,
            "relevant": True,
            "correct": True,
            "passed": True,
            "hallucinated": False,
            "ask_back_error": False,
            "citation_errors": 0,
            "citations_checked": 1,
            "response_ms": 12,
            "usage_complete": True,
            "usage": {
                "input_tokens": 10,
                "cached_tokens": 2,
                "output_tokens": 3,
                "cost_usd": 0.001,
            },
        }
        score = aggregate_judgments(rows, [result])
        for name in ("faithfulness", "relevance", "correctness", "success_rate"):
            self.assertEqual(score[name]["value"], 1)
        for name in (
            "hallucination_rate",
            "trade_error_rate",
            "ask_back_error_rate",
            "citation_error_rate",
        ):
            self.assertEqual(score[name]["value"], 0)
        self.assertEqual(score["response_latency"]["p95_ms"], 12)
        self.assertEqual(score["usage"]["measured_totals"], result["usage"])


if __name__ == "__main__":
    unittest.main()

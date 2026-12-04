import json
from pathlib import Path

root = Path(__file__).resolve().parents[3]
p = (
    root
    / json.loads(
        (root / "evaluation/v3/.cache/web-latest.json").read_text(encoding="utf-8")
    )["run_dir"]
)
assert (
    not (p / "raw-complete.jsonl").exists() and not (p / "judgments.jsonl").exists()
), "기존 결과 덮어쓰기 금지"
assert (p / "postflight.json").exists(), "사후 확인을 먼저 실행하세요."
x = json.loads((p / "observations.json").read_text(encoding="utf-8"))
pre = json.loads((p / "preflight.json").read_text(encoding="utf-8"))
tags = pre["model"]["trades"]
out = []
for o in x:
    a = o["analysis"]
    d = o["done"]
    u = a["usage_diagnostics"]
    i, n = o["id"].split("/")
    searches = []
    for s in a["searches"]:
        searches.append(
            {
                "trades": s.get("trades", []),
                "query": s["query"],
                "k": s["actual_k"],
                "ranked": [c["ref"] for c in (s.get("top10") or s["candidates"])],
                "retained": s.get("retained", []),
                "used": [c["ref"] for c in s["candidates"] if c.get("used")],
                "elapsed_ms": s["elapsed_ms"],
                "enough": s["enough"],
            }
        )
    out.append(
        {
            "id": i,
            "turn": int(n),
            "question": o["text"],
            "status": "completed",
            "request": o["request"],
            "chat_id": d["chat_id"],
            "rev": d["rev"],
            "mode": d["mode"],
            "route": d["route"],
            "answer": d["answer"],
            "public_answer": d["answer"],
            "analysis": a,
            "local_analysis": a,
            "actual_trades": [tags.get(t, t) for t in a["handlers"]],
            "searches": searches,
            "search_ms": sum(s["elapsed_ms"] for s in searches)
            if searches and all(s["elapsed_ms"] is not None for s in searches)
            else None,
            "response_ms": o["browser_ms"],
            "response_timings": o["response_timings"],
            "server_ms": a["server_ms"],
            "usage_complete": u["usage_complete"],
            "cost_complete": u["cost_complete"],
            "usage": u["usage"],
            "calls": u["calls"],
            "data_fingerprint": pre["gold"]["data_fingerprint"],
        }
    )
(p / "raw-complete.jsonl").write_text(
    "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in out), encoding="utf-8"
)
print("정규화", len(out))

sys_path = str(root / "evaluation/v3")
import sys

sys.path.insert(0, sys_path)
import run_evaluation as e

rows = e.load_set(root / pre["questions"], root / pre["rubric"])
assert len(out) == len(rows)
judgments = [{**t, **o} for t, o in zip(e.judgment_template(rows), out, strict=True)]
with (p / "judgments.jsonl").open("x", encoding="utf-8") as stream:
    stream.writelines(json.dumps(o, ensure_ascii=False) + "\n" for o in judgments)
measurements = e.aggregate_judgments(rows, out)
measurements["live_search"] = e.aggregate_live_search(
    rows, out, pre["trade"], pre["gold"]["rankings"]
)
measurements["response_events"] = {
    k: e.latency([o["response_timings"][k] for o in out])
    for k in ["first_sse_ms", "first_answer_ms", "response_ms"]
}
with (p / "measurements.json").open("x", encoding="utf-8") as stream:
    json.dump(measurements, stream, ensure_ascii=False, indent=2)
print("시간·사용량·검색 집계 완료. 품질 판정은 judgments.jsonl에서 별도 채점.")

import hashlib
import json
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / "evaluation/v3"))
import run_evaluation as e

p = (
    root
    / json.loads(
        (root / "evaluation/v3/.cache/web-latest.json").read_text(encoding="utf-8")
    )["run_dir"]
)
pre = json.loads((p / "preflight.json").read_text(encoding="utf-8"))
rows = e.load_set(root / pre["questions"], root / pre["rubric"])
gold = e.run_db(pre["trade"], rows, "check")
changes = [
    f
    for f, h in pre["code_hashes"].items()
    if hashlib.sha256((root / f).read_bytes()).hexdigest() != h
]
assert not changes and gold == pre["gold"]
assert all(
    hashlib.sha256((root / f).read_bytes()).hexdigest() == h
    for f, h in pre["set_hashes"].items()
)
# 역할 모델 설정도 기존 사전 확인의 쿼리로 대조한다.
query = "from app.config import settings; from app.agent.llm import model_for; from app.agent.v3.trades import BY_CODE; import json; print(json.dumps({'app_env':settings.app_env,'live':settings.llm_live,'jev':settings.jev_enabled,'jev_model':settings.jev_model,'embedding':settings.openai_embedding_model,'roles':{r:model_for(r) for r in ['orchestrator','trade','quote_explanation','schedule']},'trades':{v.ko:k for k,v in BY_CODE.items()}},ensure_ascii=False))"
model_proc = subprocess.run(
    ["docker", "compose", "exec", "-T", "api", "python", "-c", query],
    cwd=root,
    capture_output=True,
    text=True,
    check=True,
)
assert json.loads(model_proc.stdout) == pre["model"], "역할 모델 설정 변경"
obs = json.loads((p / "observations.json").read_text(encoding="utf-8"))
ledger = json.loads((p / "budget.json").read_text(encoding="utf-8"))
assert (
    len(obs) == ledger["attempted_turns"] == pre["turn_count"]
    and not ledger["in_flight"]
    and not any(o["blocked"] for o in obs)
), "전체 평가 미완료·재전송 금지"
ledger.update(blocked=True, collection_complete=True)
(p / "budget.json").write_text(
    json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8"
)
refs = sorted(
    {
        s["ref"]
        for o in obs
        for sec in o["done"]["answer"]["sections"]
        for s in sec["sources"]
    }
)
source = """import asyncio,json,sys
from sqlalchemy import text
from app.db import SessionLocal,engine
from app.knowledge.repository import active_versions,chunk_rows
from app.knowledge.sources import assemble
async def main():
 refs=json.load(sys.stdin)
 async with SessionLocal() as s:
  await s.execute(text("SET TRANSACTION READ ONLY"))
  chunks,docs=assemble(await chunk_rows(s,await active_versions(s)))
  print(json.dumps({c.ref:{"text":c.text,"title":docs[c.doc].title} for c in chunks if c.ref in refs},ensure_ascii=False))
 await engine.dispose()
asyncio.run(main())
"""
r = subprocess.run(
    ["docker", "compose", "exec", "-T", "api", "python", "-c", source],
    input=json.dumps(refs),
    text=True,
    capture_output=True,
    check=True,
    cwd=root,
)
sources = json.loads(r.stdout)
assert set(sources) == set(refs)
(p / "cited-sources.json").write_text(
    json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8"
)
(p / "postflight.json").write_text(
    json.dumps(
        {
            "code_changes": changes,
            "gold_unchanged": True,
            "gold": gold,
            "cited_refs": refs,
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
print(
    json.dumps(
        {
            "code_changes": changes,
            "gold_unchanged": True,
            "cited_refs": refs,
            "source_count": len(sources),
        },
        ensure_ascii=False,
    )
)

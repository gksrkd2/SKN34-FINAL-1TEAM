"""승인된 비교 평가의 모델·자료·마운트·응답 상태를 읽기 전용으로 확인한다."""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parents[3]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--trade", default="dobae")
parser.add_argument("--budget", type=float, default=0.10)
args = parser.parse_args()
if not __import__("re").fullmatch(r"[a-z][a-z0-9_]*", args.trade):
    parser.error("공종 코드 형식이 올바르지 않습니다.")
if not 0 < args.budget < float("inf"):
    parser.error("양의 유한한 예산을 지정하세요.")
p = (
    root
    / "evaluation/v3/.cache"
    / f"{args.trade}-web-{datetime.now():%Y%m%d-%H%M%S-%f}"
)
folder = root / "evaluation/v3/trades" / args.trade
rubric = folder / (
    "stage2-baseline-rubric-v2.jsonl"
    if args.trade == "dobae"
    else "stage2-baseline-rubric.jsonl"
)
sys.path.insert(0, str(root / "evaluation/v3"))
import run_evaluation as e

assert not (p / "observations.json").exists()
rows = e.load_set(folder / "stage2-baseline.jsonl", rubric)
gold = e.run_db(args.trade, rows, "check")
source = "from app.config import settings; from app.agent.llm import model_for; from app.agent.v3.trades import BY_CODE; import json; print(json.dumps({'app_env':settings.app_env,'live':settings.llm_live,'jev':settings.jev_enabled,'jev_model':settings.jev_model,'embedding':settings.openai_embedding_model,'roles':{r:model_for(r) for r in ['orchestrator','trade','quote_explanation','schedule']},'trades':{v.ko:k for k,v in BY_CODE.items()}},ensure_ascii=False))"


def docker(source, data=None):
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "api", "python", "-c", source],
        input=data,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        cwd=root,
    )
    return json.loads(r.stdout)


model = docker(source)
assert model["app_env"] == "local" and model["live"], (
    "로컬 API의 기존 LLM 실행 설정을 확인하세요."
)
hashes = {
    f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
    for d in ["backend/app", "frontend/components/secretary", "frontend/lib"]
    for f in (root / d).rglob("*")
    if f.is_file() and f.suffix in [".py", ".md", ".tsx", ".ts", ".css"]
}
sets = {
    f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
    for f in [folder / "stage2-baseline.jsonl", rubric]
}
mounted = docker(
    "import json,hashlib,sys; from pathlib import Path; paths=json.load(sys.stdin); print(json.dumps({p:hashlib.sha256((Path('/app')/p.removeprefix('backend/')).read_bytes()).hexdigest() for p in paths}))",
    json.dumps({k: v for k, v in hashes.items() if "/specialists/" in k}),
)
assert all(hashes[k] == v for k, v in mounted.items())
health = docker(
    "import json,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8000/health/live',timeout=3); print(json.dumps({'status':r.status}))"
)
assert health["status"] == 200
# 기존 시험 고객의 프로젝트만 읽는다. 다른 고객의 프로젝트로 대체하지 않는다.
project = docker("""import asyncio,json
from sqlalchemy import text
from app.db import SessionLocal,engine
async def main():
 async with SessionLocal() as session:
  await session.execute(text('SET TRANSACTION READ ONLY'))
  row = (await session.execute(text("SELECT p.id FROM projects p JOIN users u ON u.id=p.owner_id WHERE u.email='customer@mitjip.local' AND u.role='customer' AND u.status='active' ORDER BY p.created_at,p.id LIMIT 1"))).first()
  print(json.dumps({'project_id':str(row[0]) if row else None}))
 await engine.dispose()
asyncio.run(main())
""")
assert project["project_id"], (
    "기존 시험 고객 customer@mitjip.local의 프로젝트가 필요합니다."
)
port = (
    subprocess.run(
        ["docker", "compose", "port", "web", "3000"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    .stdout.strip()
    .splitlines()[0]
    .rsplit(":", 1)[1]
)
p.mkdir(parents=True, exist_ok=False)
pre = {
    "trade": args.trade,
    "gold": gold,
    "model": model,
    "code_hashes": hashes,
    "set_hashes": sets,
    "questions": (folder / "stage2-baseline.jsonl").relative_to(root).as_posix(),
    "rubric": rubric.relative_to(root).as_posix(),
    "mounted_code_matches": True,
    "health": health,
    "base_url": f"http://localhost:{port}",
    "project_id": project["project_id"],
    "email": "customer@mitjip.local",
    "screen": "vendors",
    "question_count": len({r["id"] for r in rows}),
    "turn_count": len(rows),
    "pricing": "기존 고정 요율 및 공급자 보고 기반 추정. 현재 단가/실제 청구액/강제 상한이 아님.",
}
(p / "preflight.json").write_text(
    json.dumps(pre, ensure_ascii=False, indent=2), encoding="utf-8"
)
(p / "budget.json").write_text(
    json.dumps(
        {
            "attempted_turns": 0,
            "cost_usd": 0,
            "blocked": False,
            "in_flight": None,
            "max_total_attempts": len(rows),
            "budget_stop_usd": args.budget,
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
commands = [{"op": "get", "path": f"/api/projects/{project['project_id']}"}]
for row in rows:
    if row["turn"] == 1:
        commands.append({"op": "new"})
    commands.append(
        {
            "op": "turn",
            "id": f"{row['id']}/{row['turn']}",
            "text": row["question"],
            "box": "재재에게 물을 말",
        }
    )
commands.append({"op": "stop"})
(p / "commands.jsonl").write_text(
    "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in commands),
    encoding="utf-8",
)
(root / "evaluation/v3/.cache/web-latest.json").write_text(
    json.dumps({"run_dir": p.relative_to(root).as_posix()}), encoding="utf-8"
)
print(
    json.dumps(
        {
            "ready": True,
            "questions": pre["question_count"],
            "turns": len(rows),
            "active_datasets": gold["active_datasets"],
            "chunks": gold["chunks"],
            "run_dir": p.relative_to(root).as_posix(),
            "budget_stop_usd": args.budget,
            "paid_calls": 0,
        },
        ensure_ascii=False,
    )
)

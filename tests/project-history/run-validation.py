"""Synthetic local records and synchronization payloads; no Linear writes."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/project-history.py"


def scenario(root):
    def run(*args, fail=False):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root,
                                text=True, capture_output=True)
        assert bool(result.returncode) == fail, (args, result.stderr)
        return result.stderr if fail else json.loads(result.stdout)

    def write(value):
        (root / "input.json").write_text(json.dumps(value))
        return run("record", "input.json")

    original = root / "evidence.md"
    original.write_text("Synthetic decision, review and test evidence.")
    a = dict(linear_id="EX-245", track="LITE", version="a" * 40,
             occurred_at="2026-12-09T00:00:00Z", source_path=original.name, actor="fixture",
             summary="Example\u2028receipt\u2029with\u0085Unicode", visibility="linear", source_url="https://example.org/evidence")
    req = dict(a, event_id="rq-1", kind="OWNER_REQUEST", responsible="owner", decision_kind="SKIP_QA")
    merge = dict(req, event_id="rq-2", decision_kind="MERGE")
    assert write([req, merge]) == {"recorded": 2}
    assert write(req) == {"recorded": 0}
    assert run("render")["labels"][0]["pending"]
    skipped = dict(a, event_id="ok-1", kind="OWNER_DECISION", request_id="rq-1",
                   decision_kind="SKIP_QA", verdict="APPROVED")
    wrong = dict(skipped, version="b" * 40)
    (root / "input.json").write_text(json.dumps(wrong))
    assert "match one prior request" in run("record", "input.json", fail=True)
    write(skipped)
    assert [r["event_id"] for r in run("query", "--pending-owner", "--linear", "EX-245")] == ["rq-2"]
    assert run("render")["labels"][0]["pending"]
    run("ack", "label", "ok-1", "checked label present")
    pending = run("render")
    assert not pending["labels"] and len(pending["documents"]) == 3
    assert all("evidence.md" not in d["entry"] for d in pending["documents"])
    # Lost document response: Master checks the remote marker before writing a receipt.
    marker = pending["documents"][-1]["marker"]
    simulated_remote = "Human content\n" + pending["documents"][-1]["entry"]
    assert simulated_remote.count(marker) == 1
    run("ack", "document", "ok-1", "checked one marker")
    final = dict(skipped, event_id="ok-2", request_id="rq-2", decision_kind="MERGE")
    write(final)
    assert not run("query", "--pending-owner")
    assert not run("render")["labels"][0]["pending"]
    assert "ok-1" not in [d["event_id"] for d in run("render")["documents"]]
    run("ack", "label", "ok-2", "checked label absent")
    assert not run("render")["labels"]
    assert not run("render", "--reconcile-labels")["labels"][0]["pending"]
    assert "stale label update" in run("ack", "label", "ok-1", "outdated write", fail=True)
    assert not run("render")["labels"][0]["pending"]
    old = run("query", "--linear", "EX-245")
    expected = run("render")
    db = root / ".padf-history.sqlite"
    db.unlink()
    assert run("rebuild") == {"rebuilt": 4}
    assert old == run("query", "--version", "a" * 40) and expected == run("render")
    invalid = dict(a, event_id="bad", kind="PR_DELIVERY", linear_id="N/A")
    (root / "input.json").write_text(json.dumps(invalid))
    assert "linear_id" in run("record", "input.json", fail=True)
    ledger = root / "ledger.jsonl"
    raw = ledger.read_bytes()
    ledger.write_bytes(raw)
    assert "stale" in run("render", fail=True)
    run("rebuild")
    before = sha256(db.read_bytes()).hexdigest()
    original.write_text("tampered")
    assert "evidence changed" in run("rebuild", fail=True)
    assert before == sha256(db.read_bytes()).hexdigest()
    original.write_text("Synthetic decision, review and test evidence.")
    other = dict(a, track="FULL", visibility="local", kind="VERIFICATION")
    write([dict(other, event_id=f"load-{i}", linear_id=f"EX-{500+i}") for i in range(1000)])
    start = perf_counter()
    assert run("query", "--linear", "EX-245") == old
    task_ms = (perf_counter()-start)*1000
    start = perf_counter()
    assert run("query", "--version", "a" * 40)[:4] == old
    version_ms = (perf_counter()-start)*1000
    start = perf_counter()
    assert run("query", "--pending-owner") == []
    pending_ms = (perf_counter()-start)*1000
    print(f"PASS local history/rebuild/partial sync; 1004 events; CLI ms incl. startup: task {task_ms:.1f}, version {version_ms:.1f}, pending {pending_ms:.1f}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as path:
        scenario(Path(path))

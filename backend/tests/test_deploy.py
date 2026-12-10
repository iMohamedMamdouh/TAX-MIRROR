"""Phase 13 (deploy): uptime endpoints, Sentry PII scrubbing, corpus volume seeding, registry export,
and static checks on the production files (compose, Caddyfile, scripts)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import health as health_api
from app.core import monitoring
from app.knowledge.manifest import Manifest, SourceEntry, load_manifest, save_manifest
from app.knowledge.seed import seed_corpus
from app.main import app
from tests.test_conversation import db  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
NID = "29001011234567"  # synthetic
PHONE = "01012345678"  # synthetic

client = TestClient(app)


# ------------------------------------------------------------------ /health and /ready
@pytest.mark.parametrize("path", ["/health", "/api/health"])
def test_health_get_and_head(path):
    r = client.get(path)
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert client.head(path).status_code == 200  # UptimeRobot sends HEAD


def test_ready_ok():
    r = client.get("/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ready" and body["checks"] == {"database": "ok", "rules": "ok"}
    assert r.headers["cache-control"] == "no-store"
    assert client.head("/ready").status_code == 200


def test_ready_503_when_database_down(monkeypatch):
    class Broken:
        def __enter__(self):
            raise RuntimeError(f"connection refused for {NID}")

        def __exit__(self, *a):
            return False

    import app.core.db as core_db

    monkeypatch.setattr(core_db, "SessionLocal", lambda: Broken())
    r = client.get("/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["database"] == "fail"
    assert NID not in r.text


def test_ready_503_when_no_rules(monkeypatch):
    import app.rules.service as rules_service
    from app.rules.loader import RuleRegistry

    monkeypatch.setattr(rules_service, "get_registry", lambda: RuleRegistry())
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"]["rules"] == "empty"
    assert health_api.ReadyOut.model_validate(r.json()).status == "not_ready"


# ------------------------------------------------------------------ Sentry scrubbing
def _event() -> dict:
    return {
        "user": {"id": "1", "ip_address": "10.0.0.1", "email": "x@example.com"},
        "server_name": "vps-123",
        "request": {
            "method": "POST",
            "url": f"https://taxmirror.example.com/api/ask?q={NID}",
            "query_string": f"q={NID}",
            "data": {"text": f"رقمي القومي {NID} وموبايلي {PHONE}", "turnover": 1234567},
            "cookies": {"session": "abc"},
            "headers": {"Authorization": "Bearer secret-token", "Cookie": "a=b", "X-Forwarded-For": "1.2.3.4",
                        "Content-Type": "application/json"},
            "env": {"REMOTE_ADDR": "1.2.3.4"},
        },
        "exception": {"values": [{
            "type": "ValueError",
            "value": f"bad input: national id {NID}",
            "stacktrace": {"frames": [{
                "filename": "app/answer/estimate.py", "function": "estimate", "lineno": 42,
                "vars": {"turnover": "1234567", "text": NID},
                "context_line": f"    turnover = {NID}", "pre_context": ["x"], "post_context": ["y"],
            }]},
        }]},
        "logentry": {"message": "user said %s", "params": [PHONE], "formatted": f"user said {PHONE}"},
        "extra": {"question": f"call me {PHONE}", "nested": {"ids": [NID]}, "obj": object()},
        "tags": {"lang": "ar"},
        "breadcrumbs": {"values": [
            {"category": "log", "message": f"processing {NID}"},
            {"category": "httplib", "data": {"url": f"https://api.example.com/v1?key={NID}", "http.query": "k=1"}},
        ]},
    }


def test_scrub_event_removes_identity_and_pii():
    out = monitoring.scrub_event(_event(), {})
    blob = json.dumps(out, ensure_ascii=False, default=str)
    assert NID not in blob and PHONE not in blob
    assert "secret-token" not in blob and "1.2.3.4" not in blob and "1234567" not in blob
    assert "user" not in out and "server_name" not in out
    assert out["request"] == {"method": "POST", "url": "https://taxmirror.example.com/api/ask",
                              "headers": {"Content-Type": "application/json"}}
    frame = out["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert set(frame) == {"filename", "function", "lineno"}  # enough to fix the bug, nothing about the user
    assert out["exception"]["values"][0]["type"] == "ValueError"
    assert "params" not in out["logentry"]
    assert out["extra"]["obj"] == "[object]"
    crumbs = out["breadcrumbs"]["values"]
    assert crumbs[1]["data"] == {"url": "https://api.example.com/v1"}


def test_scrub_event_tolerates_minimal_events():
    assert monitoring.scrub_event({}, None) == {}
    assert monitoring.scrub_event({"message": f"x {NID}"})["message"].count(NID) == 0


def test_init_sentry_disabled_without_dsn(monkeypatch):
    called = []
    import sentry_sdk

    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: called.append(kw))
    assert monitoring.init_sentry("", "production") is False
    assert called == []


def test_init_sentry_options(monkeypatch):
    captured = {}
    import sentry_sdk

    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: captured.update(kw))
    assert monitoring.init_sentry("https://k@o0.ingest.sentry.io/1", "production", "abc123") is True
    assert captured["send_default_pii"] is False
    assert captured["include_local_variables"] is False
    assert captured["max_request_body_size"] == "never"
    assert captured["before_send"] is monitoring.scrub_event
    assert captured["before_breadcrumb"] is monitoring.scrub_breadcrumb
    assert captured["release"] == "abc123" and captured["environment"] == "production"


# ------------------------------------------------------------------ corpus volume seed
def _manifest(dir_: Path, entries: list[SourceEntry]) -> None:
    dir_.mkdir(parents=True, exist_ok=True)
    save_manifest(Manifest(version=1, note="n", sources=entries), dir_ / "sources.json")


def _entry(sid: str, version: int = 1, file: str | None = None, sha: str | None = None) -> SourceEntry:
    return SourceEntry(id=f"SRC-{sid}", title=sid, type="law", version=version, file=file, sha256=sha, status="collected")


def test_seed_corpus_merges_without_losing_uploads(tmp_path):
    src, dst = tmp_path / "image", tmp_path / "volume"
    (src / "transcripts").mkdir(parents=True)
    (src / "A.pdf").write_bytes(b"%PDF-a")
    (src / "B.pdf").write_bytes(b"%PDF-b2")
    (src / "C.pdf").write_bytes(b"%PDF-c-repo")
    (src / "transcripts" / "A.txt").write_text("reviewed", encoding="utf-8")
    _manifest(src, [_entry("A", 1, "A.pdf", "a"), _entry("B", 2, "B.pdf", "b2"), _entry("C", 1, "C.pdf", "c")])
    # The volume already has: B v1 (older), C v3 (uploaded on the server, newer), U (upload only).
    dst.mkdir()
    (dst / "B.pdf").write_bytes(b"%PDF-b1")
    (dst / "C.pdf").write_bytes(b"%PDF-c-upload")
    (dst / "U.pdf").write_bytes(b"%PDF-u")
    _manifest(dst, [_entry("B", 1, "B.pdf", "b1"), _entry("C", 3, "C.pdf", "c3"), _entry("U", 1, "U.pdf", "u")])

    r = seed_corpus(src, dst)
    assert r.added == ["SRC-A"] and r.updated == ["SRC-B"] and r.kept == ["SRC-C"]
    m = load_manifest(dst / "sources.json")
    assert {s.id[4:]: s.version for s in m.sources} == {"A": 1, "B": 2, "C": 3, "U": 1}
    assert (dst / "A.pdf").read_bytes() == b"%PDF-a"
    assert (dst / "B.pdf").read_bytes() == b"%PDF-b2"
    assert (dst / "C.pdf").read_bytes() == b"%PDF-c-upload"  # the newer upload is never overwritten
    assert (dst / "U.pdf").exists()
    assert (dst / "transcripts" / "A.txt").read_text(encoding="utf-8") == "reviewed"

    # Idempotent: a second run changes nothing.
    r2 = seed_corpus(src, dst)
    assert r2.added == [] and r2.updated == [] and r2.files_copied == 0


def test_seed_corpus_into_empty_volume_with_real_manifest(tmp_path):
    src = REPO / "backend" / "corpus"
    dst = tmp_path / "vol"
    r = seed_corpus(src, dst)
    shipped = load_manifest(src / "sources.json")
    assert len(r.added) == len(shipped.sources)
    for s in shipped.sources:
        if s.file and (src / s.file).is_file():
            assert (dst / s.file).is_file()
    shutil.rmtree(dst)


def test_seed_same_dir_is_noop(tmp_path):
    _manifest(tmp_path, [_entry("A")])
    assert seed_corpus(tmp_path, tmp_path).added == []


# ------------------------------------------------------------------ registry export (backup)
def test_export_workflow_empty(db):  # noqa: F811
    from app.updates.export_registry import export_workflow

    out = export_workflow(db)
    assert out["rules"] == [] and out["bracket_tables"] == [] and out["exported_at"]


# ------------------------------------------------------------------ production files
def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_prod_compose_keeps_database_private_and_restarts():
    text = _read("docker-compose.prod.yml")
    db_block = text.split("\n  db:\n", 1)[1].split("\n  backend:\n", 1)[0]
    assert "ports:" not in db_block.replace('No "ports:"', "")
    assert "internal: true" in text
    assert text.count("restart: unless-stopped") == 3
    assert text.count("healthcheck:") == 3
    assert "--reload" not in text and "uvicorn.workers.UvicornWorker" in text
    assert "/ready" in text


def test_caddyfile_routes_and_limits():
    text = _read("Caddyfile")
    for needle in ("handle /api/*", "handle /admin/*", "handle /health", "handle /ready", "max_size 1MB",
                   "max_size 20MB", "Strict-Transport-Security", "frame-ancestors 'self' {$EMBED_ALLOWED_ORIGINS:}",
                   "X-Content-Type-Options", "root * /srv/frontend"):
        assert needle in text, needle


def test_scripts_exist_and_never_print_secrets():
    deploy = _read("deploy.sh")
    backup = _read("deploy/backup.sh")
    assert "alembic upgrade head" in deploy and "git merge --ff-only" in deploy and "build" in deploy
    assert "pg_dump" in backup and "-mtime" in backup and "sources.json" in backup and "rules_data" in backup
    assert "/home/deploy/backups" in backup
    for script in (deploy, backup):
        assert "cat .env" not in script and "echo \"$POSTGRES_PASSWORD" not in script
    assert (REPO / "deploy.sh").stat().st_mode & 0o111
    assert (REPO / "deploy" / "backup.sh").stat().st_mode & 0o111


def test_env_never_committed():
    assert ".env" in _read(".gitignore").splitlines()
    assert not (REPO / ".env").exists() or ".env" in _read(".dockerignore")

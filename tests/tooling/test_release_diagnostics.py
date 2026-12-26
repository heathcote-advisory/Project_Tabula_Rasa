from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from tabula_rasa.deployment import preflight, promotion_event, release, smoke

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


def workflow(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def test_intraday_dispatch_uses_production_queue_and_excludes_nas():
    config = workflow("commercial-maintenance.yml")
    assert set(config["on"]) == {"workflow_dispatch"}
    fields = config["on"]["workflow_dispatch"]["inputs"]
    assert set(fields) == {"staging_run", "confirm"}
    assert all(field["required"] == "true" and field["type"] == "string" for field in fields.values())
    assert config["permissions"]["deployments"] == "write"
    job = config["jobs"]["production"]
    assert job["uses"] == "./.github/workflows/commercial-promote.yml"
    assert job["with"] == {"environment": "production", "automatic": "true",
                           "staging_run": "${{ inputs.staging_run }}"}
    shared = workflow("commercial-promote.yml")["jobs"]["deploy"]
    for clause in ("github.event_name == 'workflow_dispatch'", "github.ref == 'refs/heads/main'",
                   "github.run_attempt == 1", "github.actor_id != vars.NAS_RELEASE_ACTOR_ID",
                   "vars.COMMERCIAL_PRODUCTION_ENABLED == 'true'", "vars.COMMERCIAL_AUTO_PRODUCTION_ENABLED == 'true'"):
        assert clause in job["if"] and clause in shared["if"]
    assert ("(github.actor_id != vars.NAS_RELEASE_ACTOR_ID && github.workflow_ref == "
            "format('{0}/.github/workflows/commercial-maintenance.yml@refs/heads/main', github.repository))"
            in " ".join(shared["if"].split()))
    step = next(step for step in shared["steps"] if step.get("id") == "automatic")
    assert step["env"]["MAINTENANCE_CONFIRM"] == "${{ github.event.inputs.confirm }}"


def test_nas_dispatch_shares_schedule_gates_queue_and_release_path():
    window = workflow("commercial-schema-window.yml")
    assert window["on"]["workflow_dispatch"]["inputs"]["release_date"]["required"] == "true"
    assert set(window["on"]["workflow_dispatch"]["inputs"]) == {"release_date"}
    shared = workflow("commercial-promote.yml")["jobs"]["deploy"]
    for job in (window["jobs"]["production"], shared):
        for condition in ("github.event_name == 'schedule'", "github.event_name == 'workflow_dispatch'",
                          "github.ref == 'refs/heads/main'", "github.run_attempt == 1",
                          "vars.COMMERCIAL_NAS_RELEASE_ENABLED == 'true'", "vars.NAS_RELEASE_ACTOR_ID != ''",
                          "github.actor_id == vars.NAS_RELEASE_ACTOR_ID", "vars.COMMERCIAL_PRODUCTION_ENABLED == 'true'",
                          "vars.COMMERCIAL_AUTO_PRODUCTION_ENABLED == 'true'"):
            assert condition in job["if"]
    # Reruns retain the original actor ID, even if the NAS requests the rerun.
    gate = "github.run_attempt == 1 && github.actor_id != vars.NAS_RELEASE_ACTOR_ID"
    condition = " ".join(shared["if"].split())
    assert f"(!inputs.automatic && {gate})" in condition
    assert ("(!inputs.automatic && inputs.environment == 'production' && "
            f"github.event_name == 'workflow_dispatch' && {gate} &&") in condition
    step = next(step for step in shared["steps"] if step.get("id") == "automatic")
    assert step["env"]["NAS_RELEASE_DATE"] == "${{ github.event.inputs.release_date }}"


@pytest.mark.parametrize(("event", "caller", "module"), [
    ("workflow_dispatch", "commercial-preflight", "preflight"),
    ("workflow_dispatch", "commercial-maintenance", "automatic_release"),
    ("workflow_dispatch", "commercial-schema-window", "automatic_release"),
    ("workflow_dispatch", "commercial-production", None),
    ("workflow_dispatch", "unknown", None),
    ("schedule", "commercial-maintenance", None),
    ("workflow_run", "commercial-preflight", None),
    ("schedule", "commercial-schema-window", "automatic_release"),
    ("workflow_run", "commercial-image", "automatic_release"),
])
def test_automatic_step_routes_by_event_and_exact_dispatch_caller(event, caller, module, monkeypatch):
    job = workflow("commercial-promote.yml")["jobs"]["deploy"]
    step = next(step for step in job["steps"] if step.get("id") == "automatic")
    assert step["run"] == "python -m tabula_rasa.deployment.promotion_event"
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", f"owner/repo/.github/workflows/{caller}.yml@refs/heads/main")
    commands = Mock()
    monkeypatch.setattr(promotion_event.preflight, "main", commands.preflight)
    monkeypatch.setattr(promotion_event.automatic_release, "main", commands.automatic_release)
    if module:
        promotion_event.main()
        assert len(commands.mock_calls) == 1
        getattr(commands, module).assert_called_once_with()
    else:
        with pytest.raises(SystemExit, match="Unexpected promotion"):
            promotion_event.main()
        assert not commands.mock_calls


def test_manual_inspection_dispatch_is_read_only_and_isolated_from_release_events():
    config = workflow("commercial-preflight.yml")
    assert set(config["on"]) == {"workflow_dispatch"}
    assert set(config["permissions"].values()) == {"read"}
    job = config["jobs"]["inspect"]
    assert job["with"] == {"environment": "production", "automatic": "true"}
    assert job["uses"] == "./.github/workflows/commercial-promote.yml"
    shared = workflow("commercial-promote.yml")["jobs"]["deploy"]
    assert "commercial-preflight.yml@refs/heads/main" in shared["if"]
    with pytest.raises(TypeError):
        preflight.read_only("/test", "fixture", body={})
    with pytest.raises(release.ReleaseError, match="refused"):
        preflight.inspect_database(apply=True)


@pytest.mark.parametrize("outcome", ["pass", "error", "skipped", "wrong_ref"])
def test_diagnostic_reports_only_safe_timing_and_refuses_invalid_context(tmp_path, monkeypatch, capsys, outcome):
    summary = tmp_path / "summary"
    for key, value in {
        "GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_REF": "refs/heads/other" if outcome == "wrong_ref" else "refs/heads/main",
        "GITHUB_WORKFLOW_REF": "owner/repo/.github/workflows/commercial-preflight.yml@refs/heads/main",
    }.items():
        monkeypatch.setenv(key, value)

    def run(env, *, emit, preflight_only, **kwargs):
        assert preflight_only
        emit({"status": "preflight_started", "private": "sensitive"})
        emit({"status": "preflight_check", "check": "serving_release_smoke"})
        if outcome == "pass":
            emit({"status": "preflight_check", "check": "first_readiness_request"})
            emit({"status": "preflight_check", "check": "readiness_warmup"})
        if outcome == "error":
            raise RuntimeError("sensitive")
        return {"status": "skipped" if outcome == "skipped" else "preflight_passed"}

    runner = Mock(side_effect=run)
    monkeypatch.setattr(preflight.automatic_release, "run", runner)
    if outcome == "pass":
        preflight.main()
    else:
        with pytest.raises(SystemExit) as stopped:
            preflight.main()
        assert "sensitive" not in str(stopped.value)
    if outcome == "wrong_ref":
        runner.assert_not_called()
        return
    text = summary.read_text()
    assert "sensitive" not in text + capsys.readouterr().out
    if outcome == "pass":
        assert "RETRY first_readiness_request" in text and "PASS readiness_warmup" in text
    assert ("PASS" if outcome == "pass" else "FAIL") + " serving_release_smoke (" in text


def test_readiness_failure_preserves_first_request_marker():
    emit = Mock()
    request = Mock()
    request.get.return_value.status = 503
    with pytest.raises(smoke.NamedSmokeError, match="Readiness"):
        smoke.named_probe(SimpleNamespace(request=request), "a" * 40, emit=emit)
    emit.assert_called_once_with({"status": "preflight_check", "check": "first_readiness_request"})


@pytest.mark.parametrize(("cron", "stamp", "delay"), [
    ("0 3 * * *", "2026-12-08T20:05:49+00:00", 43549),
    ("17 3 * * *", "2026-03-08T07:18:00+00:00", 60),
    ("43 3 * * *", "2026-12-09T08:42:00+00:00", 86340),
    ("30 * * * *", "2026-11-01T06:01:00+00:00", 1860),
    ("0 0-2,4-23 * * *", "2026-12-09T08:42:00+00:00", 6120),
])
def test_schedule_probe_records_lower_bound_without_checkout(cron, stamp, delay, tmp_path, monkeypatch):
    config = workflow("schedule-probe.yml")
    assert config["permissions"] == {}
    assert {"cron": cron, "timezone": "America/New_York"} in config["on"]["schedule"]
    step, = config["jobs"]["measure"]["steps"]
    assert "uses" not in step and "secrets" not in str(step)
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("SCHEDULE", cron)
    now = datetime.fromisoformat(stamp).astimezone(timezone.utc)
    exec(step["run"].replace("datetime.now(timezone.utc)", "instant"), {"instant": now})
    assert f"minimum delay {delay:.1f}s" in summary.read_text()

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from tabula_rasa.deployment import automatic_release, release, release_checkpoint, schema_migration
from tests.tooling.test_schema_window import CANDIDATE, ENV, IMAGE, NOW, PRIOR, PRIOR_IMAGE, SERVICE


@pytest.mark.parametrize("date", ["", "2026-10-31", "2026-11-02", "2026-11-01"])
def test_nas_release_requires_current_eastern_date_and_normal_window(date):
    env = {**ENV, "GITHUB_EVENT_NAME": "workflow_dispatch", "NAS_RELEASE_DATE": date}
    cutoff = automatic_release.production_cutoff(env, NOW)
    assert cutoff == (NOW - timedelta(minutes=5) if date == "2026-11-01" else None)
    assert automatic_release.production_cutoff(env, NOW + timedelta(minutes=10)) is None
    assert automatic_release.production_cutoff({**env, "GITHUB_RUN_ATTEMPT": "2"}, NOW) is None
    extended = {**env, "PRODUCTION_RELEASE_START_WINDOW_MINUTES": "180"}
    start = NOW - timedelta(minutes=5)
    assert automatic_release.production_cutoff(extended, start + timedelta(minutes=179)) == (
        start if date == "2026-11-01" else None
    )
    assert automatic_release.production_cutoff(extended, start + timedelta(minutes=180)) is None


@pytest.mark.parametrize("reason", ["already_live_and_ready", "disabled_or_outside_safe_start_window",
                                    "no_verified_live_staging_candidate_at_cutoff"])
def test_nas_cli_distinguishes_missed_release_from_already_live(monkeypatch, tmp_path, reason):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setattr("sys.argv", ["automatic_release"])
    monkeypatch.setattr(automatic_release, "run", Mock(return_value={"status": "skipped", "reason": reason}))
    if reason == "already_live_and_ready":
        automatic_release.main()
    else:
        with pytest.raises(SystemExit, match="NAS release skipped"):
            automatic_release.main()
    assert reason in (tmp_path / "summary").read_text()


@pytest.mark.parametrize(("utc", "hour"), [("2026-03-08", 7), ("2026-11-01", 8)])
def test_production_cutoff_follows_eastern_dst(utc, hour):
    start = datetime.fromisoformat(f"{utc}T{hour:02}:00:00+00:00")
    assert automatic_release.production_cutoff(ENV, start - timedelta(seconds=1)) is None
    assert automatic_release.production_cutoff(ENV, start + timedelta(minutes=5)) == start
    assert automatic_release.production_cutoff(ENV, start + timedelta(minutes=15)) is None
    assert automatic_release.production_cutoff({**ENV, "GITHUB_RUN_ATTEMPT": "2"}, start) is None


@pytest.mark.parametrize('minutes', [90, 120, 180])
def test_delayed_production_start_keeps_the_original_cutoff(minutes):
    start = datetime.fromisoformat("2026-11-14T08:00:00+00:00")
    env = {**ENV, "PRODUCTION_RELEASE_START_WINDOW_MINUTES": str(minutes)}
    assert automatic_release.production_cutoff(env, start - timedelta(seconds=1)) is None
    assert automatic_release.production_cutoff(env, start + timedelta(minutes=60)) == start
    assert automatic_release.production_cutoff(env, start + timedelta(minutes=minutes, microseconds=-1)) == start
    assert automatic_release.production_cutoff(env, start + timedelta(minutes=minutes)) is None
    assert automatic_release.production_cutoff({**env, "GITHUB_RUN_ATTEMPT": "2"}, start) is None


def test_three_hour_allowance_accepts_delayed_start_after_five_eastern():
    start = datetime.fromisoformat('2026-11-16T08:00:00+00:00')
    delayed = datetime.fromisoformat('2026-11-16T10:12:34+00:00')
    assert automatic_release.production_cutoff(
        {**ENV, 'PRODUCTION_RELEASE_START_WINDOW_MINUTES': '180'}, delayed,
    ) == start
    assert automatic_release.production_cutoff(
        {**ENV, 'PRODUCTION_RELEASE_START_WINDOW_MINUTES': '120'}, delayed,
    ) is None


@pytest.mark.parametrize("value", ["0", "14", "181", "999", "90.0", "invalid"])
def test_invalid_production_start_window_fails_closed(value):
    with pytest.raises(release.ReleaseError, match="start window"):
        automatic_release.production_cutoff({**ENV, "PRODUCTION_RELEASE_START_WINDOW_MINUTES": value}, NOW)


def test_selection_uses_only_the_live_release_artifact_and_defers_late_staging():
    name = f"staging-release-{CANDIDATE['release']}"
    artifact = {"name": name, "expired": False, "workflow_run": {"id": 123}}
    cutoff = NOW - timedelta(minutes=5)
    result = {"total_count": 1, "artifacts": [{**artifact, "created_at": NOW.isoformat()}]}
    github = Mock(return_value=result)
    environ = {**ENV, "GH_TOKEN": "fixture"}
    assert automatic_release.staging_run(CANDIDATE, environ, cutoff, github=github) is None
    assert automatic_release.staging_run(CANDIDATE, environ, cutoff + timedelta(days=1), github=github) == "123"
    assert f"name={name}" in github.call_args.args[0]


def test_cli_logs_preflight_check_without_unexpected_exception_details(monkeypatch, tmp_path, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr("sys.argv", ["automatic_release"])

    def fail_preflight(environ, *, emit):
        emit({"status": "preflight_check", "check": "recovery_checkpoint"})
        raise RuntimeError("private fixture payload")

    monkeypatch.setattr(automatic_release, "run", fail_preflight)

    with pytest.raises(SystemExit) as stopped:
        automatic_release.main()

    assert str(stopped.value) == "Automatic release blocked. Inspect the last release phase privately."
    assert capsys.readouterr().out == "Schema release preflight: recovery_checkpoint\n"
    assert summary.read_text(encoding="utf-8").splitlines() == [
        '{"check": "recovery_checkpoint", "status": "preflight_check"}',
    ]


def test_production_enablement_has_no_provider_side_effects():
    provider = Mock()
    result = automatic_release.run({**ENV, "TABULA_RASA_ENVIRONMENT": "production"},
                                   read=provider, github=provider, now=lambda: NOW)
    assert result["status"] == "skipped"
    provider.assert_not_called()


@pytest.mark.parametrize(("mode", "parent", "dependencies"), [
    (None, "source", None), ("destructive", "source", None),
    ("maintenance", ("source", "other"), None), ("maintenance", "source", "other"),
])
def test_unreviewed_and_nonlinear_schema_paths_fail_closed(mode, parent, dependencies):
    contract = {"mode": mode, "data": "synthetic", "recovery": "forward_only", "grants": ()} if mode else None
    scripts = Mock()
    scripts.get_revision.side_effect = lambda revision: SimpleNamespace(revision=revision)
    scripts.iterate_revisions.return_value = [
        SimpleNamespace(revision="target", down_revision=parent, dependencies=dependencies,
                        module=SimpleNamespace(rollout=contract)),
    ]
    with pytest.raises(schema_migration.ContractError, match="reviewed linear"):
        schema_migration.rollout_path("source", "target", scripts=scripts)


def test_production_attempt_is_recorded_and_a_failed_digest_requires_rearming():
    environ = {**ENV, "GH_TOKEN": "fixture", "GITHUB_RUN_ID": "123"}
    github = Mock(side_effect=[[], {"id": 9, "sha": CANDIDATE["release"]}, {}, {}])
    mark = automatic_release.journal(IMAGE, CANDIDATE, environ, github=github)
    mark("failure")
    assert github.call_args_list[2].kwargs["body"]["state"] == "in_progress"
    assert github.call_args.kwargs["body"]["state"] == "failure"
    github = Mock(side_effect=[[{"id": 9}], [{"state": "failure"}]])
    with pytest.raises(release.ReleaseError, match="already attempted"):
        automatic_release.journal(IMAGE, CANDIDATE, environ, github=github)
    assert all("body" not in call.kwargs for call in github.call_args_list)


INTRADAY = {
    "GITHUB_WORKFLOW_REF": "owner/repo/.github/workflows/commercial-maintenance.yml@refs/heads/main",
    "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": "987",
    "GITHUB_SHA": CANDIDATE["release"], "GH_TOKEN": "fixture", "MAINTENANCE_CONFIRM": "RELEASE",
    "PRODUCTION_STAGING_RUN": "123", "TABULA_RASA_ENVIRONMENT": "production",
    "COMMERCIAL_AUTO_PRODUCTION_ENABLED": "true", "STAGING_RENDER_SERVICE_ID": "srv-other",
    "STAGING_RENDER_API_KEY": "fixture",
}
NOON = NOW + timedelta(hours=9)


@pytest.mark.parametrize("change", [
    {"GITHUB_REF": "refs/heads/other"}, {"GITHUB_EVENT_NAME": "schedule"}, {"GITHUB_RUN_ATTEMPT": "2"},
    {"MAINTENANCE_CONFIRM": "release"}, {"PRODUCTION_STAGING_RUN": "12x"},
])
def test_invalid_dispatch_never_reaches_providers(change):
    provider = Mock()
    with pytest.raises(release.ReleaseError, match="Dispatch from main"):
        automatic_release.run({**ENV, **INTRADAY, **change}, read=provider, github=provider, now=lambda: NOON)
    provider.assert_not_called()


@pytest.mark.parametrize("age, overrides", [
    (30, {}), (-1, {}), (1, {"GITHUB_SHA": PRIOR["release"]}), (1, {"PRODUCTION_STAGING_RUN": "456"}),
])
def test_dispatch_rejects_expired_or_changed_selection(monkeypatch, age, overrides):
    github = Mock(return_value={"created_at": (NOON - timedelta(minutes=age)).isoformat()})
    monkeypatch.setattr(release, "live_image", Mock(return_value=(IMAGE, CANDIDATE)))
    monkeypatch.setattr(automatic_release, "staging_run", Mock(return_value="123"))
    with pytest.raises(release.ReleaseError, match="expired|Live staging"):
        automatic_release.run({**ENV, **INTRADAY, **overrides}, github=github, now=lambda: NOON)
    github.assert_called_once_with("/repos/owner/repo/actions/runs/987", "fixture", github=True)


@pytest.mark.parametrize("mode", ["scheduled", "missing_source", "intraday", "expired"])
def test_production_worker_fence_uses_qualified_schemas_instead_of_manual_list(monkeypatch, mode):
    from tabula_rasa.deployment import production, schema_window, worker_compatibility
    from tests.tooling.test_worker_compatibility import ENV as WORKER_ENV

    include_source = mode != "missing_source"
    environ = {**ENV, **WORKER_ENV, "TABULA_RASA_ENVIRONMENT": "production",
               "COMMERCIAL_AUTO_PRODUCTION_ENABLED": "true", "STAGING_RENDER_SERVICE_ID": "srv-stageother",
               "STAGING_RENDER_API_KEY": "fixture", "WINDOW_WORKER_ROLE": "recurring_worker",
               "WINDOW_WORKER_COMPATIBLE_SCHEMAS": "obsolete_manual_declaration"}
    worker = {"version": 1, "worker": worker_compatibility.identity(environ),
              "candidate": {**CANDIDATE, "image": IMAGE}, "run_id": "123", "run_attempt": 1,
              "status": "passed", "results": [
                  {"schema": schema, "success": True, "checks": worker_compatibility.CHECKS}
                  for schema in ([PRIOR["schema"]] if include_source else []) + [CANDIDATE["schema"]]
              ]}
    monkeypatch.setattr(release, "live_image", Mock(side_effect=[(IMAGE, CANDIDATE), (PRIOR_IMAGE, PRIOR)]))
    monkeypatch.setattr(schema_window, "service_state", Mock(return_value={
        "suspended": "not_suspended", "autoDeployTrigger": "off",
        "serviceDetails": {"healthCheckPath": "/health/ready", "runtime": "image"},
    }))
    monkeypatch.setattr(production, "verify_render_origin", Mock())
    monkeypatch.setattr(production, "verify_render_database", Mock(return_value="runtime"))
    monkeypatch.setattr(production, "render_setting", lambda service, token, key, **_: {
        "ENVIRONMENT": "production", "ACCESS_MODE": "named_user", "PUBLIC_ORIGIN": ENV["TABULA_RASA_PUBLIC_ORIGIN"],
    }[key])
    monkeypatch.setattr(automatic_release, "staging_run", Mock(return_value="123"))
    monkeypatch.setattr(production, "staging_evidence", Mock(return_value={
        "staging_image": IMAGE, "staging_attempt": 1, "worker_compatibility": worker,
    }))
    monkeypatch.setattr(release, "verify_prior_release", Mock())
    monkeypatch.setattr(schema_window, "verify_no_jobs", Mock())
    maintenance = Mock(return_value={"status": "smoke_passed"})
    if mode in {"intraday", "expired"}:
        monkeypatch.setattr(production, "production_target", Mock())
        monkeypatch.setattr(automatic_release, "journal", Mock())

        def maintain(env, **kwargs):
            assert not kwargs["preflight_only"]
            assert env["PRODUCTION_STAGING_RUN"] == "123"
            assert kwargs["plan"]["image"] == IMAGE
            assert env["WINDOW_WORKER_COMPATIBLE_SCHEMAS"] == ",".join([PRIOR["schema"], CANDIDATE["schema"]])
            kwargs["revalidate"]()
            kwargs["revalidate"](check_start=False)
            return {"status": "smoke_passed"}

        requested = NOON - timedelta(minutes=4)
        github = Mock(return_value={"created_at": requested.isoformat()})
        after_record = requested + timedelta(minutes=30) if mode == "expired" else NOON
        clock = Mock(side_effect=[NOON, NOON, after_record])

        def dispatch():
            return automatic_release.run({**environ, **INTRADAY}, github=github, verify=Mock(),
                                         maintenance=maintain, now=clock)

        if mode == "expired":
            with pytest.raises(release.ReleaseError, match="expired"):
                dispatch()
            automatic_release.journal.return_value.assert_called_once_with("failure")
        else:
            assert dispatch()["status"] == "smoke_passed"
            automatic_release.journal.assert_called_once()
            automatic_release.journal.return_value.assert_called_once_with("success")
            assert production.staging_evidence.call_args.kwargs["cutoff"] == requested
    elif include_source:
        automatic_release.run(environ, read=Mock(), verify=Mock(), maintenance=maintenance, now=lambda: NOW)
        assert maintenance.call_args.args[0]["WINDOW_WORKER_COMPATIBLE_SCHEMAS"] == ",".join(
            [PRIOR["schema"], CANDIDATE["schema"]]
        )
        release.live_image.side_effect = [(IMAGE, CANDIDATE), (PRIOR_IMAGE, PRIOR)]
        monkeypatch.setattr(production, "production_target", Mock())
        monkeypatch.setattr(automatic_release, "attempt_status", Mock(return_value=None))
        monkeypatch.setattr(automatic_release, "journal", Mock())
        def inspect(env, **kwargs):
            assert kwargs["preflight_only"] is True
            kwargs["revalidate"]()
            return {"status": "preflight_passed"}

        result = automatic_release.run(environ, read=Mock(), verify=Mock(), maintenance=inspect,
                                       preflight_only=True, now=lambda: NOW + timedelta(hours=8))
        assert result["status"] == "preflight_passed"
        automatic_release.journal.assert_not_called()
        production.production_target.assert_called_once()
    else:
        with pytest.raises(release.ReleaseError, match="both release schemas"):
            automatic_release.run(environ, read=Mock(), verify=Mock(), maintenance=maintenance, now=lambda: NOW)
        maintenance.assert_not_called()


@pytest.mark.parametrize("outcome", [
    "promote", "unchanged", "diagnostic", "blocked", "staging_changed", "failed_smoke", "unexpected_smoke_error",
])
def test_scheduled_production_rechecks_staging_and_records_actual_outcome(monkeypatch, outcome):
    from tabula_rasa.deployment import production, schema_window

    candidate = {**CANDIDATE, "schema": PRIOR["schema"]}
    previous = (IMAGE, candidate) if outcome == "unchanged" else (PRIOR_IMAGE, PRIOR)
    environ = {**ENV, "TABULA_RASA_ENVIRONMENT": "production", "COMMERCIAL_AUTO_PRODUCTION_ENABLED": "true",
               "STAGING_RENDER_SERVICE_ID": "srv-stageother", "STAGING_RENDER_API_KEY": "fixture"}
    monkeypatch.setattr(release, "live_image", Mock(side_effect=[(IMAGE, candidate), previous, previous]))
    monkeypatch.setattr(schema_window, "service_state", Mock(return_value={
        "suspended": "not_suspended", "autoDeployTrigger": "off",
        "serviceDetails": {"healthCheckPath": "/health/ready", "runtime": "image"},
    }))
    monkeypatch.setattr(production, "verify_render_origin", Mock())
    monkeypatch.setattr(production, "verify_render_database", Mock(return_value="runtime"))
    monkeypatch.setattr(production, "render_setting", lambda service, token, key, **_: {
        "ENVIRONMENT": "production", "ACCESS_MODE": "named_user", "PUBLIC_ORIGIN": ENV["TABULA_RASA_PUBLIC_ORIGIN"],
    }[key])
    monkeypatch.setattr(production, "production_target", Mock())
    monkeypatch.setattr(release, "verify_prior_release", Mock())
    monkeypatch.setattr(automatic_release, "staging_run", Mock(return_value="123"))
    proof = {"staging_image": IMAGE, "staging_run": "123"}
    recheck = release.ReleaseError("Staging was superseded.") if outcome == "staging_changed" else proof
    evidence = Mock(side_effect=[proof, recheck])
    monkeypatch.setattr(production, "staging_evidence", evidence)
    monkeypatch.setattr(automatic_release, "verify_checkpoint", Mock(return_value={"checkpoint_lsn": "0/ABC"}))
    monkeypatch.setattr(automatic_release, "attempt_status", Mock(return_value=None if outcome == "diagnostic" else "success"))
    status = Mock()
    record = Mock(return_value=status)
    monkeypatch.setattr(automatic_release, "journal", record)
    deploy = Mock(return_value=("dep-new", NOW.isoformat()))
    monkeypatch.setattr(release, "deploy_verified", deploy)
    monkeypatch.setattr(release, "active_deployment", Mock(side_effect=[
        {"id": "dep-prior", "image": {"ref": PRIOR_IMAGE, "sha": PRIOR["manifest_digest"]}},
        {"id": "dep-new"},
    ]))
    smoke = Mock(side_effect=[None, release.ReleaseError("New image smoke failed.")]
                 if outcome == "failed_smoke" else None)
    if outcome == "unexpected_smoke_error":
        smoke.side_effect = [None, RuntimeError("sensitive fixture diagnostic")]

    emitter = Mock()

    monkeypatch.setattr(automatic_release, "named_smoke", smoke)

    def invoke():
        return automatic_release.run(environ, read=Mock(), verify=Mock(), database=Mock(),
                                     now=lambda: NOW + timedelta(hours=8) if diagnostic else NOW,
                                     emit=emitter, preflight_only=diagnostic)

    diagnostic = outcome in {"diagnostic", "blocked"}
    if diagnostic:
        if outcome == "blocked":
            with pytest.raises(release.ReleaseError, match="already attempted"):
                invoke()
        else:
            assert invoke() == {"status": "preflight_passed"}
        assert evidence.call_count == 2
        smoke.assert_called_once_with(ENV["TABULA_RASA_PUBLIC_ORIGIN"], PRIOR["release"], warmup=True, emit=emitter)
        record.assert_not_called()
        deploy.assert_not_called()
        return

    if outcome in {"staging_changed", "failed_smoke", "unexpected_smoke_error"}:
        with pytest.raises(release.ReleaseError) as error:
            invoke()
        if outcome == "unexpected_smoke_error":
            assert str(error.value) == "Post-deployment named-user smoke failed; inspect public release handover and access checks."
        if outcome == "staging_changed":
            record.assert_not_called()
            deploy.assert_not_called()
        else:
            status.assert_called_once_with("failure")
        return
    result = invoke()
    if outcome == "unchanged":
        assert result["reason"] == "already_live_and_ready"
        smoke.assert_called_once_with(ENV["TABULA_RASA_PUBLIC_ORIGIN"], candidate["release"], warmup=True, emit=emitter)
        record.assert_not_called()
        deploy.assert_not_called()
    else:
        assert result["image"] == IMAGE and result["restarted"]
        assert deploy.call_args.args[2] == IMAGE and evidence.call_count == 2
        assert smoke.call_args_list == [call(ENV["TABULA_RASA_PUBLIC_ORIGIN"], PRIOR["release"], warmup=True, emit=emitter),
                                        call(ENV["TABULA_RASA_PUBLIC_ORIGIN"], candidate["release"],
                                             previous_release=PRIOR["release"], warmup=True, emit=emitter)]
        status.assert_called_once_with("success")


@pytest.mark.parametrize("ready", [True, False])
def test_automatic_staging_warms_serving_instance_before_downtime(staging_release, monkeypatch, ready):
    from tabula_rasa.deployment.smoke import NamedSmokeError

    stage, invoke = staging_release
    stage.smoke = None  # Exercise the default automatic release probe.
    smoke = Mock(side_effect=None if ready else NamedSmokeError("Readiness timed out."))
    monkeypatch.setattr(automatic_release, "named_smoke", smoke)

    if ready:
        assert invoke()["status"] == "smoke_passed"
        assert smoke.call_args.kwargs["previous_release"] == PRIOR["release"]
        assert smoke.call_args.kwargs["maintenance"] is True
    else:
        with pytest.raises(release.ReleaseError, match="Readiness timed out"):
            invoke()
        assert stage.actions == ["inspect"]
    preflight = smoke.call_args_list[0]
    assert preflight.args == (ENV["TABULA_RASA_PUBLIC_ORIGIN"], PRIOR["release"])
    assert preflight.kwargs["warmup"] is True
    assert callable(preflight.kwargs["emit"])


def test_immediate_staging_uses_verified_full_downtime_on_free(staging_release):
    stage, invoke = staging_release
    stage.reopened = Mock(side_effect=AssertionError('The full public smoke already verified this origin.'))
    stage.details["plan"] = "free"
    with pytest.raises(release.ReleaseError, match="Verify suspension"):
        invoke(verified=False)
    assert stage.actions == []
    result = invoke()
    assert result["restarted"] is True and result["image"] == IMAGE
    assert stage.actions.index("upgrade") < stage.actions.index("resume") < stage.actions.index("smoke_new")
    assert stage.actions.count("request_deploy") == 1
    assert stage.actions.index("resume") < stage.actions.index("request_deploy") < stage.actions.index("smoke_new")
    assert "close" not in stage.actions and "open" not in stage.actions
    stage.reopened.assert_not_called()


@pytest.mark.parametrize("diagnostic", [False, True])
def test_failed_full_downtime_smoke_suspends_candidate(staging_release, diagnostic):
    from tabula_rasa.deployment.smoke import NamedSmokeError

    stage, invoke = staging_release
    original_smoke = stage.smoke

    def fail_candidate(origin, revision, **kwargs):
        original_smoke(origin, revision, **kwargs)
        if revision == CANDIDATE["release"]:
            if diagnostic:
                raise NamedSmokeError("Public sign-in shell check failed.")
            raise RuntimeError("private response detail")

    stage.smoke = fail_candidate
    with pytest.raises(release.ReleaseError, match="Post-maintenance named-user smoke failed.*Maintenance stopped") as error:
        invoke()
    assert ("Public sign-in shell check failed." in str(error.value)) == diagnostic
    assert "private response detail" not in str(error.value)
    assert stage.suspended and stage.actions[-1] == "suspend"


def test_failed_explicit_free_deploy_stops_without_retry(staging_release):
    stage, invoke = staging_release
    stage.details["plan"] = "free"
    stage.failure = "deploy"
    with pytest.raises(release.ReleaseError, match="Maintenance stopped"):
        invoke()
    assert stage.actions.count("request_deploy") == 1
    assert stage.suspended and "smoke_new" not in stage.actions


@pytest.fixture
def staging_release(monkeypatch):
    from tests.tooling.test_schema_window import Staging

    stage = Staging()
    stage.full_downtime = True
    monkeypatch.setattr(release.subprocess, "run", Mock(return_value=Mock(returncode=0)))
    monkeypatch.setattr(automatic_release, "verify_checkpoint", lambda point, *_: point)
    original = automatic_release.schema_window.run

    def maintenance(*args, **kwargs):
        return original(*args, **kwargs, check_closed=stage.closed, check_reopened=stage.reopened)

    def database(*args, apply, checkpoint=False):
        if checkpoint:
            return {"checkpoint_at": NOW.isoformat()}
        return stage.db(*args, apply=apply)

    def invoke(*, verified=True):
        return automatic_release.run(
            {**ENV, "IMAGE": IMAGE, "RELEASE_COMMIT": CANDIDATE["release"], "WINDOW_EXCLUSIVE_RENDER_WRITER": "true",
             "WINDOW_VERIFIED_SUSPEND_SERVICE_ID": SERVICE if verified else ""},
            read=stage.read, metadata=lambda image, _: CANDIDATE if image == IMAGE else PRIOR,
            verify=Mock(), database=database, maintenance=maintenance, smoke=stage.smoke,
            now=lambda: NOW + timedelta(hours=12),
        )

    return stage, invoke


def test_recovery_checkpoint_requires_matching_neon_history():
    environ = {**ENV, "RENDER_SERVICE_ID": SERVICE, "NEON_PROJECT_ID": "project", "NEON_BRANCH_ID": "br-root",
               "NEON_ENDPOINT_ID": "ep-stage", "NEON_RELEASE_API_KEY": "fixture",
               "WINDOW_MIGRATION_DATABASE_URL": "postgresql://owner:fixture@ep-stage.neon.tech/ledger?sslmode=require"}
    point = {"lsn": "0/ABC", "at": NOW.isoformat()}
    endpoint = {"endpoint": {"id": "ep-stage", "host": "ep-stage.neon.tech", "branch_id": "br-root",
                             "type": "read_write", "disabled": False}}
    project = {"project": {"id": "project", "history_retention_seconds": 3600}}
    branch = {"branch": {"id": "br-root"}}
    read = Mock(side_effect=[endpoint, project, branch, {"sql": "CREATE TABLE public.alembic_version ();"}])
    result = release_checkpoint.verify_checkpoint(point, environ, NOW, read=read)
    assert result["checkpoint_lsn"] == "0/ABC" and len(result["recovery_sha256"]) == 64
    assert "lsn=0%2FABC" in read.call_args.args[0]
    history = [endpoint, project, branch, {"sql": "CREATE TABLE public.alembic_version ();"}]
    release_checkpoint.verify_checkpoint(point, environ, NOW - timedelta(seconds=1), read=Mock(side_effect=history))
    with pytest.raises(release.ReleaseError, match="retained history"):
        release_checkpoint.verify_checkpoint(point, environ, NOW - timedelta(seconds=6), read=Mock())
    with pytest.raises(release.ReleaseError, match="retained history"):
        release_checkpoint.verify_checkpoint(point, environ, NOW, read=Mock(side_effect=[endpoint, project, branch, {}]))
    with pytest.raises(release.ReleaseError, match="retained history"):
        release_checkpoint.verify_checkpoint(point, {**environ, "TABULA_RASA_DEPLOY_DATABASE_SHA256": "a" * 64},
                                             NOW, read=Mock())


@pytest.mark.parametrize(("fork_lsn", "accepted"), [("0/FF", True), ("0/ABC", False), ("0/1000", False), (None, False)])
def test_child_branch_checkpoint_must_follow_fork(fork_lsn, accepted):
    environ = {
        **ENV, "NEON_PROJECT_ID": "project", "NEON_BRANCH_ID": "br-child",
        "NEON_ENDPOINT_ID": "ep-stage", "NEON_RELEASE_API_KEY": "fixture",
        "WINDOW_MIGRATION_DATABASE_URL": "postgresql://owner:fixture@ep-stage.neon.tech/ledger?sslmode=require",
    }
    responses = [
        {"endpoint": {"id": "ep-stage", "host": "ep-stage.neon.tech", "branch_id": "br-child",
                      "type": "read_write", "disabled": False}},
        {"project": {"id": "project", "history_retention_seconds": 3600}},
        {"branch": {"id": "br-child", "parent_id": "br-parent", "parent_lsn": fork_lsn}},
        {"sql": "CREATE TABLE public.alembic_version ();"},
    ]
    read = Mock(side_effect=responses)
    point = {"lsn": "0/ABC", "at": NOW.isoformat()}
    if accepted:
        assert release_checkpoint.verify_checkpoint(point, environ, NOW, read=read)["checkpoint_lsn"] == "0/ABC"
        assert "/branches/br-child/schema?" in read.call_args.args[0]
    else:
        with pytest.raises(release.ReleaseError, match="retained history"):
            release_checkpoint.verify_checkpoint(point, environ, NOW, read=read)
        assert read.call_count == 3

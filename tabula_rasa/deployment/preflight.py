"""Manual, read-only diagnostics for the automatic production path."""

import os
from functools import partial
from time import monotonic

from . import automatic_release, release, schema_window
from .smoke import NamedSmokeError, named_smoke


def read_only(path, token, *, github=False):
    # No request body or method override is accepted.
    return release.api(path, token, github=github)


def inspect_database(*args, apply, checkpoint=False):
    if apply:
        raise release.ReleaseError("Diagnostic migration refused.")
    return schema_window.image_database(*args, apply=False, checkpoint=checkpoint)


def main():
    env = os.environ
    caller = f"{env['GITHUB_REPOSITORY']}/.github/workflows/commercial-preflight.yml@refs/heads/main"
    if (env.get("GITHUB_WORKFLOW_REF") != caller or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_REF") != "refs/heads/main" or env.get("GITHUB_RUN_ATTEMPT") != "1"):
        raise SystemExit("Dispatch production diagnostics from main.")

    with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        def report(line):
            print(line, flush=True)
            print(f"- {line}", file=summary, flush=True)

        phase, started = "configuration", monotonic()

        def finish(outcome):
            report(f"{outcome} {phase} ({monotonic() - started:.2f}s)")

        def emit(event):
            nonlocal phase, started
            if event["status"] == "preflight_check":
                finish("PASS")
                phase, started = event["check"], monotonic()
                print(f"Checking {phase}", flush=True)

        try:
            result = automatic_release.run(
                env, preflight_only=True, emit=emit, read=read_only, github=read_only, database=inspect_database,
                smoke=partial(named_smoke, emit=emit),
            )
            if result.get("reason") == "already_live_and_ready":
                finish("PASS")
                report("Already live. Only the serving release was checked for smoke readiness.")
            elif result["status"] == "preflight_passed":
                finish("PASS")
                report("Preflight passed at inspection time. No production attempt was recorded.")
            else:
                raise release.ReleaseError("No eligible live staging candidate or automatic production disabled.")
        except Exception as error:
            finish("FAIL")
            reason = str(error) if isinstance(error, (release.ReleaseError, NamedSmokeError)) else "Unexpected error."
            raise SystemExit(f"Diagnostic failed at {phase}. {reason}") from None


if __name__ == "__main__":
    main()

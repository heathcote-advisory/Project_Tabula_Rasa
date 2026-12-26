"""Route only recognized GitHub caller and event pairs to the shared promotion job."""

import os

from . import automatic_release, preflight


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    caller = os.environ["GITHUB_WORKFLOW_REF"]
    root = os.environ["GITHUB_REPOSITORY"] + "/.github/workflows/"
    routes = {
        ("workflow_dispatch", "commercial-preflight"): preflight.main,
        ("workflow_dispatch", "commercial-maintenance"): automatic_release.main,
        ("workflow_dispatch", "commercial-schema-window"): automatic_release.main,
        ("schedule", "commercial-schema-window"): automatic_release.main,
        ("workflow_run", "commercial-image"): automatic_release.main,
    }
    for (trigger, workflow), command in routes.items():
        if event == trigger and caller == f"{root}{workflow}.yml@refs/heads/main":
            return command()
    raise SystemExit("Unexpected promotion workflow or event.")


if __name__ == "__main__":
    main()

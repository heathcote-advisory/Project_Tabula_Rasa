"""Qualify a local NAS receipt image and export a new ARM64 upgrade archive."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from tabula_rasa.infrastructure.postgres.migrations import head_revision


HARNESS = Path(__file__).resolve().parents[1] / "tests" / "tooling"


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, stdout=subprocess.PIPE, text=True, timeout=600,
    ).stdout.strip()


def archive_identity(path, tag):
    # Desktop may identify the multi-platform index while DSM pins the image config.
    with tarfile.open(path) as archive:
        entry, = json.load(archive.extractfile("manifest.json"))
        if entry["RepoTags"] != [tag]:
            raise ValueError("Unexpected image tag in transfer archive.")
        raw = archive.extractfile(entry["Config"]).read()
    config = json.loads(raw)
    revision = config["config"]["Labels"]["org.opencontainers.image.revision"]
    if (config["architecture"] != "arm64" or config["os"] != "linux"
            or not re.fullmatch("[0-9a-f]{40}", revision)):
        raise ValueError("Expected a Linux ARM64 image with a full source commit label.")
    return "sha256:" + hashlib.sha256(raw).hexdigest(), revision


def qualify(tag, current, output):
    if not re.fullmatch(r"tabula-receipt-backup:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag):
        raise ValueError("Use a versioned local tabula-receipt-backup tag.")
    if not re.fullmatch("[A-Za-z0-9_]+", current):
        raise ValueError("Supply the current database revision.")
    if output.exists():
        raise FileExistsError(output)
    schemas = list(dict.fromkeys([current, head_revision()]))
    inspect = ("image", "inspect", "--format", "{{.Id}}", tag)
    image = docker(*inspect)
    run = ("run", "--rm", "--pull=never", "--platform=linux/arm64", "--network=none",
           "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=10001:1000")
    args = [arg for schema in schemas for arg in ("--schema", schema)]
    try:
        result = docker(*run, image, "schema-check", *args)
    except subprocess.CalledProcessError:
        raise ValueError("Cannot verify both schemas. Check Docker and rebuild the receipt image.") from None
    if json.loads(result) != {"status": "supported", "schemas": schemas}:
        raise ValueError("Receipt schema qualification failed.")
    for script, scratch in (("nas_receipt_smoke.py", "/work"), ("nas_incremental_receipt_smoke.py", "/benchmark")):
        result = docker(
            *run, "--tmpfs", f"{scratch}:rw,size=128m,uid=10001,gid=1000,mode=0700",
            "--mount", f"type=bind,source={HARNESS / script},target=/app/validation.py,readonly",
            "--entrypoint", "python", image, "/app/validation.py",
        )
        if json.loads(result.splitlines()[-1])["status"] != "passed":
            raise ValueError(f"Failed synthetic probe {script}.")
    with TemporaryDirectory(dir=output.parent) as folder:
        path = Path(folder) / "image.tar"
        docker("image", "save", "--platform=linux/arm64", "--output", str(path), tag)
        if docker(*inspect) != image:
            raise ValueError("Receipt tag changed during qualification.")
        config_id, revision = archive_identity(path, tag)
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(path, output)
    return {"status": "qualified", "tag": tag, "schemas": schemas, "source": revision,
            "config_id": config_id, "archive_sha256": checksum}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--current-schema", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = qualify(args.image, args.current_schema, args.output)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"Docker command failed ({error.cmd[1]}). Check image availability and schema support.\n")
    except (ValueError, FileExistsError) as error:
        parser.exit(1, f"Receipt image qualification failed. {error}\n")
    except (OSError, TypeError, KeyError, IndexError, tarfile.TarError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Receipt image qualification failed ({type(error).__name__}). Check inputs and output path.\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

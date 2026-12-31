"""Offline NAS receipt image qualification without a Docker daemon."""

import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile

import pytest

from scripts import qualify_nas_receipts as tool


TAG = "tabula-receipt-backup:fixture"
SOURCE = "a" * 40
SCHEMAS = ["previous", "candidate"]


def image_archive(path, tag=TAG, architecture="arm64", source=SOURCE):
    raw = json.dumps({"architecture": architecture, "os": "linux", "config": {
        "Labels": {"org.opencontainers.image.revision": source}}}).encode()
    manifest = json.dumps([{"Config": "config.json", "RepoTags": [tag]}]).encode()
    with tarfile.open(path, "w") as archive:
        for name, content in (("manifest.json", manifest), ("config.json", raw)):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return "sha256:" + hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("failure", [None, "schema", "legacy", "incremental", "retag", "save"])
def test_upgrade_only_publishes_qualified_archive(monkeypatch, tmp_path, failure):
    output = tmp_path / "upgrade.tar"
    calls = []
    pins = iter(["local-id", "other" if failure == "retag" else "local-id"])
    monkeypatch.setattr(tool, "head_revision", lambda: "candidate")

    def docker(*args):
        if args[:2] == ("image", "inspect"):
            assert args[-1] == TAG
            return next(pins)
        if args[:2] == ("image", "save"):
            calls.append("save")
            assert args[-1] == TAG
            path = Path(args[args.index("--output") + 1])
            image_archive(path)
            if failure == "save":
                raise subprocess.CalledProcessError(1, args)
            return ""
        assert {"--network=none", "--read-only", "--pull=never", "--cap-drop=ALL",
                "--user=10001:1000", "--platform=linux/arm64", "local-id"} <= set(args)
        if "schema-check" in args:
            calls.append("schema")
            assert args[-4:] == ("--schema", "previous", "--schema", "candidate")
            return json.dumps({"status": "supported", "schemas": SCHEMAS[:1] if failure == "schema" else SCHEMAS})
        mount = args[args.index("--mount") + 1]
        assert mount.endswith(",target=/app/validation.py,readonly")
        calls.append("incremental" if "nas_incremental_receipt_smoke.py" in mount else "legacy")
        return 'diagnostic\n' + json.dumps({"status": "failed" if failure == calls[-1] else "passed"})

    monkeypatch.setattr(tool, "docker", docker)
    if failure:
        with pytest.raises((ValueError, subprocess.CalledProcessError)):
            tool.qualify(TAG, "previous", output)
        assert not list(tmp_path.iterdir())
        assert calls[-1] == ("save" if failure == "retag" else failure)
        return
    result = tool.qualify(TAG, "previous", output)
    assert calls == ["schema", "legacy", "incremental", "save"]
    assert result == {"status": "qualified", "source": SOURCE, "tag": TAG, "schemas": SCHEMAS,
                      "config_id": image_archive(tmp_path / "expected.tar"),
                      "archive_sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    with pytest.raises(FileExistsError):
        tool.qualify(TAG, "previous", output)
    assert output.read_bytes() == (tmp_path / "expected.tar").read_bytes()


@pytest.mark.parametrize("kwargs", [{"tag": "other"}, {"architecture": "amd64"}, {"source": "unlabelled"}])
def test_wrong_image_metadata_is_rejected(tmp_path, kwargs):
    path = tmp_path / "image.tar"
    image_archive(path, **kwargs)
    with pytest.raises(ValueError):
        tool.archive_identity(path, TAG)

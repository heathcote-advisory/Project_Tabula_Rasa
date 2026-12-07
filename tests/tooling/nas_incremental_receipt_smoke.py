"""Measure bounded incremental capture in a network-disabled NAS container.

Provide a fresh private scratch volume at /benchmark. This harness uses synthetic
source and canonical metadata, pinned runtime dependencies, and real age and NAS I/O.
"""
import hashlib
import json
from pathlib import Path
import resource
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from scripts import nas_incremental_receipts as incremental
from scripts import nas_receipt_backup as runner
from tabula_rasa.application.entity_export import EntityExportSnapshot
from tabula_rasa.bookkeeping_export.format import build_artifact
from tabula_rasa.bookkeeping_export.schema import DOMAINS, SUPPORTED_DATABASE_REVISION


MIB = 1024 * 1024


def main():
    with runner.private_files(), TemporaryDirectory(dir='/benchmark') as workspace:
        root = Path(workspace)
        identity = root / 'synthetic-identity'
        subprocess.run(['age-keygen', '-o', str(identity)], capture_output=True, check=True)
        recipients = root / 'recipients'
        recipients.write_bytes(subprocess.run(['age-keygen', '-y', str(identity)], capture_output=True, check=True).stdout)
        enrollment = dict(entity_id='synthetic', organization_id='synthetic-org',
                          profile_key='synthetic-drive', scope_key='synthetic-folder')
        config = dict(entities=[enrollment], database_sha256='a' * 64, storage_marker='b' * 32,
                      binding_sha256='c' * 64, storage=root, object_root=root / 'objects',
                      recipients_file=recipients, recipients_sha256=runner.nas.digest(recipients),
                      max_capture_bytes=4 * MIB, delay_seconds=1, timeout_seconds=120)

        now = runner.nas.instant()
        snapshot_at = now.isoformat(timespec='microseconds').replace('+00:00', 'Z')
        data_seeds = ['seed-a', 'seed-b', 'seed-c']
        domains = {name: () for name in DOMAINS}
        row = dict(created_at=now, updated_at=now, version=1, incarnation_id='synthetic')
        domains['business_entities'] = ({**row, 'id': enrollment['entity_id'],
                                         'name': 'Synthetic business', 'currency_code': 'USD'},)

        def bytes_for(seed):
            return hashlib.shake_256(seed.encode()).digest(2 * MIB)

        def artifact():
            return build_artifact(EntityExportSnapshot(enrollment['entity_id'],
                SUPPORTED_DATABASE_REVISION, snapshot_at, domains))

        def set_documents():
            domains['documents'] = tuple({**row, 'id': f'{position:032x}', 'entity_id': enrollment['entity_id'],
                'stored_filename': f'synthetic-{position}.pdf', 'original_filename': f'synthetic-{position}.pdf',
                'mime_type': 'application/pdf', 'byte_size': 2 * MIB,
                'sha256': hashlib.sha256(bytes_for(seed)).hexdigest(), 'store_kind': 'google_drive',
                'store_scope_key': enrollment['scope_key'], 'storage_key': str(position),
                'open_url': f'https://drive.google.com/file/d/synthetic-{position}/view'}
                for position, seed in enumerate(data_seeds))

        set_documents()
        previous = {}
        records = []
        checked_bytes = 0
        check = incremental.check_object

        def checked(*args, **kwargs):
            nonlocal checked_bytes
            verified = check(*args, **kwargs)
            checked_bytes += verified['cipher']['bytes']
            return verified

        def run(label, *, seeding=False):
            nonlocal previous, checked_bytes
            checked_bytes = 0
            partial = root / (runner.nas.instant().strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid4().hex)
            partial.mkdir(mode=0o700)
            start = time.monotonic()
            def seed(doc):
                return bytes_for(data_seeds[int(doc.storage_key)]) if seeding else None

            with patch.multiple(incremental, bound_connection=lambda *a: {},
                    create_postgres_export_service=lambda *a: SimpleNamespace(export=artifact),
                    current_drive_grant=lambda *a: {}, seed_reader=lambda *a: seed, check_object=checked,
                    google_store=lambda *a, **k: SimpleNamespace(
                        fetch_bounded=lambda entity, doc: bytes_for(data_seeds[int(doc.storage_key)]))):
                result = incremental.capture(config, partial, None, None, previous=previous, seed_map={},
                                             started_at=runner.nas.stamp(now), wait=lambda _: None)
            if result['status'] == 'complete':
                previous = incremental.generation_index(config, partial)['businesses']
            assert {path.suffix for path in root.rglob('*') if path.is_file()} <= {'', '.txt', '.age', '.json'}
            records.append({'stage': label, **result, 'verified_existing_cipher_bytes': checked_bytes,
                            'elapsed_seconds': round(time.monotonic() - start, 4)})
            return result

        assert run('seed_batch_1', seeding=True)['seeded_bytes'] == 4 * MIB
        assert run('seed_batch_2', seeding=True)['seeded_bytes'] == 2 * MIB
        assert run('unchanged_before_history')['processed_bytes'] == 0
        before = records[-1]['verified_existing_cipher_bytes']
        for version in range(8):
            data_seeds[0] = f'new-version-{version}'
            set_documents()
            assert run('one_changed_receipt')['downloaded_bytes'] == 2 * MIB
        assert run('unchanged_after_history')['processed_bytes'] == 0
        assert records[-1]['verified_existing_cipher_bytes'] == before
        assert len(list(config['object_root'].glob('*/*/data.age'))) == 11
        peak = next((int(path.read_text()) for path in (
            Path('/sys/fs/cgroup/memory.peak'),
            Path('/sys/fs/cgroup/memory/memory.max_usage_in_bytes'),
        ) if path.is_file()), None)
        print(json.dumps({'status': 'passed', 'staged_plaintext_receipt_bytes': 0,
                          'peak_container_bytes': peak, 'python_peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          'runs': records}, sort_keys=True))


if __name__ == '__main__':
    main()

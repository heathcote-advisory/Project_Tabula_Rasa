"""Incremental NAS operation with real PostgreSQL and age, and scoped fake Drive."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest
from sqlalchemy import text

from scripts import nas_incremental_receipts as incremental
from scripts import nas_receipt_backup as runner
from scripts.manage_document_storage import execute
from tabula_rasa.application.documents import DocumentValidationError
from tabula_rasa.http.connections import google_store
from tabula_rasa.infrastructure.document_archive import DocumentArchive
from tabula_rasa.infrastructure.postgres.composition import create_postgres_services
from tabula_rasa.infrastructure.postgres.documents import PostgresReceiptRepository
from tabula_rasa.infrastructure.postgres.identity import database_identity
from tests.postgres.document_restore_support import cloned_database
from tests.postgres.test_nas_receipt_backup import production


pytestmark = pytest.mark.skipif(not shutil.which('age') or not shutil.which('age-keygen'),
                                reason='Real age tools required for ciphertext verification.')


@pytest.fixture
def nas_receipts(database, tmp_path, monkeypatch):
    with monkeypatch.context() as setup:
        original, payloads, secrets, clients = production(database, tmp_path, setup)
    storage = tmp_path / 'nas'
    storage.mkdir(mode=0o700)
    marker = storage / '.receipt-backup-marker'
    key = tmp_path / 'test-identity'
    recipients = tmp_path / 'recipients.txt'
    path = tmp_path / 'config.json'
    with runner.private_files():
        marker.write_text('b' * 32)
        subprocess.run(['age-keygen', '-o', str(key)], capture_output=True, check=True)
        recipients.write_bytes(subprocess.run(['age-keygen', '-y', str(key)], capture_output=True, check=True).stdout)
        raw = dict(format=2, environment='production', database_sha256=original['database_sha256'],
                   storage=str(storage), storage_marker='b' * 32, recipients_file=str(recipients),
                   approval_sha256='a' * 64, entities=original['entities'], schedule='twice_daily',
                   minimum_free_bytes=1, max_capture_bytes=1024, timeout_seconds=60, delay_seconds=1)
        runner.nas.write_json(path, raw)

    downloads = []
    def drive_factory(_config, grant):
        return clients[grant['receipt_folder']['id']]

    for folder, client in clients.items():
        def download(storage_key, *, max_bytes=None, client=client, folder=folder):
            if max_bytes is not None:
                downloads.append((folder, storage_key, max_bytes))
            return client.bytes[storage_key]
        monkeypatch.setattr(client, 'download_file', download)
    monkeypatch.setattr('tabula_rasa.google_drive.GoogleDriveClient', drive_factory)

    original_capture = incremental.capture
    def child(args, *unused, **kwargs):
        partial = config()['root'] / 'incomplete' / args[args.index('--generation') + 1]
        attempt = incremental.read_json(partial / 'attempt.json')
        assert attempt['binding_sha256'] == config()['binding_sha256']
        previous = attempt['last_success']
        selected = config()
        points = runner.verify_generation(selected, previous, verify_objects=False)['businesses'] if previous else {}
        seed_map = incremental.read_json(args[-1]) if '--seed-map' in args else {}
        try:
            result = original_capture(selected, partial, database, secrets, previous=points,
                                      seed_map={entity: Path(path) for entity, path in seed_map.items()},
                                      started_at=attempt['capture_started_at'], wait=lambda _: None)
        except runner.nas.BackupError as exc:
            runner.nas.write_json(partial / 'capture-failure.json', {'code': str(exc)})
            raise runner.nas.BackupError('source') from None
        runner.nas.write_json(partial / 'capture-result.json', result)

    monkeypatch.setattr(runner.nas, 'command', child)

    def config():
        return runner.load_config(path)

    def run(*, seed_map=None):
        with runner.private_files():
            return runner.backup(config(), path, seed_map=seed_map)

    return config, path, raw, key, payloads, secrets, clients, downloads, run


def repo(database, enrollment):
    return PostgresReceiptRepository(database, enrollment['entity_id'], store_kind='google_drive',
                                    store_scope_key=enrollment['scope_key'])


def materialize(config, generation, position, identity, path):
    return incremental.materialize(config, runner.generation_folder(config, generation), position, identity, path)


def test_seed_checkpoint_no_change_versions_and_isolated_historical_restore(database, tmp_path, nas_receipts, capsys):
    config, path, raw, identity, payloads, secrets, clients, downloads, run = nas_receipts
    alpha, beta = raw['entities']
    alpha_docs = repo(database, alpha).retained_documents()
    beta_docs = repo(database, beta).retained_documents()
    # Independently selected raw NAS copy and one older canonical recovery archive.
    raw_seed = tmp_path / 'raw-seed'
    raw_seed.mkdir(mode=0o700)
    first_alpha = alpha_docs[0]
    first_bytes = clients[alpha['scope_key']].bytes[first_alpha.storage_key]
    from tests.postgres.test_drive_document_recovery import backup
    prior_beta = tmp_path / 'prior-beta'
    with runner.private_files():
        runner.nas.write_json(path, {**raw, 'max_capture_bytes': 7})
        candidate = raw_seed / (first_alpha.metadata.document_id + '.bin')
        candidate.write_bytes(first_bytes)
        backup(database, secrets, payloads['beta']['source'], prior_beta)
        seeds = tmp_path / 'seed-map.json'
        runner.nas.write_json(seeds, {'alpha': str(raw_seed), 'beta': str(prior_beta)})

    result = run(seed_map=seeds)
    assert result == {'status': 'progress', 'code': 'capture_budget', 'processed_bytes': len(first_bytes),
                      'seeded_bytes': len(first_bytes), 'downloaded_bytes': 0}
    assert runner.health(config(), runner.nas.instant())['status'] == 'progress'
    assert 'last_success' not in runner.nas.read_state(config()['root'])
    first_cipher = next(config()['object_root'].glob('*/*/data.age'))
    first_cipher_bytes = first_cipher.read_bytes()
    assert runner.main(['run', '--config', str(path), '--seed-map', str(seeds), '--batches', '5']) == 0
    batch_result = json.loads(capsys.readouterr().out)
    assert batch_result['status'] == 'complete' and batch_result['batches'] == 3
    assert batch_result['downloaded_bytes'] == alpha_docs[1].metadata.byte_size
    assert batch_result['seeded_bytes'] == sum(doc.metadata.byte_size for doc in beta_docs)
    first = batch_result['generation']
    assert first_cipher.read_bytes() == first_cipher_bytes
    assert len(downloads) == 1

    unchanged = run()
    assert unchanged['downloaded_bytes'] == unchanged['seeded_bytes'] == unchanged['processed_bytes'] == 0
    assert len(downloads) == 1
    point = runner.verify_generation(config(), unchanged['generation'])
    assert len(point['businesses']) == 2
    for position, enrollment in enumerate((alpha, beta), 1):
        artifact_path = tmp_path / f'unchanged-{position}'
        assert materialize(config(), unchanged['generation'], position, identity, artifact_path)['documents'] == 2
        archive = DocumentArchive(artifact_path, enrollment['entity_id'])
        for doc in archive.documents:
            assert archive.fetch(archive.entity_id, doc.storage_key) == clients[enrollment['scope_key']].bytes[doc.storage_key]
        with pytest.raises(DocumentValidationError):
            DocumentArchive(artifact_path, (beta if position == 1 else alpha)['entity_id'])
    alpha_scope, beta_scope = (incremental.scoped_key(config(), entity) for entity in (alpha, beta))
    alpha_key = incremental.object_key(alpha_scope, first_alpha)
    assert incremental.object_key(beta_scope, first_alpha) != alpha_key
    with pytest.raises(runner.nas.BackupError, match='archive_integrity'):
        incremental.check_object(config(), beta_scope, alpha_key, point['businesses'][alpha_scope]['objects'][alpha_key])

    # Use a new operating budget, while keeping the existing business object scopes.
    historical_config = config()
    with runner.private_files():
        runner.nas.write_json(path, raw)
    original_config = config()
    assert original_config['root'] != historical_config['root']
    assert original_config['object_root'] == historical_config['object_root']

    with cloned_database(database) as isolated:
        alpha_client = clients[alpha['scope_key']]
        original = first_alpha
        new_locator = uuid4().hex
        replacement = b'replacement alpha bytes'
        new_hash = hashlib.sha256(replacement).hexdigest()
        alpha_client.files[new_locator] = {
            **alpha_client.files[original.storage_key], 'id': new_locator, 'size': str(len(replacement)),
            'appProperties': {**alpha_client.files[original.storage_key]['appProperties'],
                              'tabulaRasaSha256': new_hash},
        }
        alpha_client.bytes[new_locator] = replacement
        new_id = uuid4().hex
        grant = payloads['alpha']['source']
        store = google_store({**grant, 'store_scope_key': alpha['scope_key'],
                              'required_scopes': grant['google_drive']['scopes']}, grant)
        services = create_postgres_services(database, 'alpha', document_store=store, document_store_kind='google_drive')
        added = services.receipts.upload(new_id, 'new.pdf', b'new receipt')
        services.receipts.repository.register_document(replace(
            added, open_url='https://drive.google.com/file/d/' + added.storage_key + '/view'))
        with database.transaction() as connection:
            connection.execute(text("""UPDATE documents SET storage_key=:locator, byte_size=:size, sha256=:hash
                WHERE entity_id='alpha' AND id=:id"""), {'locator': new_locator, 'size': len(replacement),
                                                        'hash': new_hash, 'id': original.metadata.document_id})
        changed = run()
        assert changed['downloaded_bytes'] == len(replacement) + len(b'new receipt')
        assert len(downloads) == 3

        # Change only metadata, including locator and link, and remove a different receipt.
        rename_locator = uuid4().hex
        with database.transaction() as connection:
            connection.execute(text("""UPDATE documents SET stored_filename='renamed.pdf', storage_key=:locator
                WHERE entity_id='alpha' AND id=:id"""), {'locator': rename_locator,
                                                        'id': original.metadata.document_id})
            connection.execute(text("DELETE FROM document_links WHERE entity_id='alpha'"))
            connection.execute(text("DELETE FROM documents WHERE entity_id='alpha' AND id=:id"),
                               {'id': alpha_docs[1].metadata.document_id})
        latest = run()
        assert latest['downloaded_bytes'] == 0 and len(downloads) == 3
        materialize(original_config, latest['generation'], 1, identity, tmp_path / 'latest')
        current = DocumentArchive(tmp_path / 'latest', 'alpha')
        assert current.fetch('alpha', rename_locator) == replacement
        assert current.metadata('alpha', rename_locator).metadata.stored_filename == 'renamed.pdf'
        assert not current.artifact['domains']['document_links']
        assert len(current.documents) == 2

        for position, enrollment in enumerate((alpha, beta), 1):
            entity = enrollment['entity_id']
            restored_path = tmp_path / ('historical-' + entity)
            materialize(historical_config, first, position, identity, restored_path)
            archive = DocumentArchive(restored_path, entity)
            assert len(archive.documents) == len(alpha_docs if entity == 'alpha' else beta_docs)
            if entity == 'alpha':
                assert archive.fetch(entity, original.storage_key) == first_bytes
            options = dict(operation='restore', environment='staging', archive_path=restored_path, revision=1,
                           source_database_sha256=database_identity(database),
                           target_database_sha256=database_identity(isolated))
            plan = execute(isolated, secrets, payloads[entity]['target'], **options)
            result = execute(isolated, secrets, payloads[entity]['target'], **options, apply=True,
                             expected_plan=plan['plan_sha256'], approval_sha256='c' * 64)
            assert result['verified'] == 2 and result['promoted']
            target = payloads[entity]['target']
            assert sorted(clients[target['scope_key']].bytes.values()) == sorted(
                archive.fetch(entity, doc.storage_key) for doc in archive.documents)
            with isolated.transaction(read_only=True) as connection:
                links = connection.scalars(text("SELECT document_id FROM document_links WHERE entity_id=:entity"),
                                           {'entity': entity}).all()
            assert links == [row['document_id'] for row in archive.artifact['domains']['document_links']]
    assert len(list(config()['object_root'].glob('*/*/data.age'))) == 6


@pytest.mark.parametrize('failure', ['missing', 'corrupt', 'checksum', 'changed_binding'])
def test_failed_capture_keeps_previous_pointer(database, nas_receipts, failure, monkeypatch):
    config, _, raw, _, _, _, clients, downloads, run = nas_receipts
    last = run()['generation']
    enrollment = raw['entities'][0]
    doc = repo(database, enrollment).retained_documents()[0]
    scope = incremental.scoped_key(config(), enrollment)
    folder = incremental.object_folder(config(), scope, incremental.object_key(scope, doc))
    if failure == 'missing':
        shutil.rmtree(folder)
    elif failure == 'corrupt':
        cipher = folder / 'data.age'
        data = cipher.read_bytes()
        cipher.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    elif failure == 'checksum':
        canonical = b'canonical bytes'
        digest = hashlib.sha256(canonical).hexdigest()
        client = clients[enrollment['scope_key']]
        client.files[doc.storage_key]['size'] = str(len(canonical))
        client.files[doc.storage_key]['appProperties']['tabulaRasaSha256'] = digest
        client.bytes[doc.storage_key] = b'x' * len(canonical)
        with database.transaction() as connection:
            connection.execute(text("UPDATE documents SET sha256=:hash, byte_size=:size WHERE entity_id='alpha' AND id=:id"),
                               {'hash': digest, 'size': len(canonical), 'id': doc.metadata.document_id})
    else:
        real = incremental.bound_connection
        def change_after_snapshot(db, row):
            current = real(db, row)
            if row == raw['entities'][1]:
                with db.transaction() as connection:
                    connection.execute(text("UPDATE external_connections SET revision=revision+1 WHERE entity_id='alpha'"))
            return current
        monkeypatch.setattr(incremental, 'bound_connection', change_after_snapshot)

    expected = {'missing': 'archive_integrity', 'corrupt': 'archive_integrity',
                'checksum': 'receipt_checksum', 'changed_binding': 'source_binding'}[failure]
    with pytest.raises(runner.nas.BackupError, match=expected):
        run()
    state = runner.nas.read_state(config()['root'])
    assert state['last_success'] == last and state['result'] == 'failed' and state['code'] == expected
    assert len(list((config()['root'] / 'complete').iterdir())) == 1
    assert len(downloads) == (5 if failure == 'checksum' else 4)


def test_interrupted_capture_reuses_published_checkpoint(nas_receipts, monkeypatch):
    config, _, _, _, _, _, _, downloads, run = nas_receipts
    publish = incremental.publish_object
    def interrupt(*args):
        if len(downloads) == 2:
            raise runner.nas.BackupError('encryption')
        return publish(*args)

    with monkeypatch.context() as attempt:
        attempt.setattr(incremental, 'publish_object', interrupt)
        with pytest.raises(runner.nas.BackupError, match='encryption'):
            run()
    assert 'last_success' not in runner.nas.read_state(config()['root'])
    first = next(config()['object_root'].glob('*/*/data.age'))
    ciphertext = first.read_bytes()
    assert run()['status'] == 'complete'
    assert len(downloads) == 5 and downloads[0] not in downloads[2:]
    assert first.read_bytes() == ciphertext
    assert len(list(config()['object_root'].glob('*/*/data.age'))) == 4


def test_materialize_recovers_intact_business_when_other_manifest_is_missing(nas_receipts, tmp_path):
    config, _, _, identity, _, _, _, _, run = nas_receipts
    selected = config()
    generation = run()['generation']
    folder = runner.generation_folder(selected, generation)
    missing_scope = incremental.scoped_key(selected, selected['entities'][1])
    (folder / (missing_scope + '.age')).unlink()

    with pytest.raises(runner.nas.BackupError, match='archive_integrity'):
        runner.verify_generation(selected, generation)
    assert materialize(selected, generation, 1, identity, tmp_path / 'intact')['documents'] == 2
    with pytest.raises(runner.nas.BackupError, match='archive_integrity'):
        materialize(selected, generation, 2, identity, tmp_path / 'missing')
    assert not (tmp_path / 'missing').exists()


@pytest.mark.parametrize('content', [b'{', b'null', b'{}'])
def test_materialize_rejects_invalid_encrypted_manifest(nas_receipts, tmp_path, capsys, content):
    config, path, _, identity, _, _, _, _, run = nas_receipts
    selected = config()
    generation = run()['generation']
    folder = runner.generation_folder(selected, generation)
    scope = incremental.scoped_key(selected, selected['entities'][0])
    ciphertext = folder / (scope + '.age')
    with runner.private_files():
        index = incremental.generation_index(selected, folder)
        ciphertext.unlink()
        index['businesses'][scope]['manifest'] = incremental.encrypt(
            selected, selected['recipients_file'], ciphertext, content)
        runner.nas.write_json(folder / 'manifest.json', index)

    output = tmp_path / 'recovered'
    assert runner.main(['materialize', '--config', str(path), '--generation', generation,
                        '--business-position', '1', '--identity-file', str(identity), '--output', str(output)]) == 1
    assert json.loads(capsys.readouterr().out)['code'] == 'archive_integrity'
    assert not output.exists()

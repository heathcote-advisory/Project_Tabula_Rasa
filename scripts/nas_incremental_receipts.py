"""Business-scoped, encrypted receipt checkpoints and offline materialization."""
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from scripts import nas_postgres_backup as nas
from scripts.drive_document_recovery import drive_connection, current_drive_grant
from scripts.recovery_point_health import checksum, private_directory, sha
from tabula_rasa.application.document_recovery import verify_document
from tabula_rasa.application.documents import MAX_RECEIPT_BYTES, DocumentValidationError
from tabula_rasa.bookkeeping_export.files import write_artifact, write_private_bytes
from tabula_rasa.bookkeeping_export.format import canonical_json, validate_artifact
from tabula_rasa.http.connections import google_store
from tabula_rasa.infrastructure.document_archive import DocumentArchive, archive_binding
from tabula_rasa.infrastructure.postgres.composition import create_postgres_export_service
from tabula_rasa.infrastructure.postgres.documents import PostgresReceiptRepository


FORMAT = 2
CODES = {
    'capture_budget': 'Run another bounded receipt batch to finish the current recovery point.',
    'receipt_too_large': 'Increase the per-run byte budget to cover the largest approved receipt.',
    'receipt_checksum': 'Receipt bytes differ from the canonical size or checksum. Reconcile the source or seed copy.',
    'receipt_metadata': 'Reconcile missing or invalid canonical receipt metadata privately.',
    'source_binding': 'Inspect the enrolled connection and retry against a stable canonical point.',
    'drive_access': 'Check receipt presence and access in the exact enrolled Drive folder.',
    'drive_authorization': 'Inspect authorization for the enrolled Drive folder.',
    'document_access': 'Inspect the canonical receipt locator and the selected verification source.',
    'unsupported_database_schema': 'Qualify the receipt runner against the current bookkeeping schema.',
    'archive_integrity': 'Inspect and recover the affected ciphertext from a verified copy before retrying.',
}


def scoped_key(config, enrollment):
    return sha({'database': config['database_sha256'], 'storage': config['storage_marker'],
                'recipients': config['recipients_sha256'], 'business': enrollment})


def object_key(scope, document):
    return sha([scope, document.metadata.sha256])


def object_folder(config, scope, key):
    return config['object_root'] / checksum(scope) / checksum(key)


def read_json(path):
    return json.loads(nas.protected(path).read_text(encoding='utf-8'))


def description(cipher):
    cipher = nas.protected(cipher)
    size = cipher.stat().st_size
    if not size:
        raise nas.BackupError('archive_integrity')
    return {'bytes': size, 'sha256': nas.digest(cipher)}


def check_cipher(cipher, expected):
    try:
        if description(cipher) == expected:
            return
    except (OSError, nas.BackupError):
        pass
    raise nas.BackupError('archive_integrity')


def check_object(config, scope, key, expected=None):
    folder = object_folder(config, scope, key)
    try:
        nas.protected(config['object_root'], directory=True)
        nas.protected(folder.parent, directory=True)
        nas.protected(folder, directory=True)
        descriptor = read_json(folder / 'cipher.json')
    except (OSError, ValueError, nas.BackupError):
        raise nas.BackupError('archive_integrity') from None
    if expected is not None and descriptor != expected:
        raise nas.BackupError('archive_integrity')
    if (not isinstance(descriptor, dict) or set(descriptor) != {'receipt_bytes', 'cipher'}
            or type(descriptor['receipt_bytes']) is not int
            or not 0 < descriptor['receipt_bytes'] <= MAX_RECEIPT_BYTES):
        raise nas.BackupError('archive_integrity')
    check_cipher(folder / 'data.age', descriptor['cipher'])
    return descriptor


def encrypt(config, recipients, ciphertext, content):
    try:
        subprocess.run(['age', '--recipients-file', str(recipients), '--output', str(ciphertext)],
                       input=content, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=config['timeout_seconds'])
    except (OSError, subprocess.SubprocessError):
        raise nas.BackupError('encryption') from None
    with ciphertext.open('r+b') as output:
        os.fsync(output.fileno())
    descriptor = description(ciphertext)
    check_cipher(ciphertext, descriptor)
    return descriptor


def publish_object(config, recipients, scope, key, content):
    destination = object_folder(config, scope, key)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    nas.protected(destination.parent, directory=True)
    for directory in (destination.parent.parent, destination.parent.parent.parent, destination.parent):
        nas.sync_directory(directory)
    pending = Path(tempfile.mkdtemp(prefix='.pending-', dir=destination.parent))
    try:
        descriptor = {'receipt_bytes': len(content),
                      'cipher': encrypt(config, recipients, pending / 'data.age', content)}
        nas.write_json(pending / 'cipher.json', descriptor)
        pending.rename(destination)
        nas.sync_directory(destination.parent)
        return descriptor
    finally:
        if pending.exists():
            shutil.rmtree(pending)


def documents_for(enrollment, artifact):
    entity = enrollment['entity_id']
    validate_artifact(artifact, entity_id=entity)
    mapper = PostgresReceiptRepository(None, entity, store_kind='google_drive',
                                      store_scope_key=enrollment['scope_key'])
    documents = tuple(mapper.document(row) for row in artifact['domains']['documents'])
    for doc in documents:
        metadata = doc.metadata
        if (not re.fullmatch('[0-9a-f]{32}', metadata.document_id)
                or not re.fullmatch('[a-f0-9]{64}', metadata.sha256)
                or type(metadata.byte_size) is not int
                or not 0 < metadata.byte_size <= MAX_RECEIPT_BYTES):
            raise nas.BackupError('receipt_metadata')
    return documents


def seed_reader(enrollment, seed_map):
    path = seed_map.get(enrollment['entity_id'])
    if path is None:
        return lambda doc: None
    if (path / 'binding.json').exists() or (path / 'bookkeeping.json').exists():
        entity = enrollment['entity_id']
        archive = DocumentArchive(path, entity)
        if archive.store_kind != 'google_drive' or archive.scope_key != enrollment['scope_key']:
            raise nas.BackupError('source_binding')
        candidates = {doc.metadata.sha256: doc.storage_key for doc in archive.documents}

        def from_archive(doc):
            locator = candidates.get(doc.metadata.sha256)
            return None if locator is None else archive.fetch(entity, locator)

        return from_archive

    def from_verified_copies(doc):
        candidate = path / (doc.metadata.document_id + '.bin')
        if not candidate.exists() and not candidate.is_symlink():
            return None
        with nas.protected(candidate).open('rb') as stream:
            return stream.read(doc.metadata.byte_size + 1)

    return from_verified_copies


def bound_connection(database, enrollment):
    try:
        return drive_connection(database, enrollment, operation='backup')
    except DocumentValidationError:
        raise nas.BackupError('source_binding') from None


def capture(config, partial, database, secrets, *, previous, seed_map, started_at, wait=time.sleep):
    """Checkpoint bytes immediately. Publish metadata only for a complete stable point."""
    generation = partial.name
    recipients = partial / 'recipients.txt'
    recipients.write_bytes(config['recipients_file'].read_bytes())
    if nas.digest(recipients) != config['recipients_sha256']:
        raise nas.BackupError('source_binding')
    processed = seeded = downloaded = 0
    points = {}
    sources = []
    for enrollment in config['entities']:
        entity = enrollment['entity_id']
        scope = scoped_key(config, enrollment)
        row = bound_connection(database, enrollment)
        exporter = create_postgres_export_service(database, entity)
        artifact = exporter.export()
        documents = documents_for(enrollment, artifact)
        sources.append((enrollment, row, exporter, artifact['manifest']['content_sha256']))
        old_objects = previous.get(scope, {}).get('objects', {})
        objects = {}
        sizes = {}
        seed = seed_reader(enrollment, seed_map)
        source = None
        for doc in documents:
            key = object_key(scope, doc)
            size = doc.metadata.byte_size
            if key in objects:
                if sizes[key] != size:
                    raise nas.BackupError('receipt_metadata')
                continue
            sizes[key] = size
            folder = object_folder(config, scope, key)
            if key in old_objects or folder.exists() or folder.is_symlink():
                objects[key] = check_object(config, scope, key, old_objects.get(key))
                if objects[key]['receipt_bytes'] != size:
                    raise nas.BackupError('receipt_metadata')
                continue
            if size > config['max_capture_bytes']:
                raise nas.BackupError('receipt_too_large')
            if processed + size > config['max_capture_bytes']:
                return {'status': 'progress', 'code': 'capture_budget', 'processed_bytes': processed,
                        'seeded_bytes': seeded, 'downloaded_bytes': downloaded}
            try:
                content = seed(doc)
            except (DocumentValidationError, OSError):
                raise nas.BackupError('receipt_checksum') from None
            from_drive = content is None
            if from_drive:
                if source is None:
                    try:
                        grant = current_drive_grant(secrets, row, 'production')
                    except DocumentValidationError:
                        raise nas.BackupError('source_binding') from None
                    source = google_store(row, grant, validate=True)
                try:
                    content = source.fetch_bounded(entity, doc)
                except DocumentValidationError:
                    raise nas.BackupError('receipt_metadata') from None
                downloaded += size
            else:
                seeded += size
            try:
                verify_document(doc, content)
            except DocumentValidationError:
                raise nas.BackupError('receipt_checksum') from None
            objects[key] = publish_object(config, recipients, scope, key, content)
            del content
            processed += size
            if from_drive:
                wait(config['delay_seconds'])
        manifest = {'format': FORMAT, 'binding_sha256': config['binding_sha256'],
                    'generation': generation, 'enrollment': enrollment,
                    'bookkeeping': artifact}
        points[scope] = {
            'manifest': encrypt(config, recipients, partial / (scope + '.age'),
                                canonical_json(manifest).encode('utf-8')),
            'objects': objects,
        }
    for enrollment, row, exporter, content_hash in sources:
        if (row != bound_connection(database, enrollment)
                or content_hash != exporter.export()['manifest']['content_sha256']):
            raise nas.BackupError('source_binding')
    nas.write_json(partial / 'manifest.json', {
        'format': FORMAT, 'status': 'complete', 'binding_sha256': config['binding_sha256'],
        'generation': generation, 'capture_started_at': started_at,
        'completed_at': nas.stamp(nas.instant()), 'businesses': points,
    })
    return {'status': 'complete', 'processed_bytes': processed, 'seeded_bytes': seeded,
            'downloaded_bytes': downloaded}


def generation_index(config, folder, *, verify_objects=False, business_scope=None):
    try:
        nas.protected(folder.parent, directory=True)
        nas.protected(folder, directory=True)
        index = read_json(folder / 'manifest.json')
        if (index['format'] != FORMAT or index['status'] != 'complete'
                or index['binding_sha256'] != config['binding_sha256']
                or index['generation'] != folder.name
                or set(index['businesses']) != {scoped_key(config, row) for row in config['entities']}):
            raise ValueError
        businesses = index['businesses']
        if business_scope is not None:
            businesses = {business_scope: businesses[business_scope]}
        for scope, point in businesses.items():
            check_cipher(folder / (scope + '.age'), point['manifest'])
            if verify_objects:
                for key, expected in point['objects'].items():
                    check_object(config, scope, key, expected)
        return index
    except (OSError, TypeError, ValueError, KeyError, nas.BackupError):
        raise nas.BackupError('archive_integrity') from None


def decrypt(config, cipher, identity):
    try:
        return subprocess.run(['age', '--decrypt', '--identity', str(identity), str(cipher)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True, timeout=config['timeout_seconds']).stdout
    except (OSError, subprocess.SubprocessError):
        raise nas.BackupError('archive_integrity') from None


def materialize(config, folder, business_position, identity, output):
    """Rebuild one existing-format recovery archive, without a source grant."""
    if not 1 <= business_position <= len(config['entities']) or not output.is_absolute():
        raise nas.BackupError('configuration')
    parent = private_directory(output.parent).resolve()
    if output.exists() or output.is_symlink() or parent.is_relative_to(config['storage'].resolve()):
        raise nas.BackupError('configuration')
    identity = nas.protected(identity)
    enrollment = config['entities'][business_position - 1]
    scope = scoped_key(config, enrollment)
    index = generation_index(config, folder, business_scope=scope)
    point = index['businesses'][scope]
    try:
        manifest = json.loads(decrypt(config, folder / (scope + '.age'), identity))
        if (manifest['format'] != FORMAT or manifest['binding_sha256'] != config['binding_sha256']
                or manifest['generation'] != folder.name or manifest['enrollment'] != enrollment):
            raise nas.BackupError('archive_integrity')
        artifact = manifest['bookkeeping']
        documents = documents_for(enrollment, artifact)
    except (ValueError, TypeError, KeyError):
        raise nas.BackupError('archive_integrity') from None
    if set(point['objects']) != {object_key(scope, doc) for doc in documents}:
        raise nas.BackupError('archive_integrity')
    pending = Path(tempfile.mkdtemp(prefix='.receipt-restore-', dir=parent))
    try:
        for doc in documents:
            key = object_key(scope, doc)
            check_object(config, scope, key, point['objects'][key])
            content = decrypt(config, object_folder(config, scope, key) / 'data.age', identity)
            verify_document(doc, content)
            write_private_bytes(pending / (doc.metadata.document_id + '.bin'), content)
            del content
        write_artifact(pending / 'binding.json', archive_binding(
            enrollment['entity_id'], 'google_drive', enrollment['scope_key'], artifact))
        write_artifact(pending / 'bookkeeping.json', artifact)
        nas.sync_directory(pending)
        # Output is an explicitly selected isolated operator directory.
        if output.exists() or output.is_symlink():
            raise nas.BackupError('configuration')
        pending.rename(output)
        nas.sync_directory(parent)
    finally:
        with suppress(FileNotFoundError):
            shutil.rmtree(pending)
    return {'status': 'materialized', 'documents': len(documents)}

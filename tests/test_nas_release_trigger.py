"""Synthetic dispatches only. No network or NAS credentials."""

from datetime import datetime
from io import BytesIO
import json
from unittest.mock import Mock, patch

from joserfc import jwt
from joserfc.jwk import RSAKey
import pytest

from scripts import nas_release_trigger as trigger


def dispatch(mode, stamp, *, response=b'{"workflow_run_id": 42}'):
    opener = Mock()
    opener.open.return_value = BytesIO(response)
    opener.open.return_value.status = 200
    with patch.object(trigger, 'installation_token', return_value='synthetic'):
        result = trigger.dispatch(mode, Mock(), now=datetime.fromisoformat(stamp), opener=opener)
    assert result == 42
    opener.open.assert_called_once()
    request = opener.open.call_args.args[0]
    assert request.get_method() == 'POST'
    assert request.get_header('X-github-api-version') == '2026-03-10'
    assert request.get_header('Authorization') == 'Bearer synthetic'
    return request.full_url, json.loads(request.data)


@pytest.mark.parametrize('stamp', [
    '2026-03-08T07:00:00+00:00',  # 03:00 EDT
    '2026-11-01T08:05:00+00:00',  # 03:05 EST
    '2026-12-17T08:15:00+00:00',  # 03:15 EST
    '2026-12-17T09:30:00+00:00',  # 04:30 EST
    '2026-03-08T09:59:59+00:00',  # 05:59:59 EDT
])
def test_only_eastern_date_and_main_reach_production(stamp):
    url, body = dispatch('release', stamp)
    assert url == ('https://api.github.com/repos/heathcote-advisory/Project_Tabula_Rasa/'
                   'actions/workflows/commercial-schema-window.yml/dispatches')
    assert body == {'ref': 'main', 'inputs': {'release_date': stamp[:10]}}


def test_diagnostic_uses_existing_non_deploying_workflow_outside_window():
    url, body = dispatch('diagnose', '2026-12-17T17:30:00+00:00')
    assert url == 'https://api.github.com' + trigger.WORKFLOWS + '/commercial-preflight.yml/dispatches'
    assert body == {'ref': 'main'}


@pytest.mark.parametrize('mode,clock', [('release', '07:59'), ('release', '11:00'), ('other', '08:05')])
def test_invalid_invocation_never_reads_token_or_contacts_github(mode, clock):
    token, opener = Mock(), Mock()
    with pytest.raises(ValueError):
        trigger.dispatch(mode, token, now=datetime.fromisoformat(f'2026-12-17T{clock}:00+00:00'), opener=opener)
    assert not token.mock_calls
    opener.open.assert_not_called()


@pytest.mark.parametrize('body', [b'{}', b'{"workflow_run_id":false}', b'not JSON'])
def test_dispatch_needs_confirmed_run_identity(body):
    with pytest.raises((ValueError, KeyError)):
        dispatch('diagnose', '2026-12-17T17:30:00+00:00', response=body)


def test_uncertain_dispatch_is_sanitized_and_never_reposted(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(trigger, 'installation_token', Mock(return_value='synthetic'))
    opener = Mock()
    opener.open.side_effect = TimeoutError('sensitive')
    monkeypatch.setattr(trigger, 'build_opener', Mock(return_value=opener))
    assert trigger.main(['diagnose', '--config-dir', str(tmp_path)]) == 1
    opener.open.assert_called_once()
    result = capsys.readouterr()
    assert not result.out and 'unconfirmed' in result.err
    assert 'sensitive' not in result.err and 'synthetic' not in result.err


@pytest.mark.parametrize('accepted', [True, False])
def test_optional_heartbeat_only_confirms_dispatch(monkeypatch, tmp_path, accepted):
    heartbeat = tmp_path / 'heartbeat'
    heartbeat.write_text('fixture')
    send = Mock(return_value=42, side_effect=None if accepted else TimeoutError())
    notify = Mock()
    monkeypatch.setattr(trigger, 'dispatch', send)
    monkeypatch.setattr(trigger, 'signal', notify)
    options = ['--config-dir', 'fixture', '--heartbeat-file', str(heartbeat)]
    with pytest.raises(SystemExit):
        trigger.main(['diagnose', *options])
    send.assert_not_called()
    assert trigger.main(['release', *options]) == (0 if accepted else 1)
    notify.assert_called_once_with('fixture', accepted)
    send.assert_called_once()


def test_short_lived_installation_request_is_bound_to_one_repository(tmp_path):
    key = RSAKey.generate_key(2048, private=True)
    (tmp_path / 'app.json').write_text('{"client_id":"fixture","installation_id":123}')
    (tmp_path / 'app.pem').write_bytes(key.as_pem(private=True))
    now = datetime.now(trigger.EASTERN)
    opener = Mock()
    opener.open.return_value = BytesIO(b'{"token":"fixture"}')
    opener.open.return_value.status = 201
    assert trigger.installation_token(tmp_path, now, opener) == 'fixture'
    request = opener.open.call_args.args[0]
    assert request.full_url == 'https://api.github.com/app/installations/123/access_tokens'
    assert json.loads(request.data) == {
        'repositories': ['Project_Tabula_Rasa'], 'permissions': {'actions': 'write'},
    }
    signed = request.get_header('Authorization').removeprefix('Bearer ')
    claims = jwt.decode(signed, key, algorithms=['RS256']).claims
    assert claims == {'iss': 'fixture', 'iat': int(now.timestamp()) - 60, 'exp': int(now.timestamp()) + 300}

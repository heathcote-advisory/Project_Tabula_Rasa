"""Ask GitHub to inspect or consider a release. No Render or database access."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
from urllib.request import Request, build_opener
from zoneinfo import ZoneInfo

from joserfc import jwt
from joserfc.jwk import RSAKey

from scripts.operational_heartbeat import NoRedirects, signal


REPOSITORY = 'Project_Tabula_Rasa'
WORKFLOWS = f'/repos/heathcote-advisory/{REPOSITORY}/actions/workflows'
EASTERN = ZoneInfo('America/New_York')


def post(opener, path, token, payload, expected):
    request = Request('https://api.github.com' + path, data=json.dumps(payload).encode(), headers={
        'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json',
        'Content-Type': 'application/json', 'X-GitHub-Api-Version': '2026-03-10',
        'User-Agent': 'tabula-nas-release-trigger',
    })
    with opener.open(request, timeout=20) as response:
        if response.status != expected:
            raise ValueError('GitHub request unconfirmed.')
        return json.load(response)


def installation_token(config, now, opener):
    app = json.loads((config / 'app.json').read_text(encoding='utf-8'))
    installation = app['installation_id']
    if type(installation) is not int or installation <= 0:
        raise ValueError('Invalid GitHub App installation.')
    key = RSAKey.import_key((config / 'app.pem').read_bytes())
    issued = int(now.timestamp())
    assertion = jwt.encode({'alg': 'RS256'}, {'iss': app['client_id'], 'iat': issued - 60, 'exp': issued + 300}, key)
    result = post(opener, f'/app/installations/{installation}/access_tokens', assertion, {
        'repositories': [REPOSITORY], 'permissions': {'actions': 'write'},
    }, 201)
    return result['token']


def dispatch(mode, config, *, now, opener=None):
    local = now.astimezone(EASTERN)
    payload = {'ref': 'main'}
    if mode == 'diagnose':
        workflow = 'commercial-preflight.yml'
    elif mode == 'release' and local.hour == 3 and local.minute < 15:
        # Stay inside even the shortest supported start window. GitHub checks its own clock.
        workflow = 'commercial-schema-window.yml'
        payload['inputs'] = {'release_date': local.date().isoformat()}
    else:
        raise ValueError('Unsupported action or outside the NAS dispatch interval.')

    opener = opener or build_opener(NoRedirects())
    token = installation_token(config, now, opener)
    result = post(opener, f'{WORKFLOWS}/{workflow}/dispatches', token, payload, 200)
    run_id = result['workflow_run_id']
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('Missing run identity.')
    return run_id


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('mode', choices=('diagnose', 'release'))
    parser.add_argument('--config-dir', type=Path, required=True)
    parser.add_argument('--heartbeat-file', type=Path, help='Optional dispatch-only heartbeat for the release timer.')
    args = parser.parse_args(argv)
    if args.mode == 'diagnose' and args.heartbeat_file:
        parser.error('A diagnostic cannot satisfy the release heartbeat.')

    run_id = None
    try:
        run_id = dispatch(args.mode, args.config_dir, now=datetime.now(EASTERN))
    except Exception:
        # A timeout may follow acceptance. Never repeat the POST or print remote details.
        print('Dispatch unconfirmed. Inspect GitHub Actions before retrying.', file=sys.stderr)
    else:
        print(f'GitHub accepted {args.mode} run {run_id}. Check Actions for the outcome.')
    if args.heartbeat_file:
        try:
            signal(args.heartbeat_file.read_text(encoding='ascii').strip(), run_id is not None)
        except Exception:
            print('Dispatch heartbeat unconfirmed. Inspect monitoring separately.', file=sys.stderr)
            return 1
    return 0 if run_id is not None else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Persistent shared search credentials. Public responses never contain secrets."""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import urllib.request
import urllib.error

LOCK = threading.RLock()
USAGE_LOCK = threading.Lock()
USAGE_CACHE = {}
store_path = lambda: Path(os.environ.get('VERIFIER_DATA_DIR') or Path(__file__).resolve().parent) / 'search_credentials.json'


def saved():
    with LOCK:
        path = store_path()
        if not path.exists():
            return {}
        result = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(result, dict):
            raise ValueError('Invalid saved search configuration')
        return result


def tavily_key():
    return saved().get('tavily_api_key', os.environ.get('TAVILY_API_KEY', '')).strip()


def provider_override():
    return 'hybrid' if saved().get('tavily_api_key') else None


def persist(key):
    with LOCK:
        path = store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix='.search-credentials-', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                json.dump({'tavily_api_key': key} if key else {}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def public_status(app):
    from importlib import import_module
    providers = import_module(('.radar_providers' if __package__ else 'radar_providers'), __package__)
    own = import_module(('.independent_search' if __package__ else 'independent_search'), __package__)
    index = own.Index(app.STATE_ROOT / 'search_index.sqlite3')
    return {'configured': bool(tavily_key()), 'saved_in_settings': bool(saved().get('tavily_api_key')),
            'shared': True, 'management_password_required': bool(os.environ.get('VERIFIER_WEB_PASSWORD')),
            'search_status': providers.search_status(index)}


def can_manage(handler):
    password = os.environ.get('VERIFIER_WEB_PASSWORD', '')
    if not password:
        return True
    try:
        scheme, token = handler.headers.get('Authorization', '').split(' ', 1)
        _, supplied = base64.b64decode(token, validate=True).decode('utf-8').split(':', 1)
        return scheme.casefold() == 'basic' and hmac.compare_digest(supplied.encode(), password.encode())
    except (ValueError, UnicodeError, binascii.Error):
        return False


def fetch_usage(app, key):
    if not app.public_url('https://api.tavily.com/usage'):
        raise ValueError('Could not reach Tavily.')
    request = urllib.request.Request('https://api.tavily.com/usage', headers={'Authorization': 'Bearer ' + key})
    try:
        with app.OPENER.open(request, timeout=8) as response:
            data = json.loads(response.read(100_000))
        if not isinstance(data, dict) or not isinstance(data.get('key'), dict) or not isinstance(data.get('account'), dict):
            raise ValueError('Invalid usage response')
        def number(value):
            return value if type(value) in (int, float) and 0 <= value < 1e15 else None
        def budget(used, limit):
            used, limit = number(used), number(limit)
            return {'used': used, 'limit': limit, 'remaining': max(0, limit - used) if used is not None and limit is not None else None}
        key_data, account = data['key'], data['account']
        key_budget = budget(key_data.get('usage'), key_data.get('limit'))
        key_budget['unlimited'] = 'limit' in key_data and key_data['limit'] is None
        plan = budget(account.get('plan_usage'), account.get('plan_limit'))
        paygo = budget(account.get('paygo_usage'), account.get('paygo_limit'))
        account_remaining = (plan['remaining'] + paygo['remaining']
                             if plan['remaining'] is not None and paygo['remaining'] is not None else None)
        limits = [v for v in (key_budget['remaining'], account_remaining) if v is not None]
        included_limits = [v for v in (key_budget['remaining'], plan['remaining']) if v is not None]
        return {'available': True, 'plan_name': str(account.get('current_plan', 'Not reported'))[:80],
                'key': key_budget, 'plan': plan, 'paygo': paygo,
                'remaining': min(limits) if limits else None,
                'included_remaining': min(included_limits) if included_limits else None,
                'checked_at': time.time()}
    except urllib.error.HTTPError as exc:
        messages = {401: 'Tavily rejected this API key.', 403: 'Tavily denied access for this API key.',
                    429: 'Tavily is rate limiting usage checks. Try again shortly.'}
        raise ValueError(messages.get(exc.code, 'Tavily usage is temporarily unavailable.')) from None
    except (OSError, ValueError, TypeError):
        raise ValueError('Could not read Tavily usage. Try again shortly.') from None


def usage(app):
    key = tavily_key()
    if not key:
        return {'available': False, 'reason': 'Save a Tavily API key to see usage.'}
    with USAGE_LOCK:
        if USAGE_CACHE.get('key') == key and USAGE_CACHE.get('expires', 0) > time.monotonic():
            return USAGE_CACHE['result']
        try:
            result = fetch_usage(app, key)
        except ValueError as exc:
            result = {'available': False, 'reason': str(exc)}
        USAGE_CACHE.update(key=key, result=result, expires=time.monotonic() + 60)
        return result


def handle_get(app, handler, parsed):
    if parsed.path == '/api/settings/search/usage':
        handler.reply(usage(app))
        return True
    if parsed.path != '/api/settings/search':
        return False
    handler.reply(public_status(app))
    return True


def handle_post(app, handler, path):
    if path != '/api/settings/search':
        return False
    # Custom header plus JSON prevents cross-origin forms from changing the key.
    if handler.headers.get('X-Settings-UI') != '1' or handler.headers.get_content_type() != 'application/json':
        handler.reply({'error': 'Use the Settings page to update search credentials.'}, 403)
        return True
    if not can_manage(handler):
        handler.reply({'error': 'Enter the existing website owner password to change the shared key.'}, 403)
        return True
    try:
        length = int(handler.headers.get('Content-Length', '0'))
        if not 1 <= length <= 4096:
            raise ValueError('Expected a settings request of at most 4 KB.')
        payload = json.loads(handler.rfile.read(length))
        if not isinstance(payload, dict) or payload.get('action') not in ('save', 'reset'):
            raise ValueError('Choose save or reset.')
        with app.JOB_LOCK:
            if app.JOB['state'] == 'running':
                handler.reply({'error': 'Wait for the active scan to finish before changing the key.'}, 409)
                return True
        key = payload.get('api_key', '')
        if payload['action'] == 'save':
            if not isinstance(key, str) or not 10 <= len(key.strip()) <= 512 or any(c.isspace() for c in key.strip()) or not key.strip().isascii():
                raise ValueError('Enter a valid Tavily API key without spaces.')
            key = key.strip()
            checked_usage = fetch_usage(app, key)
        else:
            key = ''
        with app.JOB_LOCK:
            if app.JOB['state'] == 'running':
                handler.reply({'error': 'A scan started. Wait for it to finish before saving.'}, 409)
                return True
            persist(key)
            with USAGE_LOCK:
                USAGE_CACHE.clear()
                if key:
                    USAGE_CACHE.update(key=key, result=checked_usage, expires=time.monotonic() + 60)
            if key:
                connection = app.radar_service.connect(app)
                try:
                    settings = app.radar_service.settings_for(connection)
                    settings['search'] = True
                    connection.execute('INSERT OR REPLACE INTO radar_settings VALUES (1,?)', (json.dumps(settings),))
                    connection.commit()
                finally:
                    connection.close()
        message = ('Connection checked. The shared key is saved and LinkedIn search is enabled for everyone. Run a new Radar scan for fresh results.'
                   if key else 'Server defaults restored. Run a new Radar scan to refresh results.')
        handler.reply({**public_status(app), 'message': message})
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        # Validation strings are controlled above; never echo payloads or service bodies.
        message = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else 'Invalid settings request.'
        handler.reply({'error': message}, 400)
    except OSError:
        handler.reply({'error': 'Could not save search settings. Check server storage and retry.'}, 500)
    return True

#!/usr/bin/env python3
"""Go/no-go check of a production env file before activating the pilot.

Usage: preflight-pilot.py [/opt/atom/.env.prod]
Reads the file only (never the network, never the server). Exit 1 on any
blocker; warnings do not fail. Secrets are never printed.
"""
import json
import re
import stat
import sys
from pathlib import Path

PLACEHOLDERS = ('yourdomain', 'example.', 'changeme', 'change-me', 'your-secret', 'replace')
TRUTHY = ('1', 'true', 'yes')


def parse_env(text):
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.partition('=')
        value = value.split(' #', 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def _placeholder(value):
    return any(token in value.lower() for token in PLACEHOLDERS)


def check(values, mode=None):
    blockers, warnings = [], []
    if mode is not None and mode & (stat.S_IRWXG | stat.S_IRWXO):
        blockers.append('env file must be mode 600 (group/other have access)')

    secret = values.get('SECRET_KEY', '')
    if len(secret) < 32 or _placeholder(secret):
        blockers.append('SECRET_KEY missing, shorter than 32 chars or a placeholder')

    db = values.get('ATOM_DATABASE_URL', '')
    if not db.startswith('postgresql+asyncpg://'):
        blockers.append('ATOM_DATABASE_URL must be postgresql+asyncpg://...')
    elif re.search(r'@(localhost|127\.0\.0\.1)[:/]', db):
        blockers.append('ATOM_DATABASE_URL points to localhost; use the managed Postgres')
    elif _placeholder(db):
        blockers.append('ATOM_DATABASE_URL looks like a placeholder')

    domain = values.get('ATOM_DOMAIN', '')
    if not re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+', domain) or _placeholder(domain):
        blockers.append('ATOM_DOMAIN must be a real hostname without scheme or path')

    for key in ('FRONTEND_URL', 'ALLOWED_ORIGINS'):
        value = values.get(key, '')
        if not value.startswith('https://') or _placeholder(value):
            blockers.append(f'{key} must be the real https origin')
        elif domain and domain not in value:
            warnings.append(f'{key} does not mention ATOM_DOMAIN')

    if values.get('ATOM_ALLOW_REGISTRATION', 'false').lower() in TRUTHY:
        blockers.append('ATOM_ALLOW_REGISTRATION must stay false in the pilot')
    if values.get('ATOM_ENABLE_LIVE_TRADING', '').lower() in TRUTHY:
        blockers.append('ATOM_ENABLE_LIVE_TRADING must be unset in the pilot')
    if values.get('HYPERLIQUID_LIVE_TRADING', '').lower() in TRUTHY:
        blockers.append('HYPERLIQUID_LIVE_TRADING must be false in the pilot')
    if values.get('HYPERLIQUID_TESTNET', 'true').lower() in ('0', 'false', 'no'):
        blockers.append('HYPERLIQUID_TESTNET must stay true in the pilot')
    if values.get('ATOM_BIND_ADDRESS', '127.0.0.1') not in ('127.0.0.1', 'localhost'):
        blockers.append('ATOM_BIND_ADDRESS must stay on loopback; the edge proxy is the only public entry')

    if not values.get('SENTRY_DSN'):
        warnings.append('SENTRY_DSN empty: no external error tracking')
    if not values.get('ATOM_SEC_USER_AGENT'):
        warnings.append('ATOM_SEC_USER_AGENT empty: SEC EDGAR requests need a contact user agent')
    if values.get('TRADIER_ENV', 'sandbox') != 'sandbox' and not values.get('TRADIER_ACCESS_TOKEN'):
        warnings.append('TRADIER_ENV is not sandbox but no token is set')
    return blockers, warnings


def main(argv):
    path = Path(argv[1] if len(argv) > 1 else '.env.prod')
    try:
        values = parse_env(path.read_text(encoding='utf-8'))
        mode = path.stat().st_mode
    except OSError as exc:
        print(json.dumps({'ready': False, 'blockers': [f'cannot read {path}: {exc.strerror}'], 'warnings': []}))
        return 1
    blockers, warnings = check(values, mode)
    print(json.dumps({'ready': not blockers, 'blockers': blockers, 'warnings': warnings}, indent=2))
    return 1 if blockers else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))

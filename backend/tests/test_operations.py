"""Operational failure contracts: failed uploads never mark backups fresh."""
import importlib.util
import io
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / 'scripts' / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


backup = module('offsite', 'backup-offsite.py')
monitor = module('operations', 'check-operations.py')


def test_failed_upload_preserves_prior_success(tmp_path, monkeypatch):
    monkeypatch.setenv('RESTIC_REPOSITORY', 's3:https://example.test/bucket')
    monkeypatch.setenv('RESTIC_PASSWORD_FILE', '/secret-file')
    monkeypatch.setenv('ATOM_OPS_STATE', str(tmp_path))
    prior = tmp_path / 'backup-success.json'
    prior.write_text('{"completed_at":"2026-01-01T00:00:00+00:00"}')
    calls = []
    def docker(args):
        calls.append(args)
        if 'cp' in args:
            Path(args[-1]).write_bytes(b'test database snapshot')
    monkeypatch.setattr(backup, 'run', docker)
    def failed(*args, **kwargs):
        raise subprocess.CalledProcessError(1, 'restic')
    monkeypatch.setattr(backup.subprocess, 'run', failed)
    with pytest.raises(subprocess.CalledProcessError):
        backup.backup()
    assert json.loads(prior.read_text())['completed_at'].startswith('2026-01-01')
    assert any('Path(sys.argv[1]).unlink()' in arg for arg in calls[-1])


def test_successful_upload_records_freshness(tmp_path, monkeypatch):
    monkeypatch.setenv('RESTIC_REPOSITORY', 's3:https://example.test/bucket')
    monkeypatch.setenv('RESTIC_PASSWORD_FILE', '/secret-file')
    monkeypatch.setenv('ATOM_OPS_STATE', str(tmp_path))
    def docker(args):
        if 'cp' in args:
            Path(args[-1]).write_bytes(b'test database snapshot')
    monkeypatch.setattr(backup, 'run', docker)
    monkeypatch.setattr(backup.subprocess, 'run', lambda *a, **k: None)
    backup.backup()
    stamp = datetime.fromisoformat(json.loads((tmp_path / 'backup-success.json').read_text())['completed_at'])
    assert (datetime.now(UTC) - stamp).total_seconds() < 5


def test_research_db_backed_up_when_worker_is_up(tmp_path, monkeypatch):
    monkeypatch.setenv('RESTIC_REPOSITORY', 's3:https://example.test/bucket')
    monkeypatch.setenv('RESTIC_PASSWORD_FILE', '/secret-file')
    monkeypatch.setenv('ATOM_OPS_STATE', str(tmp_path))
    copied = []

    def docker(args):
        if 'cp' in args:
            copied.append(args[-2])
            Path(args[-1]).write_bytes(b'snapshot bytes')

    def probe(*args, **kwargs):
        if args and isinstance(args[0], list) and 'quantmind' in args[0]:
            return SimpleNamespace(stdout='abc123\n')
        return SimpleNamespace(stdout='')

    monkeypatch.setattr(backup, 'run', docker)
    monkeypatch.setattr(backup.subprocess, 'run', probe)
    backup.backup()
    assert 'quantmind:/data/research.db' in copied
    assert (tmp_path / 'backup-success.json').exists()


def test_local_repository_rejected_before_snapshot(monkeypatch):
    monkeypatch.setenv('RESTIC_REPOSITORY', '/local/directory')
    monkeypatch.setattr(backup, 'run', lambda _: pytest.fail('must not create a snapshot'))
    with pytest.raises(RuntimeError, match='external'):
        backup.backup()


def test_monitor_detects_missing_backup_low_disk_and_api_failure(tmp_path, monkeypatch):
    monkeypatch.setenv('ATOM_OPS_STATE', str(tmp_path))
    monkeypatch.setattr(monitor, 'urlopen', lambda *a, **k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(monitor.shutil, 'disk_usage', lambda _: SimpleNamespace(free=0,total=100))
    errors = monitor.problems()
    assert len(errors) == 3


def test_monitor_healthy_then_stale(tmp_path, monkeypatch):
    monkeypatch.setenv('ATOM_OPS_STATE', str(tmp_path))
    def response(*a, **k):
        stream = io.BytesIO(b'{"status":"healthy"}')
        stream.status = 200
        return stream
    monkeypatch.setattr(monitor, 'urlopen', response)
    monkeypatch.setattr(monitor.shutil, 'disk_usage', lambda _: SimpleNamespace(free=10*1024**3,total=20*1024**3))
    (tmp_path / 'backup-success.json').write_text('{"completed_at":"2026-09-10T00:00:00+00:00"}')
    assert monitor.problems(datetime(2026,9,10,12,tzinfo=UTC)) == []
    assert monitor.problems(datetime(2026,9,12,tzinfo=UTC)) == ['Offsite backup stale or invalid timestamp']


ROOT = Path(__file__).resolve().parents[2]


def _exec_start_lines(unit_text: str) -> list[str]:
    return [line.split('=', 1)[1] for line in unit_text.splitlines() if line.startswith('ExecStart=')]


def test_atom_unit_reuses_images_on_boot_instead_of_rebuilding():
    unit = (ROOT / 'ops/systemd/atom.service').read_text()
    starts = _exec_start_lines(unit)
    assert len(starts) == 1
    start = starts[0]
    assert '--no-build' in start
    assert '--build' not in start.replace('--no-build', '')
    timeout_line = next(line for line in unit.splitlines() if line.startswith('TimeoutStartSec='))
    timeout = timeout_line.split('=', 1)[1]
    assert timeout.endswith('s') or timeout.isdigit()
    seconds = int(timeout.rstrip('s'))
    assert seconds <= 180
    setup = (ROOT / 'scripts/setup-server.sh').read_text()
    assert 'for unit in atom.service atom-monitor.service' in setup
    assert 'ops/systemd/$unit' in setup
    assert 'up -d --build' not in setup.split('Installing systemd units')[1].split('Summary')[0]


def test_deploy_script_builds_then_ups_without_rebuild():
    script = (ROOT / 'scripts/deploy.sh').read_text()
    assert 'build_services=(backend frontend)' in script
    assert 'build "${build_services[@]}"' in script
    assert 'up -d --no-build' in script
    assert 'up -d --build' not in script


preflight = module('preflight', 'preflight-pilot.py')

GOOD_ENV = {
    'SECRET_KEY': 'k' * 40,
    'ATOM_DATABASE_URL': 'postgresql+asyncpg://u:p@db.prod.internal:25060/atom',
    'ATOM_DOMAIN': 'atom.acme.com.br',
    'FRONTEND_URL': 'https://atom.acme.com.br',
    'ALLOWED_ORIGINS': 'https://atom.acme.com.br',
}


def test_preflight_accepts_a_correct_env():
    blockers, _ = preflight.check(GOOD_ENV, 0o600)
    assert blockers == []


@pytest.mark.parametrize('override, fragment', [
    ({'SECRET_KEY': 'short'}, 'SECRET_KEY'),
    ({'ATOM_DATABASE_URL': 'sqlite:///x.db'}, 'ATOM_DATABASE_URL'),
    ({'ATOM_DATABASE_URL': 'postgresql+asyncpg://u:p@localhost:5432/a'}, 'localhost'),
    ({'ATOM_DOMAIN': 'https://atom.acme.com.br'}, 'ATOM_DOMAIN'),
    ({'FRONTEND_URL': 'http://atom.acme.com.br'}, 'FRONTEND_URL'),
    ({'ALLOWED_ORIGINS': 'https://atom.yourdomain.com'}, 'ALLOWED_ORIGINS'),
    ({'ATOM_ALLOW_REGISTRATION': 'true'}, 'REGISTRATION'),
    ({'ATOM_ENABLE_LIVE_TRADING': '1'}, 'LIVE_TRADING'),
    ({'HYPERLIQUID_LIVE_TRADING': 'true'}, 'HYPERLIQUID_LIVE_TRADING'),
    ({'HYPERLIQUID_TESTNET': 'false'}, 'HYPERLIQUID_TESTNET'),
    ({'ATOM_BIND_ADDRESS': '0.0.0.0'}, 'loopback'),
])
def test_preflight_blocks_unsafe_values(override, fragment):
    blockers, _ = preflight.check({**GOOD_ENV, **override}, 0o600)
    assert any(fragment in b for b in blockers)


def test_preflight_blocks_loose_permissions_and_never_prints_secrets(tmp_path, capsys):
    env = tmp_path / '.env.prod'
    env.write_text('\n'.join(f'{k}={v}' for k, v in GOOD_ENV.items()))
    env.chmod(0o644)
    assert preflight.main(['x', str(env)]) == 1
    out = capsys.readouterr().out
    assert 'mode 600' in out and GOOD_ENV['SECRET_KEY'] not in out
    env.chmod(0o600)
    assert preflight.main(['x', str(env)]) == 0
    assert preflight.main(['x', str(tmp_path / 'missing')]) == 1

#!/usr/bin/env python3
"""Host-only storage lifecycle. Network access is restricted to explicit fetch commands."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import posixpath
from pathlib import Path
import socketserver
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid as uuid_module

ROOT = Path('/etc/.hypernode/storage-guard')
RUN = Path('/run/hypernode-storage')
LABEL = 'com.arteco.storage-guard'
SERVICES = {'recording': ('RECORDING_PATH', '/recording_files'),
            'snapshot': ('SNAPSHOT_PATH', '/snapshot_files')}


def run(*args, check=True):
    p = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and p.returncode:
        raise RuntimeError(f'{args[0]}: {p.stderr.strip()}')
    return p.stdout.strip()


def atomic(path, value, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
            temporary.chmod(mode)
            if path.exists():
                previous = path.with_name(path.name + '.previous')
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as backup:
                    backup.write(path.read_bytes())
                    backup.flush()
                    os.fsync(backup.fileno())
                    backup_path = Path(backup.name)
                    backup_path.chmod(mode)
                os.replace(backup_path, previous)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def key(name):
    return hashlib.sha256(name.encode()).hexdigest()[:24]


def records():
    return [json.loads(p.read_text()) for p in (ROOT / 'instances').glob('*.json')]


def record(name):
    return json.loads((ROOT / 'instances' / (key(name) + '.json')).read_text())


def save(rec):
    atomic(ROOT / 'instances' / (key(rec['name']) + '.json'), json.dumps(rec))


def mount_info(path):
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    data = json.loads(run('findmnt', '--json', '--target', str(p), '--output', 'TARGET,SOURCE,UUID,FSTYPE'))
    return data['filesystems'][0]


def read_hypebundle(path, service_name, machine):
    """Read existing application evidence without creating or changing the marker."""
    marker = Path(path) / '.hypebundle'
    if not service_name or not machine:
        raise RuntimeError('Cannot verify .hypebundle without service identity and MACHINE')
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 16384:
        raise RuntimeError('Missing or unsafe .hypebundle')
    try:
        value = json.loads(marker.read_text())
        if not isinstance(value, dict):
            raise ValueError('not an object')
        uuid_module.UUID(value['serviceGuid'])
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('Invalid .hypebundle serviceGuid or JSON') from exc
    if value.get('serviceName') != service_name or value.get('machine') != machine:
        raise RuntimeError('.hypebundle belongs to a different service or machine')
    return {field: value[field] for field in ('serviceName', 'serviceGuid', 'machine')}


def configured_uuid(row):
    source = row['source']
    if source.startswith('UUID='):
        return source[5:]
    if source.startswith('/dev/disk/by-uuid/'):
        return source.removeprefix('/dev/disk/by-uuid/')
    device = run('findfs', source, check=False) if '=' in source else source
    value = run('blkid', '-s', 'UUID', '-o', 'value', device, check=False)
    if not value:
        raise RuntimeError('Cannot resolve persistent filesystem identity')
    return value


def resolve_configured_mount(path, rows):
    """Follow configured bind sources, never the currently visible filesystem."""
    current = posixpath.normpath(path)
    visited = set()
    while True:
        matches = [r for r in rows if isinstance(r.get('target'), str)
                   and r['target'].startswith('/')
                   and (current == r['target'] or current.startswith(r['target'].rstrip('/') + '/'))]
        if not matches:
            raise RuntimeError('No persistent mount configuration; set the service FILESYSTEM_UUID explicitly')
        length = max(len(r['target']) for r in matches)
        candidates = [r for r in matches if len(r['target']) == length]
        if len(candidates) != 1:
            raise RuntimeError('Ambiguous duplicate mount targets in fstab')
        row = candidates[0]
        options = set((row.get('options') or '').split(','))
        if not options.intersection({'bind', 'rbind'}):
            return row
        target = row['target']
        if target in visited:
            raise RuntimeError('Cyclic bind mount configuration in fstab')
        visited.add(target)
        source = row.get('source', '')
        if not source.startswith('/'):
            raise RuntimeError('Bind mount source must be an absolute path')
        suffix = posixpath.relpath(current, target)
        current = posixpath.normpath(posixpath.join(source, suffix))


def expected(path, explicit=None, *, service=None, service_name=None, machine=None):
    if explicit:
        return explicit.removeprefix('UUID=')
    rows = json.loads(run('findmnt', '--fstab', '--json', '--output', 'TARGET,SOURCE,FSTYPE,OPTIONS'))['filesystems']
    row = resolve_configured_mount(path, rows)
    identity = configured_uuid(row)
    # The installer builds <chosen mount>/<compose service>. For a root choice
    # that means a direct child named for the service, never /missing-disk/service.
    # A configured more-specific mount ALWAYS wins, including unavailable disks.
    if row['target'] == '/':
        if service not in SERVICES or Path(path) != Path('/') / service:
            raise RuntimeError('Root storage requires explicit FILESYSTEM_UUID enrollment: no verified installer layout')
        read_hypebundle(path, service_name, machine)
        actual = mount_info(path)
        if actual.get('target') != '/' or actual.get('uuid') != identity:
            raise RuntimeError('Root enrollment conflicts with the actual mount; refusing to learn its UUID')
    return identity


def validate(rec, path=None):
    actual = mount_info(path or rec['path'])
    if actual.get('uuid') != rec['uuid']:
        raise RuntimeError(f"[StorageCheck] {rec['name']} path={rec['path']} expected=UUID={rec['uuid']} actual={actual}")
    return actual


@contextlib.contextmanager
def lock(name):
    RUN.mkdir(parents=True, exist_ok=True)
    with (RUN / (key(name) + '.lock')).open('w') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def compose(rec, *args):
    return run('docker', 'compose', '-p', rec['project'], '-f', rec['compose'], *args)


def stop(rec, remove=False):
    if not run('docker', 'inspect', '-f', '{{.Id}}', rec['name'], check=False):
        return
    run('docker', 'stop', rec['name'])
    if remove:
        run('docker', 'rm', rec['name'])


def start(rec):
    if rec.get('suspended'):
        raise RuntimeError('Instance is being updated')
    if not rec.get('enabled', True):
        raise RuntimeError('Instance intentionally disabled')
    if not rec.get('uuid'):
        raise RuntimeError('Filesystem identity enrollment required')
    deadline = time.monotonic() + 120
    while True:
        try:
            validate(rec)
            break
        except RuntimeError as exc:
            print(str(exc) + ' waiting; startup blocked', flush=True)
            if time.monotonic() >= deadline:
                raise RuntimeError(f"[StorageCheck] {rec['name']} timeout; startup blocked") from exc
            time.sleep(5)
    doc = json.loads(Path(rec['compose']).read_text())
    for dependency, rule in doc['services'][rec['service']].get('depends_on', {}).items():
        name = doc['services'][dependency].get('container_name', rec['project'] + '-' + dependency + '-1')
        state = json.loads(run('docker', 'inspect', name))[0]['State']
        condition = rule.get('condition', 'service_started') if isinstance(rule, dict) else 'service_started'
        if not state.get('Running') or (condition == 'service_healthy' and state.get('Health', {}).get('Status') != 'healthy'):
            raise RuntimeError(f'Dependency not ready: {name}')
    # The read-only backing mount prevents writes if the private data bind is absent.
    stage = RUN / key(rec['name'])
    stage.mkdir(exist_ok=True)
    if subprocess.run(['mountpoint', '-q', str(stage)]).returncode:
        run('mount', '-t', 'tmpfs', '-o', 'size=1m,mode=0700', 'tmpfs', str(stage))
        (stage / 'data').mkdir()
        run('mount', '-o', 'remount,ro', str(stage))
    data = stage / 'data'
    stop(rec, remove=True)
    if subprocess.run(['mountpoint', '-q', str(data)]).returncode == 0:
        run('umount', str(data))
    # Validate parent before creating any missing source directories.
    Path(rec['path']).mkdir(parents=True, exist_ok=True)
    validate(rec)
    run('mount', '--bind', rec['path'], str(data))
    run('mount', '--make-private', str(data))
    try:
        validate(rec, str(data))
        compose(rec, 'up', '-d', '--no-deps', '--force-recreate', '--pull', 'never', rec['service'])
    except Exception:
        stop(rec, remove=True)
        run('umount', str(data), check=False)
        raise
    if run('docker', 'inspect', '-f', '{{.State.Running}}', rec['name']) != 'true':
        raise RuntimeError(f"[StorageCheck] {rec['name']} exited during startup")
    print(f"[StorageCheck] {rec['name']} ready UUID={rec['uuid']}", flush=True)


def supervise(name):
    while True:
        try:
            with lock(name):
                rec = record(name)
                if rec.get('enabled', True):
                    status = run('docker', 'inspect', '-f', '{{.State.Running}}', name, check=False)
                    if status != 'true':
                        start(rec)
            time.sleep(5)
        except Exception as exc:
            print(str(exc), flush=True)
            time.sleep(60)


def install():
    if os.geteuid() != 0:
        raise RuntimeError('Storage protection requires root')
    target = ROOT / 'guard.py'
    if Path(__file__).resolve() != target:
        atomic(target, Path(__file__).read_text(), 0o700)
    unit = '''[Unit]
Description=Hypernode protected storage %i
After=docker.service
Wants=docker.service
[Service]
ExecStart=/usr/bin/python3 /etc/.hypernode/storage-guard/guard.py supervise %i
ExecStop=/usr/bin/python3 /etc/.hypernode/storage-guard/guard.py halt %i
Restart=always
RestartSec=5
TimeoutStopSec=150
[Install]
WantedBy=multi-user.target
'''
    atomic(Path('/etc/systemd/system/hypernode-storage@.service'), unit, 0o644)
    atomic(Path('/etc/systemd/system/hypernode-storage-api.service'), '''[Unit]
Description=Hypernode storage control
After=docker.service
[Service]
ExecStart=/usr/bin/python3 /etc/.hypernode/storage-guard/guard.py serve
Restart=always
[Install]
WantedBy=multi-user.target
''', 0o644)
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', 'hypernode-storage-api.service')
    run('systemctl', 'restart', 'hypernode-storage-api.service')


def prepare(source, project=None):
    install()
    # A legacy watchdog must not race migration or bypass the new lifecycle.
    if run('docker', 'inspect', '-f', '{{.Id}}', 'agent-k', check=False):
        run('docker', 'update', '--restart=no', 'agent-k')
        stop({'name': 'agent-k'})
    args = ['docker', 'compose', '--profile', '*']
    if project:
        args += ['-p', project]
    doc = json.loads(run(*args, '-f', source, 'config', '--format', 'json'))
    if not project:
        existing = set()
        for definition in doc['services'].values():
            name = definition.get('container_name')
            if name:
                value = run('docker', 'inspect', '-f', '{{index .Config.Labels "com.docker.compose.project"}}', name, check=False)
                if value and value != '<no value>':
                    existing.add(value)
        if len(existing) > 1:
            raise RuntimeError('Conflicting existing Compose projects; specify the intended project')
        selected = next(iter(existing), None)
        if selected:
            doc = json.loads(run('docker', 'compose', '--profile', '*', '-p', selected, '-f', source, 'config', '--format', 'json'))
    project = doc['name']
    graph = {'services': {}}
    protected = []
    for service, spec in doc['services'].items():
        name = spec.get('container_name', project + '-' + service + '-1')
        graph['services'][name] = {'container_name': name, 'healthcheck': {k: v for k, v in spec.get('healthcheck', {}).items() if k in ('interval', 'timeout', 'retries', 'start_period')}, 'depends_on': {doc['services'][d].get('container_name', project + '-' + d + '-1'): v for d, v in spec.get('depends_on', {}).items()}}
        if service not in SERVICES:
            continue
        variable, destination = SERVICES[service]
        volume = next(v for v in spec.get('volumes', []) if v['target'] == destination)
        path = volume['source']
        if volume['type'] != 'bind' or not Path(path).is_absolute() or Path(path).resolve() != Path(path):
            raise RuntimeError(f'Unsupported storage path: {path}')
        with lock(name):
            try:
                prior = record(name)
                prior['suspended'] = True
                save(prior)
            except FileNotFoundError:
                pass
        unit = 'hypernode-storage@' + run('systemd-escape', name) + '.service'
        run('systemctl', 'stop', unit, check=False)
        # Immediately remove the legacy auto-start path, even if enrollment later fails.
        if run('docker', 'inspect', '-f', '{{.Id}}', name, check=False):
            run('docker', 'update', '--restart=no', name)
            stop({'name': name})
        try:
            old = record(name)
        except FileNotFoundError:
            old = {}
        uuid = old.get('uuid') if old.get('path') == path else None
        problem = None
        if not uuid:
            try:
                uuid = expected(path, os.environ.get(variable.replace('_PATH', '_FILESYSTEM_UUID')),
                                service=service, service_name=spec.get('environment', {}).get('SRV_INST_NAME') or service,
                                machine=spec.get('environment', {}).get('MACHINE'))
            except Exception as exc:
                problem = str(exc)
        spec['restart'] = 'no'
        spec['profiles'] = ['protected-storage']
        spec.setdefault('labels', {})[LABEL] = 'true'
        volume.update(source=str(RUN / key(name) / 'data'), bind={'create_host_path': False, 'propagation': 'rprivate'})
        rec = {'name': name, 'service': service, 'project': project, 'path': path, 'uuid': uuid,
               'enabled': old.get('enabled', True), 'suspended': True, 'compose': str(ROOT / 'projects' / key(project) / 'compose.json')}
        # Retain corroborating identity only when it is on the expected filesystem.
        try:
            if uuid and mount_info(path).get('uuid') == uuid:
                rec['hypebundle'] = read_hypebundle(
                    path, spec.get('environment', {}).get('SRV_INST_NAME') or service,
                    spec.get('environment', {}).get('MACHINE'))
                rec['identity_source'] = 'filesystem-uuid-with-hypebundle'
        except (OSError, RuntimeError, ValueError):
            pass
        with lock(name):
            save(rec)
        protected.append(rec)
        if problem:
            print(f'[StorageCheck] {name}: configuration-required: {problem}', file=sys.stderr)
    cache = ROOT / 'projects' / key(project) / 'compose.json'
    # Compose config JSON already escapes literal dollars for safe reloading.
    cached_doc = doc
    atomic(cache, json.dumps(cached_doc))
    # Public manifest contains dependencies only, never application secrets.
    atomic(ROOT / 'graphs' / (key(project) + '.json'), json.dumps(graph), 0o644)
    Path(source).write_text(json.dumps(cached_doc))
    for rec in protected:
        unit = 'hypernode-storage@' + run('systemd-escape', rec['name']) + '.service'
        run('systemctl', 'enable', unit)
    return protected


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            request = json.loads(self.rfile.readline(4096))
            name, action = request['name'], request['action']
            if action not in ('restart', 'start', 'stop', 'disable', 'enable', 'flush'):
                raise ValueError('Unsupported action')
            with lock(name):
                rec = record(name)
                if action in ('stop', 'disable'):
                    rec['enabled'] = False
                    save(rec)
                    stop(rec)
                elif action == 'flush':
                    if rec.get('suspended'):
                        raise RuntimeError('Instance is being updated')
                    if not rec.get('enabled', True):
                        raise RuntimeError('Instance intentionally disabled')
                    inspect = json.loads(run('docker', 'inspect', name))[0]
                    if inspect['HostConfig']['LogConfig']['Type'] != 'json-file':
                        raise RuntimeError('Only json-file logs can be flushed')
                    log = Path(inspect['LogPath'])
                    if not log.is_absolute() or log.is_symlink() or not log.is_file():
                        raise RuntimeError('Invalid Docker log path')
                    stop(rec)
                    with log.open('w'):
                        pass
                    start(rec)
                else:
                    if action == 'enable':
                        rec['enabled'] = True
                        save(rec)
                    start(rec)
            result = {'ok': True}
        except Exception as exc:
            result = {'ok': False, 'error': str(exc)}
        self.wfile.write(json.dumps(result).encode() + b'\n')


def serve():
    RUN.mkdir(parents=True, exist_ok=True)
    sock = RUN / 'control.sock'
    sock.unlink(missing_ok=True)
    with socketserver.ThreadingUnixStreamServer(str(sock), Handler) as server:
        sock.chmod(0o600)
        server.serve_forever()


def fetch(url, destination):
    cache = ROOT / 'downloads' / hashlib.sha256(url.encode()).hexdigest()
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            content = response.read().decode()
    except Exception:
        if not cache.exists():
            raise
        print('[StorageCheck] Download unavailable; using cached source', file=sys.stderr)
        content = cache.read_text()
    Path(destination).write_text(content)
    run('docker', 'compose', '--profile', '*', '-f', destination, 'config', '--quiet')
    atomic(cache, content)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'supervise', 'serve', 'check', 'fetch', 'activate', 'halt', 'remove', 'list', 'path', 'wait', 'control'])
    parser.add_argument('args', nargs='*')
    args = parser.parse_args()
    if args.action == 'control':
        import socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(180)
            client.connect(str(RUN / 'control.sock'))
            client.sendall(json.dumps({'name': args.args[0], 'action': args.args[1]}).encode() + b'\n')
            result = json.loads(client.makefile('rb').readline(65536))
            if not result['ok']:
                raise RuntimeError(result['error'])
    elif args.action == 'wait':
        project = json.loads(Path(args.args[0]).read_text())['name']
        pending = {r['name'] for r in records() if r['project'] == project and r['enabled']}
        deadline = time.monotonic() + 180
        while pending and time.monotonic() < deadline:
            pending = {name for name in pending if run('docker', 'inspect', '-f', '{{.State.Running}}', name, check=False) != 'true'}
            if pending:
                time.sleep(2)
        if pending:
            raise RuntimeError('Update completed with blocked storage services: ' + ', '.join(sorted(pending)))
    elif args.action == 'path':
        print(record(args.args[0])['path'])
    elif args.action == 'list':
        for rec in records():
            print(rec['name'])
    elif args.action in ('halt', 'remove'):
        names = [r['name'] for r in records()] if args.args == ['--all'] else args.args
        for name in names:
            if args.action == 'halt':
                name = run('systemd-escape', '--unescape', name)
            if args.action == 'remove':
                run('systemctl', 'disable', '--now', 'hypernode-storage@' + run('systemd-escape', name) + '.service', check=False)
            with lock(name):
                try:
                    rec = record(name)
                except FileNotFoundError:
                    continue
                stop(rec, remove=args.action == 'remove')
                if args.action == 'remove':
                    run('umount', str(RUN / key(name) / 'data'), check=False)
                    run('umount', str(RUN / key(name)), check=False)
                    (ROOT / 'instances' / (key(name) + '.json')).unlink()
                    graph_path = ROOT / 'graphs' / (key(rec['project']) + '.json')
                    if graph_path.exists():
                        graph = json.loads(graph_path.read_text())
                        graph['services'].pop(name, None)
                        if graph['services']:
                            atomic(graph_path, json.dumps(graph), 0o644)
                        else:
                            graph_path.unlink()
    elif args.action == 'activate':
        doc = json.loads(Path(args.args[0]).read_text())
        # Shared mutable tags must not silently update a different instance at reboot.
        cache_path = ROOT / 'projects' / key(doc['name']) / 'compose.json'
        cached = json.loads(cache_path.read_text())
        for service in SERVICES:
            if service in cached['services']:
                image = cached['services'][service]['image']
                cached['services'][service]['image'] = run('docker', 'image', 'inspect', '-f', '{{.Id}}', image)
        atomic(cache_path, json.dumps(cached))
        for rec in records():
            if rec['project'] == doc['name']:
                with lock(rec['name']):
                    rec['suspended'] = False
                    save(rec)
                if rec.get('enabled', True):
                    run('systemctl', 'start', 'hypernode-storage@' + run('systemd-escape', rec['name']) + '.service')
    elif args.action == 'prepare':
        with lock('deployment'):
            prepare(*args.args)
    elif args.action == 'fetch':
        fetch(*args.args)
    elif args.action == 'serve':
        serve()
    elif args.action == 'supervise':
        # systemd instance names are escaped; translate back before registry lookup.
        supervise(run('systemd-escape', '--unescape', args.args[0]))
    else:
        failed = False
        for rec in records():
            try:
                validate(rec)
                if not rec.get('uuid') or rec.get('suspended'):
                    raise RuntimeError(f"[StorageCheck] {rec['name']}: configuration-required or update incomplete")
                status = run('docker', 'inspect', '-f', '{{.State.Running}}', rec['name'], check=False)
                if rec['enabled'] and status != 'true':
                    raise RuntimeError(f"[StorageCheck] {rec['name']}: blocked or waiting")
                if status == 'true':
                    validate(rec, str(RUN / key(rec['name']) / 'data'))
                print(f"[StorageCheck] {rec['name']}: filesystem valid; enabled={rec['enabled']}")
            except Exception as exc:
                failed = True
                print(str(exc))
        return int(failed)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print(f'[StorageCheck] {exc}', file=sys.stderr)
        sys.exit(1)

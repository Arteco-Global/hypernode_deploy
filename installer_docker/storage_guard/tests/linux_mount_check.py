"""Run as root in an isolated Linux mount namespace, never on a production host."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('guard', Path(__file__).parents[1] / 'guard.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    disk = base / 'disk.img'
    with disk.open('wb') as stream:
        stream.truncate(64 * 1024 * 1024)
    g.run('mkfs.ext4', '-q', '-F', str(disk))
    source = base / 'source'
    source.mkdir()
    runtime = base / 'run'
    runtime.mkdir()
    mounted = []
    real_run = g.run

    def commands(*args, **kwargs):
        if args[0] == 'docker':
            return 'true' if args[1] == 'inspect' else ''
        return real_run(*args, **kwargs)

    try:
        g.run('mount', '-o', 'loop', str(disk), str(source))
        mounted.append(source)
        uuid = g.mount_info(source)['uuid']
        assert uuid
        doc = base / 'compose.json'
        doc.write_text(json.dumps({'services': {'recording': {}, 'snapshot': {}}}))
        with patch.object(g, 'RUN', runtime), patch.object(g, 'run', side_effect=commands), patch.object(g, 'compose') as compose:
            for service in ('recording', 'snapshot'):
                rec = {'name': service, 'service': service, 'project': 'test', 'path': str(source / service), 'uuid': uuid, 'compose': str(doc)}
                g.start(rec)
                stage = runtime / g.key(service)
                mounted.extend([stage, stage / 'data'])
                g.validate(rec, str(stage / 'data'))
                (stage / 'data' / 'proof').write_text(service)
                assert (source / service / 'proof').read_text() == service
            assert compose.call_count == 2
            real_run('umount', str(source))
            mounted.remove(source)
            # Removing the original mount never redirects the pinned bind to root.
            assert not (source / 'recording' / 'proof').exists()
            assert g.mount_info(runtime / g.key('recording') / 'data')['uuid'] == uuid
            real_run('umount', str(runtime / g.key('recording') / 'data'))
            mounted.remove(runtime / g.key('recording') / 'data')
            try:
                (runtime / g.key('recording') / 'data' / 'must-not-write').write_text('bad')
                raise AssertionError('Backing directory was writable')
            except OSError:
                pass
        print('PASS: both media binds pinned to expected UUID; absent bind backing is read-only')
    finally:
        for path in reversed(mounted):
            real_run('umount', str(path), check=False)

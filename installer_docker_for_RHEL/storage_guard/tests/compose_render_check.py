"""Validate actual Compose rendering without touching containers or host services."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('guard', Path(__file__).parents[1] / 'guard.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
root = Path(__file__).parents[2]
for service in ('server', 'recording', 'snapshot'):
    source = root / 'composes' / service / 'docker-compose.yaml'
    env = dict(os.environ)
    for variable in re.findall(r'\$\{([A-Z_]+)', source.read_text()):
        env[variable] = 'test'
    for variable in ('RECORDING_PATH', 'SNAPSHOT_PATH', 'STORAGE_PATH'):
        env[variable] = '/media/' + variable.lower()
    for variable in ('DB_PORT', 'SSL_PORT'):
        env[variable] = '27017'
    env['DB_PASSWORD'] = 'literal$secret${not_an_env_variable}'
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        candidate = base / 'compose.yaml'
        candidate.write_text(source.read_text())

        def commands(*args, **kwargs):
            if args[:2] == ('docker', 'compose'):
                return subprocess.check_output(args, text=True, env=env)
            if args[0] == 'systemd-escape':
                return args[-1]
            return ''

        with patch.object(g, 'ROOT', base / 'config'), patch.object(g, 'RUN', base / 'runtime'), \
             patch.object(g, 'install'), patch.object(g, 'run', side_effect=commands), \
             patch.object(g, 'expected', return_value='expected-uuid'), \
             patch.object(g, 'mount_info', return_value={'uuid': 'expected-uuid'}):
            original = json.loads(commands('docker', 'compose', '--profile', '*', '-f', str(candidate), 'config', '--format', 'json'))
            ordinary = json.loads(commands('docker', 'compose', '-f', str(candidate), 'config', '--format', 'json'))
            for media in ('recording', 'snapshot'):
                if media in original['services']:
                    assert media in ordinary['services']
                    assert ordinary['services'][media]['restart'] == 'unless-stopped'
                    assert not ordinary['services'][media].get('profiles')
                    assert 'com.arteco.storage-guard' not in ordinary['services'][media].get('labels', {})
            enrolled = g.prepare(str(candidate), 'verification')
            result = json.loads(commands('docker', 'compose', '--profile', '*', '-f', str(candidate), 'config', '--format', 'json'))
            for rec in enrolled:
                definition = result['services'][rec['service']]
                assert definition['restart'] == 'no'
                assert definition['profiles'] == ['protected-storage']
                assert definition['volumes'][0]['bind'].get('create_host_path', False) is False
                assert definition['environment'] == original['services'][rec['service']]['environment']
                graph = next((base / 'config' / 'graphs').glob('*.json')).read_text()
                assert 'DATABASE_URI' not in graph and env['DB_PASSWORD'] not in graph
            assert len(enrolled) == (2 if service == 'server' else 1)
print('PASS: all protected Compose configurations render; dollar-containing credentials survive cache roundtrip')

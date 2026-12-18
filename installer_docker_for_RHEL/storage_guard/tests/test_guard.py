import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('guard', Path(__file__).parents[1] / 'guard.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class StorageTests(unittest.TestCase):
    def test_existing_directory_on_wrong_filesystem_is_rejected(self):
        with patch.object(g, 'mount_info', return_value={'uuid': 'root'}):
            with self.assertRaisesRegex(RuntimeError, 'expected=UUID=data'):
                g.validate({'name': 'snapshot', 'path': '/data/photos', 'uuid': 'data'})

    def test_explicit_root_identity_is_allowed(self):
        self.assertEqual(g.expected('/recording', 'UUID=root'), 'root')

    def test_absent_secondary_uses_fstab_not_visible_root(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'},
                                {'target': '/data', 'source': 'UUID=data'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)):
            self.assertEqual(g.expected('/data/recording'), 'data')
            with self.assertRaisesRegex(RuntimeError, 'Root storage requires'):
                g.expected('/database/recording')

    def test_most_specific_mount_wins(self):
        rows = {'filesystems': [{'target': '/data', 'source': 'UUID=a'},
                                {'target': '/data/archive', 'source': 'UUID=b'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)):
            self.assertEqual(g.expected('/data/archive/photos'), 'b')

    def test_root_installer_layout_and_matching_marker_enroll_automatically(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'}]}
        for service in ('recording', 'snapshot'):
            with patch.object(g, 'run', return_value=json.dumps(rows)), \
                 patch.object(g, 'read_hypebundle', return_value={'serviceGuid': 'existing'}) as marker, \
                 patch.object(g, 'mount_info', return_value={'target': '/', 'uuid': 'root'}):
                self.assertEqual(g.expected('/' + service, service=service,
                                            service_name=service, machine='machine'), 'root')
                marker.assert_called_once_with('/' + service, service, 'machine')

    def test_root_marker_never_overrides_configured_secondary(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'},
                                {'target': '/recording', 'source': 'UUID=secondary'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)), \
             patch.object(g, 'read_hypebundle') as marker:
            self.assertEqual(g.expected('/recording', service='recording',
                                        service_name='recording', machine='machine'), 'secondary')
            marker.assert_not_called()

    def test_shadow_marker_under_missing_disk_cannot_enroll_root(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)), \
             patch.object(g, 'read_hypebundle') as marker:
            with self.assertRaises(RuntimeError):
                g.expected('/data1/recording', service='recording', service_name='recording', machine='machine')
            marker.assert_not_called()

    def test_unconfigured_overmount_does_not_change_root_identity(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)), \
             patch.object(g, 'read_hypebundle'), \
             patch.object(g, 'mount_info', return_value={'target': '/recording', 'uuid': 'other'}):
            with self.assertRaisesRegex(RuntimeError, 'conflicts'):
                g.expected('/recording', service='recording', service_name='recording', machine='machine')

    def test_missing_marker_keeps_root_enrollment_blocked(self):
        rows = {'filesystems': [{'target': '/', 'source': 'UUID=root'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)), \
             patch.object(g, 'read_hypebundle', side_effect=RuntimeError('Missing marker')):
            with self.assertRaisesRegex(RuntimeError, 'Missing marker'):
                g.expected('/snapshot', service='snapshot', service_name='snapshot', machine='machine')

    def test_marker_identity_validation_and_non_destructive_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / '.hypebundle'
            payload = {'serviceName': 'recording_additional-one',
                       'serviceGuid': '9e29a25b-2a1c-4377-8f39-f5eab43853d2', 'machine': 'machine'}
            original = json.dumps(payload)
            marker.write_text(original)
            self.assertEqual(g.read_hypebundle(tmp, 'recording_additional-one', 'machine'), payload)
            for name, machine in [('recording', 'machine'), ('recording_additional-one', 'other'), ('recording_additional-one', '')]:
                with self.assertRaises(RuntimeError):
                    g.read_hypebundle(tmp, name, machine)
            self.assertEqual(marker.read_text(), original)
            marker.write_text('{broken')
            with self.assertRaises(RuntimeError):
                g.read_hypebundle(tmp, 'recording_additional-one', 'machine')

    def test_symlink_marker_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'other'
            destination.write_text('{}')
            (Path(tmp) / '.hypebundle').symlink_to(destination)
            with self.assertRaises(RuntimeError):
                g.read_hypebundle(tmp, 'recording', 'machine')

    def test_server_bind_layout_resolves_uuid_without_live_disk(self):
        rows = {'filesystems': [
            {'target': '/', 'source': '/dev/disk/by-uuid/root', 'options': 'defaults'},
            {'target': '/mnt/hypernode-data', 'source': 'UUID=data', 'options': 'defaults,nofail'},
            {'target': '/recording', 'source': '/mnt/hypernode-data/recording', 'options': 'bind'},
            {'target': '/snapshot', 'source': '/mnt/hypernode-data/snapshot', 'options': 'bind'}]}
        with patch.object(g, 'run', return_value=json.dumps(rows)), \
             patch.object(g, 'mount_info', side_effect=AssertionError('Must not learn current root')):
            self.assertEqual(g.expected('/recording'), 'data')
            self.assertEqual(g.expected('/snapshot'), 'data')
            self.assertEqual(g.expected('/recording/child'), 'data')

    def test_bind_chain_preserves_suffix_and_selects_nested_mount(self):
        rows = [
            {'target': '/', 'source': 'UUID=root'},
            {'target': '/alias', 'source': '/data', 'options': 'rbind'},
            {'target': '/recording', 'source': '/alias/archive', 'options': 'rw,bind'},
            {'target': '/data', 'source': 'UUID=outer'},
            {'target': '/data/archive', 'source': 'UUID=nested'}]
        self.assertEqual(g.resolve_configured_mount('/recording/files', rows)['source'], 'UUID=nested')

    def test_cyclic_and_duplicate_bind_configuration_is_rejected(self):
        rows = [{'target': '/a', 'source': '/b', 'options': 'bind'},
                {'target': '/b', 'source': '/a', 'options': 'bind'}]
        with self.assertRaisesRegex(RuntimeError, 'Cyclic'):
            g.resolve_configured_mount('/a/files', rows)
        with self.assertRaisesRegex(RuntimeError, 'duplicate'):
            g.resolve_configured_mount('/a', [rows[0], rows[0]])

    def test_by_uuid_source_does_not_require_present_device(self):
        with patch.object(g, 'run', side_effect=AssertionError('No probing absent device')):
            self.assertEqual(g.configured_uuid({'source': '/dev/disk/by-uuid/persistent-id'}), 'persistent-id')

    def test_timeout_never_starts_docker(self):
        rec = {'name': 'recording', 'uuid': 'data', 'path': '/absent'}
        with patch.object(g, 'validate', side_effect=RuntimeError('absent')), \
             patch.object(g.time, 'monotonic', side_effect=[0, 121]), \
             patch.object(g, 'compose') as compose:
            with self.assertRaisesRegex(RuntimeError, 'timeout'):
                g.start(rec)
            compose.assert_not_called()

    def test_disabled_or_suspended_never_starts(self):
        for flag in ({'enabled': False}, {'suspended': True}):
            with patch.object(g, 'validate') as validate:
                with self.assertRaises(RuntimeError):
                    g.start(flag)
                validate.assert_not_called()

    def test_atomic_cache_retains_previous_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'compose.json'
            g.atomic(path, 'old')
            g.atomic(path, 'new')
            self.assertEqual(path.read_text(), 'new')
            self.assertEqual(path.with_name('compose.json.previous').read_text(), 'old')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_different_instances_have_independent_lock_names(self):
        self.assertNotEqual(g.key('recording'), g.key('snapshot'))
        self.assertNotEqual(g.key('recording_extra'), g.key('recording'))

    def test_bound_filesystem_is_checked_again(self):
        rec = {'name': 'snapshot', 'path': '/configured', 'uuid': 'expected'}
        with patch.object(g, 'mount_info', side_effect=[{'uuid': 'expected'}, {'uuid': 'wrong'}]):
            g.validate(rec)
            with self.assertRaises(RuntimeError):
                g.validate(rec, '/pinned')

    def test_download_failure_uses_cache_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(g, 'ROOT', Path(tmp)), patch.object(g, 'run'), \
                 patch.object(g.urllib.request, 'urlopen', side_effect=OSError('offline')):
                url = 'https://example.invalid/compose'
                cache = Path(tmp) / 'downloads' / g.hashlib.sha256(url.encode()).hexdigest()
                g.atomic(cache, 'services: {}')
                destination = Path(tmp) / 'result'
                g.fetch(url, str(destination))
                self.assertEqual(destination.read_text(), 'services: {}')

    def test_invalid_download_does_not_replace_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            url = 'https://example.invalid/compose'
            cache = Path(tmp) / 'downloads' / g.hashlib.sha256(url.encode()).hexdigest()
            g.atomic(cache, 'old')
            with patch.object(g, 'ROOT', Path(tmp)), patch.object(g, 'run', side_effect=RuntimeError('invalid')), \
                 patch.object(g.urllib.request, 'urlopen') as response:
                response.return_value.__enter__.return_value.read.return_value = b'bad'
                with self.assertRaises(RuntimeError):
                    g.fetch(url, str(Path(tmp) / 'result'))
                self.assertEqual(cache.read_text(), 'old')


if __name__ == '__main__':
    unittest.main()

"""Exercise the standalone updater env persistence without running deployment."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class AgentImageEnvTests(unittest.TestCase):
    def test_updaters_preserve_and_override_saved_selection(self):
        for script in ('native_update.sh', 'native_service_update.sh'):
            source = (Path(__file__).parents[2] / script).read_text()
            start = source.index('AGENT_K_TAG_OVERRIDE=')
            end = source.index('\n}\n', start) + 3
            helper = source[start:end]
            for override, saved, wanted in [
                ('AST-7315', 'old', 'AST-7315'),
                ('', 'AST-7315', 'AST-7315'),
                ('', '', 'latest'),
            ]:
                with self.subTest(script=script, override=override, saved=saved), tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'install.env'
                    path.write_text('DOCKER_TAG=keep-this-tag\n' + (f'AGENT_K_TAG={saved}\n' if saved else ''))
                    environment = dict(os.environ, TEST_INSTALL_ENV=str(path))
                    environment.pop('AGENT_K_TAG', None)
                    environment.pop('AGENT_K_IMAGE', None)
                    if override:
                        environment['AGENT_K_TAG'] = override
                    code = helper + '\nsource "$TEST_INSTALL_ENV"\npersist_agent_k_tag "$TEST_INSTALL_ENV"\n'
                    subprocess.run(['bash', '-eu', '-c', code], env=environment, check=True, capture_output=True)
                    content = path.read_text()
                    self.assertIn('AGENT_K_TAG=' + wanted, content)
                    self.assertIn('DOCKER_TAG=keep-this-tag', content)
                    self.assertEqual(content.count('AGENT_K_TAG='), 1)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_legacy_saved_image_is_migrated(self):
        for script in ('native_update.sh', 'native_service_update.sh'):
            source = (Path(__file__).parents[2] / script).read_text()
            start = source.index('AGENT_K_TAG_OVERRIDE=')
            helper = source[start:source.index('\n}\n', start) + 3]
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'install.env'
                path.write_text('AGENT_K_IMAGE=artecoglobalcompany/agent-k:AST-7315\n')
                env = dict(os.environ, TEST_INSTALL_ENV=str(path))
                env.pop('AGENT_K_IMAGE', None)
                env.pop('AGENT_K_TAG', None)
                subprocess.run(['bash', '-eu', '-c', helper + '\nsource "$TEST_INSTALL_ENV"\npersist_agent_k_tag "$TEST_INSTALL_ENV"'],
                               env=env, check=True, capture_output=True)
                self.assertEqual(path.read_text(), 'AGENT_K_TAG=AST-7315\n')

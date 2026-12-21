import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.env_file import deployment_settings, write_server_env


class DeploymentEnvTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.env = Path(self.directory.name) / '.env'
        self.output = Path(self.directory.name) / 'server.env'
        self.env.write_text(
            'GEMINI_API_KEY="example secret"\n'
            'DEPLOY_EC2_HOST=example.com\n'
            'export DEPLOY_EC2_USER=ec2-user\n'
            'DEPLOY_EC2_SSH_KEY=~/key.pem\n'
            'DEPLOY_EC2_HOST_KEY_SHA256=SHA256:example\n'
            'DEPLOY_FUTURE_LOCAL_SETTING=private\n'
            'MULTILINE="one\ntwo"\n'
        )

    def test_reads_only_deployment_settings_and_expands_key_path(self):
        with patch.dict(os.environ, {'HOME': '/tmp/example-home'}):
            self.assertEqual(deployment_settings(self.env), [
                'example.com', 'ec2-user', '/tmp/example-home/key.pem', 'SHA256:example',
            ])

    def test_server_copy_removes_local_settings_preserves_values(self):
        write_server_env(self.env, self.output)
        self.assertEqual(self.output.read_text(), 'GEMINI_API_KEY="example secret"\nMULTILINE="one\ntwo"\n')

    def test_missing_deployment_setting_fails(self):
        self.env.write_text('DEPLOY_EC2_HOST=example.com\n')
        with self.assertRaisesRegex(ValueError, 'DEPLOY_EC2_USER'):
            deployment_settings(self.env)

    def test_sync_script_reads_config_and_excludes_local_values(self):
        project = Path(self.directory.name) / 'project'
        (project / 'deploy').mkdir(parents=True)
        (project / '.venv').symlink_to(Path(sys.executable).parent.parent, target_is_directory=True)
        source = Path(__file__).resolve().parents[1] / 'deploy'
        shutil.copy2(source / 'env_file.py', project / 'deploy/env_file.py')
        shutil.copy2(source / 'sync-env.sh', project / 'deploy/sync-env.sh')
        shutil.copy2(self.env, project / '.env')
        (Path(self.directory.name) / 'key.pem').write_text('test key')
        fakebin = Path(self.directory.name) / 'bin'
        fakebin.mkdir()
        for name, script in {
            'ssh-keyscan': 'echo "example.com ssh-ed25519 fake"',
            'ssh-keygen': 'echo "256 SHA256:example example.com (ED25519)"',
            'ssh': 'cat > "$CAPTURE_PATH"',
        }.items():
            fake = fakebin / name
            fake.write_text('#!/bin/sh\n' + script + '\n')
            fake.chmod(0o755)
        capture = Path(self.directory.name) / 'sent.env'
        env = dict(os.environ, HOME=self.directory.name, PATH=str(fakebin) + ':' + os.environ['PATH'], CAPTURE_PATH=str(capture))
        result = subprocess.run(['bash', str(project / 'deploy/sync-env.sh')], input='y\n', text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(capture.read_text(), 'GEMINI_API_KEY="example secret"\nMULTILINE="one\ntwo"\n')

    def test_invalid_line_is_rejected(self):
        self.env.write_text('VALUE="unterminated\n')
        with self.assertRaises(ValueError):
            write_server_env(self.env, self.output)


if __name__ == '__main__':
    unittest.main()

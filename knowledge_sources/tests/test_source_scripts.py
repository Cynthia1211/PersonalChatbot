import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import source_manager


class SourceScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'custom.md'
        self.path.write_text('# Profile\n## Info\n### Name\nCynthia\n')
        self.addCleanup(self.temp.cleanup)

    def test_no_args_use_script_variables(self):
        calls = []
        def request(method, path, **kwargs):
            calls.append((method, path, kwargs))
            return [] if method == 'GET' else 1
        with patch.object(sys, 'argv', ['insert_source.py']), patch.object(source_manager, 'request', side_effect=request), patch.object(source_manager, 'embed', return_value=[0.1]), contextlib.redirect_stdout(io.StringIO()):
            source_manager.run('insert', markdown_file=self.path, source_id='profile.md')
        self.assertEqual(calls[0][2]['params']['id'], 'eq.profile.md')
        self.assertEqual(calls[-1][2]['json']['p_source_id'], 'profile.md')

    def test_file_argument_override_uses_file_name(self):
        calls = []
        def request(method, path, **kwargs):
            calls.append((method, path, kwargs))
            return [] if method == 'GET' else 1
        with patch.object(sys, 'argv', ['insert_source.py', str(self.path)]), patch.object(source_manager, 'request', side_effect=request), patch.object(source_manager, 'embed', return_value=[0.1]), contextlib.redirect_stdout(io.StringIO()):
            source_manager.run('insert', markdown_file=Path('/unused'), source_id='profile.md')
        self.assertEqual(calls[-1][2]['json']['p_source_id'], 'custom.md')

    def test_update_rejects_missing_source(self):
        with patch.object(sys, 'argv', ['update_source.py']), patch.object(source_manager, 'request', return_value=[]), patch.object(source_manager, 'embed') as embed:
            with self.assertRaisesRegex(SystemExit, 'Source not found'):
                source_manager.run('update', markdown_file=self.path, source_id='profile.md')
        embed.assert_not_called()

    def test_update_rejects_table_mismatch_before_embedding(self):
        with patch.object(sys, 'argv', ['update_source.py']), patch.object(source_manager, 'request', return_value=[{'id': 'profile.md', 'current_version': 1, 'table_name': 'knowledge_documents'}]), patch.object(source_manager, 'embed') as embed:
            with self.assertRaisesRegex(SystemExit, 'different table'):
                source_manager.run('update', markdown_file=self.path, source_id='profile.md', table_name='knowledge_projects')
        embed.assert_not_called()

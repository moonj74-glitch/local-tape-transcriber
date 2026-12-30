"""Package-focused tests: environment configuration, defaults, fail-closed paths.

Prepared by Vibe Computer Code for B8 shared-package review.
These tests require no model, no network, no FFmpeg and no real recordings.
"""
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transcriber as t


DEFAULT_ROOT = r'C:\Users\jason'
DEFAULT_MODEL = r'C:\Users\jason\api-programs\local-tape-transcriber\models\small.en'
DEFAULT_FFBIN = r'C:\Users\jason\scoop\apps\ffmpeg-shared\current\bin'


def reload_transcriber():
    """Re-execute transcriber.py so module-level env reads take effect."""
    return importlib.reload(t)


class EnvConfigTests(unittest.TestCase):
    """ROOT, MODEL and FFBIN respond to environment variables; defaults unchanged."""

    def setUp(self):
        # Ensure a clean environment for each test, then restore afterwards.
        self._saved = {k: os.environ.get(k) for k in (
            'LOCAL_TAPE_TRANSCRIBER_ROOT',
            'LOCAL_TAPE_TRANSCRIBER_MODEL',
            'LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN',
        )}
        for k in self._saved:
            os.environ.pop(k, None)
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        reload_transcriber()

    def test_defaults_unchanged_when_vars_absent(self):
        mod = reload_transcriber()
        self.assertEqual(str(mod.ROOT), DEFAULT_ROOT)
        self.assertEqual(str(mod.FFBIN), DEFAULT_FFBIN)
        self.assertEqual(str(mod.MODEL), DEFAULT_MODEL)
        self.assertEqual(mod.MODEL, mod.DEFAULT_MODEL)

    def test_root_env_var_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_ROOT': tmp}):
                mod = reload_transcriber()
                self.assertEqual(str(mod.ROOT), str(Path(tmp)))
                # MODEL and FFBIN fall back to defaults when only ROOT is set.
                self.assertEqual(str(mod.FFBIN), DEFAULT_FFBIN)

    def test_model_env_var_overrides(self):
        with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_MODEL': r'C:\Models\other'}):
            mod = reload_transcriber()
            self.assertEqual(str(mod.MODEL), r'C:\Models\other')
            self.assertEqual(str(mod.ROOT), DEFAULT_ROOT)

    def test_ffbin_env_var_overrides(self):
        with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN': r'C:\Tools\ffmpeg\bin'}):
            mod = reload_transcriber()
            self.assertEqual(str(mod.FFBIN), r'C:\Tools\ffmpeg\bin')
            self.assertEqual(str(mod.ROOT), DEFAULT_ROOT)

    def test_all_three_env_vars_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                'LOCAL_TAPE_TRANSCRIBER_ROOT': tmp,
                'LOCAL_TAPE_TRANSCRIBER_MODEL': str(Path(tmp) / 'model'),
                'LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN': str(Path(tmp) / 'ffbin'),
            }
            with patch.dict(os.environ, env):
                mod = reload_transcriber()
                self.assertEqual(str(mod.ROOT), str(Path(tmp)))
                self.assertEqual(str(mod.MODEL), str(Path(tmp) / 'model'))
                self.assertEqual(str(mod.FFBIN), str(Path(tmp) / 'ffbin'))

    def test_safe_env_uses_configured_ffbin(self):
        with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN': r'C:\Tools\ffmpeg\bin'}):
            mod = reload_transcriber()
            env = mod.safe_env()
            self.assertTrue(env['PATH'].startswith(r'C:\Tools\ffmpeg\bin'))


class FailClosedTests(unittest.TestCase):
    """approved() stays fail-closed with default and custom ROOT."""

    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in (
            'LOCAL_TAPE_TRANSCRIBER_ROOT',
            'LOCAL_TAPE_TRANSCRIBER_MODEL',
            'LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN',
        )}
        for k in self._saved:
            os.environ.pop(k, None)
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        reload_transcriber()

    def test_rejects_path_outside_default_root(self):
        reload_transcriber()
        with self.assertRaises(ValueError):
            t.approved(r'D:\elsewhere\file.wav', exists=False)

    def test_rejects_onedrive_path(self):
        reload_transcriber()
        with self.assertRaises(ValueError):
            t.approved(r'C:\Users\jason\OneDrive\file.wav', exists=False)

    def test_rejects_unc_path(self):
        reload_transcriber()
        with self.assertRaises(ValueError):
            t.approved(r'\\server\share\file.wav', exists=False)

    def test_rejects_relative_path(self):
        reload_transcriber()
        with self.assertRaises(ValueError):
            t.approved('relative\\file.wav', exists=False)

    def test_rejects_dotdot_traversal(self):
        reload_transcriber()
        with self.assertRaises(ValueError):
            t.approved(r'C:\Users\jason\..\..\etc\file.wav', exists=False)

    def test_custom_root_still_fail_closed(self):
        """With a custom ROOT, paths outside it are rejected; paths inside pass."""
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_ROOT': tmp}):
                mod = reload_transcriber()
                # A path under the default root but outside the custom root is rejected.
                # Parent C:\Users\jason exists so resolve(strict=True) succeeds,
                # then the is_relative_to(root) check rejects it.
                with self.assertRaises(ValueError):
                    mod.approved(r'C:\Users\jason\B8-nonexistent-output', exists=False)
                # A path under the custom root is accepted (parent must exist).
                inside = Path(tmp) / 'output-job'
                result = mod.approved(str(inside), exists=False)
                self.assertEqual(result, inside)

    def test_custom_root_rejects_onedrive_and_unc(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'LOCAL_TAPE_TRANSCRIBER_ROOT': tmp}):
                mod = reload_transcriber()
                with self.assertRaises(ValueError):
                    mod.approved(r'\\server\share\file.wav', exists=False)
                with self.assertRaises(ValueError):
                    mod.approved(str(Path(tmp) / 'OneDrive' / 'file.wav'), exists=False)


class ImportSurfaceTests(unittest.TestCase):
    """The three py-modules import without heavy third-party dependencies."""

    def test_modules_import_with_stdlib_only(self):
        # Use a fresh interpreter so this check is independent of test order.
        root = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        env['PYTHONPATH'] = str(root) + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        code = ("import importlib, sys; "
                "[importlib.import_module(n) for n in ('transcriber', 'draft_checks', 'batch')]; "
                "assert 'faster_whisper' not in sys.modules; assert 'numpy' not in sys.modules")
        result = subprocess.run([sys.executable, '-c', code], cwd=root, env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_console_script_entry_points_exist(self):
        self.assertTrue(callable(t.console_main))
        import batch
        self.assertTrue(callable(batch.console_main))

    def test_transcriber_console_errors_are_clean(self):
        with (
            patch.object(t, 'main', side_effect=ValueError('synthetic failure')),
            patch('sys.stderr', new_callable=io.StringIO) as err,
        ):
            self.assertEqual(t.console_main(), 1)
        self.assertEqual(err.getvalue(), 'Error: synthetic failure\n')
        self.assertNotIn('Traceback', err.getvalue())

    def test_transcriber_console_interrupt_returns_130(self):
        with (
            patch.object(t, 'main', side_effect=KeyboardInterrupt),
            patch('sys.stderr', new_callable=io.StringIO) as err,
        ):
            self.assertEqual(t.console_main(), 130)
        self.assertIn('Completed sections remain', err.getvalue())

    def test_batch_console_errors_are_clean(self):
        import batch
        with (
            patch.object(batch, 'main', side_effect=ValueError('synthetic batch failure')),
            patch('sys.stderr', new_callable=io.StringIO) as err,
        ):
            self.assertEqual(batch.console_main(), 1)
        self.assertEqual(err.getvalue(), 'Error: synthetic batch failure\n')
        self.assertNotIn('Traceback', err.getvalue())


if __name__ == '__main__':
    unittest.main()

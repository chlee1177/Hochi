from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
import cli_install as cli
from cli_ai import CliClient


class InstallerTests(unittest.TestCase):
    def test_existing_supported_cli_does_not_invoke_installer_or_login(self):
        with (patch.object(sys, 'platform', 'win32'),
              patch.object(cli, 'find_windows_cli', return_value=(['codex'], '0.173.0', '')),
              patch.object(cli, '_winget', side_effect=AssertionError)):
            code, message = cli.install_or_check('codex')
        self.assertEqual(code, 0)
        self.assertIn('기존 설치', message)

    def test_winget_uses_verified_id_and_source_and_rechecks_even_after_an_error(self):
        for provider, package in cli.PACKAGE_IDS.items():
            with (self.subTest(provider=provider), tempfile.TemporaryDirectory() as temp,
                  patch.object(sys, 'platform', 'win32'),
                  patch.object(cli, '_winget', return_value=Path(temp) / 'winget.exe'),
                  patch.object(cli, 'find_windows_cli', side_effect=[(None,None,'missing'), ([provider],'2.1.335','')]) as finder,
                  patch.object(cli.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run):
                code, result = cli.install_or_check(provider)
                self.assertEqual(code, 0)
                self.assertEqual(finder.call_count, 2)
                args = run.call_args.args[0]
                self.assertEqual(args[:7], [str(Path(temp) / 'winget.exe'), 'install', '--id', package, '--exact', '--source', 'winget'])
                self.assertIn('--disable-interactivity', args)
                self.assertNotIn('--skip-dependencies', args)
                self.assertNotIn('--force', args)
                self.assertNotIn('login', args)
                self.assertNotIn('shell', run.call_args.kwargs)
                self.assertNotEqual(Path(run.call_args.kwargs['cwd']), Path.cwd())
                self.assertIn('확인', result)

    def test_missing_app_installer_shows_store_remedy_and_zero_without_postcheck_fails(self):
        for outcome, text in ((FileNotFoundError(), 'App Installer'), (subprocess.CompletedProcess([],0), '다시 시도'),
                              (subprocess.CompletedProcess([],17), '0x00000011')):
            with (self.subTest(text=text), patch.object(sys, 'platform', 'win32'),
                  patch.object(cli, 'find_windows_cli', return_value=(None, None, 'missing')),
                  patch.object(cli.time, 'sleep'),
                  patch.object(cli, '_winget', return_value=Path('/known/winget.exe')),
                  patch.object(cli.subprocess, 'run') as run):
                if isinstance(outcome, Exception):
                    run.side_effect = outcome
                else:
                    run.return_value = outcome
                code, message = cli.install_or_check('claude')
                self.assertNotEqual(code, 0)
                self.assertIn(text, message)

    def test_version_validates_product_skips_wrong_binary_and_respects_legacy_compatibility(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / 'other', Path(temp) / 'actual'
            for folder in (first, second):
                folder.mkdir()
                exe = folder / 'claude.exe'
                exe.touch()
                exe.chmod(0o700)
            def versions(args, cwd):
                if args[0] == str(first / 'claude.exe'):
                    return 'codex-cli 0.173.0'
                return '2.1.334 (Claude Code)'
            with patch.object(cli, '_windows_dirs', return_value=[first, second]), patch.object(cli, '_probe', side_effect=versions):
                cmd, version, _ = cli.find_windows_cli('claude')
                self.assertEqual(cmd, [str(second / 'claude.exe')])
                self.assertEqual(version, '2.1.334')
        with patch.object(cli, '_probe', return_value='2.1.119 (Claude Code)'), patch.object(cli, '_git_bash', return_value=None):
            self.assertIn('Git Bash', cli._check_candidate('claude', ['cli'])[1])
        with patch.object(cli, '_probe', return_value='2.1.334 (Claude Code)'), patch.object(cli, '_git_bash', side_effect=AssertionError):
            self.assertEqual(cli._check_candidate('claude', ['cli']), ('2.1.334', ''))

    def test_windows_refresh_preserves_known_installs_and_filters_relative_project_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / 'source'
            source.mkdir()
            installed = base / 'installed'
            installed.mkdir()
            package = installed / 'Microsoft/WinGet/Packages/OpenAI.Codex_Microsoft.Winget.Source_8wekyb3d8bbwe'
            package.mkdir(parents=True)
            actual = package / 'codex-x86_64-pc-windows-msvc.exe'
            actual.touch()
            with (patch.dict(os.environ, {'LOCALAPPDATA': str(installed), 'PATH':str(source / 'node_modules/.bin')}, clear=True),
                  patch.object(Path, 'cwd', return_value=source),
                  patch.object(cli, '_registry_path', return_value=['.', str(source), str(installed)])):
                dirs = cli._windows_dirs()
                self.assertIn(installed / 'Microsoft/WinGet/Links', dirs)
                self.assertIn(installed, dirs)
                self.assertNotIn(source, dirs)
                self.assertNotIn(source / 'node_modules/.bin', dirs)
                self.assertEqual(list(cli.candidates('codex', dirs, True)), [[str(actual)]])
                self.assertEqual(cli._winget(), installed / 'Microsoft/WindowsApps/winget.exe')

    def test_nonprovider_and_unsupported_platform_do_not_launch_any_command(self):
        with patch.object(cli, 'find_windows_cli', side_effect=AssertionError):
            self.assertNotEqual(cli.install_or_check('../other')[0], 0)
            with patch.object(sys, 'platform', 'linux'):
                self.assertNotEqual(cli.install_or_check('codex')[0], 0)

    def test_checked_client_resolves_command_once_for_each_batch(self):
        result = '{"type":"result","subtype":"success","structured_output":{"folder":["업무"]}}'
        with (patch('cli_ai._command', return_value=['claude']) as locate,
              patch('cli_ai.check_login', return_value='로그인 확인') as verify,
              patch('cli_ai._run', return_value=result)):
            client = CliClient('claude')
            for _ in range(3):
                client([{'type':'input_text', 'text':'demo'}], 'classify')
            locate.assert_called_once_with('claude')
            verify.assert_called_once_with('claude', command=['claude'])

"""Exercise the official CLI protocol with an offline executable fixture."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
import cli_ai
from analysis_errors import UnsupportedFile


DRIVER = '''
import json, os, pathlib, sys
args = sys.argv[1:]
provider, args = args[0], args[1:]
assert 'HOCHI_AI_KEY' not in os.environ and 'ANTHROPIC_API_KEY' not in os.environ
if 'status' in args:
    print('Logged in using ChatGPT' if provider == 'codex' else
          json.dumps({'loggedIn': True, 'authMethod': 'claude.ai'}))
    sys.exit(0)
data = sys.stdin.buffer.read().decode()
assert 'only-approved-text' in data
result = {'folder': ['work'], 'reason': 'a', 'summary':'b', 'tags':[], 'confidence':0.9}
if provider == 'codex':
    assert '--ignore-user-config' in args and '--skip-git-repo-check' in args
    assert 'read-only' in args and 'approval_policy="never"' in args
    assert 'only-approved-text' not in ' '.join(args)
    assert pathlib.Path(args[args.index('--image')+1]).read_bytes() == b'image'
    assert pathlib.Path('schema.json').exists()
    pathlib.Path(args[args.index('-o')+1]).write_text(json.dumps(result), encoding='utf-8')
else:
    assert '--strict-mcp-config' in args and args[args.index('--tools')+1] == ''
    assert json.loads(data)['message']['content'][1]['source']['data'] == 'aW1hZ2U='
    print(json.dumps({'type':'result','subtype':'success','structured_output':result}))
'''


class CliTests(unittest.TestCase):
    def test_windows_npm_shims_resolve_to_the_official_binary_or_script(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'claude.cmd').touch()
            node = folder / 'node.exe'
            node.touch()
            package = folder / 'node_modules/@anthropic-ai/claude-code'
            (package / 'bin').mkdir(parents=True)
            native = package / 'bin' / 'claude.exe'
            native.write_bytes(b'MZfixture')
            self.assertEqual(cli_ai._find_installed('claude', [folder], True), [str(native)])
            native.write_text('npm placeholder')
            wrapper = package / 'cli-wrapper.cjs'
            wrapper.touch()
            self.assertEqual(cli_ai._find_installed('claude', [folder], True), [str(node), str(wrapper)])
            wrapper.unlink()
            (package / 'cli.js').touch()
            self.assertEqual(cli_ai._find_installed('claude', [folder], True), [str(node), str(package / 'cli.js')])

    def test_offline_processes_use_real_stdin_and_ephemeral_attachments(self):
        inputs = [{'type': 'input_text', 'text': 'only-approved-text && echo $(echo unexpected)'},
                  {'type': 'input_image', 'image_url': 'data:image/png;base64,' + base64.b64encode(b'image').decode()}]
        with tempfile.TemporaryDirectory() as temp:
            driver = Path(temp) / 'cli with spaces.py'
            driver.write_text(DRIVER, encoding='utf-8')
            with (patch('cli_ai._command', side_effect=lambda name: [sys.executable, str(driver), name]),
                  patch.dict(os.environ, {'HOCHI_AI_KEY': 'fake', 'ANTHROPIC_API_KEY': 'fake'})):
                for name in cli_ai.CLI_LABELS:
                    with self.subTest(name=name):
                        client = cli_ai.CliClient(name)
                        self.assertFalse(client.checked)
                        self.assertEqual(json.loads(client(inputs, 'Classify as JSON'))['folder'], ['work'])
                        self.assertTrue(client.checked)

    def test_status_requires_correct_account_method_and_never_echoes_provider_output(self):
        for name, response in [('codex', 'Logged in using an API key secret'),
                               ('claude', '{"loggedIn":true,"authMethod":"api_key","apiKey":"secret"}'),
                               ('claude', '{"loggedIn":false,"authMethod":"claude.ai","email":"secret"}'),
                               ('claude', 'secret malformed output')]:
            with self.subTest(name=name, response=response), patch('cli_ai._run', return_value=response), patch('cli_ai._command', return_value=['cli']):
                with self.assertRaises(ValueError) as caught:
                    cli_ai.check_login(name)
                self.assertNotIn('secret', str(caught.exception))

    def test_unusable_credentials_and_images_do_not_fall_back(self):
        with patch('cli_ai._command', return_value=['codex']), patch('cli_ai.check_login', side_effect=ValueError('로그인 필요')), patch('cli_ai._run') as runner:
            with self.assertRaisesRegex(ValueError, '로그인'):
                cli_ai.CliClient('codex')([], '')
            runner.assert_not_called()
        for bad in ('https://example.org/image.jpg', 'data:image/png;base64,%%', '', 'data:image/svg+xml;base64,YQ=='):
            with self.subTest(url=bad), self.assertRaises(UnsupportedFile):
                cli_ai._image({'image_url':bad})

    def test_native_login_arguments_and_sanitized_environment(self):
        with (patch('cli_ai._command', side_effect=lambda name: [name]),
              patch('cli_ai.shutil.which', return_value='/usr/bin/xterm'),
              patch('cli_ai.subprocess.Popen') as popen):
            for name in ['codex', 'claude']:
                cli_ai.launch_login(name)
                args = popen.call_args.args[0]
                self.assertEqual(args[-(2 if name == 'codex' else 3):], ['codex', 'login'] if name == 'codex' else ['claude', 'auth', 'login'])
                self.assertNotIn('shell', popen.call_args.kwargs)

    def test_timeout_and_nonzero_exit_do_not_echo_private_output(self):
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, '제한 시간'):
                cli_ai._run([sys.executable, '-c', 'import time;time.sleep(5)'], work, timeout=.05)
            with self.assertRaises(ValueError) as caught:
                cli_ai._run([sys.executable, '-c', 'print("private-data");exit(1)'], work, combine=True)
            self.assertNotIn('private-data', str(caught.exception))

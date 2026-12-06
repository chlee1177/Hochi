"""Use official authenticated desktop CLIs for bounded classification requests."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

from analysis_errors import UnsupportedFile
from cli_install import CODEX_DISABLED_FEATURES, candidates, cli_environment as _environment, find_windows_cli
from local_ai import CLASSIFICATION_SCHEMA

CLI_LABELS = {'codex': 'Codex CLI · ChatGPT', 'claude': 'Claude Code · Claude 계정'}
OUTPUT_LIMIT = 4 * 1024 * 1024


def _command(provider):
    if provider not in CLI_LABELS:
        raise ValueError('지원하지 않는 CLI입니다.')
    if os.name == 'nt':
        command, _, reason = find_windows_cli(provider)
        if command:
            return command
        raise ValueError(f'{CLI_LABELS[provider]} · {reason} FileNest 설치 프로그램의 CLI 설치 옵션을 확인하세요.')
    dirs = [Path(p) for p in os.get_exec_path() if p and Path(p).is_absolute() and Path(p).resolve() != Path.cwd()]
    return _find_installed(provider, dirs, False)


def _find_installed(provider, dirs, windows):
    command = next(candidates(provider, dirs, windows), None)
    if not command:
        raise ValueError(f'{CLI_LABELS[provider]}를 설치하고 FileNest를 다시 여세요.')
    return command


def _run(args, cwd, data=None, timeout=180, combine=False):
    # Machine diagnostics may include the prompt, tokens, or account details.
    # Keep them out of exceptions, the catalog, and the GUI.
    with tempfile.TemporaryFile() as output:
        options = ({'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt'
                   else {'start_new_session': True})
        try:
            process = subprocess.Popen(args, cwd=cwd, env=_environment(),
                                       stdin=subprocess.PIPE, stdout=output,
                                       stderr=subprocess.STDOUT if combine else subprocess.DEVNULL, **options)
        except OSError:
            raise ValueError('공식 CLI를 실행할 수 없습니다. 설치 상태를 확인하세요.') from None
        try:
            process.communicate(input=data, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':
                # Terminate the Node shim and its native worker.
                killer = Path(os.environ['SystemRoot']) / 'System32' / 'taskkill.exe'
                subprocess.run([str(killer), '/F', '/T', '/PID', str(process.pid)],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.kill()
            process.wait()
            raise ValueError('공식 CLI가 제한 시간 안에 응답하지 않았습니다.') from None
        if process.returncode:
            raise ValueError('공식 CLI 요청 실패 · 로그인 상태, 클라이언트 버전과 이용 한도를 확인하세요.')
        output.seek(0)
        result = output.read(OUTPUT_LIMIT + 1)
        if len(result) > OUTPUT_LIMIT:
            raise ValueError('공식 CLI 응답이 너무 큽니다.')
        return result.decode('utf-8', errors='replace')


def check_login(provider, *, command=None):
    command = command or _command(provider)
    with tempfile.TemporaryDirectory(prefix='filenest-status-') as work:
        if provider == 'codex':
            status = _run([*command, 'login', 'status'], work, timeout=12, combine=True)
            logged_in = bool(re.search(r'^Logged in (?:using|with) ChatGPT\b', status, re.I | re.M))
        else:
            try:
                status = json.loads(_run([*command, 'auth', 'status', '--json'], work, timeout=12))
                logged_in = isinstance(status, dict) and status.get('loggedIn') is True and status.get('authMethod') == 'claude.ai'
            except json.JSONDecodeError:
                logged_in = False
    if not logged_in:
        raise ValueError(f'{CLI_LABELS[provider]} 공식 계정 로그인이 필요합니다.')
    return f'{CLI_LABELS[provider]} 로그인 확인'


def launch_login(provider):
    args = [*_command(provider), *(['login'] if provider == 'codex' else ['auth', 'login'])]
    kwargs = {'cwd': tempfile.gettempdir(), 'env': _environment()}
    try:
        if os.name == 'nt':
            subprocess.Popen(args, creationflags=subprocess.CREATE_NEW_CONSOLE, **kwargs)
        elif sys.platform == 'darwin':
            # Pass executable and options as AppleScript argv. Terminal receives
            # only individually shell-quoted literal arguments, never a filename.
            script = ('on run argv\nset cmd to "cd /tmp && "\nrepeat with arg in argv\n'
                      'set cmd to cmd & quoted form of (contents of arg) & " "\nend repeat\n'
                      'tell application "Terminal"\ndo script cmd\nactivate\nend tell\nend run')
            subprocess.Popen(['/usr/bin/osascript', '-e', script, *args], **kwargs)
        else:
            terminal = shutil.which('x-terminal-emulator') or shutil.which('xterm')
            if not terminal:
                raise ValueError('터미널 앱에서 ' + ('codex login' if provider == 'codex' else 'claude auth login') + '을 실행하세요.')
            subprocess.Popen([terminal, '-e', *args], start_new_session=True, **kwargs)
    except OSError:
        raise ValueError('공식 로그인 터미널을 열 수 없습니다.') from None
    return '공식 로그인 창에서 인증한 뒤 로그인 상태 확인을 누르세요.'


def _image(part):
    value = part.get('image_url')
    if not isinstance(value, str):
        raise UnsupportedFile('이미지 데이터를 읽을 수 없습니다.')
    prefix, _, data = value.partition(',')
    match = re.fullmatch(r'data:(image/(?:png|jpeg|webp|gif));base64', prefix)
    if not match or not data or len(data) > 12 * 1024 * 1024:
        raise UnsupportedFile('CLI에 전달할 수 없는 이미지 형식 또는 크기입니다.')
    try:
        decoded = base64.b64decode(data, validate=True)
    except ValueError:
        raise UnsupportedFile('이미지 인코딩이 올바르지 않습니다.') from None
    return match[1], data, decoded


class CliClient:
    def __init__(self, provider):
        if provider not in CLI_LABELS:
            raise ValueError('지원하지 않는 CLI입니다.')
        self.provider = provider
        self.checked = False
        self.command = None

    def check(self):
        command = _command(self.provider)
        result = check_login(self.provider, command=command)
        self.command = command
        self.checked = True
        return result

    def __call__(self, content, instructions):
        if not self.checked:
            self.check()
        texts, images = [], []
        for part in content:
            if part['type'] == 'input_text':
                texts.append(part['text'])
            elif part['type'] == 'input_image':
                images.append(_image(part))
            else:
                raise ValueError('지원하지 않는 AI 입력 형식입니다.')
        prompt = '\n\n'.join(texts)
        command = self.command
        schema = json.dumps(CLASSIFICATION_SCHEMA)
        with tempfile.TemporaryDirectory(prefix='filenest-cli-') as directory:
            work = Path(directory)
            if self.provider == 'codex':
                (work / 'schema.json').write_text(schema, encoding='utf-8')
                args = [*command, 'exec', '--ignore-user-config', '--ignore-rules', '--ephemeral',
                        '--skip-git-repo-check', '--sandbox', 'read-only', '--color', 'never',
                        '-c', 'forced_login_method="chatgpt"', '-c', 'model_provider="openai"',
                        '-c', 'approval_policy="never"', '-c', 'mcp_servers={}', '-c', 'web_search="disabled"',
                        '-c', 'project_doc_max_bytes=0', '-c', 'skills.bundled.enabled=false',
                        '-c', 'skills.include_instructions=false',
                        '-c', 'developer_instructions=' + json.dumps(instructions, ensure_ascii=False),
                        '-c', 'shell_environment_policy.inherit="none"']
                for feature in CODEX_DISABLED_FEATURES:
                    args += ['--disable', feature]
                for index, (mime, _, data) in enumerate(images):
                    attachment = work / f'preview-{index}.{mime.split("/")[1]}'
                    attachment.write_bytes(data)
                    args += ['--image', str(attachment)]
                args += ['--output-schema', 'schema.json', '-o', 'response.json', '-']
                _run(args, work, prompt.encode('utf-8'))
                output = work / 'response.json'
                if not output.is_file() or output.is_symlink() or output.stat().st_size > OUTPUT_LIMIT:
                    raise ValueError('Codex CLI의 분류 응답을 읽을 수 없습니다.')
                return output.read_text(encoding='utf-8')
            args = [*command, '-p', '--tools', '', '--permission-mode', 'dontAsk',
                    '--disable-slash-commands', '--no-session-persistence', '--setting-sources', '',
                    '--settings', '{"disableAllHooks":true,"autoMemoryEnabled":false}',
                    '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
                    '--system-prompt', instructions, '--json-schema', schema,
                    '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose']
            blocks = [{'type': 'text', 'text': prompt}]
            for mime, data, _ in images:
                blocks.append({'type': 'image', 'source': {'type': 'base64', 'media_type': mime, 'data': data}})
            message = {'type': 'user', 'message': {'role': 'user', 'content': blocks}}
            output = _run(args, work, (json.dumps(message, ensure_ascii=False) + '\n').encode('utf-8'))
            try:
                for line in reversed(output.splitlines()):
                    event = json.loads(line)
                    if isinstance(event, dict) and event.get('type') == 'result':
                        if event.get('subtype') == 'success' and not event.get('is_error'):
                            if isinstance(event.get('structured_output'), dict):
                                return json.dumps(event['structured_output'], ensure_ascii=False)
                            if isinstance(event.get('result'), str):
                                return event['result']
                        break
            except json.JSONDecodeError:
                pass
            raise ValueError('Claude Code에서 완성된 분류 응답을 받지 못했습니다.')

"""Find installed CLIs and install selected official packages with Windows App Installer."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

PACKAGE_IDS = {'codex': 'OpenAI.Codex', 'claude': 'Anthropic.ClaudeCode'}
NAMES = {'codex': 'Codex CLI', 'claude': 'Claude Code'}
APP_INSTALLER_URL = 'https://apps.microsoft.com/detail/9nblggh4nns1'
CODEX_DISABLED_FEATURES = ('shell_tool', 'unified_exec', 'apps', 'plugins', 'hooks', 'browser_use',
                           'computer_use', 'view_image', 'multi_agent', 'js_repl', 'code_mode', 'image_generation')


def _registry_path():
    import winreg
    result = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
                      (winreg.HKEY_CURRENT_USER, 'Environment')):
        try:
            with winreg.OpenKey(hive, key) as handle:
                value, kind = winreg.QueryValueEx(handle, 'Path')
                if kind in (winreg.REG_EXPAND_SZ, winreg.REG_SZ):
                    result.extend(winreg.ExpandEnvironmentStrings(value).split(os.pathsep))
        except OSError:
            continue
    return result


def _location(var, *parts):
    base = os.environ.get(var)
    if base and Path(base).is_absolute():
        return Path(base).joinpath(*parts)
    return None


def _windows_dirs():
    known = [_location('LOCALAPPDATA', 'Microsoft', 'WinGet', 'Links'),
             _location('ProgramFiles', 'WinGet', 'Links'),
             _location('LOCALAPPDATA', 'Programs', 'OpenAI', 'Codex', 'bin'),
             _location('USERPROFILE', '.local', 'bin'),
             _location('APPDATA', 'npm'), _location('ProgramFiles', 'nodejs')]
    for base in ('LOCALAPPDATA', 'ProgramFiles'):
        prefix = ('Microsoft', 'WinGet') if base == 'LOCALAPPDATA' else ('WinGet',)
        for package in PACKAGE_IDS.values():
            known.append(_location(base, *prefix, 'Packages', package + '_Microsoft.Winget.Source_8wekyb3d8bbwe'))
    dirs = [d for d in known if d is not None]
    # The setup process still has its old PATH after WinGet/npm updates the registry.
    # Ignore relative directories, including implicit "." entries on Windows.
    cwd = Path.cwd().resolve()
    for entry in [*_registry_path(), *os.get_exec_path()]:
        entry = entry.strip().strip('"')
        path = Path(entry)
        if not entry or not path.is_absolute() or path in dirs:
            continue
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            continue
        if resolved == cwd or (cwd != Path(cwd.anchor) and resolved.is_relative_to(cwd)):
            continue
        dirs.append(path)
    return dirs


def candidates(provider, dirs, windows):
    """Yield explicit executable argv; never execute npm .cmd or .ps1 wrappers."""
    for folder in dirs:
        executable = folder / (provider + '.exe' if windows else provider)
        if executable.is_file() and os.access(executable, os.X_OK):
            yield [str(executable)]
        if windows and provider == 'codex' and folder.name.casefold() == 'openai.codex_microsoft.winget.source_8wekyb3d8bbwe':
            # The WinGet manifest uses a portable alias for a differently named
            # binary. Some Windows installations add the package directory to PATH.
            for arch in ('x86_64', 'aarch64'):
                native = folder / f'codex-{arch}-pc-windows-msvc.exe'
                if native.is_file():
                    yield [str(native)]
        if windows and (folder / (provider + '.cmd')).is_file():
            modules = folder / 'node_modules'
            if provider == 'claude':
                base = modules / '@anthropic-ai' / 'claude-code'
                native = base / 'bin' / 'claude.exe'
                if native.is_file():
                    try:
                        with native.open('rb') as stream:
                            if stream.read(2) == b'MZ':
                                yield [str(native)]
                    except OSError:
                        pass
                scripts = (base / 'cli-wrapper.cjs', base / 'cli.js')
            else:
                scripts = (modules / '@openai' / 'codex' / 'bin' / 'codex.js',)
            node = next((p / 'node.exe' for p in dirs if (p / 'node.exe').is_file()), None)
            if node:
                for script in scripts:
                    if script.is_file():
                        yield [str(node), str(script)]


def _git_bash():
    # Older Claude versions used Git Bash. Verify the path before forwarding a
    # user-supplied override, and never substitute WSL's bash.exe from System32.
    override = _location('CLAUDE_CODE_GIT_BASH_PATH')
    known = [override, _location('ProgramFiles', 'Git', 'bin', 'bash.exe'),
             _location('LOCALAPPDATA', 'Programs', 'Git', 'bin', 'bash.exe')]
    for path in known:
        if path and path.name.lower() == 'bash.exe' and path.is_file():
            return path
    return None


def cli_environment():
    blocked = {'HOCHI_AI_KEY', 'NODE_OPTIONS', 'NODE_PATH', 'AZURE_OPENAI_ENDPOINT'}
    prefixes = ('OPENAI_', 'ANTHROPIC_', 'CLAUDE_', 'CLAUDECODE', 'CODEX_')
    allowed = {'CODEX_HOME', 'CLAUDE_CONFIG_DIR'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed or
           (key.upper() not in blocked and not key.upper().startswith(prefixes))}
    if os.name == 'nt':
        env['PATH'] = os.pathsep.join(str(p) for p in _windows_dirs())
        bash = _git_bash()
        if bash:
            env['CLAUDE_CODE_GIT_BASH_PATH'] = str(bash)
    env['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] = '1'
    return env


def _probe(args, cwd):
    # These local information commands do not require account credentials.
    with tempfile.TemporaryFile() as output:
        proc = subprocess.run(args, cwd=cwd, env=cli_environment(), stdin=subprocess.DEVNULL, stdout=output,
                              stderr=subprocess.STDOUT, timeout=30,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if proc.returncode:
            return ''
        output.seek(0)
        result = output.read(256 * 1024 + 1)
        if len(result) > 256 * 1024:
            return ''
        return result.decode('utf-8', errors='replace')


def _check_candidate(provider, command):
    with tempfile.TemporaryDirectory(prefix='filenest-cli-version-') as work:
        out = _probe([*command, '--version'], work)
        pattern = (r'^codex-cli (\d+\.\d+\.\d+)[-+.\w]*\s*$' if provider == 'codex' else
                   r'^(\d+\.\d+\.\d+)[-+.\w]*\s+\(Claude Code\)\s*$')
        match = re.search(pattern, out, re.M)
        if not match:
            return None, '공식 CLI 버전을 확인할 수 없습니다.'
        version = match[1]
        number = tuple(map(int, version.split('.')))
        if provider == 'claude':
            if number < (2, 1, 120) and not _git_bash():
                return None, '이 구버전의 Claude Code에는 Git Bash가 필요합니다. 최신 Claude Code에서는 PowerShell을 사용할 수 있습니다.'
            if number >= (2, 1, 334):
                return version, ''
            # A custom or older install is usable if it supports the explicit
            # auth status and restricted structured-classification switches.
            help_text = _probe([*command, '--help'], work)
            required = ('--json-schema', '--strict-mcp-config', '--setting-sources',
                        '--disable-slash-commands', '--permission-mode', '--no-session-persistence')
            if all(token in help_text for token in required) and '--json' in _probe([*command, 'auth', 'status', '--help'], work):
                return version, ''
        elif number >= (0, 159, 2):
            return version, ''
        else:
            # Inspect capabilities before requiring an upgrade to an older CLI.
            help_text = _probe([*command, 'exec', '--help'], work)
            if all(token in help_text for token in ('--ignore-user-config', '--ignore-rules', '--output-schema', '--ephemeral')):
                features = {line.split()[0] for line in _probe([*command, 'features', 'list'], work).splitlines() if line.split()}
                if features.issuperset(CODEX_DISABLED_FEATURES):
                    return version, ''
        return None, '설치된 CLI에 FileNest가 사용하는 분석 옵션이 없습니다.'


def find_windows_cli(provider):
    if provider not in PACKAGE_IDS:
        raise ValueError('지원하지 않는 CLI입니다.')
    last_reason = '설치된 CLI를 찾을 수 없습니다.'
    for command in candidates(provider, _windows_dirs(), True):
        try:
            version, last_reason = _check_candidate(provider, command)
        except (OSError, subprocess.TimeoutExpired):
            last_reason = '설치된 CLI가 실행되지 않거나 버전 확인 시간이 초과되었습니다.'
            continue
        if version:
            return command, version, ''
    return None, None, last_reason


def _winget():
    # WinGet's Microsoft App Installer execution alias. Never launch a program
    # named winget supplied in the project folder or arbitrary PATH entries.
    return _location('LOCALAPPDATA', 'Microsoft', 'WindowsApps', 'winget.exe')


def install_or_check(provider):
    """Installer entry point; returns a sanitized, human-readable status report."""
    if provider not in PACKAGE_IDS or sys.platform != 'win32':
        return 1, '이 설치 옵션은 Windows용 Codex CLI와 Claude Code를 지원합니다.'
    if getattr(sys, 'frozen', False):
        # This mode runs in a separate process. External EXEs should resolve
        # system DLLs with the Windows default search order, outside PyInstaller.
        import ctypes
        if not ctypes.windll.kernel32.SetDllDirectoryW(None):
            return 1, 'Windows 라이브러리 검색 경로를 초기화하지 못했습니다. 설치를 다시 실행하세요.'
    name, package = NAMES[provider], PACKAGE_IDS[provider]
    command, version, reason = find_windows_cli(provider)
    if command:
        return 0, f'{name} {version} · 기존 설치를 확인했습니다.'
    winget = _winget()
    missing = (f'{name} 설치에 필요한 WinGet을 실행할 수 없습니다. Microsoft Store에서 앱 설치 관리자(App Installer)를 '
               f'설치하거나 업데이트한 후 다시 시도하세요.\n{APP_INSTALLER_URL}')
    if winget is None:
        return 1, missing
    args = [str(winget), 'install', '--id', package, '--exact', '--source', 'winget',
            '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity', '--silent']
    try:
        with tempfile.TemporaryDirectory(prefix='filenest-winget-') as work:
            result = subprocess.run(args, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=1200,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        return 1, missing
    except subprocess.TimeoutExpired:
        return 1, f'{name} 설치가 제한 시간을 초과했습니다. 인터넷 연결과 다른 설치 작업을 확인한 뒤 다시 시도하세요.'
    except OSError:
        return 1, missing
    command, version, after = find_windows_cli(provider)
    if not command and result.returncode == 0:
        # WinGet may have just published the command alias; a first launch
        # can also wait for antivirus to finish scanning the new executable.
        time.sleep(1)
        command, version, after = find_windows_cli(provider)
    if command:
        return 0, f'{name} {version} · 설치와 실행을 확인했습니다.'
    detail = after if not result.returncode else f'WinGet 결과 0x{result.returncode & 0xffffffff:08X} · {reason}'
    return 1, (f'{name} 설치를 완료하지 못했습니다. {detail}\n인터넷 연결, 앱 설치 관리자와 Windows 권한 요청을 확인하고 '
               f'다시 시도하세요. 터미널에서 winget install --id {package} --exact --source winget 으로도 설치할 수 있습니다.')

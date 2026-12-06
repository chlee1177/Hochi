"""Exercise a real FileNest Setup in a disposable Windows profile with a fake WinGet.

Requires Windows Python with pip. This test installs and uninstalls temporary
copies of FileNest. The package-manager fixture writes only inside its simulated
profile. Optional --codex-exe / --claude-exe use real offline vendor binaries
instead of version-reporting test doubles; they are never part of FileNest.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4
import zipfile

INSTALL_IDS = {'codex': 'OpenAI.Codex', 'claude': 'Anthropic.ClaudeCode'}
VERSIONS = {'codex': 'codex-cli 0.173.0', 'claude': '2.1.334 (Claude Code)'}


def launcher(path, script):
    import pip
    # The test launcher is a standard distlib console-script wrapper. It avoids
    # cmd.exe interpolation and works with the same CreateProcess call as WinGet.
    stub = Path(pip.__file__).parent / '_vendor' / 'distlib' / 't64.exe'
    source = io.BytesIO()
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('__main__.py', script)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as out:
        out.write(stub.read_bytes())
        out.write(('#!"' + sys.executable + '"\n').encode('utf-8'))
        out.write(source.getvalue())


def make_manager(profile):
    launcher(profile / 'Microsoft/WindowsApps/winget.exe', '''import json, os, shutil, sys
from pathlib import Path
profile = Path(os.environ['LOCALAPPDATA'])
args = sys.argv[1:]
with (profile / 'calls').open('a', encoding='utf-8') as log:
    print(json.dumps(args), file=log)
assert args[0] == 'install' and '--exact' in args and '--disable-interactivity' in args
assert args[args.index('--source') + 1] == 'winget'
package = args[args.index('--id') + 1]
provider = {'OpenAI.Codex': 'codex', 'Anthropic.ClaudeCode': 'claude'}[package]
links = profile / 'Microsoft/WinGet/Links'
links.mkdir(parents=True, exist_ok=True)
source = Path(json.loads((profile / 'payloads.json').read_text(encoding='utf-8'))[provider])
shutil.copyfile(source, links / (provider + '.exe'))
''')


def run_case(setup, work, label, chosen, manager, payloads):
    case = work / label
    profile = case / '사용자 로컬'
    profile.mkdir(parents=True)
    if manager:
        make_manager(profile)
        sources = {}
        for provider, version in VERSIONS.items():
            payload = profile / (provider + '.payload')
            if payloads[provider]:
                sources[provider] = str(payloads[provider].resolve(strict=True))
            else:
                sources[provider] = str(payload)
                launcher(payload, f"import sys\nassert sys.argv[1:] == ['--version']\nprint({version!r})")
        (profile / 'payloads.json').write_text(json.dumps(sources), encoding='utf-8')
    clean = dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(case / 'roaming'),
                 USERPROFILE=str(case / 'user'), PATH=str(Path(os.environ['SystemRoot']) / 'System32'))
    target = case / 'FileNest 설치'
    flags = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
    outcome = {}
    log = case / 'setup.log'
    def install():
        args = [setup, *flags, '/FILENESTTEST=' + test_id, '/DIR=' + str(target),
                '/FILENESTDATA=' + str(case / 'app-data'), '/LOG=' + str(log)]
        if chosen is not None:
            args.append('/TASKS=' + ','.join(p + 'cli' for p in chosen))
        subprocess.run(args, check=True, env=clean, timeout=210)
        data = log.read_text(encoding='utf-8-sig', errors='replace')
        statuses = {}
        for provider in INSTALL_IDS:
            selected = chosen and provider in chosen
            status = ('exit=0' if manager else 'exit=1') if selected else 'skipped'
            assert f'FileNest CLI {provider}: {status}' in data, (label, provider, data[-3500:])
            statuses[provider] = status
        assert (target / 'FileNest.exe').is_file()
        return statuses
    test_id = uuid4().hex
    try:
        outcome['results'] = install()
        calls = profile / 'calls'
        recorded = calls.read_text(encoding='utf-8').splitlines() if calls.exists() else []
        installed = [json.loads(s) for s in recorded]
        actual_ids = [args[args.index('--id') + 1] for args in installed]
        assert actual_ids == ([INSTALL_IDS[p] for p in chosen] if chosen and manager else [])
        outcome['simulated_winget_install_ids'] = actual_ids
        if manager and chosen:
            outcome['rerun_results'] = install()
            assert calls.read_text(encoding='utf-8').splitlines() == recorded, 'Reinstall ran WinGet again'
    finally:
        uninstaller = target / 'unins000.exe'
        if uninstaller.exists():
            subprocess.run([uninstaller, *flags], env=clean, check=True, timeout=180)
    assert not (target / 'FileNest.exe').exists()
    for provider in chosen or ():
        if manager:
            assert (profile / f'Microsoft/WinGet/Links/{provider}.exe').is_file(), 'Uninstall removed independent CLI'
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('installer', type=Path)
    parser.add_argument('report', type=Path)
    parser.add_argument('--codex-exe', type=Path)
    parser.add_argument('--claude-exe', type=Path)
    parser.add_argument('--disposable-profile', action='store_true', required=True)
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Use a disposable Windows environment')
    setup = args.installer.resolve(strict=True)
    real = {'codex': args.codex_exe, 'claude': args.claude_exe}
    report = {'winget': 'simulated', 'version_probes': {p: 'vendor' if path else 'fixture' for p, path in real.items()}}
    with setup.open('rb') as file:
        report['setup_sha256'] = hashlib.file_digest(file, 'sha256').hexdigest()
    with tempfile.TemporaryDirectory(prefix='filenest-cli-') as directory:
        work = Path(directory)
        for label, chosen, manager in [
                ('silent_default', None, True), ('deselected', [], True),
                ('codex_only', ['codex'], True), ('claude_only', ['claude'], True),
                ('both', ['codex', 'claude'], True), ('no_winget', ['codex', 'claude'], False)]:
            report[label] = run_case(setup, work, label, chosen, manager, real)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()

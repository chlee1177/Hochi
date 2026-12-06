"""Prepare pinned Windows OCR tools and language models on a publisher's machine."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

TESS = 'https://github.com/tesseract-ocr/tesseract/releases/download/5.5.3/'
LANG = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/'
SOURCES = {
    'tesseract-ocr-w64-setup-5.5.3.20260724.exe': (TESS, 'bee9e3434bd94fd65387d9be28cd467a41f61b1275383b55b0f59a1331270ae4'),
    'kor.traineddata': (LANG, '6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2'),
    'eng.traineddata': (LANG, '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2'),
    'LICENSE': (LANG, 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
}


def prepare(output, sevenzip, cache):
    output.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name, (base, checksum) in SOURCES.items():
            data = cache / name
            if not data.is_file():
                with urlopen(base + name, timeout=90) as source, (tmp / name).open('wb') as dest:
                    shutil.copyfileobj(source, dest)
                shutil.copyfile(tmp / name, data)
            with data.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
                    raise ValueError(f'Unexpected SHA-256 for {data}')
        executable = next(name for name in SOURCES if name.endswith('.exe'))
        extract = tmp / 'upstream'
        subprocess.run([sevenzip, 'x', '-y', '-o' + str(extract), str(cache / executable)],
                       check=True, stdout=subprocess.DEVNULL)
        shutil.copy2(extract / 'tesseract.exe', output)
        for dll in extract.glob('*.dll'):
            shutil.copy2(dll, output)
        shutil.copytree(extract / 'doc', output / 'doc', dirs_exist_ok=True)
        langs = output / 'tessdata'
        langs.mkdir(exist_ok=True)
        for name in ('eng.traineddata', 'kor.traineddata', 'LICENSE'):
            shutil.copy2(cache / name, langs / name)


def copy_runtime(source, destination):
    import pefile

    destination.mkdir(parents=True, exist_ok=True)
    dlls = {p.name.lower(): p for p in source.glob('*.dll')}
    pending = [source / 'tesseract.exe']
    copied = set()
    while pending:
        path = pending.pop()
        if path in copied:
            continue
        copied.add(path)
        shutil.copy2(path, destination)
        with pefile.PE(str(path), fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT'],
                                                  pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT']])
            for table in ('DIRECTORY_ENTRY_IMPORT', 'DIRECTORY_ENTRY_DELAY_IMPORT'):
                for dep in getattr(pe, table, ()):
                    library = dlls.get(dep.dll.decode('ascii').lower())
                    if library:
                        pending.append(library)
    shutil.copytree(source / 'doc', destination / 'doc')
    # Attach FileNest's source and license materials at final assembly, including
    # builds that reuse a previously prepared OCR runtime with --ocr-dir.
    shutil.copytree(Path(__file__).with_name('ocr_licenses'),
                    destination / 'doc' / 'third-party')
    languages = destination / 'tessdata'
    languages.mkdir()
    for name in ('eng.traineddata', 'kor.traineddata', 'LICENSE'):
        shutil.copy2(source / 'tessdata' / name, languages / name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--sevenzip', default=shutil.which('7z') or
                        str(Path(os.environ.get('ProgramFiles', '')) / '7-Zip' / '7z.exe'))
    parser.add_argument('--cache', type=Path, default=Path('build/ocr-downloads'))
    args = parser.parse_args()
    prepare(args.output.resolve(), args.sevenzip, args.cache.resolve())

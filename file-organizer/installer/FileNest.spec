# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

app = Path(SPECPATH).parent
data = collect_data_files('googleapiclient', includes=['discovery_cache/documents/drive.v3.json'])
data += collect_data_files('pypdfium2_raw', include_py_files=False)
data += collect_data_files('pypdfium2', include_py_files=False)
# The Windows wheel ships PDFium and its third-party notices under dist-info/licenses.
data += copy_metadata('pypdfium2')
data.append((str(app / 'assets' / 'fonts'), 'assets/fonts'))
google_client = app / 'google_oauth_client.json'
if google_client.is_file():
    data.append((str(google_client), '.'))

analysis = Analysis([str(app / 'installer' / 'desktop_entry.py')],
                    pathex=[str(app), str(app.parent)], datas=data,
                    hiddenimports=['google_auth_httplib2', 'send2trash.win.modern'])
# The upstream Google hook includes every API's discovery document.
def used_data(entry):
    dest = entry[0].replace('\\', '/')
    return ('googleapiclient/discovery_cache/documents/' not in dest or
            dest.endswith('/drive.v3.json'))


analysis.datas = [entry for entry in analysis.datas if used_data(entry)]
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name='FileNest',
          console=False, upx=False, version=str(app / 'installer' / 'version_info.txt'),
          disable_windowed_traceback=False)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name='FileNest', upx=False)

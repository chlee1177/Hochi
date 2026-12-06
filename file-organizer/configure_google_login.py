"""Prepare a publisher's desktop OAuth metadata before building FileNest."""
import argparse
import json
from pathlib import Path
import tempfile

from google_login_config import CONFIG_FILE, desktop_client, load_google_config


def configure(source):
    with Path(source).open(encoding='utf-8-sig') as stream:
        config = desktop_client(json.load(stream))
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=CONFIG_FILE.parent,
                                     prefix='.google-config-', suffix='.tmp', delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(config, stream)
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(CONFIG_FILE)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='배포용 Google 데스크톱 OAuth 클라이언트 설정')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--client-json', type=Path)
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        if args.check:
            load_google_config()
        else:
            configure(args.client_json)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'Google 클라이언트 설정 실패: {exc}\n')
    print('Google 데스크톱 로그인 설정을 확인했습니다.')

"""Publisher-owned configuration for the installed desktop OAuth flow."""
import json
import os
from pathlib import Path
import re


class GoogleConfigError(ValueError):
    pass


CONFIG_FILE = Path(__file__).with_name('google_oauth_client.json')
GOOGLE_AUTH = 'https://accounts.google.com/o/oauth2/auth'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'


def desktop_client(config):
    client = config.get('installed') if isinstance(config, dict) else None
    if not isinstance(client, dict):
        raise GoogleConfigError('Google Cloud에서 데스크톱 앱 유형으로 발급한 OAuth 클라이언트가 필요합니다.')
    client_id = client.get('client_id')
    secret = client.get('client_secret')
    if (not isinstance(client_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com', client_id)
            or not isinstance(secret, str) or not secret.strip()
            or client.get('auth_uri', GOOGLE_AUTH) != GOOGLE_AUTH
            or client.get('token_uri', GOOGLE_TOKEN) != GOOGLE_TOKEN):
        raise GoogleConfigError('Google 데스크톱 OAuth 클라이언트 설정을 확인하세요.')
    return {'installed': {'client_id': client_id, 'client_secret': secret,
                           'auth_uri': GOOGLE_AUTH, 'token_uri': GOOGLE_TOKEN,
                           'redirect_uris': ['http://localhost']}}


def load_google_config():
    client_id = os.environ.get('FILENEST_GOOGLE_CLIENT_ID')
    secret = os.environ.get('FILENEST_GOOGLE_CLIENT_SECRET')
    if client_id or secret:
        return desktop_client({'installed': {'client_id': client_id, 'client_secret': secret}})
    try:
        return desktop_client(json.loads(CONFIG_FILE.read_text(encoding='utf-8-sig')))
    except FileNotFoundError:
        raise GoogleConfigError('이 배포본에는 Google 로그인 설정이 없습니다. 배포자가 데스크톱 OAuth 클라이언트를 등록해야 합니다.') from None
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise GoogleConfigError('배포본의 Google 로그인 설정을 읽을 수 없습니다.') from None

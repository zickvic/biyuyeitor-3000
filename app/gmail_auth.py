"""Personal read-only OAuth; never reuse company credentials."""
import json
import os
import tempfile
from pathlib import Path
from dotenv import load_dotenv

SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'

def verify_account(service, expected):
    actual = service.users().getProfile(userId='me').execute().get('emailAddress', '')
    if actual.casefold() != expected.casefold():
        raise ValueError('Wrong Gmail account; authorize the dedicated finance mailbox.')
    return actual

def validate_scopes(scopes):
    if set(scopes or []) != {SCOPE}:
        raise ValueError('Token must have exactly the Gmail read-only scope.')

def save_token(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def connect(interactive=False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    load_dotenv(override=False)
    expected = os.getenv('GMAIL_ACCOUNT', '').strip()
    if expected.casefold() != 'zickvic.finance@gmail.com':
        raise ValueError('Configure GMAIL_ACCOUNT as the dedicated finance mailbox.')
    client = Path(os.getenv('GMAIL_CREDENTIALS_PATH', '.local/gmail/credentials.json'))
    token = Path(os.getenv('GMAIL_TOKEN_PATH', '.local/gmail/token.json'))
    if client.resolve() == token.resolve():
        raise ValueError('Credentials and token paths must differ.')
    if token.exists():
        raw = json.loads(token.read_text(encoding='utf-8'))
        validate_scopes(raw.get('scopes'))
        creds = Credentials.from_authorized_user_info(raw, [SCOPE])
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
    elif interactive:
        flow = InstalledAppFlow.from_client_secrets_file(str(client), [SCOPE])
        creds = flow.run_local_server(port=0, prompt='consent', login_hint=expected)
    else:
        raise ValueError('Run python -m app.gmail_cli login first.')
    if not creds.valid or not creds.refresh_token:
        raise ValueError('Invalid token or no refresh token; reauthorize locally.')
    validate_scopes(creds.granted_scopes or creds.scopes)
    service = build('gmail', 'v1', credentials=creds, cache_discovery=False)
    verify_account(service, expected)
    save_token(token, creds.to_json())
    return service

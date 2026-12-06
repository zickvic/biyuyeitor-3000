"""Static checks for the installable, online-only frontend."""
import json
import struct
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'


def test_manifest_and_icons():
    manifest = json.loads((FRONTEND / 'public/manifest.webmanifest').read_text())
    assert manifest['display'] == 'standalone'
    assert manifest['id'] == manifest['start_url'] == manifest['scope'] == '/'
    assert {i['sizes'] for i in manifest['icons'] if i['purpose'] == 'any'} == {'192x192', '512x512'}
    for icon in manifest['icons']:
        data = (FRONTEND / 'public' / icon['src'].lstrip('/')).read_bytes()
        assert data[:8] == b'\x89PNG\r\n\x1a\n'
        assert struct.unpack('>II', data[16:24]) == tuple(map(int, icon['sizes'].split('x')))
    apple = (FRONTEND / 'public/icons/apple-touch-icon.png').read_bytes()
    assert struct.unpack('>II', apple[16:24]) == (180, 180)


def test_install_metadata_and_single_sync_indicator():
    html = (FRONTEND / 'index.html').read_text()
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'rel="apple-touch-icon" href="/icons/apple-touch-icon.png"' in html
    assert 'viewport-fit=cover' in html
    main = (FRONTEND / 'src/main.tsx').read_text()
    assert '<GmailSyncStatus sync={status.gmail_sync}/>' in main
    assert 'Gmail Push:' not in main
    assert 'serviceWorker.register' not in main

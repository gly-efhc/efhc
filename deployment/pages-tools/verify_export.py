"""Reject missing, incomplete or unsafe compiled Next.js Pages artifacts."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--directory', required=True)
    ap.add_argument('--base-path', required=True)
    args = ap.parse_args()
    root = Path(args.directory)
    index = root / 'index.html'
    if not index.is_file():
        raise ValueError('Next static export missing index.html')
    content = index.read_text(encoding='utf-8')
    if '__NEXT_DATA__' not in content and '/_next/' not in content:
        raise ValueError('index.html does not appear to be a Next.js build')
    static = root / '_next' / 'static'
    js = list(static.rglob('*.js')) if static.exists() else []
    css = list(static.rglob('*.css')) if static.exists() else []
    if not js or not css:
        raise ValueError('Next compiled JavaScript/CSS missing')
    base = args.base_path.rstrip('/')
    if base and base + '/_next/' not in content:
        raise ValueError('Next static asset basePath was not applied')
    if not (root / 'public-runtime-config.js').is_file():
        raise ValueError('Public runtime bootstrap file missing')
    worker = root / 'sw.js'
    manifest = root / 'manifest.webmanifest'
    pwa = root / 'pwa-build.json'
    if not all(path.is_file() for path in (worker, manifest, pwa)):
        raise ValueError('Missing PWA Service Worker, Manifest or build config')
    config = json.loads(pwa.read_text(encoding='utf-8'))
    if config.get('static_export') is not True or not config.get('precache'):
        raise ValueError('PWA full static export precache is not configured')
    expected = base.rstrip('/') + '/'
    # Serwist atomically installs critical assets; deferred assets populate later.
    critical = config.get('precache_critical')
    deferred = config.get('precache_deferred')
    if not isinstance(critical, list) or not isinstance(deferred, list):
        raise TypeError('PWA critical/deferred partition is missing')
    if (any(not isinstance(path, str) for path in critical + deferred)
            or len(set(critical)) != len(critical)
            or len(set(deferred)) != len(deferred)
            or set(critical) & set(deferred)
            or set(critical) | set(deferred) != set(config['precache'])
            or len(critical) + len(deferred) != len(config['precache'])
            or expected + 'index.html' not in critical
            or not any('/_next/static/' in path and path.endswith('.js') for path in critical)):
        raise ValueError('PWA critical/deferred partition violates export contract')
    missing = []
    for item in config['precache']:
        if not isinstance(item, str) or not item.startswith(expected) or '?' in item or '#' in item:
            raise ValueError('Unsafe or unscoped PWA resource')
        candidate = (root / item[len(expected):]).resolve()
        if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
            missing.append(item)
    if missing:
        raise ValueError(f'PWA resources absent: {missing[:5]}')
    for retired in ('404', '500'):
        if ((root / (retired + '.html')).exists()
                or (root / retired).exists()
                or any(path == expected + retired + '.html'
                       or path.startswith(expected + retired + '/')
                       for path in config['precache'])):
            raise ValueError('Retired technical HTML is present in the published artifact: ' + retired)
    # Deleted operator route must never be reintroduced by source/public imports
    # or retained in any new precache generation.
    if (root / 'dev').exists() or any(
        re.search(r'/dev(?:/|$)', path) for path in config['precache']
    ):
        raise ValueError('Retired development route is present in the published artifact')
    fingerprinted = re.compile(r'\.[a-f0-9]{16}\.css$')
    compiled_assets = [
        entry for entry in root.rglob('*')
        if entry.is_file() and entry.suffix in {'.html', '.js'} and entry.name != 'sw.js'
    ]
    for stylesheet in sorted(root.glob('*.css')):
        if fingerprinted.search(stylesheet.name):
            continue
        raw = stylesheet.read_bytes()
        hashed_name = f'{stylesheet.stem}.{hashlib.sha256(raw).hexdigest()[:16]}.css'
        hashed = root / hashed_name
        if not hashed.is_file() or hashed.read_bytes() != raw:
            raise ValueError('Public stylesheet fingerprint missing: ' + stylesheet.name)
        if expected + hashed_name not in config['precache']:
            raise ValueError('Fingerprint stylesheet not precached: ' + hashed_name)
        for entry in compiled_assets:
            if '/' + stylesheet.name in entry.read_text(encoding='utf-8'):
                raise ValueError('Unversioned public CSS in compiled asset: ' + stylesheet.name)

    # Public referral share cards are derived during the frontend build. Each
    # edition must resolve its image on this exact Pages origin and retain the
    # query-bearing share URL (no common og:url that drops referral attribution).
    if (root / 'assets' / 'referral-invite').exists() or (root / 'invitation').exists():
        invite_locales = {
            'en', 'uk', 'de', 'fr', 'es', 'it', 'tr', 'pl', 'da', 'hi', 'id',
            'sw', 'pt-PT', 'pt-BR', 'ko', 'ja', 'vi', 'ms', 'th', 'fil', 'nl', 'ru',
        }
        invite_root = root / 'invitation'
        invite_pages = {file.parent.name: file for file in invite_root.glob('*/index.html')}
        if set(invite_pages) != invite_locales:
            raise ValueError('Public referral invitation pages missing or unexpected locale')
        public_origin = json.loads((root / 'tonconnect-manifest.json').read_text(encoding='utf-8'))['url'].rstrip('/')
        image_url = public_origin + '/assets/referral-invite/efhc-city-lights.jpg'
        for locale, page in invite_pages.items():
            text = page.read_text(encoding='utf-8')
            if (f'property="og:image" content="{image_url}"' not in text
                    or 'name="twitter:card" content="summary_large_image"' not in text
                    or 'name="robots" content="noindex,nofollow"' not in text
                    or 'property="og:url"' in text):
                raise ValueError(f'Invalid social invitation metadata: {locale}')
        for name in ('efhc-city-lights.jpg', 'efhc-city-lights-thumb.jpg'):
            media = root / 'assets' / 'referral-invite' / name
            if not media.is_file() or not media.read_bytes().startswith(b'\xff\xd8'):
                raise ValueError('Invalid invitation JPEG: ' + name)
        print('EFHC_REFERRAL_INVITATION_PREVIEWS_PASS count=22')

    pages = len(list(root.rglob('*.html')))
    if len([item for item in config['precache'] if item.endswith('.html')]) != pages:
        raise ValueError('PWA does not cover every static HTML page')
    bundled = worker.read_text(encoding='utf-8')
    if ('EFHC_HTML_GENERATION_MISMATCH' not in bundled
            or 'efhc-serwist-pages' not in bundled
            or '__SW_MANIFEST' in bundled):
        raise ValueError('Deployed Serwist worker is missing pinned generation and native cache strategies')
    deployed_manifest = json.loads(manifest.read_text(encoding='utf-8'))
    if deployed_manifest.get('scope') != expected:
        raise ValueError('PWA Manifest scope differs from Pages basePath')
    if (root / 'efhc-demo-safety.js').exists():
        raise ValueError('Obsolete browser DEMO bootstrap is forbidden')
    forbidden = [
        p for p in root.rglob('*')
        if p.is_file() and (
            p.suffix.lower() in {'.zip', '.log', '.pem', '.key', '.db', '.sqlite'}
            or p.name.startswith('.env')
        )
    ]
    if forbidden:
        raise ValueError(f'Forbidden published asset: {forbidden[0]}')
    pages = len(list(root.rglob('*.html')))
    print(f'EFHC_PAGES_EXPORT_PASS js={len(js)} css={len(css)} pages={pages}')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TypeError, OSError) as exc:
        print('EFHC_PAGES_EXPORT_FAIL: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)

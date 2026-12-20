import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def identity(root: Path, export: Path, expected_commit: str) -> dict:
    def git(*args: str) -> bytes:
        return subprocess.check_output(['git', '-C', str(root), *args])

    commit = git('rev-parse', 'HEAD').decode().strip()
    if commit != expected_commit:
        raise ValueError('Release checkout differs from expected commit')
    if git('status', '--porcelain', '--untracked-files=no', '--', 'site', 'frontend', 'main', 'backend', 'contracts', 'environments', 'tests', 'scripts', 'deployment', 'requirements.txt', 'requirements-dev.txt', 'requirements-test.txt', 'pytest.ini', 'pyproject.toml', 'VERSION', '.dockerignore', 'ROUTES.json', '.github/workflows'):
        raise ValueError('Tracked release sources differ from checkout')
    policy = json.loads(git('show', 'HEAD:frontend/RELEASE.json'))
    if policy['schema'] != 'efhc.release.identity' or policy['environment'] != 'TEST':
        raise ValueError('Invalid TEST release identity contract')
    pwa = json.loads((export / 'pwa-build.json').read_bytes())
    if pwa.get('static_export') is not True or not pwa.get('build_id'):
        raise ValueError('Compiled static Serwist generation required')
    asset_hashes = {}
    for category in ('locale', 'faq'):
        for lang in ('ru', 'en', 'uk', 'de', 'fr', 'es', 'it', 'tr',
                     'pl', 'da', 'hi', 'id', 'sw', 'pt', 'ko', 'ja', 'vi', 'ms', 'th', 'fil', 'nl'):
            relative = f'{category}/{lang}.json'
            source = git('show', f'HEAD:frontend/public/{relative}')
            built = (export / relative).read_bytes()
            if built != source:
                raise ValueError(f'Exported asset differs from source: {relative}')
            asset_hashes[relative] = hashlib.sha256(built).hexdigest()
    return {
        'public_language_assets_sha256': asset_hashes,
        'schema': policy['schema'],
        'environment': policy['environment'],
        'source_commit': commit,
        'frontend_tree': git('rev-parse', 'HEAD:frontend').decode().strip(),
        'backend_source_tree': git('rev-parse', 'HEAD:backend').decode().strip(),
        'test_adapter_tree': git('rev-parse', 'HEAD:environments/test/demo_backend').decode().strip(),
        'migration_source_tree': git('rev-parse', 'HEAD:backend/migrations').decode().strip(),
        'openapi_sha256': hashlib.sha256(git('show', 'HEAD:backend/openapi/openapi.json')).hexdigest(),
        'frontend_lock_sha256': hashlib.sha256(git('show', 'HEAD:frontend/package-lock.json')).hexdigest(),
        'serwist_build_id': pwa['build_id'],
        'service_worker_sha256': hashlib.sha256((export / 'sw.js').read_bytes()).hexdigest(),
        'backend_runtime_attested': False,
        'database_migrations_attested': False,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--export', required=True, type=Path)
    parser.add_argument('--expected-commit', required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    manifest = identity(root, args.export, args.expected_commit)
    (args.export / 'release.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')

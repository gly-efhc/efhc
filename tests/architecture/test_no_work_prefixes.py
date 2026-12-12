"""Exercise real Git snapshots and negative exit statuses without runtime changes."""

import hashlib
import importlib.util
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/ci/no_work_prefixes.py'
spec = importlib.util.spec_from_file_location('prefix_guard', SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class PrefixGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git('init', '-q')
        self.git('config', 'user.email', 'guard@example.invalid')
        self.git('config', 'user.name', 'Guard test')
        self.policy = {'schema': 1, 'exceptions': []}
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        self.put('src/header.css', '.header { color: inherit; }\n')
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args]).decode().strip()

    def put(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'guard fixture')
        return self.git('rev-parse', 'HEAD')

    def check(self, expected, base=None):
        result = subprocess.run(
            ['python3', str(SCRIPT), '--base', base or self.base, '--head', 'HEAD'],
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def test_approved_exact_move_requires_removed_source_and_identical_blob_mode(self):
        source, target = 'old/example.py', 'new/example.py'
        content = ('const internal_' + 'v' + '1 = 1').encode()
        self.put(source, content)
        base = self.commit()
        entry = ('100644', 'blob', self.git('rev-parse', base + ':' + source))
        pin = guard.move_pin(source, target, entry)
        script = (
            'import importlib.util, sys; '
            'spec = importlib.util.spec_from_file_location("guard", sys.argv[1]); '
            'g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g); '
            'g.APPROVED_MOVE_PINS = frozenset([sys.argv[2]]); '
            'result = g.inspect(sys.argv[3], sys.argv[4], sys.argv[3]); '
            'print(result); sys.exit(result["status"] != "PASS")'
        )
        def check(expected):
            head = self.commit()
            result = subprocess.run(
                ['python3', '-c', script, str(SCRIPT), pin, base, head],
                cwd=self.root, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            self.git('reset', '--hard', base)
        self.put(target, content)
        check(1)  # copy, not a move
        (self.root / source).unlink()
        self.put(target, content)
        check(0)
        (self.root / source).unlink()
        self.put(target, content + b'\n')
        check(1)
        (self.root / source).unlink()
        self.put(target, content)
        (self.root / target).chmod(0o755)
        check(1)
        (self.root / source).unlink()
        self.put('other/example.py', content)
        check(1)
        (self.root / source).unlink()
        self.put('new/example-' + 'v' + '1.py', content)
        check(1)

    def test_stable_source_change_passes(self):
        self.put('src/header.css', '.header { color: currentColor; }\n')
        self.commit()
        self.assertEqual(self.check(0)['checked_files'], 1)

    def test_new_filename_fails(self):
        self.put('src/header-' + 'v' + '123.css', '.header {}')
        self.commit()
        self.assertTrue(self.check(1)['violations'])

    def test_all_work_identities_fail_in_arbitrary_working_files(self):
        markers = ['v' + '123', 'cycle' + '0036', 'iteration_' + '01',
                   'c' + '0034', 'iter-' + '02', 'revision' + '42',
                   'release_' + '99', 'build' + '42']
        for marker in markers:
            with self.subTest(marker=marker):
                self.put('arbitrary.asset', 'name_' + marker)
                self.commit()
                self.check(1)

    def test_camel_function_and_variable_names_fail(self):
        for marker in ['V' + '123', 'Cycle' + '0036', 'Iteration_' + '03', 'C' + '0034']:
            self.put('src/runtime.ts', 'const header' + marker + ' = 1;')
            self.commit()
            self.check(1)

    def test_css_and_dom_attributes_fail(self):
        self.put('src/header.css', '.header-' + 'cycle' + '0036 { color: inherit; }')
        self.put('src/layout.tsx', '<div data-header-' + 'cycle' + '="0007" />')
        self.commit()
        violations = self.check(1)['violations']
        self.assertTrue(any(x['identity'].startswith('attribute:') for x in violations))
        self.assertTrue(any(x['path'].endswith('.css') for x in violations))

    def test_legacy_occurrence_can_remain_but_not_grow(self):
        legacy = '.header-' + 'v' + '123'
        self.put('src/header.css', legacy + ' { color: inherit; }')
        base = self.commit()
        self.put('src/header.css', legacy + ' { color: currentColor; }')
        self.commit()
        self.check(0, base)
        self.put('src/header.css', (legacy + ' {}\n') * 2)
        self.commit()
        self.check(1, base)

    def test_debt_cannot_be_moved_to_another_file(self):
        self.put('src/header.css', '.header-' + 'v' + '123 {}')
        base = self.commit()
        (self.root / 'src/header.css').rename(self.root / 'src/header-layout.css')
        self.commit()
        self.check(1, base)

    def test_removed_debt_cannot_return_after_cleanup(self):
        self.put('src/header.css', '.header-' + 'v' + '123 {}')
        self.commit()
        self.put('src/header.css', '.header {}')
        clean = self.commit()
        self.put('src/header.css', '.header-' + 'v' + '123 {}')
        self.commit()
        self.check(1, clean)

    def test_unchanged_historical_reference_is_preserved(self):
        self.put('reference/FRONTEND_' + 'v' + '866.html', '<html />')
        base = self.commit()
        self.put('src/header.css', '.header { color: currentColor; }')
        self.commit()
        self.check(0, base)

    def test_portable_env_official_rpc_endpoint_exception_is_path_bound(self):
        endpoint = 'https://toncenter.com/api/' + 'v' + '2/jsonRPC'
        self.policy['exceptions'] = [
            {'path': '.env.example', 'literal': endpoint, 'kind': 'protocol',
             'reason': 'Exact official endpoint, not an application work identity.'},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        base = self.commit()
        self.put('.env.example', 'NEXT_PUBLIC_TON_RPC_ENDPOINT=' + endpoint)
        clean = self.commit()
        self.check(0, base)
        self.put('.env.example', 'NEXT_PUBLIC_TON_RPC_ENDPOINT=' + endpoint + '0')
        self.commit()
        self.check(1, base)
        self.git('reset', '--hard', clean)
        self.put('src/other.ts', endpoint)
        self.commit()
        self.check(1, base)

    def test_exact_protocol_and_action_exceptions_only(self):
        action = 'actions/checkout@' + 'v' + '7'
        protocol = '/api/' + 'v' + '1'
        self.policy['exceptions'] = [
            {'path': '.github/workflows/check.yml', 'literal': action, 'kind': 'external-action', 'reason': 'third-party version'},
            {'path': 'src/api.ts', 'literal': protocol, 'kind': 'protocol', 'reason': 'existing server protocol'},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        base = self.commit()
        self.put('.github/workflows/check.yml', 'uses: ' + action)
        self.put('src/api.ts', 'const endpoint = "' + protocol + '";')
        self.commit()
        self.check(0, base)
        self.put('src/other.ts', 'const endpoint = "' + protocol + '";')
        self.commit()
        self.check(1, base)


    def test_exact_workflow_metadata_is_not_runtime_code(self):
        branch = 'cycle' + '0045/iteration' + '22-official-tonconnect-ui-react'
        action = 'actions/checkout@' + 'v' + '4'
        message = 'build(c' + '0045): completed official wallet migration'
        workflow = '\n'.join([
            'on:',
            '  push:',
            '    branches:',
            '      - ' + branch,
            'jobs:',
            '  install:',
            '    if: github.ref == ' + repr('refs/heads/' + branch),
            '    steps:',
            '      - uses: ' + action,
            '      - run: |',
            "          git commit -m '" + message + "'",
            '          git push origin HEAD:refs/heads/' + branch,
        ]) + '\n'
        self.put('.github/workflows/official-wallet.yml', workflow)
        self.commit()
        self.check(0)

    def test_workflow_script_and_unrelated_values_remain_guarded(self):
        marker = 'widgetCycle' + '0045'
        branch = 'cycle' + '0045/iteration' + '22-wallet'
        self.put('.github/workflows/official-wallet.yml', '\n'.join([
            'on:',
            '  push:',
            '    branches:',
            '      - ' + branch,
            'jobs:',
            '  build:',
            '    steps:',
            '      - uses: actions/checkout@' + 'v' + '4',
            '      - run: |',
            '          const ' + marker + ' = true;',
        ]))
        self.commit()
        self.assertTrue(any(marker in row['identity'] for row in self.check(1)['violations']))
        self.put('src/code.ts', 'const ' + marker + ' = 1;')
        self.commit()
        self.check(1)

    def test_only_exact_external_action_fields_are_exempt(self):
        action = 'actions/checkout@' + 'v' + '4'
        self.put('.github/workflows/action.yml', 'env:\n  EXTERNAL: ' + action + '\n')
        self.commit()
        self.check(1)

    def test_npm_integrity_is_data_but_application_names_remain_guarded(self):
        digest = 'sha' + '512-b' + 'V' + '4' + 'A' * 83 + '=='
        self.assertEqual(len(base64.b64decode(digest[7:], validate=True)), 64)
        lock = {'name': 'frontend', 'lockfileVersion': 3, 'packages': {
            '': {'integrity': digest}
        }}
        self.put('frontend/package-lock.json', json.dumps(lock))
        self.commit()
        self.check(0)
        lock['packages']['']['runtimeName'] = 'buttonCycle' + '0045'
        self.put('frontend/package-lock.json', json.dumps(lock))
        self.commit()
        self.check(1)
        del lock['packages']['']['runtimeName']
        lock['packages']['']['integrity'] = 'sha512-' + 'AAAA'
        self.put('frontend/package-lock.json', json.dumps(lock))
        self.commit()
        self.check(2)


    def test_external_exceptions_are_exact_and_path_bound(self):
        suffix = 'v' + '2'
        helper = 'external_api_' + suffix
        signed = 'signed-item-' + suffix + '/'
        dependency = '# Pydantic ' + suffix + ' is required.'
        self.policy['exceptions'] = [
            {'path': 'src/api.py', 'literal': helper, 'kind': 'external-identifier', 'reason': 'External API version'},
            {'path': 'src/api.py', 'literal': '/' + suffix, 'kind': 'protocol', 'reason': 'External API path'},
            {'path': 'src/proof.py', 'literal': signed, 'kind': 'signed-prefix', 'reason': 'Signed protocol payload'},
            {'path': 'backend/requirements.txt', 'literal': dependency, 'kind': 'dependency-comment', 'reason': 'Dependency version'},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        base = self.commit()
        self.put('src/api.py', 'def ' + helper + '(): return "/' + suffix + '"')
        self.put('src/proof.py', 'PREFIX = b"' + signed + '"')
        self.put('backend/requirements.txt', dependency + '\npydantic>=2,<3\n')
        clean = self.commit()
        self.check(0, base)
        for path, addition in [
            ('src/other.py', helper),
            ('src/api.py', helper + '0'),
            ('src/api.py', '"/' + suffix + '0"'),
            ('src/proof.py', 'b"other-' + signed + '"'),
            ('src/proof.py', 'b"' + signed + 'unexpected"'),
            ('backend/requirements.txt', dependency + ' newCycle' + '1234'),
        ]:
            with self.subTest(path=path, addition=addition):
                self.git('reset', '--hard', clean)
                target = self.root / path
                self.put(path, (target.read_text() if target.exists() else '') + '\n' + addition)
                self.commit()
                self.check(1, base)

    def test_contract_record_is_exact_bounded_and_path_specific(self):
        name = 'api_contract_' + 'v' + '1.json'
        path = 'contracts/' + name
        stable = 'API_CONTRACT_' + 'V' + '1'
        self.policy['exceptions'] = [
            {'path': path, 'literal': 'path:' + name, 'kind': 'verified-contract',
             'reason': 'published schema pathname', 'max_count': 1},
            {'path': path, 'literal': 'identifier:' + stable, 'kind': 'verified-contract',
             'reason': 'published schema compatibility', 'max_count': 1},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        base = self.commit()
        self.put(path, json.dumps({'schema': stable}))
        clean = self.commit()
        self.check(0, base)
        self.put(path, json.dumps({'schema': stable, 'second': stable}))
        self.commit()
        self.check(1, base)
        self.git('reset', '--hard', clean)
        self.put('other/' + name, json.dumps({'schema': stable}))
        self.commit()
        self.check(1, base)

    def test_sdk_contract_does_not_exempt_other_paths_or_methods(self):
        path = 'src/transport.py'
        token = 'self._client.' + 'v' + '3.accounts.get_account_states'
        self.policy['exceptions'] = [
            {'path': path, 'literal': 'identifier:' + token, 'kind': 'verified-contract',
             'reason': 'exact official SDK contract', 'max_count': 1},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        base = self.commit()
        self.put(path, token + '()')
        clean = self.commit()
        self.check(0, base)
        for wrong in (token + '_internal', token + '()\n' + token + '()', 'app.' + 'v' + '3'):
            self.put(path, wrong)
            self.commit()
            self.check(1, base)
            self.git('reset', '--hard', clean)
        self.put('src/other.py', token + '()')
        self.commit()
        self.check(1, base)

    def test_candidate_cannot_grant_itself_exception(self):
        self.policy['exceptions'] = [{'path': 'src/other.ts', 'literal': '/api/' + 'v' + '1', 'kind': 'protocol', 'reason': 'self-approved'}]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        self.put('src/other.ts', 'const endpoint = "/api/' + 'v' + '1";')
        self.commit()
        self.check(1)

    def test_trusted_base_approves_only_the_pinned_standalone_policy(self):
        path = self.root / guard.POLICY_PATH
        old_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.policy['exceptions'] = [
            {'path': 'src/api.ts', 'literal': '/api/' + 'v' + '1', 'kind': 'protocol', 'reason': 'reviewed exception'},
        ]
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        new_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        exact = self.commit()
        script = (
            'import importlib.util, sys; '
            'spec = importlib.util.spec_from_file_location("guard", sys.argv[1]); '
            'g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g); '
            'g.APPROVED_POLICY_TRANSITIONS = {sys.argv[2]: sys.argv[3]}; '
            'result = g.inspect(sys.argv[4], sys.argv[5], sys.argv[4]); '
            'print(result); sys.exit(result["status"] != "PASS")'
        )
        def check(head, expected):
            result = subprocess.run(
                ['python3', '-c', script, str(SCRIPT), old_digest, new_digest, self.base, head],
                cwd=self.root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        check(exact, 0)
        self.put('src/header.css', '.header { color: red; }')
        check(self.commit(), 1)
        self.git('reset', '--hard', exact)
        self.policy['exceptions'][0]['reason'] = 'different bytes'
        self.put(guard.POLICY_PATH, json.dumps(self.policy))
        check(self.commit(), 1)

    def test_exact_manifest_relocation_is_standalone_and_one_way(self):
        canonical = self.root / guard.POLICY_PATH
        legacy = self.root / guard.LEGACY_POLICY_PATH
        legacy.parent.mkdir(parents=True, exist_ok=True)
        canonical.rename(legacy)
        base = self.commit()
        digest = hashlib.sha256(legacy.read_bytes()).hexdigest()
        canonical.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(canonical)
        moved = self.commit()
        script = (
            'import importlib.util, sys; '
            'spec=importlib.util.spec_from_file_location("guard", sys.argv[1]); '
            'g=importlib.util.module_from_spec(spec); spec.loader.exec_module(g); '
            'g.APPROVED_POLICY_RELOCATION_DIGEST=sys.argv[2]; '
            'sys.exit(g.main())'
        )
        # Use the exact inspected commit as trusted policy; only fixture changes the pin.
        def check(head, expected, trusted=base, pin=digest):
            runner = script.replace('sys.exit(g.main())',
                'result=g.inspect(sys.argv[3],sys.argv[4],sys.argv[3]); '
                'sys.exit(result["status"] != "PASS")')
            result = subprocess.run(['python3', '-c', runner, str(SCRIPT), pin,
                                     trusted, head], cwd=self.root, capture_output=True)
            self.assertEqual(result.returncode, expected, result.stderr.decode())
        check(moved, 0)
        check(moved, 1, pin='0' * 64)
        self.put('src/header.css', '.header { color: red; }')
        check(self.commit(), 1)
        self.git('reset', '--hard', moved)
        canonical.write_bytes(canonical.read_bytes() + b' ')
        check(self.commit(), 1)
        self.git('reset', '--hard', moved)
        legacy.parent.mkdir(parents=True, exist_ok=True)
        canonical.rename(legacy)
        check(self.commit(), 1, trusted=moved)

    def test_missing_or_duplicate_manifest_fails_closed(self):
        canonical = self.root / guard.POLICY_PATH
        self.put(guard.LEGACY_POLICY_PATH, canonical.read_bytes())
        self.commit()
        self.check(2)
        self.git('reset', '--hard', self.base)
        canonical.unlink()
        self.commit()
        self.check(2)

    def test_missing_baseline_fails_closed(self):
        self.check(2, 'missing-reference')

    def test_binary_filename_is_checked(self):
        self.put('assets/header-' + 'cycle' + '0036.png', b'\xff\x00')
        self.commit()
        self.check(1)

    def test_malformed_source_cannot_hide_identifiers(self):
        self.put('src/hidden.ts', b'\xff\x00')
        self.commit()
        self.check(2)

    def test_checksum_metadata_is_not_a_work_identity(self):
        digest = 'c' + '123' + 'a' * 36
        self.put('metadata.json', json.dumps({'commit': digest, 'sha256': digest + 'b' * 24}))
        self.commit()
        self.check(0)
        self.put('src/runtime.ts', 'const ' + digest + ' = 1;')
        self.commit()
        self.check(1)

    def test_css_color_data_is_not_a_selector_exemption(self):
        color = 'c' + '00334'
        self.put('src/header.css', '.header { color: #' + color + '; }')
        self.commit()
        self.check(0)
        self.put('src/header.css', '#' + color + ' { color: inherit; }')
        self.commit()
        self.check(1)

    def test_internationalization_is_not_an_iteration(self):
        self.put('src/i' + '18n.ts', 'const i' + '18nKey = "language";')
        self.commit()
        self.check(0)

    def test_validated_historical_rename_retains_only_previous_debt(self):
        old = 'src/header-' + 'v' + '123.css'
        self.put(old, '.header-' + 'v' + '123 {}')
        base = self.commit()
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': base, 'aliases': {old: 'src/header-layout.css'}}))
        (self.root / old).rename(self.root / 'src/header-layout.css')
        self.commit()
        self.check(0, base)
        self.put('src/header-layout.css', ('.header-' + 'v' + '123 {}\n') * 2)
        self.commit()
        self.check(1, base)

    def test_repeated_historical_move_requires_identical_removed_destination(self):
        old = 'src/header-' + 'v' + '123.css'
        content = '.header-' + 'v' + '123 {}'
        self.put(old, content)
        source = self.commit()
        middle = 'src/header-layout.css'
        final = 'src/layout.css'
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': source, 'aliases': {old: middle}}))
        (self.root / old).rename(self.root / middle)
        base = self.commit()
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': source, 'aliases': {old: final}}))
        (self.root / middle).rename(self.root / final)
        moved = self.commit()
        self.check(0, base)
        self.put(final, content + '\n/* edit */')
        self.commit()
        self.check(1, base)
        self.git('reset', '--hard', moved)
        self.put(middle, content)
        self.commit()
        self.check(1, base)

    def test_legacy_provenance_path_is_validated_before_relocation(self):
        old = 'src/header-' + 'v' + '123.css'
        content = '.header-' + 'v' + '123 {}'
        self.put(old, content)
        source = self.commit()
        middle = 'src/header-layout.css'
        final = 'src/layout.css'
        self.put(guard.LEGACY_IDENTITIES_PATH, json.dumps({'source_commit': source, 'aliases': {old: middle}}))
        (self.root / old).rename(self.root / middle)
        base = self.commit()
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': source, 'aliases': {old: final}}))
        self.commit()
        self.check(2, base)  # duplicate mapping is never accepted
        (self.root / guard.LEGACY_IDENTITIES_PATH).unlink()
        (self.root / middle).rename(self.root / final)
        self.commit()
        self.check(0, base)

    def test_historical_map_cannot_invent_identity_or_keep_original_copy(self):
        old = 'src/header-' + 'v' + '123.css'
        self.put(old, '.header-' + 'v' + '123 {}')
        base = self.commit()
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': base, 'aliases': {old: 'src/header-layout.css'}}))
        self.put('src/header-layout.css', '.header-' + 'v' + '123 {}')
        self.commit()
        self.check(1, base)
        self.put(guard.IDENTITIES_PATH, json.dumps({'source_commit': base, 'aliases': {'absent-' + 'v' + '999': 'stable'}}))
        self.commit()
        self.check(2, base)

    def test_binary_image_data_is_preserved_but_cannot_hide_selector_names(self):
        raw = b'RIFF\x00\x00\x00\x00WEBP' + b'v' + b'123'
        uri = 'data:image/webp;base64,' + base64.b64encode(raw).decode()
        self.put('src/header.css', '.header { background:url("' + uri + '"); }')
        self.commit()
        self.check(0)
        self.put('src/header.css', '.header-' + 'v' + '123 { background:url("' + uri + '"); }')
        self.commit()
        self.check(1)

    def test_gradient_color_is_data_but_descendant_id_is_an_identity(self):
        color = '#' + '4c' + '81c8'
        self.put('src/header.css', '.header { background:linear-gradient(' + color + ',#000); }')
        self.commit()
        self.check(0)
        self.put('src/header.css', '.header #' + 'c' + '00334 { color: inherit; }')
        self.commit()
        self.check(1)


if __name__ == '__main__':
    unittest.main()

import contextlib
import io
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        base = Path(self.work.name)
        self.root = base / 'deployment'
        self.source = base / 'source'
        self.source.mkdir()
        (self.source / 'index.html').write_bytes(b'<h1>Hello</h1>')
        assets = self.source / 'assets'
        assets.mkdir()
        (assets / 'photo.jpg').write_bytes(b'jpeg sample')

    def command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            release.main([args[0], '--root', str(self.root), *args[1:]])
        return output.getvalue().strip()

    def stage(self, change=None):
        if change is not None:
            (self.source / 'index.html').write_text(change)
        return self.command('stage', '--source', str(self.source))

    def promote(self, revision, expected):
        return self.command('promote', '--revision', revision, '--expect', expected)

    def rollback(self, expected):
        return self.command('rollback', '--expect', expected)

    def status(self):
        return json.loads(self.command('status'))

    def test_preview_promotion_retry_rollback_and_status(self):
        self.assertEqual(self.status(), {'current': None, 'previous': None})
        a = self.stage()
        self.assertRegex(a, r'^[a-f0-9]{64}$')
        self.assertEqual(self.stage(), a)
        self.promote(a, 'none')
        b = self.stage('Next')
        self.assertNotEqual(a, b)
        self.assertEqual(self.status(), {'current': a, 'previous': None})
        with self.assertRaises(release.ReleaseError):
            self.promote(b, 'none')
        self.promote(b, a)
        self.assertEqual(self.promote(b, a), b)
        self.assertEqual(self.status(), {'current': b, 'previous': a})
        self.assertEqual(self.rollback(b), a)
        self.assertEqual(self.rollback(b), a)
        self.assertEqual(self.status(), {'current': a, 'previous': b})
        self.assertEqual((self.root / 'current/index.html').read_text(), '<h1>Hello</h1>')
        self.command('verify')
        for revision in (a, b):
            self.command('verify', '--revision', revision)
            self.assertTrue((self.root / 'versions' / revision / 'release.json').is_file())

    def test_unrelated_new_current_fails_closed(self):
        a = self.stage()
        b = self.stage('B')
        self.promote(a, 'none')
        (self.root / 'current/local.txt').write_text('untouched')
        with self.assertRaises(release.ReleaseError):
            self.promote(b, a)
        self.assertEqual((self.root / 'current/local.txt').read_text(), 'untouched')

    def test_immutable_content_corruption_fails_verification_and_restage(self):
        a = self.stage()
        (self.root / 'versions' / a / 'assets/photo.jpg').write_bytes(b'changed')
        for command in ((self.stage, ()), (self.command, ('verify',)), (self.promote, (a, 'none'))):
            with self.assertRaisesRegex(release.ReleaseError, 'assets do not match'):
                command[0](*command[1])
        self.assertFalse((self.root / 'current').exists())

    def test_invalid_marker_and_path_rejection(self):
        a = self.stage()
        directory = self.root / 'versions' / a
        raw = (directory / 'release.json').read_text()
        for mutation in (raw.replace('index.html', '../index.html'), raw.replace('"format":1', '"format":1,"format":1'),
                         raw.replace('"format":1', '"format":true'), raw.replace('index.html', 'release.json')):
            with self.subTest(mutation=mutation):
                (directory / 'release.json').write_text(mutation)
                with self.assertRaises(release.ReleaseError):
                    self.command('verify')
        for filename in ('other.HTML', 'Other.html'):
            (self.source / filename).write_text(filename)
        with self.assertRaisesRegex(release.ReleaseError, 'collision'):
            self.stage()
        with self.assertRaises(release.ReleaseError):
            self.promote('../outside', 'none')

    def test_symlinks_and_nested_roots_rejected(self):
        (self.source / 'alias.css').symlink_to(self.source / 'index.html')
        with self.assertRaisesRegex(release.ReleaseError, 'symlink'):
            self.stage()
        (self.source / 'alias.css').unlink()
        self.root.mkdir(exist_ok=True)
        (self.root / 'versions').symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(release.ReleaseError, 'symlink'):
            self.stage()
        with self.assertRaisesRegex(release.ReleaseError, 'must be separate'):
            self.command('stage', '--source', str(self.root))

    def test_interrupted_switch_recovers_before_or_after_install(self):
        a = self.stage()
        b = self.stage('B')
        self.promote(a, 'none')
        saved = self.root / '.release-previous'
        (self.root / 'current').rename(saved)
        with self.assertRaisesRegex(release.ReleaseError, 'interrupted'):
            self.status()
        self.promote(b, a)
        self.assertEqual(self.status()['current'], b)
        shutil.copytree(self.root / 'current', saved)
        saved_marker = saved / 'release.json'
        rollback_marker = release.preview(self.root, a) | {'previous': b, 'transition': 'rollback'}
        (self.root / 'current/index.html').write_text('<h1>Hello</h1>')
        release.write_marker(self.root / 'current', rollback_marker)
        self.assertTrue(saved_marker.is_file())
        self.assertEqual(self.rollback(b), a)
        self.assertFalse(saved.exists())

    def test_simultaneous_promotions_have_one_winner(self):
        a = self.stage()
        b = self.stage('B')
        c = self.stage('C')
        self.promote(a, 'none')
        processes = [subprocess.Popen([sys.executable, release.__file__, 'promote', '--root', str(self.root),
                                       '--revision', target, '--expect', a], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) for target in (b, c)]
        results = [p.communicate(timeout=10) for p in processes]
        self.assertEqual(sorted(p.returncode for p in processes), [0, 1], results)
        self.assertIn(self.status()['current'], [b, c])
        self.command('verify')

    def test_live_verification_reads_every_asset_for_preview_and_current(self):
        a = self.stage()
        self.promote(a, 'none')
        base = 'https://example.org/releases/'
        hits = []

        def fetch(url, limit, nonce):
            self.assertTrue(url.startswith(base))
            path = url.removeprefix(base)
            hits.append(path)
            if url.endswith('/'):
                self.assertIsNone(nonce)
                path += 'index.html'
            return release.read_bytes(self.root / path, limit)

        with patch.object(release, 'download', side_effect=fetch):
            result = release.verify_live(base, a, 'both')
            self.assertEqual(result['verified'], ['preview', 'current'])
            self.assertEqual(len(hits), 10)
            self.assertEqual(hits.count('current/release.json'), 2)
            self.assertIn('current/', hits)
            self.assertIn(f'versions/{a}/', hits)
            self.assertIn('current/assets/photo.jpg', hits)
            self.assertIn(f'versions/{a}/assets/photo.jpg', hits)
            (self.root / 'current/index.html').write_text('unrelated')
            with self.assertRaisesRegex(release.ReleaseError, 'live asset mismatch'):
                release.verify_live(base, a, 'both')
            self.assertEqual(release.verify_live(base, a, 'preview')['verified'], ['preview'])

    def test_directory_routes_serving_another_page_fail(self):
        a = self.stage()
        self.promote(a, 'none')
        base = 'https://example.org/releases/'

        def misrouted(url, limit, nonce):
            if url.endswith('/'):
                return b'fallback page at this directory'
            return release.read_bytes(self.root / url.removeprefix(base), limit)

        with patch.object(release, 'download', side_effect=misrouted):
            for target in ('current', 'preview'):
                with self.subTest(target=target), self.assertRaisesRegex(release.ReleaseError, 'default document mismatch'):
                    release.verify_live(base, a, target)

    def test_marker_is_reread_after_all_assets_with_a_fresh_cache_key(self):
        a = self.stage()
        self.promote(a, 'none')
        base = 'https://example.org/releases/'
        for target in ('current', 'preview'):
            seen = []

            def rotating(url, limit, nonce):
                path = url.removeprefix(base)
                data = release.read_bytes(self.root / (path + 'index.html' if path.endswith('/') else path), limit)
                if path.endswith('/release.json'):
                    seen.append(nonce)
                    if len(seen) == 2:
                        return data + b' '
                return data

            with self.subTest(target=target), patch.object(release, 'download', side_effect=rotating):
                with self.assertRaisesRegex(release.ReleaseError, 'marker changed during verification'):
                    release.verify_live(base, a, target)
                self.assertEqual(len(set(seen)), 2)


if __name__ == '__main__':
    unittest.main()

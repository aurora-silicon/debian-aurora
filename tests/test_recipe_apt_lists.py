"""Shared locked apt-lists caching in scripts/recipe.py debian_source()."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


BASE = {
    'suite': 'testing',
    'mirror': 'https://snapshot.debian.org/archive/debian/20261120T000000Z',
    'components': ['main'],
    'keyring': '/usr/share/keyrings/debian-archive-keyring.gpg',
}


def make_recipe(source, version='1.0-1', **debian_extra):
    debian = {'source': source, 'version': version, **debian_extra}
    return {'source': source, 'version': f'{version}+aurora1', 'debian': debian}


def simulate_apt_list_cleanup(lists_dir):
    """Simulate apt-get update's pkgAcquire::Clean(Dir::State::Lists)."""
    for child in lists_dir.iterdir():
        if child.name not in ('partial', 'auxfiles') and not child.is_dir():
            child.unlink()


class DebianSourceAptListsCacheTests(unittest.TestCase):
    def test_concurrent_and_staggered_recipes_update_once_across_list_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / 'cache'
            updates = []
            lock = threading.Lock()
            cleaned = threading.Event()

            def fake_run(cmd, cwd=None, check=False, stdout=None):
                if cmd[0] == 'apt-get' and 'update' in cmd:
                    lists_opt = next(a for a in cmd if a.startswith('Dir::State::Lists='))
                    lists_dir = Path(lists_opt.split('=', 1)[1])
                    simulate_apt_list_cleanup(lists_dir)
                    cleaned.set()
                    time.sleep(0.05)
                    with lock:
                        updates.append(lists_dir)
                elif cmd[0] == 'dpkg-source':
                    Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    # First wave races on the initial lock; second wave arrives
                    # strictly after apt-get update's List-Cleanup has run.
                    futures = [
                        pool.submit(recipe.debian_source, make_recipe(f'pkg{i}'), BASE, root / f'work{i}', cache)
                        for i in range(2)
                    ]
                    self.assertTrue(cleaned.wait(timeout=5))
                    futures.extend(
                        pool.submit(recipe.debian_source, make_recipe(f'pkg{i}'), BASE, root / f'work{i}', cache)
                        for i in range(2, 4)
                    )
                    for future in futures:
                        future.result()

            self.assertEqual(len(updates), 1)
            lists_dir = updates[0]
            self.assertTrue((lists_dir.parent / '.lock').is_file())
            self.assertTrue((lists_dir.parent / '.ready').is_file())
            self.assertFalse((lists_dir / '.lock').exists())
            self.assertFalse((lists_dir / '.ready').exists())

    def test_distinct_snapshot_or_suite_uses_separate_lists_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / 'cache'
            updates = []

            def fake_run(cmd, cwd=None, check=False, stdout=None):
                if cmd[0] == 'apt-get' and 'update' in cmd:
                    lists_opt = next(a for a in cmd if a.startswith('Dir::State::Lists='))
                    lists_dir = Path(lists_opt.split('=', 1)[1])
                    simulate_apt_list_cleanup(lists_dir)
                    updates.append(lists_dir)
                elif cmd[0] == 'dpkg-source':
                    Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                recipe.debian_source(make_recipe('pkg-default'), BASE, root / 'w1', cache)
                recipe.debian_source(
                    make_recipe('pkg-unstable', suite='unstable', snapshot='20261209T120000Z'),
                    BASE,
                    root / 'w2',
                    cache,
                )

            self.assertEqual(len(updates), 2)
            self.assertNotEqual(updates[0], updates[1])

    def test_failed_update_does_not_mark_cache_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / 'cache'
            attempts = []

            def fake_run(cmd, cwd=None, check=False, stdout=None):
                if cmd[0] == 'apt-get' and 'update' in cmd:
                    lists_opt = next(a for a in cmd if a.startswith('Dir::State::Lists='))
                    simulate_apt_list_cleanup(Path(lists_opt.split('=', 1)[1]))
                    attempts.append(cmd)
                    if len(attempts) == 1:
                        raise subprocess.CalledProcessError(100, cmd)
                elif cmd[0] == 'dpkg-source':
                    Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                with self.assertRaises(subprocess.CalledProcessError):
                    recipe.debian_source(make_recipe('pkg-a'), BASE, root / 'w1', cache)
                recipe.debian_source(make_recipe('pkg-a'), BASE, root / 'w2', cache)
                recipe.debian_source(make_recipe('pkg-b'), BASE, root / 'w3', cache)

            self.assertEqual(len(attempts), 2)

    def test_moving_mirror_uses_private_lists_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / 'cache'
            moving_base = {**BASE, 'mirror': 'https://deb.debian.org/debian'}
            updates = []

            def fake_run(cmd, cwd=None, check=False, stdout=None):
                if cmd[0] == 'apt-get' and 'update' in cmd:
                    lists_opt = next(a for a in cmd if a.startswith('Dir::State::Lists='))
                    lists_dir = Path(lists_opt.split('=', 1)[1])
                    simulate_apt_list_cleanup(lists_dir)
                    updates.append(lists_dir)
                elif cmd[0] == 'dpkg-source':
                    Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                recipe.debian_source(make_recipe('pkg-a'), moving_base, root / 'w1', cache)
                recipe.debian_source(make_recipe('pkg-b'), moving_base, root / 'w2', cache)

            self.assertEqual(updates, [root / 'w1/apt/lists', root / 'w2/apt/lists'])
            self.assertFalse((cache / 'apt-lists').exists())


if __name__ == '__main__':
    unittest.main()

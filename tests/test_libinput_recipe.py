import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from scripts import recipe


class LibinputRecipeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bundle = recipe.load('libinput')['patch_bundle']

    def archive(self, names):
        cache = self.root / 'cache/sources'
        cache.mkdir(parents=True)
        path = cache / 'patches.tar.gz'
        with tarfile.open(path, 'w:gz') as stream:
            for name in names:
                info = tarfile.TarInfo('tree/packages/libinput/' + name)
                info.size = 1
                stream.addfile(info, io.BytesIO(b'x'))
        self.bundle['sha256'] = recipe.sha256(path)
        filename = self.bundle['url'].rsplit('/', 1)[1]
        path.rename(cache / (self.bundle['sha256'] + '-' + filename))

    def test_only_numbered_patches_in_order(self):
        self.archive(['0002-second.patch', 'test.c', '0001-first.patch', 'extra.patch'])
        patches = recipe.bundle_patches(self.bundle, self.root, self.root / 'cache')
        self.assertEqual([p.name for p in patches], ['0001-first.patch', '0002-second.patch'])

    def test_empty_series_fails(self):
        self.archive(['PKGBUILD'])
        with self.assertRaises(recipe.RecipeError):
            recipe.bundle_patches(self.bundle, self.root, self.root / 'cache')

    def test_require_digest_and_relative_directory(self):
        directory = self.root / 'packages/libinput'
        directory.mkdir(parents=True)
        source = recipe.ROOT / 'packages/libinput/recipe.json'
        for key, value in [('directory', '../libinput'), ('sha256', ''), ('url', '')]:
            data = json.loads(source.read_text())
            data['patch_bundle'][key] = value
            (directory / 'recipe.json').write_text(json.dumps(data))
            with self.subTest(key=key), self.assertRaises(recipe.RecipeError):
                recipe.load('libinput', self.root)

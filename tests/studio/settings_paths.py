"""Check settings upgrades without touching the developer's home directory."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ['CVM_SDK_ROOT'] = str(Path(sys.argv.pop(1)).resolve())
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from cvmproject import local_settings, read_settings, user_directory


class SettingsPaths(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        home = patch.object(Path, 'home', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_user_paths(self):
        for platform, parent in [('linux', '.config'), ('darwin', 'Library/Application Support'),
                                 ('win32', 'Roaming Profile')]:
            with self.subTest(platform=platform), patch('sys.platform', platform), patch.dict(
                    os.environ, APPDATA=str(self.home/'Roaming Profile')):
                old = self.home/parent/'cvmbench'
                new = old.with_name('cvmstudio')
                self.assertEqual(user_directory(), new)
                self.assertFalse(new.exists())
                (old/'packages').mkdir(parents=True)
                (old/'packages/example').write_bytes(b'package')
                (old/'preferences.json').write_bytes(b'{}')
                self.assertEqual(user_directory(), new)
                self.assertFalse(old.exists())
                self.assertEqual((new/'preferences.json').read_bytes(), b'{}')
                self.assertEqual((user_directory()/'packages/example').read_bytes(), b'package')

    def test_project(self):
        old = self.home/'.cvmbench'
        old.mkdir()
        (old/'settings.json').write_text('{"board":"vm"}')
        (old/'weather.json.settings.json').write_text('{"board":"sim-pico2"}')
        current = local_settings(self.home/'project.json')
        self.assertEqual(current, self.home/'.cvmstudio/settings.json')
        self.assertEqual(read_settings(current)['board'], 'vm')
        self.assertEqual(read_settings(local_settings(self.home/'weather.json'))['board'], 'sim-pico2')
        self.assertFalse(old.exists())

    def test_both_exist(self):
        for folder in ('.cvmbench', '.cvmstudio'):
            (self.home/folder).mkdir()
            (self.home/folder/'settings.json').write_text(folder)
        self.assertEqual(local_settings(self.home/'project.json').read_text(), '.cvmstudio')
        self.assertEqual((self.home/'.cvmbench/settings.json').read_text(), '.cvmbench')

    def test_legacy_link(self):
        target = self.home/'other'
        target.mkdir()
        link = self.home/'.cvmbench'
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.assertFalse(local_settings(self.home/'project.json').parent.exists())
        self.assertTrue(link.is_symlink())

    def test_denied_move(self):
        (self.home/'.cvmbench').mkdir()
        with patch.object(Path, 'rename', side_effect=PermissionError()):
            with self.assertRaisesRegex(OSError, 'Check directory permissions'):
                local_settings(self.home/'project.json')
        self.assertTrue((self.home/'.cvmbench').is_dir())
        self.assertFalse((self.home/'.cvmstudio').exists())


if __name__ == '__main__':
    unittest.main()

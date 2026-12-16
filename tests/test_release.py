import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import release


class ReleaseTests(unittest.TestCase):
    def test_release_uses_unpublished_app_changes_not_the_last_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def git(*args):
                return subprocess.check_output(
                    ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.test',
                     '-c', 'commit.gpgsign=false', *args], cwd=root, text=True)

            def commit(path):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(file.read_text() + 'updated\n' if file.exists() else 'new\n')
                git('add', path)
                git('commit', '-qm', f'test: change {path}')

            git('init', '-q')
            with patch.object(release, '_git', git):
                self.assertTrue(release.release_needed(None))
                commit('tools/app.py')
                git('tag', '-f', 'v0.5.7')
                commit('.github/workflows/codeql.yml')
                commit('.github/workflows/ci.yml')
                self.assertFalse(release.release_needed(release.latest_tag()))
                commit('tools/app.py')
                commit('README.md')
                self.assertTrue(release.release_needed(release.latest_tag()))
                git('tag', '-f', 'v0.5.8')
                commit('.github/requirements-build.txt')
                self.assertTrue(release.release_needed(release.latest_tag()))

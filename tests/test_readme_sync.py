# Синхронизация docs/COMMANDS.md с help_data.py: файл генерируется
# скриптом scripts/gen_readme_commands.py, тест ловит забытую перегенерацию.

import os
import unittest

from scripts.gen_readme_commands import OUT_PATH, render

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestReadmeCommandsSync(unittest.TestCase):
    def test_generated_file_exists_and_matches(self):
        self.assertTrue(os.path.isfile(OUT_PATH),
                        'docs/COMMANDS.md отсутствует — запусти scripts/gen_readme_commands.py')
        with open(OUT_PATH, encoding='utf-8') as f:
            current = f.read()
        self.assertEqual(
            current, render(),
            'docs/COMMANDS.md устарел — запусти scripts/gen_readme_commands.py')

    def test_readme_links_generated_docs(self):
        with open(os.path.join(ROOT, 'README.md'), encoding='utf-8') as f:
            readme = f.read()
        self.assertIn('docs/COMMANDS.md', readme)


if __name__ == '__main__':
    unittest.main()

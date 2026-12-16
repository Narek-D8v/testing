# -*- coding: utf-8 -*-
"""Генерация docs/COMMANDS.md из help_data.py.

Справка бота (help_data.CMD_DESCS / COMMANDS_LIST) — единственный источник
истины. Скрипт читает литеральные словари через ast (без импорта проекта),
поэтому не требует .env и Telethon.

Запуск:
    python scripts/gen_readme_commands.py          # перезаписать файл
    python scripts/gen_readme_commands.py --check  # проверить синхронизацию
"""

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELP_PATH = os.path.join(ROOT, 'help_data.py')
OUT_PATH = os.path.join(ROOT, 'docs', 'COMMANDS.md')

HEADER = (
    '# Команды бота\n\n'
    'Этот файл сгенерирован из `help_data.py` скриптом '
    '`scripts/gen_readme_commands.py`. Не правьте его вручную — меняйте '
    '`help_data.py` и перегенерируйте.\n'
)


def _load_literals():
    with open(HELP_PATH, encoding='utf-8') as f:
        tree = ast.parse(f.read())
    wanted = {'CMD_DESCS', 'COMMANDS_LIST', 'HELP_TITLES'}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id in wanted:
                    out[tgt.id] = ast.literal_eval(node.value)
    missing = wanted - set(out)
    if missing:
        raise SystemExit(f'help_data.py: не найдены {sorted(missing)}')
    return out


def _esc(text):
    return str(text or '').replace('|', '\\|').replace('\n', ' ').strip()


def render():
    lits = _load_literals()
    descs = lits['CMD_DESCS']
    categories = lits['COMMANDS_LIST']
    titles = lits['HELP_TITLES']
    lines = [HEADER]
    for cat, cmds in categories.items():
        lines.append(f"\n## {titles.get(cat, cat)}\n")
        lines.append('| Команда | Описание | Синтаксис | Пример |')
        lines.append('|---------|----------|-----------|--------|')
        for cmd in cmds:
            key = cmd.lstrip('!')
            info = descs.get(key, {})
            lines.append(
                f"| `{cmd}` | {_esc(info.get('desc'))} | "
                f"{_esc(info.get('syntax'))} | {_esc(info.get('example'))} |")
    return '\n'.join(lines) + '\n'


def main():
    content = render()
    if '--check' in sys.argv:
        try:
            with open(OUT_PATH, encoding='utf-8') as f:
                current = f.read()
        except OSError:
            current = ''
        if current != content:
            print('docs/COMMANDS.md устарел — запусти scripts/gen_readme_commands.py')
            return 1
        print('docs/COMMANDS.md синхронизирован')
        return 0
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, 'w', encoding='utf-8', newline='\n') as f:
        f.write(content)
    print(f'записано {OUT_PATH}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

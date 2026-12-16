# Тесты userbot: python -m unittest discover -s tests -v
#
# Заглушки обязательных секретов и отдельная БД нужны, чтобы тесты не
# зависели от .env и не создавали userbot.db в корне проекта.
import os
import tempfile

os.environ.setdefault('API_ID', '1')
os.environ.setdefault('API_HASH', 'test')
os.environ.setdefault('OWNER_ID', '1')
os.environ.setdefault(
    'DB_PATH',
    os.path.join(tempfile.mkdtemp(prefix='ubtest_db_'), 'userbot.db'),
)

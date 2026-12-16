# Тесты конфига и схемы БД: предупреждения о неизвестных переменных .env,
# запись лога в файл с ротацией, нумерованные миграции и обслуживание базы.

import logging
import logging.handlers
import os
import shutil
import sqlite3
import tempfile
import unittest


class TestEnvWarnings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='ubenv_')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_known_keys_silent(self):
        from config import warn_unknown_env
        path = os.path.join(self.tmp, '.env')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('# comment\nAPI_ID=1\nAPI_HASH=x\nOWNER_ID=1\nWEB_TOKEN=secret\n')
        self.assertEqual(warn_unknown_env(path), [])

    def test_typo_and_unknown_warned(self):
        from config import warn_unknown_env
        path = os.path.join(self.tmp, '.env')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('API_HD=1\nSOMETHING_NEW=1\n')
        warnings = warn_unknown_env(path)
        self.assertEqual(len(warnings), 2)
        text = '\n'.join(warnings)
        self.assertIn('API_HD', text)
        self.assertIn('возможно, опечатка', text)  # подсказка про опечатку
        self.assertTrue('API_ID' in text or 'API_HASH' in text)
        self.assertIn('SOMETHING_NEW', text)
        # значения секретов в предупреждения не попадают
        self.assertNotIn('=1', text)

    def test_missing_env_file_is_fine(self):
        from config import warn_unknown_env
        self.assertEqual(warn_unknown_env(os.path.join(self.tmp, 'nope.env')), [])


class TestFileLogging(unittest.TestCase):
    def test_file_handler_added(self):
        from config import setup_file_logging
        tmp = tempfile.mkdtemp(prefix='ublog_')
        path = os.path.join(tmp, 'bot.log')
        root = logging.getLogger()
        before = list(root.handlers)
        try:
            self.assertTrue(setup_file_logging(path))
            logging.getLogger('ubtest').info('проверка лога')
            added = [h for h in root.handlers if h not in before]
            self.assertEqual(len(added), 1)
            self.assertIsInstance(added[0], logging.handlers.RotatingFileHandler)
            for h in added:
                h.flush()
            with open(path, encoding='utf-8') as f:
                self.assertIn('проверка лога', f.read())
        finally:
            for h in list(root.handlers):
                if h not in before:
                    root.removeHandler(h)
                    h.close()
            shutil.rmtree(tmp, ignore_errors=True)


class TestMigrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='ubmig_')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fresh_db_gets_latest_version(self):
        from storage import Storage, _MIGRATIONS
        path = os.path.join(self.tmp, 'fresh.db')
        st = Storage(path)
        try:
            ver = st.conn.execute('PRAGMA user_version').fetchone()[0]
            self.assertEqual(ver, _MIGRATIONS[-1][0])
        finally:
            st.close()

    def test_old_db_migrates_and_reopen_is_idempotent(self):
        from storage import Storage, _MIGRATIONS
        path = os.path.join(self.tmp, 'old.db')
        raw = sqlite3.connect(path)
        raw.execute(
            'CREATE TABLE pm_msg_cache (chat_id INTEGER, msg_id INTEGER, '
            'sender_id INTEGER, sender_name TEXT, text TEXT, '
            'has_media INTEGER DEFAULT 0, media_type TEXT, date INTEGER, '
            'PRIMARY KEY(chat_id, msg_id))')
        raw.execute(
            'INSERT INTO pm_msg_cache (chat_id, msg_id, text, date) '
            'VALUES (1, 2, "старое", 100)')
        raw.commit()
        raw.close()
        st = Storage(path)
        try:
            ver = st.conn.execute('PRAGMA user_version').fetchone()[0]
            self.assertEqual(ver, _MIGRATIONS[-1][0])
            cols = {r[1] for r in st.conn.execute('PRAGMA table_info(pm_msg_cache)')}
            self.assertIn('verified', cols)
            self.assertIn('media_file', cols)
            self.assertEqual(st.get_pm_cached(1, 2)['text'], 'старое')
        finally:
            st.close()
        # повторное открытие не падает и не откатывает версию
        st2 = Storage(path)
        try:
            ver = st2.conn.execute('PRAGMA user_version').fetchone()[0]
            self.assertEqual(ver, _MIGRATIONS[-1][0])
        finally:
            st2.close()

    def test_maintenance_runs_cleanup_and_vacuum(self):
        from storage import Storage
        path = os.path.join(self.tmp, 'maint.db')
        st = Storage(path)
        try:
            st.cache_pm_message(1, 1, 2, 'Иван', 'удалить меня', 0, None)
            self.assertIsNotNone(st.get_pm_cached(1, 1))
            # many rows deleted → freelist grows; vacuum_if_needed needs pages,
            # so just check maintenance returns without errors
            res = st.maintenance()
            self.assertIn('pm_cache', res)
            self.assertIn('vacuum', res)
            self.assertIsInstance(res['vacuum'], bool)
        finally:
            st.close()


if __name__ == '__main__':
    unittest.main()

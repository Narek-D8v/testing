# Тесты main.py: доступ к /stats, кэш личных сообщений и подтверждение
# !resetdata. Импорт main поднимает плагины и Flask-приложение, но клиент
# Telegram ленивый и файл сессии не создаёт.

import asyncio
import os
import re
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault('API_ID', '1')
os.environ.setdefault('API_HASH', 'test')
os.environ.setdefault('OWNER_ID', '1')

import config

if config.DB_PATH == os.path.join(config.BASE_DIR, 'userbot.db'):
    config.DB_PATH = os.path.join(
        tempfile.mkdtemp(prefix='ubtest_db_'), 'userbot.db')


class TestStatsAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main
        cls.main = main
        cls.client = main.app.test_client()

    def setUp(self):
        self._token = self.main.WEB_TOKEN

    def tearDown(self):
        self.main.WEB_TOKEN = self._token

    def test_token_only_in_header(self):
        self.main.WEB_TOKEN = 'secret'
        self.assertEqual(self.client.get('/stats').status_code, 401)
        # токен в URL больше не принимается
        self.assertEqual(self.client.get('/stats?token=secret').status_code, 401)
        self.assertEqual(
            self.client.get('/stats', headers={'X-Token': 'wrong'}).status_code, 401)
        res = self.client.get('/stats', headers={'X-Token': 'secret'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['status'], 'ok')

    def test_no_token_localhost_only(self):
        self.main.WEB_TOKEN = ''
        self.assertEqual(self.client.get('/stats').status_code, 200)
        res = self.client.get('/stats', headers={'X-Forwarded-For': '8.8.8.8'})
        self.assertEqual(res.status_code, 401)
        # подделка локального адреса в X-Forwarded-For не должна давать доступ
        res = self.client.get('/stats', headers={'X-Forwarded-For': '127.0.0.1'})
        self.assertEqual(res.status_code, 401)
        res = self.client.get('/stats', headers={'X-Real-IP': '127.0.0.1'})
        self.assertEqual(res.status_code, 401)


class TestPmCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main as main_mod  # поднимает core.db и pm_watch
        import pm_watch
        from core import db
        cls.main = main_mod
        cls.pm_watch = pm_watch
        cls.db = db

    def _event(self, chat_id, msg_id, text):
        msg = SimpleNamespace(
            text=text, message=text, media=None, photo=None, video_note=None,
            video=None, document=None, voice=None, audio=None, sticker=None,
            gif=None,
        )

        async def get_sender():
            return SimpleNamespace(first_name='Иван', last_name='')

        return SimpleNamespace(
            is_private=True, chat_id=chat_id, id=msg_id, sender_id=777,
            message=msg, get_sender=get_sender,
        )

    def test_incoming_cached(self):
        chat_id = 900001
        self.db.unmute_pm_chat(chat_id)
        asyncio.run(self.pm_watch.pm_cache_incoming(self._event(chat_id, 10, 'привет')))
        row = self.db.get_pm_cached(chat_id, 10)
        self.assertIsNotNone(row)
        self.assertEqual(row['text'], 'привет')

    def test_muted_chat_not_cached(self):
        chat_id = 900002
        self.db.mute_pm_chat(chat_id)
        try:
            asyncio.run(self.pm_watch.pm_cache_incoming(self._event(chat_id, 11, 'секрет')))
            self.assertIsNone(self.db.get_pm_cached(chat_id, 11))
        finally:
            self.db.unmute_pm_chat(chat_id)


class TestResetDataConfirm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main as main_mod  # поднимает плагины
        import plugins.system as system_mod
        from core import db, state, OWNER_ID
        cls.main = main_mod
        cls.system = system_mod
        cls.db = db
        cls.state = state
        cls.owner_id = OWNER_ID

    def _run(self, text):
        replies = []

        async def fake_respond(event, body, **kwargs):
            replies.append(body)
            return None

        old = self.system.respond
        self.system.respond = fake_respond
        try:
            ev = SimpleNamespace(
                sender_id=self.owner_id, chat_id=1,
                pattern_match=re.match(r'!resetdata(?:\s+(confirm|подтвердить))?$', text),
            )
            asyncio.run(self.system.resetdata_cmd(ev))
        finally:
            self.system.respond = old
        return replies

    def test_without_confirm_keeps_data(self):
        self.db.set_saved('_reset_guard', 'keep')
        replies = self._run('!resetdata')
        self.assertTrue(replies)
        self.assertIn('confirm', replies[0])
        self.assertEqual(self.db.get_saved('_reset_guard'), 'keep')

    def test_with_confirm_clears_data(self):
        self.db.set_saved('_reset_guard', 'keep')
        self._run('!resetdata confirm')
        self.assertIsNone(self.db.get_saved('_reset_guard'))


if __name__ == '__main__':
    unittest.main()

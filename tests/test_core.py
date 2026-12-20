# Тесты core.respond: правка у владельца, реплай у остальных,
# безопасная заглушка, когда все способы отправки упали.

import asyncio
import os
import tempfile
import unittest

os.environ.setdefault('API_ID', '1')
os.environ.setdefault('API_HASH', 'test')
os.environ.setdefault('OWNER_ID', '1')

import config

if config.DB_PATH == os.path.join(config.BASE_DIR, 'userbot.db'):
    config.DB_PATH = os.path.join(
        tempfile.mkdtemp(prefix='ubtest_db_'), 'userbot.db')


class _FakeEvent:
    def __init__(self, sender_id, fail_edit=False, fail_reply=False):
        self.sender_id = sender_id
        self.chat_id = 100
        self.fail_edit = fail_edit
        self.fail_reply = fail_reply
        self.calls = []

    async def edit(self, text, **kwargs):
        self.calls.append(('edit', text, kwargs))
        if self.fail_edit:
            raise RuntimeError('edit failed')
        return 'edited'

    async def reply(self, text, **kwargs):
        self.calls.append(('reply', text, kwargs))
        if self.fail_reply:
            raise RuntimeError('reply failed')
        return 'replied'


class TestRespond(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core import respond, _NOOP_MESSAGE, OWNER_ID
        cls.respond = staticmethod(respond)
        cls.noop = _NOOP_MESSAGE
        cls.owner_id = OWNER_ID

    def test_owner_edits_message(self):
        ev = _FakeEvent(self.owner_id)
        res = asyncio.run(self.respond(ev, 'hi'))
        self.assertEqual(res, 'edited')
        self.assertEqual(ev.calls[0][0], 'edit')
        self.assertEqual(ev.calls[0][2].get('parse_mode'), 'md')

    def test_non_owner_gets_reply(self):
        ev = _FakeEvent(self.owner_id + 1)
        res = asyncio.run(self.respond(ev, 'hi', parse_mode=None))
        self.assertEqual(res, 'replied')
        self.assertEqual(ev.calls[0][0], 'reply')
        self.assertIsNone(ev.calls[0][2].get('parse_mode'))

    def test_owner_falls_back_to_reply(self):
        ev = _FakeEvent(self.owner_id, fail_edit=True)
        res = asyncio.run(self.respond(ev, 'hi'))
        self.assertEqual(res, 'replied')
        self.assertEqual([c[0] for c in ev.calls], ['edit', 'reply'])

    def test_all_failed_returns_noop(self):
        import client as client_mod

        class _DeadClient:
            async def send_message(self, *args, **kwargs):
                raise RuntimeError('send failed')

        old = client_mod.client._client
        client_mod.client._client = _DeadClient()
        try:
            ev = _FakeEvent(self.owner_id + 1, fail_reply=True)
            res = asyncio.run(self.respond(ev, 'hi'))
        finally:
            client_mod.client._client = old
        self.assertIs(res, self.noop)
        # заглушка не падает на edit/delete
        asyncio.run(res.edit('x'))
        asyncio.run(res.delete())


if __name__ == '__main__':
    unittest.main()

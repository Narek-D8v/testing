import asyncio
import time
from collections import defaultdict

from config import OWNER_ID, MAX_FILE_SIZE_MB, DB_PATH, logger
from downloaders import set_max_file_size
from storage import Storage
from utils import fmt_time

set_max_file_size(MAX_FILE_SIZE_MB)

db = Storage(DB_PATH)
_log = logger


class BotState:
    def __init__(self):
        self._load()

    def _load(self):
        stored = db.get_states()

        def val(key, default):
            v = stored.get(key)
            return default if v is None else v

        self.auto_reply_enabled = val('auto_reply_enabled', 'False') == 'True'
        self.auto_reply_text = val('auto_reply_text',
            '💫 Я автоответчик, хозяин скоро ответит! Спасибо за терпение 😘')
        self.ghost_mode = val('ghost_mode', 'False') == 'True'
        raw_afk = val('afk_start_time', '')
        self.afk_start_time = float(raw_afk) if raw_afk else None
        self.afk_reason = val('afk_reason', '')
        self.bot_start_time = float(val('bot_start_time', str(time.time())))

        self.cover_enabled = val('cover_enabled', 'False') == 'True'
        self.silent_enabled = val('silent_enabled', 'False') == 'True'
        self.shadow_enabled = val('shadow_enabled', 'False') == 'True'
        self.shadow_delay = int(val('shadow_delay', '5'))
        self.lock_enabled = val('lock_enabled', 'False') == 'True'
        self.mute_enabled = val('mute_enabled', 'False') == 'True'
        self.typing_enabled = val('typing_enabled', 'False') == 'True'
        self.autodel_enabled = val('autodel_enabled', 'False') == 'True'
        self.autodel_delay = int(val('autodel_delay', '10'))
        self.reply_delay = int(val('reply_delay', '0'))
        # Дефолт — False: отмечать прочитанными только чаты из белого списка
        # после явного включения (!readreceipt on). Дефолт совпадает с reset_stealth().
        self.readreceipt_enabled = val('readreceipt_enabled', 'False') == 'True'
        raw_sudo = val('sudo_users', '')
        self.sudo_users = set(int(x) for x in raw_sudo.split(',') if x.strip())

    def _save(self):
        db.set_states({
            'auto_reply_enabled': self.auto_reply_enabled,
            'auto_reply_text': self.auto_reply_text,
            'ghost_mode': self.ghost_mode,
            'afk_start_time': self.afk_start_time if self.afk_start_time else '',
            'afk_reason': self.afk_reason,
            'bot_start_time': self.bot_start_time,
            'cover_enabled': self.cover_enabled,
            'silent_enabled': self.silent_enabled,
            'shadow_enabled': self.shadow_enabled,
            'shadow_delay': self.shadow_delay,
            'lock_enabled': self.lock_enabled,
            'mute_enabled': self.mute_enabled,
            'typing_enabled': self.typing_enabled,
            'autodel_enabled': self.autodel_enabled,
            'autodel_delay': self.autodel_delay,
            'reply_delay': self.reply_delay,
            'readreceipt_enabled': self.readreceipt_enabled,
            'sudo_users': ','.join(str(x) for x in self.sudo_users),
        })

    def toggle_auto_reply(self, state=None):
        if state is None:
            self.auto_reply_enabled = not self.auto_reply_enabled
        else:
            self.auto_reply_enabled = state
        self._save()

    def set_auto_reply_text(self, text):
        self.auto_reply_text = text
        self._save()

    def toggle_ghost(self, state=None):
        if state is None:
            self.ghost_mode = not self.ghost_mode
        else:
            self.ghost_mode = state
        self._save()

    def set_afk(self, reason=''):
        self.afk_start_time = time.time()
        self.afk_reason = reason
        self._save()

    def clear_afk(self):
        duration = None
        if self.afk_start_time:
            duration = time.time() - self.afk_start_time
        self.afk_start_time = None
        self.afk_reason = ''
        self._save()
        return duration

    @property
    def uptime(self):
        return fmt_time(time.time() - self.bot_start_time)

    def set_cover(self, value):
        self.cover_enabled = value
        self._save()

    def set_silent(self, value):
        self.silent_enabled = value
        self._save()

    def set_shadow(self, value, delay=5):
        self.shadow_enabled = value
        self.shadow_delay = delay
        self._save()

    def set_lock(self, value):
        self.lock_enabled = value
        self._save()

    def set_mute(self, value):
        self.mute_enabled = value
        self._save()

    def set_typing(self, value):
        self.typing_enabled = value
        self._save()

    def set_autodel(self, value, delay=10):
        self.autodel_enabled = value
        self.autodel_delay = delay
        self._save()

    def set_reply_delay(self, seconds):
        self.reply_delay = max(0, seconds)
        self._save()

    def set_readreceipt(self, value):
        self.readreceipt_enabled = value
        self._save()

    def add_sudo(self, uid):
        self.sudo_users.add(uid)
        self._save()

    def remove_sudo(self, uid):
        self.sudo_users.discard(uid)
        self._save()

    def clear_sudo(self):
        self.sudo_users.clear()
        self._save()

    def reset_stealth(self):
        self.cover_enabled = False
        self.silent_enabled = False
        self.shadow_enabled = False
        self.shadow_delay = 5
        self.lock_enabled = False
        self.mute_enabled = False
        self.typing_enabled = False
        self.autodel_enabled = False
        self.autodel_delay = 10
        self.reply_delay = 0
        self.readreceipt_enabled = False
        self._save()


state = BotState()
# Единый источник общего состояния для main.py (тут — единственные определения):
# кулдауны команд/ответов, лок загрузки и хэндлеры фоновых задач.
command_cooldown = defaultdict(float)
reply_cooldown = {}
_download_lock = asyncio.Lock()
_watch_task = None
_protect_task = None


def spawn_task(name, coro):
    """Фоновая задача с логированием исключения (а не молчаливой потерей).

    Использует текущий event loop, а вне корутины (на старте main) — loop
    клиента. Возвращает Task.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        from client import client as _client
        loop = _client.loop
    task = loop.create_task(coro)

    def _done(t):
        if t.cancelled():
            return
        ex = t.exception()
        if ex is not None:
            _log.error(f"[TASK] {name} завершилась с ошибкой: {ex}", exc_info=ex)

    task.add_done_callback(_done)
    return task


class _NoopMessage:
    """Заглушка вместо неотправленного сообщения: edit/delete ничего не делают."""

    async def edit(self, *args, **kwargs):
        return None

    async def delete(self, *args, **kwargs):
        return None


_NOOP_MESSAGE = _NoopMessage()


def owner_filter(event):
    if state.cover_enabled:
        text = event.raw_text or ''
        if not text.startswith('!cover') and not text.startswith('!status_reset'):
            return False
    return event.sender_id == OWNER_ID or event.sender_id in state.sudo_users


async def respond(event, text, **kwargs):
    """Ответ на команду: правка своего сообщения (владелец) или реплай.

    Возвращает Message или None. Вызывающий код часто делает `msg.edit(...)`,
    поэтому последним шагом идёт отправка нового сообщения: без неё None
    приводил к AttributeError в хендлере вместо ответа.
    """
    from telethon.errors import MessageNotModifiedError

    if 'parse_mode' not in kwargs:
        kwargs['parse_mode'] = 'md'

    if event.sender_id == OWNER_ID:
        try:
            return await event.edit(text, **kwargs)
        except MessageNotModifiedError:
            return None
        except Exception:
            try:
                return await event.reply(text, **kwargs)
            except Exception:
                pass
    try:
        return await event.reply(text, **kwargs)
    except Exception:
        try:
            return await event.reply(str(text))
        except Exception:
            pass
    # Последний шанс: отдельное сообщение в тот же чат (например, команду
    # уже удалили ghost-режимом и edit/reply цепляться не к чему)
    try:
        from client import client as _client
        chat_id = getattr(event, 'chat_id', None)
        if chat_id:
            return await _client.send_message(chat_id, str(text))
    except Exception:
        pass
    # Все способы не сработали. Возвращаем безопасную заглушку, чтобы
    # вызывающий код (`msg = await respond(...)`; `msg.edit(...)`) не падал
    # с AttributeError.
    return _NOOP_MESSAGE


_translator = {}

def _get_translator(target='ru'):
    if target not in _translator:
        from deep_translator import GoogleTranslator
        _translator[target] = GoogleTranslator(source='auto', target=target)
    return _translator[target]

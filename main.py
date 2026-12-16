import asyncio
import atexit
import os
import sys
import time

from flask import Flask, request

from telethon import events
from telethon import utils as tgutils
from telethon.errors import FloodWaitError
from client import client
from telethon.tl import types


from config import (
    PORT, MEDIA_DIR, MAX_COOLDOWN_ENTRIES, MAX_FILE_SIZE_MB, WEB_TOKEN, LOCK_PATH, logger,
    validate_config,
)
from notifier import notify
from utils import fmt_time
from downloaders import set_max_file_size
from rp_commands import RP_COMMANDS, format_rp_action, get_rp_reply
import core
from core import db, state, reply_cooldown

from helpers import _pm_suppress_delete, safe_flood, shadow_delete_msg

set_max_file_size(MAX_FILE_SIZE_MB)


_log = logger


def _force_utf8_console():
    """Windows-консоль по умолчанию cp1251 — `print` с эмодзи падал
    UnicodeEncodeError ещё на строке «Запуск UserBot...». Переводим потоки
    в utf-8, а неисправимые символы заменяем вместо падения."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


_force_utf8_console()


_pm_delete_queue = asyncio.Queue()


_pm_delete_worker_started = False


_pm_delete_seen = {}


def _pm_delete_is_new(chat_id, msg_id, ttl=20):
    """Дедуп уведомлений об удалении. Ключ — (chat_id, msg_id): msg_id
    уникален только внутри чата, поэтому без chat_id разные чаты глушили друг друга."""
    now = time.monotonic()
    for k in [k for k, v in _pm_delete_seen.items() if now - v > ttl]:
        _pm_delete_seen.pop(k, None)
    try:
        key = (int(chat_id), int(msg_id))
    except (TypeError, ValueError):
        return False
    if key in _pm_delete_seen:
        return False
    _pm_delete_seen[key] = now
    return True


async def _enqueue_pm_delete(chat_id, msg_id, old=None, username=None, event_sender_id=0, source="?"):
    """Единая точка постановки удаления в очередь (raw / edit / сверка)."""
    if not chat_id:
        return
    try:
        mid = int(msg_id)
    except Exception:
        return
    if mid in _pm_suppress_delete or (int(chat_id) if str(chat_id).lstrip('-').isdigit() else None, mid) in _pm_suppress_delete:
        _pm_suppress_delete.discard(mid)
        try:
            _pm_suppress_delete.discard((int(chat_id), mid))
        except (TypeError, ValueError):
            pass
        logger.debug(f"[PM-DEL] msg={mid} удалён самим ботом — пропуск")
        return
    if old is None:
        try:
            old = db.get_pm_cached(chat_id, mid)
        except Exception:
            old = None
    if not _pm_delete_is_new(chat_id, mid):
        logger.debug(f"[PM-DEL] msg={mid} уже обработан, дедуп")
        return
    await ensure_pm_delete_worker()
    logger.debug(f"[PM-DEL] {source}: chat={chat_id} msg={mid} has_old={bool(old)}")
    await _pm_delete_queue.put({
        'chat_id': chat_id,
        'msg_id': mid,
        'old': old,
        'username': username,
        'event_sender_id': event_sender_id,
    })


_me_id_cache = None


async def _get_me_id():
    global _me_id_cache
    if _me_id_cache is None:
        _me_id_cache = (await client.get_me()).id
    return _me_id_cache


async def _is_own_message(sender_id):
    """Сообщение отправлено именно этим аккаунтом (владельца).
    Единая проверка для всех каналов удаления/правок — бот не должен
    реагировать на собственные удаления/правки."""
    if not sender_id:
        return False
    try:
        me = await _get_me_id()
    except Exception:
        me = None
    return bool(me) and sender_id == me


# Лимит проактивного кэша медиа: меньше лимита Bot API (50 МБ),
# чтобы файл гарантированно дошёл через внешнего бота
MEDIA_CACHE_MAX_MB = 45
_media_restore_recent = {}   # (chat_id, replied_msg_id) → ts (дедуп 5 мин)


async def _try_cache_media(chat_id, msg):
    """Скачивает медиа из ЛС-сообщения сразу при получении (фото, видео,
    кружок, стикер, GIF, голосовое, аудио, документ): файл пригодится, если
    сообщение потом удалят или на него ответят — к моменту удаления на
    сервере его уже нет, скачать будет нечего.
    Сгорающее (view-once/ttl) медиа сохраняем СРАЗУ при получении: после
    просмотра или истечения ttl скачать его уже невозможно."""
    try:
        media = getattr(msg, 'media', None)
        if not media:
            return
        # Кэшируем ЛЮБОЕ скачиваемое медиа, а не только фото/видео/кружки:
        # стикер, GIF, голосовое, аудио, документ и исчезающее медиа к моменту
        # удаления уже не скачать — без копии оставался только тип файла.
        f = getattr(msg, 'file', None)
        if f is None:
            return
        size = getattr(f, 'size', 0) or 0
        name = getattr(f, 'name', None) or ''
        if size and size > MEDIA_CACHE_MAX_MB * 1024 * 1024:
            # файл не влезет в Bot API — но имя и размер всё равно покажем
            db.set_pm_file_meta(chat_id, msg.id, name, size)
            return
        os.makedirs(MEDIA_DIR, exist_ok=True)
        path = await msg.download_media(file=os.path.join(MEDIA_DIR, f'pm_{chat_id}_{msg.id}_'))
        if path:
            db.set_pm_media_file(chat_id, msg.id, path)
            try:
                real_size = os.path.getsize(path)
            except OSError:
                real_size = size
            db.set_pm_file_meta(chat_id, msg.id, name, real_size)
            for p in (db.prune_pm_media() or []):
                _delete_media_file(p)
    except Exception as ex:
        logger.debug(f"[PM-CACHE-MEDIA] chat={chat_id} msg={getattr(msg, 'id', None)}: {ex}")


def _delete_media_file(path):
    """Удаляет сохранённый медиафайл (после re-send или прореживания)."""
    if not path:
        return
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError as ex:
        logger.debug(f"[PM-CACHE-MEDIA] не удалось удалить {path}: {ex}")


def _read_lock_pid(path):
    try:
        with open(path, encoding='utf-8') as f:
            return int((f.read() or '0').strip() or 0)
    except (OSError, ValueError):
        return 0


def release_instance_lock(path=LOCK_PATH):
    """Убирает bot.lock, только если он принадлежит этому процессу."""
    try:
        if _read_lock_pid(path) == os.getpid() and os.path.exists(path):
            os.remove(path)
    except OSError as ex:
        logger.debug(f"[LOCK] не удалось удалить {path}: {ex}")


def _pid_alive(pid):
    """Проверка, жив ли процесс с таким PID (Windows и POSIX)."""
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def acquire_instance_lock(path=LOCK_PATH, stale_after=6 * 3600):
    """Пишет PID в bot.lock и не даёт запустить второй экземпляр.

    Второй экземпляр с той же сессией приводит к AuthKeyDuplicatedError
    и отзыву сессионного ключа, поэтому живой чужой lock — стоп-сигнал.
    Возвращает True, если можно продолжать запуск.
    """
    if os.path.exists(path):
        pid = _read_lock_pid(path)
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            age = stale_after + 1
        if pid and pid != os.getpid() and age <= stale_after and _pid_alive(pid):
            print(f"❌ bot.lock принадлежит работающему процессу {pid} (обновлён {int(age)}с назад).")
            print("   Другой экземпляр бота уже использует ту же сессию.")
            print("   Останови его (или удали bot.lock, если уверен, что процесс мёртв) и запусти снова.")
            return False
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    except OSError as ex:
        logger.warning(f"[LOCK] не удалось записать {path}: {ex}")
        return True
    atexit.register(release_instance_lock, path)
    return True


async def _restore_media_to_notify(old, chat_id, msg_id, text_note):
    """Скачивает медиа из сообщения (по реплаю или до удаления) и
    переотправляет через внешнего бота с подписью. Возвращает True при успехе."""
    try:
        path = (old or {}).get('media_file') or ''
        fresh = not path or not os.path.isfile(path)
        if fresh:
            msg = await client.get_messages(chat_id, ids=msg_id)
            if not msg or not getattr(msg, 'media', None):
                return False
            os.makedirs(MEDIA_DIR, exist_ok=True)
            path = await msg.download_media(file=os.path.join(MEDIA_DIR, f'mr_{msg_id}_'))
            if not path:
                return False
            # имя/размер для подписи: у сообщения ещё есть метаданные,
            # после удаления/просмотра их уже не получить
            fmeta = getattr(msg, 'file', None)
            try:
                real_size = os.path.getsize(path)
            except OSError:
                real_size = getattr(fmeta, 'size', 0) or 0
            old = dict(old or {})
            old['file_name'] = getattr(fmeta, 'name', None) or ''
            old['file_size'] = real_size
            try:
                db.set_pm_media_file(chat_id, msg_id, path)
                db.set_pm_file_meta(chat_id, msg_id, old['file_name'], real_size)
            except Exception:
                pass
        if path and os.path.isfile(path):
            old = dict(old or {})
            if not old.get('file_size'):
                try:
                    old['file_size'] = os.path.getsize(path)
                except OSError:
                    pass
        return await notify.pm_media(chat_id, old, path, text_note)
    except Exception as ex:
        logger.warning(f"[PM-MEDIA] не удалось получить медиа msg={msg_id}: {ex}")
        return False


@client.on(events.Raw)
async def pm_delete_raw_update(e):
    try:
        # events.Raw передаёт сам объект Update (а не обёртку с .update)
        u = getattr(e, 'update', e)
        if not isinstance(u, types.UpdateDeleteMessages):
            return
        msg_ids = list(u.messages or [])
        if not msg_ids:
            return
        # ВАЖНО: у UpdateDeleteMessages НЕТ поля peer — Telegram не сообщает,
        # в каком чате удалили сообщение. Поэтому chat_id берём из своего кэша.
        logger.debug(f"[PM-DEL-RAW] UpdateDeleteMessages count={len(msg_ids)} ids={msg_ids}")
        user_cache = {}  # sender_id → username: один GetUsers на отправителя в пакете
        for msg_id in msg_ids:
            try:
                matches = db.get_pm_cached_matches_by_msg(msg_id)
                if not matches:
                    logger.debug(f"[PM-DEL-RAW] msg={msg_id} нет в кэше ЛС — пропуск (не ЛС или старое)")
                    continue
                if len(matches) > 1:
                    # msg_id совпадает в нескольких чатах (ID уникальны только
                    # внутри чата), а в UpdateDeleteMessages нет peer. Не гадаем,
                    # чтобы не отправить уведомление в чужой чат.
                    logger.warning(
                        f"[PM-DEL-RAW] msg={msg_id} найден в {len(matches)} чатах — неоднозначно, пропуск"
                    )
                    continue
                old = matches[0]
                if not db.pm_chat_monitored(old.get('chat_id')):
                    # чат выключен из !pmwatch: удаление не оповещаем
                    try:
                        db.delete_pm_cached(old.get('chat_id'), msg_id)
                    except Exception:
                        pass
                    continue
                # своё сообщение (исходящее) — уведомление об удалении не отправляем,
                # но если это было фото/видео — сохраняем копию через внешнего бота
                if old.get('sender_id') and await _is_own_message(old['sender_id']):
                    # своё сообщение: копию НЕ шлём — пересылка медиа только
                    # когда удалил собеседник (см. требование ниже по флоу)
                    logger.debug(f"[PM-DEL-RAW] msg={msg_id} своё сообщение — пропуск")
                    _delete_media_file(old.get('media_file'))
                    try:
                        db.delete_pm_cached(old.get('chat_id'), msg_id)
                    except Exception:
                        pass
                    continue
                sid = old.get('sender_id')
                username = None
                if sid:
                    if sid not in user_cache:
                        try:
                            s = await client.get_entity(sid)
                            user_cache[sid] = getattr(s, 'username', None) or ''
                        except Exception:
                            user_cache[sid] = ''
                    username = user_cache[sid] or None
                await _enqueue_pm_delete(old.get('chat_id'), msg_id, old=old, username=username, source="raw")
                await asyncio.sleep(0.01)
            except Exception as item_ex:
                # ошибка одного сообщения не должна обрывать остальные в пакете
                logger.warning(f"[PM-DEL-RAW] msg={msg_id} err: {item_ex}", exc_info=True)
                continue
    except Exception as ex:
        logger.warning(f"[PM-DEL-RAW] err: {ex}", exc_info=True)


async def _pm_delete_worker():
    while True:
        try:
            item = await _pm_delete_queue.get()
            chat_id = item.get('chat_id')
            msg_id = item['msg_id']
            if not chat_id:
                logger.warning(f"[PM-DEL-WORKER] chat_id пустой для msg={msg_id} — пропуск")
                continue
            logger.debug(f"[PM-DEL-WORKER] Получено из очереди: chat={chat_id} msg_id={msg_id} size~{_pm_delete_queue.qsize()}")

            old = item.get('old')
            if old is None:
                old = db.get_pm_cached(chat_id, msg_id)
                logger.debug(f"[PM-DEL-WORKER] Кэша не было в очереди, взяли из БД: {bool(old)}")
            else:
                logger.debug("[PM-DEL-WORKER] Используем снапшот кэша из очереди")

            username = item.get('username')
            event_sid = item.get('event_sender_id', 0)

            if old and not db.pm_chat_monitored(chat_id):
                # чат успели выключить из !pmwatch, пока элемент ждал в очереди
                logger.debug(f"[PM-DEL-WORKER] chat={chat_id} вне мониторинга — пропуск")
                _delete_media_file(old.get('media_file'))
                try:
                    db.delete_pm_cached(chat_id, msg_id)
                except Exception:
                    pass
                continue

            if old:
                sender_id = old.get('sender_id') or event_sid or 0
                sender_name = old.get('sender_name') or 'пользователь'
                text = old.get('text') or ''
                has_media = bool(old.get('has_media'))
                media_type = old.get('media_type')
            else:
                sender_id = event_sid or 0
                sender_name = 'пользователь'
                text = ''
                has_media = False
                media_type = None

            logger.debug(f"[PM-DEL-WORKER] Отправляю уведомление: from={sender_id} name={sender_name} txt_len={len(text)} cache={bool(old)}")
            # финальный гейт: оповещения на свои сообщения не уходят
            if sender_id and await _is_own_message(sender_id):
                logger.debug(f"[PM-DEL-WORKER] msg={msg_id} своё сообщение — пропуск")
                _delete_media_file((old or {}).get('media_file'))
                try:
                    db.delete_pm_cached(chat_id, msg_id)
                except Exception:
                    pass
                continue
            media_file = (old or {}).get('media_file')
            file_name = (old or {}).get('file_name') or ''
            file_size = (old or {}).get('file_size') or 0
            if media_file and not file_size:
                # старые записи кэша/реплай-путь: размер берём с диска
                try:
                    file_size = os.path.getsize(media_file)
                except OSError:
                    file_size = 0
            if media_file and not file_name and (media_type or '') not in ('photo', 'video', 'video_note', 'sticker'):
                # имя осмысленно для документов/аудио; у фото и стикеров
                # локальное имя вида pm_<chat>_<id>.jpg только мешает
                file_name = os.path.basename(media_file)
            res = await notify.pm_deleted(chat_id, sender_id, sender_name, text, has_media, media_type,
                                          username=username, cached=bool(old),
                                          media_file=media_file, file_name=file_name,
                                          file_size=file_size, msg_id=msg_id)
            logger.debug(f"[PM-DEL-WORKER] Результат отправки: {res}")

            try:
                db.delete_pm_cached(chat_id, msg_id)
            except Exception as e:
                logger.debug(f"[PM-DEL-WORKER] delete cache err: {e}")

            await asyncio.sleep(0.1)
        except Exception as ex:
            logger.error(f"Ошибка в воркере pm_delete_worker: {ex}")
        finally:
            try:
                _pm_delete_queue.task_done()
            except Exception:
                pass


async def ensure_pm_delete_worker():
    global _pm_delete_worker_started
    if not _pm_delete_worker_started:
        _pm_delete_worker_started = True
        asyncio.create_task(_pm_delete_worker())
        logger.info("[TASK] pm_delete_worker запущен (from handler)")
    else:
        logger.debug("[TASK] pm_delete_worker уже запущен")


async def pm_presence_watcher(interval=45, max_age=259200, chats_per_cycle=20, ids_per_chat=100):
    await asyncio.sleep(20)  # даём клиенту подняться
    while True:
        try:
            chats = db.get_pm_chats_for_check(max_age=max_age, limit=chats_per_cycle)
            for cid in chats:
                if not cid:
                    continue
                if not db.pm_chat_monitored(cid):
                    continue  # чат выключен из мониторинга (!pmwatch mute)
                try:
                    rows = db.get_pm_rows_for_check(cid, max_age=max_age, limit=ids_per_chat)
                    if not rows:
                        continue
                    ids = [int(r['msg_id']) for r in rows]
                    try:
                        msgs = await client.get_messages(cid, ids=ids)
                    except FloodWaitError as fe:
                        logger.warning(f"[PM-CHECK] FloodWait {fe.seconds}s — пауза")
                        await asyncio.sleep(fe.seconds + 5)
                        break
                    except Exception as ex:
                        logger.debug(f"[PM-CHECK] get_messages chat={cid}: {ex}")
                        continue

                    alive = []
                    for row, m in zip(rows, msgs):
                        exists = m is not None and not isinstance(m, types.MessageEmpty)
                        if exists:
                            alive.append(row['msg_id'])
                            continue
                        # сообщение отсутствует в чате
                        if row.get('verified'):
                            # своё сообщение — молча убираем строку, не оповещаем
                            if await _is_own_message(row.get('sender_id')):
                                logger.info(
                                    f"[PM-CHECK] своё сообщение исчезло: chat={cid} msg={row['msg_id']} — пропуск"
                                )
                                _delete_media_file(row.get('media_file'))
                                try:
                                    db.delete_pm_cached(cid, row['msg_id'])
                                except Exception:
                                    pass
                                continue
                            logger.info(
                                f"[PM-CHECK] ПРОПАЛО: chat={cid} msg={row['msg_id']} "
                                f"from={row.get('sender_name')} txt={(row.get('text') or '')[:30]!r}"
                            )
                            username = None
                            if row.get('sender_id'):
                                try:
                                    s = await client.get_entity(row['sender_id'])
                                    username = getattr(s, 'username', None)
                                except Exception:
                                    pass
                            await _enqueue_pm_delete(
                                cid, row['msg_id'], old=row, username=username, source="check"
                            )
                        else:
                            # первая сверка (базовая линия) — тихо чистим
                            try:
                                db.delete_pm_cached(cid, row['msg_id'])
                            except Exception:
                                pass

                    db.mark_pm_alive(cid, alive)
                    await asyncio.sleep(1.2)
                except Exception as ex:
                    logger.debug(f"[PM-CHECK] chat={cid} err: {ex}")
                    continue
        except Exception as ex:
            logger.warning(f"[PM-CHECK] loop err: {ex}")
        await asyncio.sleep(interval)


app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 UserBot работает 24/7!"


@app.route('/stats')
def stats_route():
    """Дашборд статистики: команды, активные треки, напоминания, размер media/."""
    import hmac
    if WEB_TOKEN:
        given = request.args.get('token') or request.headers.get('X-Token', '')
        if not hmac.compare_digest(str(given), WEB_TOKEN):
            return {'error': 'unauthorized'}, 401
    else:
        # Токен не задан — только локальные запросы. За reverse-proxy
        # remote_addr тоже 127.0.0.1, поэтому проверяем X-Forwarded-For.
        remote = request.remote_addr or ''
        if remote not in ('127.0.0.1', '::1'):
            return {'error': 'unauthorized: задай WEB_TOKEN в .env'}, 401
        xff = (request.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
        if xff and xff not in ('127.0.0.1', '::1'):
            return {'error': 'unauthorized: задай WEB_TOKEN в .env'}, 401
    s = db.all_stats()
    media_bytes = 0
    try:
        for root, _dirs, files in os.walk(MEDIA_DIR):
            for fn in files:
                try:
                    media_bytes += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return {
        'status': 'ok',
        'uptime': state.uptime,
        'commands_total': s.get('cmds', 0),
        'stats': s,
        'onwatch_tracks': len(db.get_online_watches()),
        'pending_reminders': len(db.get_pending_reminders()),
        'protected_chats': len(db.get_protected_chat_ids()),
        'media_files_mb': round(media_bytes / 1024 / 1024, 1),
        'max_file_mb': MAX_FILE_SIZE_MB,
    }


def run_web():
    app.run(host=os.environ.get('HOST', '0.0.0.0'), port=PORT)


@client.on(events.NewMessage(func=lambda e: e.is_private))
async def private_handler(event):
    # свои исходящие: AFK и автоответчик должны отвечать только на
    # входящие, иначе бот отвечает на сообщения владельца самому себе
    if event.out:
        return
    sender = await event.get_sender()
    if not sender:
        return

    _log.info(f"📩 [ЛС] От {sender.first_name} (id:{sender.id})")
    if event.reply_to_msg_id:
        _log.info(f"↩️ Ответ на сообщение ID:{event.reply_to_msg_id}")

    uid = sender.id
    now = time.time()

    if len(reply_cooldown) > MAX_COOLDOWN_ENTRIES:
        cutoff = now - 3600
        kept = {k: v for k, v in reply_cooldown.items() if v > cutoff}
        reply_cooldown.clear()
        reply_cooldown.update(kept)

    if state.mute_enabled:
        logger.info(f"🔇 Mute — игнорирую {uid}")
        return

    if state.lock_enabled:
        try:
            me = await client.get_me()
            if uid == me.id:
                pass
            else:
                is_contact = db.get_saved(f'_lock_cache_{uid}')
                if is_contact is None:
                    is_contact = '0'
                    try:
                        contact = await client.get_entity(uid)
                        if getattr(contact, 'contact', False):
                            is_contact = '1'
                    except Exception:
                        pass
                    if is_contact == '0':
                        try:
                            common = await client.get_common_chats(uid)
                            if common:
                                is_contact = '1'
                        except Exception:
                            pass
                    db.set_saved(f'_lock_cache_{uid}', is_contact)
                if is_contact == '0':
                    logger.info(f"🔒 Lock: {uid} не контакт и нет общих чатов — игнорирую")
                    return
        except Exception as ex:
            logger.warning(f"Lock check error for {uid}: {ex}")

    silent_mode = state.silent_enabled

    if state.readreceipt_enabled:
        try:
            await client.send_read_acknowledge(event.chat_id, event.message)
        except Exception:
            pass

    if event.reply_to_msg_id and not event.out:
        try:
            reply_msg = await event.get_reply_message()
            if reply_msg and reply_msg.sender_id:
                raw_text = event.raw_text.strip()
                lines = raw_text.split('\n', 1)
                cmd_part = lines[0].strip().lower()
                custom_reply = lines[1].strip() if len(lines) > 1 else None
                if cmd_part in RP_COMMANDS:
                    target_entity = await client.get_entity(reply_msg.sender_id)
                    target_name = target_entity.first_name or "пользователь"
                    user_name = sender.first_name or "Кто-то"
                    action_text = format_rp_action(cmd_part, user_name, target_name)
                    reply_text = custom_reply or get_rp_reply(cmd_part)
                    if state.typing_enabled:
                        async with client.action(event.chat_id, 'typing'):
                            await asyncio.sleep(0.8)
                    sent = await safe_flood(lambda: event.reply(f"{action_text}\n{reply_text}"))
                    logger.info(f"✅ RP (in): {user_name} -> {target_name} ({cmd_part})")
                    if state.ghost_mode or state.shadow_enabled:
                        asyncio.create_task(shadow_delete_msg(sent))
                    if state.autodel_enabled:
                        asyncio.create_task(shadow_delete_msg(sent, state.autodel_delay))
                    db.bump_stat('cmds')
                    return
        except Exception as e:
            logger.error(f"RP error (in): {e}")

    if state.afk_start_time and now - reply_cooldown.get(f'afk_{uid}', 0) > 60:
        if silent_mode:
            logger.info(f"🔇 Silent — AFK ответ скрыт для {uid}")
        else:
            dur = fmt_time(now - state.afk_start_time)
            reason_part = f"\n📝 _{state.afk_reason}_" if state.afk_reason else ""
            reply_cooldown[f'afk_{uid}'] = now
            if state.typing_enabled:
                async with client.action(event.chat_id, 'typing'):
                    await asyncio.sleep(0.8)
            sent = await safe_flood(lambda: event.reply(f"😴 Хозяин AFK уже **{dur}**{reason_part}"))
            if state.ghost_mode or state.shadow_enabled:
                asyncio.create_task(shadow_delete_msg(sent))
            if state.autodel_enabled:
                asyncio.create_task(shadow_delete_msg(sent, state.autodel_delay))
            # AFK-ответ уже ушёл — автоответчик не должен дублировать его тем же
            # собеседникам (раньше приходили два сообщения подряд)
            return
    if state.auto_reply_enabled and now - reply_cooldown.get(uid, 0) > 10:
        reply_text = db.get_reply_text(uid)
        if reply_text is None:
            reply_text = db.get_default_reply()
        if reply_text is None:
            reply_text = state.auto_reply_text if state.auto_reply_text else None
        if reply_text and not silent_mode:
            reply_cooldown[uid] = now
            if state.reply_delay:
                await asyncio.sleep(state.reply_delay)
            if state.typing_enabled:
                async with client.action(event.chat_id, 'typing'):
                    await asyncio.sleep(0.8)
            sent = await safe_flood(lambda: event.reply(reply_text))
            if state.ghost_mode or state.shadow_enabled:
                asyncio.create_task(shadow_delete_msg(sent))
            if state.autodel_enabled:
                asyncio.create_task(shadow_delete_msg(sent, state.autodel_delay))
        elif silent_mode:
            logger.info(f"🔇 Silent — автоответ скрыт для {uid}")


@client.on(events.NewMessage(incoming=True))
async def pm_cache_incoming(e):
    if not e.is_private:
        return
    # !pmwatch mute: чат вне мониторинга не кэшируем вообще — ни уведомлений,
    # ни текстов в БД, ни файлов на диске
    if not db.pm_chat_monitored(e.chat_id):
        return
    try:
        msg = e.message
        text = msg.text or msg.message or ''
        has_media = bool(msg.media)
        media_type = None
        if getattr(msg, 'photo', None):
            media_type = 'photo'
        elif getattr(msg, 'video_note', None):
            media_type = 'video_note'
        elif getattr(msg, 'video', None):
            media_type = 'video'
        elif getattr(msg, 'document', None):
            media_type = 'document'
        elif getattr(msg, 'voice', None):
            media_type = 'voice'
        elif getattr(msg, 'audio', None):
            media_type = 'audio'
        elif getattr(msg, 'sticker', None):
            media_type = 'sticker'
        elif getattr(msg, 'gif', None):
            media_type = 'gif'
        sender = await e.get_sender()
        sender_name = f"{getattr(sender, 'first_name', '') or ''} {getattr(sender, 'last_name', '') or ''}".strip() or str(e.sender_id)
        db.cache_pm_message(e.chat_id, e.id, e.sender_id, sender_name, text, has_media, media_type)
        db.clean_pm_cache()
        if has_media:
            await _try_cache_media(e.chat_id, msg)
    except Exception as ex:
        logger.debug(f"pm_cache_incoming err: {ex}")


@client.on(events.NewMessage(outgoing=True))
async def pm_cache_outgoing(e):
    if not e.is_private:
        return
    if not db.pm_chat_monitored(e.chat_id):
        return
    try:
        msg = e.message
        text = msg.text or msg.message or ''
        has_media = bool(msg.media)
        media_type = None
        if getattr(msg, 'photo', None):
            media_type = 'photo'
        elif getattr(msg, 'video_note', None):
            media_type = 'video_note'
        elif getattr(msg, 'video', None):
            media_type = 'video'
        elif getattr(msg, 'document', None):
            media_type = 'document'
        elif getattr(msg, 'voice', None):
            media_type = 'voice'
        elif getattr(msg, 'audio', None):
            media_type = 'audio'
        elif getattr(msg, 'sticker', None):
            media_type = 'sticker'
        elif getattr(msg, 'gif', None):
            media_type = 'gif'
        me = await client.get_me()
        sender_name = f"{getattr(me, 'first_name', '') or ''} {getattr(me, 'last_name', '') or ''}".strip() or 'Ты'
        db.cache_pm_message(e.chat_id, e.id, me.id, sender_name, text, has_media, media_type)
        db.clean_pm_cache()
        # свои медиа не кэшируем: переотправка идёт только для удалений
        # собеседника, а свои сообщения он удалять не может
    except Exception as ex:
        logger.debug(f"pm_cache_outgoing err: {ex}")


@client.on(events.MessageEdited())
async def pm_edited_handler(e):
    try:
        if not e.is_private:
            return
        if not db.pm_chat_monitored(e.chat_id):
            return
        # Свои исходящие сообщения не оповещаем — фича следит за тем,
        # что делает собеседник (правки/удаления в ЛС), а не за своими.
        if getattr(e.message, 'out', False) or await _is_own_message(e.sender_id):
            logger.debug(f"[PM-EDIT] исходящее (своё) — пропуск msg={e.id}")
            return
        new_text = e.message.text or e.message.message or ''
        old = db.get_pm_cached(e.chat_id, e.id)
        logger.debug(f"[PM-EDIT] chat={e.chat_id} msg_id={e.id} new_empty={not new_text.strip()} has_old={bool(old)}")

        # 1) Текст не изменился — это реакции/закреп/перепин, а не правка.
        #    Раньше эта проверка стояла ПОСЛЕ проверки на пустой текст, из-за чего
        #    реакция на фото/стикере (без подписи) считалась удалением.
        if old is not None and (old['text'] or '') == (new_text or ''):
            logger.debug("[PM-EDIT] текст не менялся — пропуск (реакция/пин)")
            return

        # 2) Сообщения нет в кэше (пришло до старта бота) — сравнивать не с чем,
        #    отличить правку от реакции нельзя → молчим вместо ложного алерта.
        if old is None:
            logger.debug("[PM-EDIT] нет базы в кэше — пропуск")
            return

        # 3) Текст очистили — трактуем как удаление (дедуп с raw UpdateDeleteMessages).
        if not new_text.strip():
            username = None
            if old.get('sender_id'):
                try:
                    s = await client.get_entity(old['sender_id'])
                    username = getattr(s, 'username', None)
                except Exception:
                    pass
            await _enqueue_pm_delete(
                e.chat_id, e.id, old=old, username=username,
                event_sender_id=e.sender_id if e.sender_id else 0, source="edit-empty"
            )
            return

        sender = None
        try:
            sender = await e.get_sender()
        except Exception:
            sender = None

        username = getattr(sender, 'username', None) if sender else None
        if sender:
            sender_name = f"{getattr(sender, 'first_name', '') or ''} {getattr(sender, 'last_name', '') or ''}".strip()
        else:
            sender_name = old['sender_name'] or ''

        if not sender_name:
            sender_name = username or str(e.sender_id)

        # 4) Настоящая правка текста.
        await notify.pm_edited(e.chat_id, e.sender_id, sender_name, old['text'] or '', new_text,
                               username=username, msg_id=e.id)

        db.cache_pm_message(e.chat_id, e.id, e.sender_id, sender_name,
                             new_text, bool(old['has_media']), old['media_type'])
    except Exception as ex:
        logger.warning(f"pm_edited_handler err: {ex}", exc_info=True)


def _media_type(msg):
    """Тип медиа сообщения (цепочка как в кэше pm_msg_cache)."""
    if getattr(msg, 'photo', None):
        return 'photo'
    if getattr(msg, 'video_note', None):
        return 'video_note'
    if getattr(msg, 'video', None):
        return 'video'
    if getattr(msg, 'document', None):
        return 'document'
    if getattr(msg, 'voice', None):
        return 'voice'
    if getattr(msg, 'audio', None):
        return 'audio'
    if getattr(msg, 'sticker', None):
        return 'sticker'
    if getattr(msg, 'gif', None):
        return 'gif'
    return None


@client.on(events.NewMessage(func=lambda e: e.out and bool(e.reply_to_msg_id) and e.is_private))
async def media_reply_restore(e):
    """Реплай ВЛАДЕЛЬЦА на исчезающее (view-once/ttl) сообщение → скачать
    копию и прислать через внешнего бота, пока её не удалили/не закрыли.

    Правила:
      - срабатывает только на исходящий реплай владельца (чужие реплаи
        на медиа не перехватываем — раньше бот слал ВСЁ, чему ответили
        другие люди);
      - только исчезающие сообщения (ttl на медиа или ttl_period чата);
      - обычные неисчезающие медиа уходят через внешнего бота только
        когда собеседник удаляет сообщение (см. pm_delete_raw_update)."""
    try:
        text = (e.raw_text or '').strip()
        if text.startswith('!'):
            return  # команды — не триггер
        replied = await e.get_reply_message()
        if not replied or not getattr(replied, 'media', None):
            return
        disappearing = (getattr(replied.media, 'ttl_seconds', None)
                        or getattr(replied, 'ttl_period', None))
        if not disappearing:
            return  # обычное медиа — только при удалении собеседником
        rmid = e.reply_to_msg_id
        key = (e.chat_id, rmid)
        now = time.time()
        if now - _media_restore_recent.get(key, 0) < 300:
            return  # дедуп: не спамим на повторные ответы одному сообщению
        mtype = _media_type(replied) or 'document'
        _media_restore_recent[key] = now
        for k in [k for k, v in _media_restore_recent.items() if now - v > 600]:
            _media_restore_recent.pop(k, None)

        old = db.get_pm_cached(e.chat_id, rmid)
        if not old:
            try:
                sender = await replied.get_sender()
                name = tgutils.get_display_name(sender) if sender else ''
            except Exception:
                name = ''
            old = {
                'chat_id': e.chat_id, 'msg_id': rmid,
                'sender_id': replied.sender_id or 0,
                'sender_name': name or str(replied.sender_id or ''),
                'text': replied.raw_text or '',
                'has_media': 1, 'media_type': mtype, 'media_file': '',
            }
        logger.info(f"[PM-MEDIA] реплай владельца на исчезающее msg={rmid} (type={mtype}) — сохраняю")
        ok = await _restore_media_to_notify(
            old, e.chat_id, rmid,
            "🔥 <b>Исчезающее медиа сохранено по реплаю</b>"
        )
        if not ok:
            await notify.pm_media(
                e.chat_id, old, None,
                "🔥 Медиа не удалось скачать (возможно, уже просмотрено или удалено)"
            )
    except Exception as ex:
        logger.warning(f"[PM-MEDIA] media_reply_restore err: {ex}", exc_info=True)


# ── Плагины: регистрация всех команд из plugins/*.py ──
import plugins
plugins.load_all()

from plugins.watch import connection_watcher, online_watcher
from plugins.menu import handle_bot_callback, handle_bot_message
from plugins.toolbox import reminder_worker


def spawn_task(name, coro):
    """Фоновая задача: исключение логируется, а не теряется молча."""
    task = client.loop.create_task(coro)

    def _done(t):
        if t.cancelled():
            return
        ex = t.exception()
        if ex is not None:
            logger.error(f"[TASK] {name} завершилась с ошибкой: {ex}", exc_info=ex)

    task.add_done_callback(_done)
    return task

if __name__ == "__main__":
    import glob as _glob
    import threading
    from telethon.errors import AuthKeyDuplicatedError

    print("🚀 Запуск UserBot...")
    validate_config()
    os.makedirs(MEDIA_DIR, exist_ok=True)
    threading.Thread(target=run_web, daemon=True).start()

    _base = os.path.dirname(os.path.abspath(__file__))
    if not acquire_instance_lock(LOCK_PATH):
        sys.exit(1)

    try:
        client.start()
    except AuthKeyDuplicatedError:
        print("❌ AuthKeyDuplicatedError: сессия использовалась под двумя разными IP одновременно и отозвана.")
        for _f in _glob.glob(os.path.join(_base, 'my_userbot.session*')):
            try:
                os.remove(_f)
                print(f"   Удалена устаревшая сессия: {_f}")
            except OSError:
                pass
        try:
            client.session.close()
        except Exception:
            pass
        print("ℹ️ Сессия сброшена. Будет предложена новая авторизация: введи телефон и код.")
        print("   Совет: останови второй экземпляр бота (локальный или на Render), иначе — снова блок.")
        print("   Для удельной смены окружения задай STRING_SESSION в .env.")
        client.start()
    try:
        spawn_task('online_watcher', online_watcher())
        logger.info("[TASK] online_watcher запущен")
    except Exception as e:
        logger.warning(f"[TASK] online_watcher не запущен: {e}")

    # Сторож соединения: внеплановый опрос караула через 2с после реконнекта,
    # не дожидаясь шага поллера (до 35с)
    try:
        spawn_task('connection_watcher', connection_watcher())
        logger.info("[TASK] connection_watcher запущен")
    except Exception as e:
        logger.warning(f"[TASK] connection_watcher не запущен: {e}")

    # Напоминания: воркер БД + восстановление отложенных после рестарта
    try:
        spawn_task('reminder_worker', reminder_worker())
        pending = db.get_pending_reminders()
        if pending:
            logger.info(f"[TASK] восстановлено напоминаний из БД: {len(pending)}")
    except Exception as e:
        logger.warning(f"[TASK] reminder_worker не запущен: {e}")

    # Восстановление фоновых мониторингов, включённых до рестарта
    try:
        if db.get_state('watch_enabled') == 'True':
            from plugins.security import sessions_monitor
            core._watch_task = spawn_task('watch_restore', sessions_monitor())
            logger.info("[TASK] watch восстановлен из БД")
        if db.get_state('protect_enabled') == 'True':
            from plugins.security import protect_monitor
            core._protect_task = spawn_task('protect_restore', protect_monitor())
            logger.info("[TASK] protect восстановлен из БД")
    except Exception as e:
        logger.warning(f"[TASK] restore watch/protect: {e}")

    try:
        if not _pm_delete_worker_started:
            globals()['_pm_delete_worker_started'] = True
            spawn_task('pm_delete_worker', _pm_delete_worker())
            logger.info("[TASK] pm_delete_worker запущен")
    except Exception as e:
        logger.warning(f"[TASK] pm_delete_worker не запущен: {e}")

    # приём нажатий инлайн-кнопок внешнего бота (getUpdates long-poll)
    try:
        saved_biz = db.get_saved('_biz_conn')
        if saved_biz:
            notify.business_connection_id = saved_biz
            logger.info(f"[TASK] business_connection_id восстановлен из БД: {saved_biz}")
    except Exception as e:
        logger.warning(f"[TASK] business_connection не восстановлен: {e}")

    try:
        if notify.enabled:
            spawn_task(
                'external_bot_poll',
                notify.poll_updates(handle_bot_callback, message_handler=handle_bot_message))
            logger.info("[TASK] external_bot_poll запущен")
        else:
            logger.info("[TASK] external_bot_poll пропущен: NOTIFY_* не заданы")
    except Exception as e:
        logger.warning(f"[TASK] external_bot_poll не запущен: {e}")

    try:
        # Базовая линия: первая сверка только фиксирует наличие сообщений,
        # чтобы не завалить уведомлениями за время оффлайна
        db.reset_pm_verified()
        spawn_task('pm_presence_watcher', pm_presence_watcher())
        logger.info("[TASK] pm_presence_watcher запущен")
    except Exception as e:
        logger.warning(f"[TASK] pm_presence_watcher не запущен: {e}")

    # Принудительно подгружаем диалоги в память клиента, чтобы сервер присылал сырые апдейты
    async def preload_dialogs():
        try:
            async for dialog in client.iter_dialogs(limit=50):
                pass
            logger.info("[INIT] Диалоги подгружены в память для отслеживания сырых апдейтов.")
        except Exception as ex:
            logger.warning(f"[INIT] Ошибка подгрузки диалогов: {ex}")

    spawn_task('preload_dialogs', preload_dialogs())
    print("✅ Бот запущен!")
    client.run_until_disconnected()

# -*- coding: utf-8 -*-
"""Слежка за удалениями/правками личных сообщений.

Кэш входящих/исходящих ЛС, сохранение медиа, уведомления через внешнего
бота, воркер очереди удалений и периодическая сверка. Вынесено из main.py,
чтобы bootstrap-файл занимал только запуск и общие хендлеры.
"""

import asyncio
import os
import time

from telethon import events
from telethon import utils as tgutils
from telethon.errors import FloodWaitError
from telethon.tl import types

from client import client
from config import MEDIA_DIR, logger
from core import db, spawn_task
from helpers import _pm_suppress_delete
from notifier import notify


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
        spawn_task('pm_delete_worker', _pm_delete_worker())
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


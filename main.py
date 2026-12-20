import asyncio
import atexit
import os
import sys
import time

from flask import Flask, request

from telethon import events
from client import client


from config import (
    PORT, HOST, MEDIA_DIR, MAX_COOLDOWN_ENTRIES, MAX_FILE_SIZE_MB, WEB_TOKEN, LOCK_PATH, logger,
    validate_config, setup_file_logging,
)
from notifier import notify
from utils import fmt_time
from downloaders import set_max_file_size
from rp_commands import RP_COMMANDS, format_rp_action, get_rp_reply
import core
from core import db, state, reply_cooldown, spawn_task
import pm_watch

from helpers import safe_flood, shadow_delete_msg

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



app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 UserBot работает 24/7!"


@app.route('/stats')
def stats_route():
    """Дашборд статистики: команды, активные треки, напоминания, размер media/."""
    import hmac
    if WEB_TOKEN:
        # Только заголовок: токен в URL попадает в логи прокси и браузера.
        given = request.headers.get('X-Token', '')
        if not hmac.compare_digest(str(given), WEB_TOKEN):
            return {'error': 'unauthorized'}, 401
    else:
        # Токен не задан — только локальные запросы. За reverse-proxy
        # remote_addr тоже 127.0.0.1, а любой клиент может подставить
        # X-Forwarded-For: 127.0.0.1 и обойти проверку по значению заголовка.
        # Поэтому наличие любого прокси-заголовка = запрос не от локального
        # клиента: без WEB_TOKEN отказываем (подставить «пустой» заголовок
        # прокси-клиент не может, а свой XFF он может только сам себе закрыть
        # доступ — это безопасно).
        remote = request.remote_addr or ''
        if remote not in ('127.0.0.1', '::1'):
            return {'error': 'unauthorized: задай WEB_TOKEN в .env'}, 401
        proxy_headers = ('X-Forwarded-For', 'Forwarded', 'X-Real-IP', 'X-Forwarded-Host')
        if any(request.headers.get(h) for h in proxy_headers):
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
    app.run(host=HOST, port=PORT)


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

    if state.readreceipt_enabled and db.readreceipt_chat_allowed(event.chat_id):
        try:
            await client.send_read_acknowledge(event.chat_id, event.message)
        except Exception as ex:
            logger.debug(f"Readreceipt error for {event.chat_id}: {ex}")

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
                        spawn_task('shadow_delete', shadow_delete_msg(sent))
                    if state.autodel_enabled:
                        spawn_task('autodel', shadow_delete_msg(sent, state.autodel_delay))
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
                spawn_task('shadow_delete', shadow_delete_msg(sent))
            if state.autodel_enabled:
                spawn_task('autodel', shadow_delete_msg(sent, state.autodel_delay))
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
                spawn_task('shadow_delete', shadow_delete_msg(sent))
            if state.autodel_enabled:
                spawn_task('autodel', shadow_delete_msg(sent, state.autodel_delay))
        elif silent_mode:
            logger.info(f"🔇 Silent — автоответ скрыт для {uid}")


# ── Плагины: регистрация всех команд из plugins/*.py ──
import plugins
plugins.load_all()

from plugins.watch import connection_watcher, online_watcher
from plugins.menu import handle_bot_callback, handle_bot_message
from plugins.toolbox import reminder_worker


if __name__ == "__main__":
    import glob as _glob
    import threading
    from telethon.errors import AuthKeyDuplicatedError

    print("🚀 Запуск UserBot...")
    validate_config()
    setup_file_logging()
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
        if not pm_watch._pm_delete_worker_started:
            pm_watch._pm_delete_worker_started = True
            spawn_task('pm_delete_worker', pm_watch._pm_delete_worker())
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
        spawn_task('pm_presence_watcher', pm_watch.pm_presence_watcher())
        logger.info("[TASK] pm_presence_watcher запущен")
    except Exception as e:
        logger.warning(f"[TASK] pm_presence_watcher не запущен: {e}")

    # Периодическая уборка: ретеншн логов/истории/кэша и VACUUM базы
    async def maintenance_worker():
        await asyncio.sleep(300)
        while True:
            try:
                res = await asyncio.to_thread(db.maintenance)
                logger.info(f"[MAINT] уборка: {res}")
            except Exception as ex:
                logger.warning(f"[MAINT] ошибка уборки: {ex}")
            await asyncio.sleep(6 * 3600)

    try:
        spawn_task('maintenance_worker', maintenance_worker())
        logger.info("[TASK] maintenance_worker запущен")
    except Exception as e:
        logger.warning(f"[TASK] maintenance_worker не запущен: {e}")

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

# -*- coding: utf-8 -*-
import asyncio
import datetime
import os
import re
import sys
import time

from telethon import events

from client import client
from config import logger, MEDIA_DIR
from core import db, state, owner_filter, respond
from helpers import (resolve_peer, normalize_command_text, entity_label,
                     build_status_card)
import ui



@client.on(events.NewMessage(pattern=r'!sleep$', func=owner_filter))
async def sleep_cmd(e):

    state.toggle_auto_reply(True)
    await respond(e, ui.card("💤 Автоответчик",
                             ui.rows(("Статус", "включён ✅"),
                                     ("Что делает", "отвечает на входящие ЛС"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!wake$', func=owner_filter))
async def wake_cmd(e):

    state.toggle_auto_reply(False)
    await respond(e, ui.card("💤 Автоответчик",
                             ui.rows(("Статус", "выключен ❌"),
                                     ("Что делает", "ЛС без ответа"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!setreply(?:\s+(\S+))?(?:\s+(.+))?$', func=owner_filter))
async def setreply_cmd(e):

    text, _ = normalize_command_text(e)
    g = re.match(r'!setreply(?:\s+(@?[\w-]+))?(?:\s+(.+))?', text, re.IGNORECASE)
    target, text = (g.group(1), g.group(2)) if g else (None, None)
    # Одиночный аргумент без '@' и не число/не default — это текст глобального
    # автоответа ('!setreply привет'), а не ник. Так работало и раньше.
    if target and not (target.startswith('@') or target.lstrip('-').isdigit()
                       or target.lower().lstrip('@') == 'default'):
        text = f"{target} {text}".strip() if text else target
        target = None
    if target and target.lower().lstrip('@') == 'default':
        db.set_default_reply(text or '')
        await respond(e, ui.card("💬 Дефолтный ответ",
                                 ui.rows(("Текст", text or "пусто")),
                                 hint="!setreply default <текст>"))
    elif target:
        try:
            ent = await resolve_peer(target, positive_only=True)
        except Exception as ex:
            await respond(e, ui.err(f"Не удалось найти `{target}`: {ex}",
                                    title="Пользователь не найден",
                                    hint="Можно указать числовой ID: `!setreply 12345 текст`"))
            db.bump_stat('cmds')
            return
        # автоответчик ищет ответ по числовому id отправителя, поэтому
        # храним именно id, а не ник (иначе правило никогда не срабатывало)
        db.set_reply_text(ent.id, text or '')
        await respond(e, ui.card("💬 Ответ установлен",
                                 ui.rows(("Кому", entity_label(ent, target.lstrip('@'))),
                                         ("Текст", text or "пусто"))))
    elif text:
        state.set_auto_reply_text(text)
        await respond(e, ui.card("💬 Автоответчик",
                                 ui.rows(("Текст", text))))
    else:
        await respond(e, ui.usage("!setreply текст",
                                  "!setreply @username|ID текст",
                                  "!setreply default текст"))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!status$', func=owner_filter))
async def status_cmd(e):
    await respond(e, await build_status_card())
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!time$', func=owner_filter))
async def time_cmd(e):

    now = datetime.datetime.now()
    utc = datetime.datetime.now(datetime.timezone.utc)
    week_days = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']
    await respond(e, ui.card(
        "🕐 Время и дата",
        ui.rows(
            ("Локальное", f"`{now.strftime('%H:%M:%S')}`", "🏠"),
            ("UTC", f"`{utc.strftime('%H:%M:%S')}`", "🌍"),
            ("Дата", f"`{now.strftime('%d.%m.%Y')}`", "📅"),
            ("День", week_days[now.weekday()], "📆"),
        ),
    ))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!ping$', func=owner_filter))
async def ping_cmd(e):

    t0 = time.monotonic()
    await respond(e, "🏓 ...")
    ms = (time.monotonic() - t0) * 1000
    q = "🟢 Отлично" if ms < 150 else "🟡 Нормально" if ms < 400 else "🔴 Высокая"
    await respond(e, ui.card("🏓 Понг!",
                             ui.rows(("Задержка", f"`{ms:.1f} мс`", "⚡"),
                                     ("Качество", q, "📶"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!id(?:\s+(\S+))?$', func=owner_filter))
async def id_cmd(e):

    text, _ = normalize_command_text(e)
    g = re.match(r'!id(?:\s+(\S+))?$', text, re.IGNORECASE)
    target = g.group(1) if g else None
    chat = await e.get_chat()
    lines = [ui.kv("ID чата", f"`{chat.id}`", "🆔")]
    if target:
        try:
            ent = await resolve_peer(target)
            lines.append(ui.kv("ID пользователя", f"`{ent.id}`", "👤"))
            uname = getattr(ent, 'username', None)
            if uname:
                lines.append(ui.kv("Username", f"@{uname}", "🔖"))
        except Exception as ex:
            await respond(e, ui.err(f"Не найден: `{target}` ({ex})", title="ID"))
            db.bump_stat('cmds')
            return
    elif e.reply_to_msg_id:
        r = await e.get_reply_message()
        lines += [
            ui.kv("ID отправителя", f"`{r.sender_id}`", "👤"),
            ui.kv("ID сообщения", f"`{r.id}`", "📨"),
        ]
        if r.sender and getattr(r.sender, 'username', None):
            lines.append(ui.kv("Username", f"@{r.sender.username}", "🔖"))
    else:
        me = await client.get_me()
        lines.append(ui.kv("Мой ID", f"`{me.id}`", "👤"))
    hint = ("Ответьте на сообщение или укажите @username / ID" if not target
            else "!id @username|ID")
    await respond(e, ui.card("🆔 ID", "\n".join(lines), hint=hint))
    db.bump_stat('cmds')



@client.on(events.NewMessage(pattern=r'!info$', func=owner_filter))
async def info_cmd(e):

    me = await client.get_me()
    dialogs = await client.get_dialogs()
    await respond(e, ui.card(
        "🚀 UserBot Info",
        ui.rows(
            ("Имя", f"{me.first_name} {me.last_name or ''}".strip(), "👤"),
            ("ID", f"`{me.id}`", "🆔"),
            ("Username", f"@{me.username}" if me.username else "нет", "🔰"),
            ("Телефон", f"`{me.phone}`" if me.phone else "скрыт", "📱"),
            ("Чатов", f"`{len(dialogs)}`", "💬"),
            ("Аптайм", f"`{state.uptime}`", "⏱"),
            ("Статус", "активен ✅", "⚡"),
        ),
        hint="`!status` — детальный статус режимов",
    ))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!restart$', func=owner_filter))
async def restart_cmd(e):

    await respond(e, ui.card("🔄 Перезапуск", "Бот перезапускается…"))
    await asyncio.sleep(2)
    await client.disconnect()
    try:
        db.close()  # закрываем SQLite перед жёстким выходом
    except Exception:
        pass
    # Снимаем только СВОЙ bot.lock (сверяем PID), иначе можно удалить
    # блокировку другого экземпляра
    try:
        from config import LOCK_PATH
        if os.path.exists(LOCK_PATH):
            with open(LOCK_PATH, encoding='utf-8') as f:
                if f.read().strip() == str(os.getpid()):
                    os.remove(LOCK_PATH)
    except OSError:
        pass
    # os.execv заменяет процесс новым запуском (на Windows — перезапускает),
    # а не просто убивает бота. Если не вышло — выходим с кодом ошибки,
    # чтобы супервизор (systemd/docker) поднял процесс заново.
    try:
        os.execv(sys.executable, [sys.executable, *sys.argv])
    except Exception as ex:
        logger.error(f"[restart] os.execv failed: {ex}")
        os._exit(1)


@client.on(events.NewMessage(pattern=r'!sudo(?:\s+(on|off)\s+(\S+))?\s*$', func=owner_filter))
async def sudo_cmd(e):

    text, _ = normalize_command_text(e)
    g = re.match(r'!sudo(?:\s+(on|off)\s+(\S+))?\s*$', text, re.IGNORECASE)
    action, target = (g.group(1), g.group(2)) if g else (None, None)
    if not action:
        if state.sudo_users:
            lines = []
            for uid in list(state.sudo_users):
                try:
                    ent = await client.get_entity(uid)
                    name = getattr(ent, 'first_name', '') or str(uid)
                    uname = f" @{ent.username}" if getattr(ent, 'username', None) else ''
                    lines.append(f"• {name}{uname} (`{uid}`)")
                except Exception:
                    lines.append(f"• `{uid}`")
            await respond(e, ui.card("👑 Sudo-пользователи", "\n".join(lines),
                                     hint="`!sudo off @username|ID` — снять доступ"))
        else:
            await respond(e, ui.card("👑 Sudo-пользователи", "список пуст",
                                     hint="`!sudo on @username|ID` — выдать доступ"))
        db.bump_stat('cmds')
        return
    if not target:
        await respond(e, ui.usage('!sudo on @username|ID',
                                  '!sudo off @username|ID', title='Sudo'))
        db.bump_stat('cmds')
        return
    try:
        ent = await resolve_peer(target, positive_only=True)
    except Exception as ex:
        await respond(e, ui.err(f"Пользователь `{target}` не найден: {ex}",
                                title="Sudo",
                                hint="Формат: `!sudo on @username|ID`"))
        db.bump_stat('cmds')
        return
    name = getattr(ent, 'first_name', '') or str(ent.id)
    if action == 'on':
        state.add_sudo(ent.id)
        await respond(e, ui.ok(ui.kv("Пользователь", f"**{name}**"), title="Добавлен в sudo"))
    else:
        state.remove_sudo(ent.id)
        await respond(e, ui.ok(ui.kv("Пользователь", f"**{name}**"), title="Удалён из sudo"))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!status_reset$', func=owner_filter))
async def status_reset_cmd(e):
    state.reset_stealth()
    await respond(e, ui.ok(
        "Выключены: cover, silent, shadow, lock, mute, typing, autodel, readreceipt.",
        title="Режимы сброшены"))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!resetdata(?:\s+(confirm|подтвердить))?$', func=owner_filter))
async def resetdata_cmd(e):
    confirmed = (e.pattern_match.group(1) or '').strip().lower()
    if not confirmed:
        await respond(e, ui.warn(
            "Команда сотрёт базу, автоответчик, AFK, sudo и медиа из кэша ЛС.\n"
            "Если уверен — отправь `!resetdata confirm`.",
            title="Сброс данных"))
        db.bump_stat('cmds')
        return

    # Собираем пути медиа из кэша ЛС до очистки БД и удаляем только файлы
    # внутри MEDIA_DIR (в БД может оказаться любой путь).
    base = os.path.abspath(MEDIA_DIR)
    media_files = db.all_pm_media_files()
    db.clear_all()
    removed = 0
    for f in media_files:
        try:
            p = os.path.abspath(f)
            if os.path.commonpath([base, p]) == base and os.path.isfile(p):
                os.remove(p)
                removed += 1
        except (OSError, ValueError):
            continue
    state.reset_stealth()
    state.auto_reply_enabled = False
    state.auto_reply_text = '💫 Я автоответчик, хозяин скоро ответит! Спасибо за терпение 😘'
    state.ghost_mode = False
    state.afk_start_time = None
    state.afk_reason = ''
    state.sudo_users.clear()
    state._save()
    extra = f"\nУдалено медиафайлов: **{removed}**." if removed else ""
    await respond(e, ui.warn("База, автоответчик, AFK, sudo и медиа из кэша ЛС очищены." + extra,
                             title="Данные сброшены"))
    db.bump_stat('cmds')

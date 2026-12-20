# -*- coding: utf-8 -*-
import asyncio
import re

from telethon import events

from client import client
from core import db, state, owner_filter, respond
from helpers import normalize_command_text, resolve_peer
import ui



@client.on(events.NewMessage(pattern=r'!ghost$', func=owner_filter))
async def ghost_cmd(e):

    state.toggle_ghost()
    if state.ghost_mode:
        await respond(e, ui.card("👻 Ghost-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "команды удаляются мгновенно"))))
        await asyncio.sleep(2)
        await e.delete()
    else:
        await respond(e, ui.card("👻 Ghost-режим", ui.rows(("Статус", "выключен ❌"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!cover(?:\s+(off|on))?$', func=owner_filter))
async def cover_cmd(e):
    arg = e.pattern_match.group(1)
    if arg == 'off':
        state.set_cover(False)
        await respond(e, ui.card("🛡️ Cover-режим",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "команды снова работают"))))
    else:
        state.set_cover(True)
        await respond(e, ui.card("🛡️ Cover-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "все команды, кроме `!cover off`, игнорируются"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!silent\s*(on|off)?$', func=owner_filter))
async def silent_cmd(e):
    arg = e.pattern_match.group(1)
    if arg == 'off':
        state.set_silent(False)
        await respond(e, ui.card("🤐 Silent-режим",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "ответы снова отправляются"))))
    else:
        state.set_silent(True)
        await respond(e, ui.card("🤐 Silent-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "бот молчит в ЛС"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!shadow(?:\s+(\d+))?$', func=owner_filter))
async def shadow_cmd(e):
    delay = e.pattern_match.group(1)
    if delay:
        d = int(delay)
        state.set_shadow(True, max(1, d))
        await respond(e, ui.card("👤 Shadow-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Удаление ответов", f"через `{max(1, d)}с`"))))
    elif state.shadow_enabled:
        state.set_shadow(False)
        await respond(e, ui.card("👤 Shadow-режим",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "автоудаление ответов отключено"))))
    else:
        state.set_shadow(True)
        await respond(e, ui.card("👤 Shadow-режим",
                                 ui.rows(("Статус", "включён ✅ (по умолчанию)"),
                                         ("Удаление ответов", "через `5с`"),
                                         ("Смена", "`!shadow <сек>`"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!lock(?:\s+(on|off))?$', func=owner_filter))
async def lock_cmd(e):
    arg = e.pattern_match.group(1)
    if arg == 'off':
        state.set_lock(False)
        await respond(e, ui.card("🔒 Lock-режим",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "ЛС от всех открыты"))))
    else:
        state.set_lock(True)
        await respond(e, ui.card("🔒 Lock-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "бот отвечает только контактам"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!mute(?:\s+(on|off))?$', func=owner_filter))
async def mute_cmd(e):
    arg = e.pattern_match.group(1)
    if arg == 'off':
        state.set_mute(False)
        await respond(e, ui.card("🔇 Mute-режим",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "ЛС принимаются"))))
    else:
        state.set_mute(True)
        await respond(e, ui.card("🔇 Mute-режим",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "все ЛС игнорируются"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!typing(?:\s+(on|off))?$', func=owner_filter))
async def typing_cmd(e):

    arg = e.pattern_match.group(1)
    if arg == 'off':
        state.set_typing(False)
        await respond(e, ui.card("⌨️ Тайпинг",
                                 ui.rows(("Статус", "выключен ❌"),
                                         ("Что делает", "индикатор «печатает…» не показывается"))))
    else:
        state.set_typing(True)
        await respond(e, ui.card("⌨️ Тайпинг",
                                 ui.rows(("Статус", "включён ✅"),
                                         ("Что делает", "перед ответом показывается «печатает…»"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!autodel(?:\s+(on|off))?(?:\s+(\d+))?$', func=owner_filter))
async def autodel_cmd(e):

    arg = e.pattern_match.group(1)
    delay_str = e.pattern_match.group(2)
    if arg == 'off':
        state.set_autodel(False)
        await respond(e, ui.card("🗑️ Автоудаление",
                                 ui.rows(("Статус", "выключено ❌"),
                                         ("Что делает", "сообщения не удаляются"))))
    else:
        d = int(delay_str) if delay_str else 10
        state.set_autodel(True, max(3, d))
        await respond(e, ui.card("🗑️ Автоудаление",
                                 ui.rows(("Статус", "включено ✅"),
                                         ("Удаление", f"через `{max(3, d)}с`"),
                                         ("Смена", "`!autodel on|off [сек]`"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!delay\s+(\d+)$', func=owner_filter))
async def delay_cmd(e):

    sec = int(e.pattern_match.group(1))
    state.set_reply_delay(min(sec, 30))
    if state.reply_delay > 0:
        await respond(e, ui.card("⏳ Задержка ответа",
                                 ui.rows(("Задержка", f"`{state.reply_delay}с`"),
                                         ("Что делает", "имитация живого ответа"))))
    else:
        await respond(e, ui.card("⏳ Задержка ответа",
                                 ui.rows(("Статус", "выключена ❌"))))
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!readreceipt(?:\s+\S+)?(?:\s+\S+)?$', func=owner_filter))
async def readreceipt_cmd(e):
    """Отметка прочитанным только в ЛС из белого списка.

    `!readreceipt on|off` — глобальный переключатель, `add`/`del @user|ID` —
    добавить/убрать чат, `list` — показать список, `clear` — очистить.
    """
    text, _ = normalize_command_text(e)
    g = re.match(r'!readreceipt(?:\s+(\S+)(?:\s+(\S+))?)?\s*$',
                 text, re.IGNORECASE)
    action = g.group(1).lower() if g and g.group(1) else None
    target = g.group(2) if g else None

    def _hint():
        return '`!readreceipt add @user|ID` · `!readreceipt del @user|ID` · `!readreceipt list`'

    if action in (None, 'on', 'off'):
        enabled = action != 'off'
        state.set_readreceipt(enabled)
        count = len(db.get_readreceipt_chats())
        if enabled:
            body = ui.rows(("Статус", "включено ✅"),
                           ("Чатов в белом списке", f"`{count}`"),
                           ("Что делает", "отмечает прочитанными только ЛС из списка"))
            footer = _hint()
        else:
            body = ui.rows(("Статус", "выключено ❌"),
                           ("Что делает", "сообщения остаются непрочитанными"))
            footer = None
        await respond(e, ui.card("👁️ Прочтение", body, hint=footer))
        db.bump_stat('cmds')
        return

    if action == 'list':
        chats = sorted(db.get_readreceipt_chats())
        if chats:
            lines = []
            for cid in chats:
                try:
                    ent = await client.get_entity(cid)
                    name = getattr(ent, 'first_name', '') or ''
                    uname = f" @{ent.username}" if getattr(ent, 'username', None) else ''
                    lines.append(f"• {name}{uname} (`{cid}`)")
                except Exception:
                    lines.append(f"• `{cid}`")
            body = "\n".join(lines)
        else:
            body = "Белый список пуст — сообщения не отмечаются прочитанными."
        await respond(e, ui.card("👁️ Белый список прочтения", body, hint=_hint()))
        db.bump_stat('cmds')
        return

    if action == 'clear':
        db.set_readreceipt_chats(set())
        await respond(e, ui.ok("Белый список очищен: сообщения не отмечаются прочитанными.",
                               title="Прочтение"))
        db.bump_stat('cmds')
        return

    if action not in ('add', 'del', 'remove'):
        await respond(e, ui.usage('!readreceipt on|off',
                                  '!readreceipt add @user|ID',
                                  '!readreceipt del @user|ID',
                                  '!readreceipt list | clear',
                                  title="Прочтение"))
        db.bump_stat('cmds')
        return
    if not target:
        await respond(e, ui.usage('!readreceipt add @user|ID',
                                  '!readreceipt del @user|ID',
                                  title="Прочтение"))
        db.bump_stat('cmds')
        return

    if action in ('del', 'remove') and target.lower() == 'all':
        db.set_readreceipt_chats(set())
        await respond(e, ui.ok("Белый список очищен: сообщения не отмечаются прочитанными.",
                               title="Прочтение"))
        db.bump_stat('cmds')
        return

    try:
        ent = await resolve_peer(target)
        cid = ent.id
    except Exception as ex:
        if target.lstrip('-').isdigit():
            cid = int(target)
        else:
            await respond(e, ui.err(f"Не найден: `{target}` ({ex})", title="Прочтение",
                                    hint="Формат: `!readreceipt add @username|ID`"))
            db.bump_stat('cmds')
            return

    # Режим выключен — добавление в список само по себе не начнёт отмечать
    # прочитанным, поэтому показываем явную подсказку включить его.
    off_hint = None if state.readreceipt_enabled else 'Режим выключен — включи `!readreceipt on`'

    if action == 'add':
        db.allow_readreceipt_chat(cid)
        await respond(e, ui.ok(
            ui.rows(("Чат", f"`{cid}`"),
                    ("Что сделано", "добавлен в белый список прочтения")),
            title="Чат добавлен", hint=off_hint))
    else:
        db.disallow_readreceipt_chat(cid)
        await respond(e, ui.ok(
            ui.rows(("Чат", f"`{cid}`"),
                    ("Что сделано", "убран из белого списка прочтения")),
            title="Чат удалён", hint=off_hint))
    db.bump_stat('cmds')

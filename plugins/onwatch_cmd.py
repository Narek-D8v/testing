# -*- coding: utf-8 -*-
"""Команды владельца !onwatch / !unonwatch / !onwatchlist / !onwatchstatus /
!onwatchlog. Вынесены из plugins/watch.py; логика опроса и чистые помощники
остаются там.
"""

import datetime
import re
import time

from telethon import events
from telethon.tl.types import User

from client import client
from config import OWNER_ID, logger
from core import db, owner_filter, respond
from helpers import normalize_command_text, resolve_peer
import ui

from plugins.watch import (
    _FIRE_COOLDOWN,
    _REENTRY_MIN_GAP,
    _fmt_dur,
    _fmt_win,
    _flicker_window,
    _log_source_tag,
    _next_due,
    _parse_onwatch_args,
    _parse_window,
    _poll_base,
    _poll_gap,
    _poll_issue_text,
    _session_active,
    _status_name,
    watch_label,
)


@client.on(events.NewMessage(func=owner_filter))
async def onwatch_unified(e):
    """Команды владельца (!onwatch…): owner_filter отсекает чужие сообщения,
    поэтому с onwatch_activity_msg (входящие ЛС цели) обработчики не
    пересекаются — там sender это цель, здесь только владелец и sudo."""
    try:
        text, _ = normalize_command_text(e)
        text = text.strip()
        if not text:
            return
        low = text.lower()
        # !unonwatch тоже должен проходить ранний return
        if not (low.startswith('!onwatch') or low.startswith('!unonwatch')):
            return

        if low == '!onwatchlist' or low.startswith('!onwatchlist '):
            rows = db.get_online_watches()
            if not rows:
                await respond(e, ui.card("📡 ONWATCH", "список пуст",
                                         hint="`!onwatch @username|ID <текст>` — добавить"))
                db.bump_stat('cmds')
                return
            lines = []
            now_ts = int(time.time())
            for r in rows:
                # одно get_entity на строку — и для лейбла, и для статуса
                try:
                    ent = await client.get_entity(int(r['target_id']))
                    now = _status_name(getattr(ent, 'status', None))
                except Exception as ex:
                    ent = None
                    now = f'err: {str(ex)[:40]}'
                label = watch_label(r['target_id'], r['target_username'], ent)
                fired = r.get('last_fired') or 0
                exit_ts = r.get('last_exit') or 0
                cd_gap = (_REENTRY_MIN_GAP if exit_ts and exit_ts >= fired
                          else _FIRE_COOLDOWN)
                ago = now_ts - fired
                if not fired:
                    sent_txt = 'никогда'
                elif ago < cd_gap:
                    sent_txt = f'через {max(0, int(cd_gap - ago))}с'
                else:
                    sent_txt = f'{ago // 60} мин назад'
                src = r.get('last_source') or '—'
                lines.append(
                    f"• {label} | was: `{r['last_status']}` → now: `{now}` | отправка: `{sent_txt}`\n"
                    f"  отправок: {r.get('fires') or 0} (последний триггер: `{src}`) · "
                    f"  _{r['message'][:40]}{'...' if len(r['message']) > 40 else ''}_"
                )
            await respond(e, ui.card(f"📡 ONWATCH ({len(rows)})", "\n".join(lines),
                                     hint="`!unonwatch @username|ID` — снять трек"))
            db.bump_stat('cmds')
            return

        if low.startswith('!unonwatch'):
            m = re.match(r'^!unonwatch\s+(@?[\w\d_-]+)$', text, re.IGNORECASE)
            if not m:
                await respond(e, ui.usage("!unonwatch @username|ID", title="Снять отслеживание"))
                db.bump_stat('cmds')
                return
            target_raw = m.group(1)
            try:
                ent = await resolve_peer(target_raw)
            except Exception:
                # аккаунт мог быть удалён — снимаем трек по числовому ID
                if target_raw.isdigit():
                    db.remove_online_watch(target_id=int(target_raw))
                    logger.info(f"[ONWATCH] трек снят (без резолва): id {target_raw}")
                    await respond(e, ui.ok(ui.kv("Цель", f"`{target_raw}`"),
                                           title="Отслеживание снято"))
                    db.bump_stat('cmds')
                    return
                await respond(e, ui.err(f"Не найден: {target_raw}", title="ONWATCH",
                                        hint="Формат: `!unonwatch @username|ID`"))
                db.bump_stat('cmds')
                return
            db.remove_online_watch(target_id=ent.id)
            logger.info(f"[ONWATCH] трек снят: {watch_label(ent.id, getattr(ent, 'username', None), ent=ent)}")
            await respond(e, ui.ok(ui.kv("Цель", watch_label(ent.id, getattr(ent, 'username', None), ent=ent)),
                                   title="Отслеживание снято"))
            db.bump_stat('cmds')
            return

        if low.startswith('!onwatchstatus'):
            m = re.match(r'^!onwatchstatus\s+(@?[\w\d_-]+)$', text, re.IGNORECASE)
            if not m:
                await respond(e, ui.usage("!onwatchstatus @username|ID", title="ONWATCH-статус"))
                db.bump_stat('cmds')
                return
            target_raw = m.group(1)
            ent = None
            tid = None
            try:
                ent = await resolve_peer(target_raw)
                tid = ent.id
            except Exception:
                if target_raw.isdigit():
                    tid = int(target_raw)
            if tid is None:
                await respond(e, ui.err(f"Не найден: {target_raw}", title="ONWATCH"))
                db.bump_stat('cmds')
                return
            row = db.get_online_watch_by_target(tid)
            if not row:
                await respond(e, ui.err(f"Трек на `{target_raw}` не установлен", title="ONWATCH",
                                        hint="`!onwatch @user <текст>` — добавить"))
                db.bump_stat('cmds')
                return
            now_name = '—'
            try:
                live = ent or await client.get_entity(int(tid))
                now_name = _status_name(getattr(live, 'status', None))
            except Exception as ex:
                now_name = f'err: {str(ex)[:30]}'
            label = watch_label(tid, row.get('target_username'), ent)
            ts_now = int(time.time())
            since = row.get('status_since') or 0
            in_status = _fmt_dur(ts_now - since) if since else '—'
            fired = row.get('last_fired') or 0
            exit_ts = row.get('last_exit') or 0
            # после наблюдённого выхода действует короткий зазор, не обычный кулдаун
            cd_gap = (_REENTRY_MIN_GAP if exit_ts and exit_ts >= fired
                      else _FIRE_COOLDOWN)
            ago = ts_now - fired
            if not fired:
                cd = 'отправлялось никогда'
            elif ago < cd_gap:
                cd = f'кулдаун: через {max(0, int(cd_gap - ago))}с'
            else:
                cd = 'кулдаун свободен'
            exit_txt = (f'{_fmt_dur(ts_now - exit_ts)} назад' if exit_ts
                        else 'не зафиксирован')
            due = _next_due.get(tid)
            nxt = f'через {int(due - time.monotonic())}с' if due and due > time.monotonic() else 'сейчас'
            gap = _poll_gap(_poll_base(len(db.get_online_watches())),
                            row.get('last_status') or 'unknown')
            la = row.get('last_activity') or 0
            if _session_active(la, ts_now):
                sess = f'открыта · активность {_fmt_dur(ts_now - la)} назад'
            elif la:
                sess = f'закрыта · {_fmt_dur(ts_now - la)} тишины'
            else:
                sess = 'нет · следующая активность отправит уведомление'
            await respond(e, ui.card(
                f"🔍 ONWATCH-статус {label}",
                ui.rows(
                    ("Статус сейчас", f"`{now_name}`, в статусе {in_status}"),
                    ("Отправок", f"{row.get('fires') or 0}"),
                    ("Последний триггер", f"`{row.get('last_source') or '—'}`"),
                    ("Последняя ошибка", f"`{row.get('last_error') or '—'}`"),
                    ("Отправка", cd),
                    ("Последний выход", exit_txt),
                    ("Следующий опрос", nxt),
                    ("Опрос", _poll_issue_text(tid) or 'ок'),
                    ("Сессия", sess),
                    ("Такт опроса", f"{gap}с · flicker-окно {_flicker_window(gap)}с"),
                    ("Формат текста", "markdown (-m)" if row.get('md') else "обычный"),
                ),
                footer=f"_{row['message'][:60]}{'…' if len(row['message']) > 60 else ''}_",
            ))
            db.bump_stat('cmds')
            return

        if low.startswith('!onwatchlog'):
            m = re.match(r'^!onwatchlog\s+(@?[\w\d_-]+)(?:\s+(\d+[smhd]))?$', text, re.IGNORECASE)
            if not m:
                await respond(e, ui.usage("!onwatchlog @username|ID [7d|12h|30m]", title="ONWATCH-лог"))
                db.bump_stat('cmds')
                return
            target_raw = m.group(1)
            ent = None
            tid = None
            try:
                ent = await resolve_peer(target_raw)
                tid = ent.id
            except Exception:
                if target_raw.isdigit():
                    tid = int(target_raw)
            if tid is None:
                await respond(e, ui.err(f"Не найден: {target_raw}", title="ONWATCH"))
                db.bump_stat('cmds')
                return
            win = _parse_window(m.group(2))
            logs = db.get_online_watch_log(tid, int(time.time()) - win)
            label = watch_label(tid, getattr(ent, 'username', None) if ent else None, ent)
            if not logs:
                await respond(e, ui.card(f"📜 ONWATCH-лог {label}",
                                         f"за {_fmt_win(win)} — сессий за окно нет",
                                         hint="время местное · `!onwatchlog @user 30d` — другое окно"))
                db.bump_stat('cmds')
                return
            now_ts = int(time.time())
            entries = []
            for i, r in enumerate(logs):
                end = logs[i + 1]['ts'] if i + 1 < len(logs) else now_ts
                # fromtimestamp без tz = местное время машины бота
                t = datetime.datetime.fromtimestamp(r['ts']).strftime('%d.%m %H:%M')
                src = _log_source_tag(r.get('source'))
                entries.append(f"`{t}` → `{r['status']}`{src} — "
                               f"{_fmt_dur(end - r['ts'])}")
            total = len(entries)
            if total > 40:
                entries = entries[-40:]
                entries.insert(0, f"_…показаны последние 40 из {total}_")
            entries[-1] += " _(сейчас)_"
            await respond(e, ui.card(f"📜 ONWATCH-лог {label} · {_fmt_win(win)}",
                                     "\n".join(entries),
                                     hint="время местное · `!onwatchlog @user 30d` — другое окно"))
            db.bump_stat('cmds')
            return

        if low.startswith('!onwatch '):
            parsed = _parse_onwatch_args(text)
            if not parsed:
                await respond(e, ui.usage("!onwatch [-m] @username|ID <текст сообщения>",
                                          title="ONWATCH"))
                db.bump_stat('cmds')
                return
            md_flag, target_raw, msg_text = parsed
            if len(msg_text) > 4096:
                await respond(e, ui.err("Сообщение слишком длинное (макс. 4096 символов).",
                                        title="ONWATCH"))
                db.bump_stat('cmds')
                return
            try:
                ent = await resolve_peer(target_raw, positive_only=True)
            except Exception as ex:
                await respond(e, ui.err(f"Не удалось найти пользователя: {ex}",
                                        title="ONWATCH",
                                        hint="Можно указать числовой ID, флаг -m работает с ним так же: "
                                             "`!onwatch -m 12345 Привет`"))
                db.bump_stat('cmds')
                return
            if getattr(ent, 'bot', False):
                await respond(e, ui.err("За ботами следить нельзя.", title="ONWATCH"))
                db.bump_stat('cmds')
                return
            if not isinstance(ent, User) and not getattr(ent, 'id_only', False):
                # send_message в группу/канал упал бы вашим аккаунтом внутрь чата
                await respond(e, ui.err("Караулить можно только пользователей — не группы и каналы.",
                                        title="ONWATCH"))
                db.bump_stat('cmds')
                return
            if ent.id == OWNER_ID:
                await respond(e, ui.err("Караулить себя бессмысленно 😄", title="ONWATCH"))
                db.bump_stat('cmds')
                return
            try:
                is_new = db.add_online_watch(ent.id, getattr(ent, 'username', None) or '', msg_text,
                                             OWNER_ID, e.chat_id, md=1 if md_flag else 0)
            except Exception as ex:
                await respond(e, ui.err(f"Ошибка БД: {ex}", title="ONWATCH"))
                db.bump_stat('cmds')
                return
            logger.info(f"[ONWATCH] трек {'добавлен' if is_new else 'обновлён'}: {watch_label(ent.id, getattr(ent, 'username', None), ent=ent)} "
                        f"chat={e.chat_id} статус={_status_name(getattr(ent, 'status', None))}")
            # счётчик треков пересчитает поллер на следующем цикле
            await respond(e, ui.card(
                "✅ ONWATCH добавлен" if is_new else "🔁 ONWATCH обновлён",
                ui.rows(
                    ("Цель", watch_label(ent.id, getattr(ent, 'username', None), ent=ent)),
                    ("Статус сейчас", f"`{_status_name(getattr(ent, 'status', None))}`"),
                    ("Сообщение", f"_{msg_text}_"),
                    *((("Формат", "markdown (флаг -m)"),) if md_flag else ()),
                ),
                footer=("Как только цель окажется в сети после оффлайна — отправлю сообщение и уведомлю во внешнем боте.\nТрек работает раз за разом."
                        if is_new else
                        "Текст трека обновлён — кулдаун и история сохранены."),
            ))
            db.bump_stat('cmds')
            return

        await respond(e, ui.usage("!onwatch [-m] @username|ID <текст>",
                                  "!onwatchlist",
                                  "!onwatchstatus @username|ID",
                                  "!onwatchlog @username|ID [7d]",
                                  "!unonwatch @username|ID",
                                  title="ONWATCH"))
        db.bump_stat('cmds')
        return
    except Exception as ex:
        logger.error(f"onwatch_unified err: {ex}")
        try:
            await respond(e, ui.err(f"Ошибка: {ex}", title="ONWATCH"))
        except Exception:
            pass


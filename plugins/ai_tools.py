# -*- coding: utf-8 -*-
"""AI-команды редактуры и медиа: !rewrite, !fix, !factcheck, !args, !tr,
!ocr, !tts, !circle. Вынесены из plugins/ai.py; общие помощники берутся
оттуда же, чтобы не дублировать промпты и рендер ответа.
"""

import asyncio
import os
import shutil
import subprocess
import tempfile
import time

from telethon import events

from ai_engine import AIError
from ai_utils import swap_layout, truncate
from client import client
from config import AI_TTS_VOICE, MEDIA_DIR, logger
from core import db, owner_filter, respond
import ui

from plugins.ai import _ai_result, _finish, _gen, _last_text, _status



# ────────────────────────────────────────────────────────────
# Команды: редактура
# ────────────────────────────────────────────────────────────

async def _edit_target(e):
    text, err = await _last_text(e)
    if not text:
        return None, ('Нет текста. Ответь на сообщение, передай текст аргументом '
                      'или используй в ЛС.')
    return text, None


@client.on(events.NewMessage(pattern=r'!rewrite(?:\s+(.+))?$', func=owner_filter))
async def rewrite_cmd(e):
    style = (e.pattern_match.group(1) or '').strip() or 'вежливо'
    text, err = await _edit_target(e)
    if err:
        await respond(e, ui.err(err, title='Редактура'))
        return
    msg = await _status(e, f'⏳ Переписываю в стиле «{style}»...')
    try:
        answer, prov = await _gen(
            f'Перепиши сообщение в стиле «{style}», сохранив смысл. '
            f'Верни только готовый текст:\n\n{truncate(text, 2000)}',
            system='Ты — редактор текста.',
        )
        await _finish(msg, _ai_result(f'✍️ Переписано · {style}', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!fix(?:\s+(.+))?$', func=owner_filter))
async def fix_cmd(e):
    raw = (e.pattern_match.group(1) or '').strip()
    if raw:
        text = raw
    else:
        text, err = await _edit_target(e)
        if err:
            await respond(e, ui.err(err, title='Редактура'))
            return
    swapped = swap_layout(text)
    msg = await _status(e, '⏳ Правлю...')
    try:
        answer, prov = await _gen(
            'Исправь грамматику, опечатки и раскладку текста. '
            f'Верни только исправленный текст:\n\n{truncate(swapped, 2000)}',
            system='Ты — редактор: верни только итоговый текст без объяснений.',
        )
        await _finish(msg, _ai_result('🔧 Исправлено', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!factcheck$', func=owner_filter))
async def factcheck_cmd(e):
    text, err = await _edit_target(e)
    if err:
        await respond(e, ui.err(err, title='Фактчек'))
        return
    msg = await _status(e, '⏳ Проверяю факты...')
    try:
        answer, prov = await _gen(
            'Проверь факты и нестыковки в утверждениях. Где сомнительно — отметь и предложи, '
            f'как проверить. Ответь кратко:\n\n{truncate(text, 2500)}',
            system='Ты — фактчекер. Подчёркивай степень уверенности каждого пункта.',
        )
        await _finish(msg, _ai_result('🔍 Фактчек', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!args$', func=owner_filter))
async def args_cmd(e):
    text, err = await _edit_target(e)
    if err:
        await respond(e, ui.err(err, title='Контраргументы'))
        return
    msg = await _status(e, '⏳ Куём контраргументы...')
    try:
        answer, prov = await _gen(
            'Дай 3 железных контраргумента на утверждение — логичных, с фактами и без эмоций. '
            f'Нумеруй:\n\n{truncate(text, 2000)}',
            system='Ты — мастер дебатов.',
        )
        await _finish(msg, _ai_result('⚔️ Контраргументы', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!tr(?:\s+([a-z]{2}))?$', func=owner_filter))
async def tr_cmd(e):
    lang = (e.pattern_match.group(1) or 'ru').lower()
    text, err = await _edit_target(e)
    if err:
        await respond(e, ui.err(err, title='Перевод'))
        return
    msg = await _status(e, f'⏳ Перевожу на {lang}...')
    try:
        answer, prov = await _gen(
            f'Переведи на язык с кодом {lang}. Только перевод, без пояснений:\n\n'
            f'{truncate(text, 2500)}',
            system='Ты — профессиональный переводчик.',
        )
        await _finish(msg, _ai_result(f'🌐 Перевод · {lang}', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    db.bump_stat('cmds')


# ────────────────────────────────────────────────────────────
# Команды: медиа (OCR / TTS / кружок)
# ────────────────────────────────────────────────────────────

@client.on(events.NewMessage(pattern=r'!ocr$', func=owner_filter))
async def ocr_cmd(e):
    if not e.reply_to_msg_id:
        await respond(e, ui.usage('!ocr (ответом на картинку)', title='Распознавание текста'))
        return
    replied = await e.get_reply_message()
    if not replied or not replied.media:
        await respond(e, ui.err('В ответном сообщении нет картинки.', title='OCR'))
        return
    msg = await _status(e, '⏳ Распознаю текст...')
    os.makedirs(MEDIA_DIR, exist_ok=True)
    path = os.path.join(MEDIA_DIR, f'ai_ocr_{int(time.time() * 1000)}')
    downloaded = None
    try:
        downloaded = await replied.download_media(file=path)
        if not downloaded:
            await _finish(msg, '❌ Не удалось скачать картинку.', parse_mode=None)
            return
        try:
            size = os.path.getsize(downloaded)
            if size > 15 * 1024 * 1024:
                await _finish(msg, '❌ Картинка больше 15 МБ.', parse_mode=None)
                return
            with open(downloaded, 'rb') as f:
                image = f.read()
        except OSError as ex:
            await _finish(msg, f'❌ Ошибка чтения файла: {ex}', parse_mode=None)
            return
        answer, prov = await _gen(
            'Распознай весь текст с изображения. Если текста нет — так и напиши. '
            'Верни только распознанный текст.',
            system='Ты — OCR-движок.',
            image=image,
        )
        await _finish(msg, _ai_result('📄 Распознанный текст', answer, prov))
    except AIError as ex:
        await _finish(msg, f'❌ {ex}', parse_mode=None)
    except Exception as ex:
        logger.warning(f'ocr: {ex}')
        await _finish(msg, f'❌ Ошибка OCR: {ex}', parse_mode=None)
    finally:
        for p in (path, downloaded):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!tts(?:\s+(.+))?$', func=owner_filter))
async def tts_cmd(e):
    text = (e.pattern_match.group(1) or '').strip()
    if not text:
        text, err = await _edit_target(e)
        if err:
            await respond(e, ui.err(err, title='Озвучка'))
            return
    if len(text) > 4000:
        await respond(e, ui.err('Текст длиннее 4000 символов — сократи.', title='Озвучка'))
        return
    msg = await _status(e, '⏳ Озвучиваю...')
    stamp = int(time.time() * 1000)
    mp3 = os.path.join(tempfile.gettempdir(), f'ai_tts_{stamp}.mp3')
    ogg = os.path.join(tempfile.gettempdir(), f'ai_tts_{stamp}.ogg')
    try:
        try:
            import edge_tts
        except ImportError:
            await _finish(msg, '❌ edge-tts не установлен: `pip install edge-tts`', parse_mode=None)
            return
        await edge_tts.Communicate(text, AI_TTS_VOICE).save(mp3)
        if not os.path.exists(mp3):
            await _finish(msg, '❌ Не удалось синтезировать голос.', parse_mode=None)
            return
        ffmpeg = shutil.which('ffmpeg')
        voice = False
        path = mp3
        if ffmpeg:
            proc = await asyncio.to_thread(
                subprocess.run,
                [ffmpeg, '-y', '-i', mp3, '-c:a', 'libopus', '-b:a', '48k',
                 '-ar', '48000', ogg],
                capture_output=True, timeout=120,
            )
            if proc.returncode == 0 and os.path.exists(ogg):
                path, voice = ogg, True
        await client.send_file(e.chat_id, path, voice_note=voice, reply_to=getattr(msg, 'id', None))
        try:
            await msg.delete()
        except Exception:
            pass
        logger.info(f'🎙 AI TTS → {e.chat_id}')
    except Exception as ex:
        logger.warning(f'tts: {ex}')
        await _finish(msg, f'❌ Ошибка TTS: {ex}', parse_mode=None)
    finally:
        for p in (mp3, ogg):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
    db.bump_stat('cmds')


@client.on(events.NewMessage(pattern=r'!circle$', func=owner_filter))
async def circle_cmd(e):
    if not e.reply_to_msg_id:
        await respond(e, ui.usage('!circle (ответом на видео/гифку)', title='Кружочек'))
        return
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        await respond(e, ui.err('ffmpeg не установлен — кружочек недоступен.', title='Кружочек'))
        return
    replied = await e.get_reply_message()
    if not replied or not replied.media:
        await respond(e, ui.err('В ответном сообщении нет медиа.', title='Кружочек'))
        return
    msg = await _status(e, '⏳ Конвертирую в кружочек...')
    os.makedirs(MEDIA_DIR, exist_ok=True)
    stamp = int(time.time() * 1000)
    src = os.path.join(MEDIA_DIR, f'ai_circle_src_{stamp}')
    out = os.path.join(MEDIA_DIR, f'ai_circle_{stamp}.mp4')
    downloaded = None
    try:
        downloaded = await replied.download_media(file=src)
        if not downloaded:
            await _finish(msg, '❌ Не удалось скачать медиа.', parse_mode=None)
            return
        base = [ffmpeg, '-y', '-t', '60', '-i', downloaded,
                '-vf', "crop='min(iw,ih)':min(iw,ih),scale=512:512,setsar=1",
                '-pix_fmt', 'yuv420p', '-an']
        encoders = (
            ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '28'],
            ['-c:v', 'libopenh264', '-b:v', '900k'],
            ['-c:v', 'mpeg4', '-q:v', '5'],
        )
        last_err = ''
        ok = False
        for enc in encoders:
            proc = await asyncio.to_thread(
                subprocess.run,
                base + enc + ['-movflags', '+faststart', out],
                capture_output=True, timeout=180,
            )
            if proc.returncode == 0 and os.path.exists(out):
                ok = True
                break
            last_err = (proc.stderr or b'').decode('utf-8', errors='replace')[-300:]
            try:
                os.remove(out)
            except OSError:
                pass
        if not ok:
            await _finish(msg, f'❌ Конвертация не удалась: {last_err}', parse_mode=None)
            return
        await client.send_file(e.chat_id, out, video_note=True, reply_to=getattr(msg, 'id', None))
        try:
            await msg.delete()
        except Exception:
            pass
    except Exception as ex:
        logger.warning(f'circle: {ex}')
        await _finish(msg, f'❌ Ошибка: {ex}', parse_mode=None)
    finally:
        for p in (src, out, downloaded):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
    db.bump_stat('cmds')

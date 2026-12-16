# Команды бота

Этот файл сгенерирован из `help_data.py` скриптом `scripts/gen_readme_commands.py`. Не правьте его вручную — меняйте `help_data.py` и перегенерируйте.


## Основные

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!sleep` | Включить автоответчик | !sleep | !sleep |
| `!wake` | Выключить автоответчик | !wake | !wake |
| `!setreply` | Установить текст ответа | !setreply [@user\|ID\|default] [текст] | !setreply @username Привет |
| `!status` | Полный статус: режимы, слежка, шаг опроса ONWATCH | !status | !status |
| `!time` | Текущее время и дата | !time | !time |
| `!ping` | Проверить задержку | !ping | !ping |
| `!id` | ID чата / пользователя | !id [@username\|ID] | !id |
| `!info` | Информация о боте | !info | !info |
| `!menu` | Меню с кнопками в этом чате (Telegram Business) | !menu | !menu |
| `!restart` | Перезапустить бота | !restart | !restart |
| `!ghost` | Ghost-режим (автоудаление команд) | !ghost | !ghost |
| `!resetdata` | Сбросить все данные ⚠️ (нужно подтверждение) | !resetdata confirm | !resetdata confirm |

## Онлайн и слежка

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!onwatch` | Караулить появление в сети и прислать текст | !onwatch [-m] @user\|ID <текст> | !onwatch -m 12345 *привет* |
| `!onwatchlist` | Список треков: статус цели и время уведомления | !onwatchlist | !onwatchlist |
| `!onwatchstatus` | Детали трека: статус, последний выход, кулдаун, ошибки, причина простоя | !onwatchstatus @user\|ID | !onwatchstatus @username |
| `!onwatchlog` | История сессий: когда заходил и сколько был | !onwatchlog @user\|ID [7d\|12h\|30m] | !onwatchlog @username 7d |
| `!unonwatch` | Снять отслеживание | !unonwatch @user\|ID | !unonwatch @username |
| `!pmwatch` | Где выключена слежка за удалениями/правками ЛС | !pmwatch [mute\|unmute] @user\|ID | !pmwatch mute @username |

## AI-помощник

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!summary` | Выжимка переписки в 3 предложениях | !summary @ник [n] | !summary @username 50 |
| `!vibe` | Настроение: шкалы, цитаты-доказательства, динамика и советы | !vibe @ник | !vibe @username |
| `!liar` | Противоречия: цитаты с датами, достоверность, вопросы | !liar @ник | !liar @username |
| `!promises` | Обещания: невыполненные помнятся между перезапусками | !promises @ник \| !promises done <id> \| !promises all | !promises @username |
| `!mediation` | План примирения с готовыми формулировками | !mediation @ник [мягко\|жёстко] | !mediation @username мягко |
| `!reality` | Отделяет факты-цитаты от интерпретаций | !reality @ник | !reality @username |
| `!roles` | Роли участников чата с уверенностью в процентах | !roles @ник\|ID\|чат | !roles @username |
| `!sync` | Сохранить историю переписки в базу для AI | !sync @ник [кол-во] | !sync @username 200 |
| `!fact` | Добавить/очистить факты о человеке | !fact @ник текст \| !fact clear @ник | !fact @username любит кофе |
| `!facts` | Показать факты о человеке | !facts @ник | !facts @username |
| `!rewrite` | Переписать текст в заданном стиле | !rewrite [стиль] | !rewrite официально |
| `!fix` | Исправить грамматику и раскладку | !fix [текст] | !fix ghbdtn |
| `!factcheck` | Проверить факты и нестыковки в тексте | !factcheck | !factcheck |
| `!args` | Три контраргумента на утверждение | !args | !args |
| `!tr` | Перевести текст через AI | !tr [код языка] | !tr en |
| `!ocr` | Распознать текст с картинки | !ocr (ответом на изображение) | !ocr |
| `!tts` | Озвучить текст голосовым сообщением | !tts [текст] | !tts Привет |
| `!circle` | Сделать видео-кружочек из видео/гифки | !circle (ответом на медиа) | !circle |
| `!auto` | AI-автоответчик на пользователя (копирует вашу манеру) | !auto @ник on\|off [кто он] | !auto @username on коллега |
| `!style` | Источник манеры речи для автоответчика | !style @чат on [N] \| !style off | !style @chat on 60 |
| `!prompt` | Присылать 3 варианта ответа вместо автоответа | !prompt @ник on\|off | !prompt @username on |
| `!blacklist` | Запретить AI-автоответчик для пользователя | !blacklist [@ник] | !blacklist @username |
| `!whitelist` | Разрешить AI-автоответчик только этим людям | !whitelist [@ник] | !whitelist @username |
| `!quest` | Интерактивный квест в ЛС с кнопками | !quest начать \| !quest <действие> \| !quest стоп | !quest начать |
| `!helpai` | Справка по AI-командам | !helpai [раздел\|all] | !helpai all |

## Заметки и TODO

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!save` | Сохранить значение по ключу (или медиа из ответа) | !save <ключ> <значение> \| !save (ответом на медиа) | !save пароль 12345 |
| `!get` | Получить значение по ключу | !get <ключ> | !get пароль |
| `!del` | Удалить значение по ключу | !del <ключ> | !del пароль |
| `!list` | Список всех сохранённых данных | !list | !list |
| `!find` | Поиск по сохранённым данным и заметкам | !find <слово> | !find пароль |
| `!note` | Сохранить заметку | !note <название> <текст> | !note Идея Купить молоко |
| `!getnote` | Получить заметку | !getnote <название> | !getnote Идея |
| `!delnote` | Удалить заметку | !delnote <название> | !delnote Идея |
| `!notes` | Список всех заметок | !notes | !notes |
| `!todo` | Добавить задачу | !todo <текст> | !todo Купить молоко |
| `!todos` | Список всех задач | !todos | !todos |
| `!done` | Отметить задачу выполненной | !done <номер> | !done 1 |
| `!undone` | Снять отметку выполнения | !undone <номер> | !undone 1 |
| `!deltodo` | Удалить задачу | !deltodo <номер> | !deltodo 1 |

## Сообщения

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!type` | Печать текста с эффектом | !type [fast\|slow\|matrix\|glitch] [текст] | !type slow Привет |
| `!echo` | Отправить сообщение | !echo [текст] | !echo Тест |
| `!bold` | Жирный текст | !bold [текст] | !bold Важно |
| `!italic` | Курсивный текст | !italic [текст] | !italic Цитата |
| `!mono` | Моноширинный текст | !mono [текст] | !mono code |
| `!clean` | Удалить свои N сообщений | !clean [n] | !clean 5 |
| `!purge` | Удалить любые N сообщений | !purge [n] | !purge 10 |
| `!spam` | Спам N сообщений | !spam [n] [текст] | !spam 5 Привет |
| `!forward` | Переслать сообщение в чат | !forward [@user\|ID] | !forward -100123456789 |
| `!pin` | Закрепить сообщение | !pin | !pin |
| `!unpin` | Открепить сообщение | !unpin | !unpin |
| `!copyall` | Копировать N сообщений в чат | !copyall [n] [@user\|ID] | !copyall 50 -100123456789 |
| `!react` | Поставить реакцию | !react [эмодзи] | !react 👍 |

## Утилиты

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!calc` | Калькулятор | !calc [выражение] | !calc 2+2*2 |
| `!remind` | Напоминание | !remind [сек] [текст] | !remind 60 Поставить чайник |
| `!search` | Поиск в Wikipedia, вебе (DuckDuckGo) или новостях | !search [web\|news] [запрос] | !search Пушкин |
| `!shorten` | Сократить ссылку | !shorten [url] | !shorten https://example.com |
| `!weather` | Текущая погода в городе | !weather [город] | !weather Moscow |
| `!translate` | Переводчик (Google) | !translate [код_языка] [текст] | !translate en Привет |
| `!trhelp` | Список кодов языков для !translate | !trhelp | !trhelp |
| `!base64` | Base64 кодирование/декодирование | !base64 encode\|decode [текст] | !base64 encode Привет |
| `!hash` | Хэши (MD5/SHA) | !hash [текст] | !hash password |
| `!morse` | Азбука Морзе | !morse [текст] | !morse SOS |
| `!caesar` | Шифр Цезаря | !caesar encode\|decode [сдвиг] [текст] | !caesar encode 3 Привет |
| `!vigenere` | Шифр Виженера | !vigenere encode\|decode [ключ] [текст] | !vigenere encode key Привет |
| `!password` | Генератор паролей | !password [длина] [simple] | !password 20 |
| `!qr` | Сгенерировать QR-код | !qr [текст] | !qr https://example.com |
| `!uuid` | Генератор UUID | !uuid | !uuid |
| `!color` | Образец цвета + Hex/RGB | !color [#HEX или R,G,B] | !color #FF0000 |
| `!ascii` | ASCII коды символов | !ascii [текст] | !ascii Hello |
| `!write` | Написать в ЛС: markdown — **жирный**, *курсив* / __курсив__, ~~зачёркнутый~~, \|\|спойлер\|\|, `код`, [ссылка](url); внизу — подпись бота | !write @user\|ID [текст] | !write @durov **привет** \|\|секрет\|\| |

## Загрузка медиа

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!ytshow` | Скачать видео с YouTube | !ytshow <URL> [качество] | !ytshow https://youtu.be/... 720 |
| `!dl` | Скачать видео (YouTube / Instagram / TikTok) | !dl <URL> \| !dl (ответом на ссылку) | !dl https://www.tiktok.com/@user/video/... |
| `!playlist` | Скачать плейлист YouTube | !playlist <URL> [кол-во] \| [start-end] | !playlist https://youtube.com/playlist?list=... 5 |
| `!audio` | Скачать аудио с YouTube | !audio <URL> [128\|192\|320] [voice\|file] | !audio https://youtu.be/... 192 voice |
| `!sub` | Скачать субтитры с YouTube | !sub <URL> [язык] | !sub https://youtu.be/... ru |
| `!ytupdate` | Обновить yt-dlp вручную | !ytupdate | !ytupdate |

## Стелс-режимы

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!cover` | Игнор всех команд кроме !cover off | !cover [on\|off] | !cover on |
| `!silent` | Бот молчит в ЛС | !silent [on\|off] | !silent on |
| `!shadow` | Автоудаление ответов через N сек | !shadow [сек] | !shadow 10 |
| `!lock` | Отвечать только контактам | !lock [on\|off] | !lock on |
| `!mute` | Игнорировать все ЛС | !mute [on\|off] | !mute on |
| `!typing` | Показывать «печатает…» перед ответом | !typing [on\|off] | !typing on |
| `!autodel` | Автоудаление всех исходящих сообщений | !autodel [on\|off] [сек] | !autodel on 10 |
| `!delay` | Задержка перед автоответом (симуляция человека) | !delay [сек] | !delay 3 |
| `!readreceipt` | Отмечать прочитанными только ЛС из белого списка | !readreceipt [on\|off\|add\|del @user\|ID\|list\|clear] | !readreceipt add @username |
| `!status_reset` | Сбросить все стелс-режимы | !status_reset | !status_reset |

## Профиль

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!me` | Мой профиль | !me | !me |
| `!avatar` | Получить аватарку | !avatar [@username\|ID] | !avatar |
| `!name` | Сменить имя | !name [имя] | !name НовоеИмя |
| `!lastname` | Сменить фамилию | !lastname [фамилия] | !lastname Иванов |
| `!bio` | Обновить «о себе» | !bio [текст] | !bio Люблю котиков |
| `!whois` | Информация о пользователе | !whois @username\|ID | !whois @durov |
| `!username_check` | Проверить занятость username | !username_check @username\|ID | !username_check @test |

## Информация о чате

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!chatinfo` | Информация о чате | !chatinfo | !chatinfo |
| `!members` | Количество участников | !members | !members |
| `!admins` | Список администраторов | !admins | !admins |
| `!top` | Топ активных пользователей | !top [n] | !top 100 |
| `!bots` | Список ботов в чате | !bots | !bots |

## AFK

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!afk` | Включить AFK-режим | !afk [причина] | !afk Сплю |
| `!unafk` | Выключить AFK-режим | !unafk | !unafk |

## Безопасность

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!sudo` | Управление sudo-пользователями | !sudo [on\|off] @username\|ID | !sudo on @durov |
| `!watch` | Мониторинг новых сессий аккаунта | !watch [on\|off] | !watch on |
| `!check_email` | Проверить email на утечки | !check_email <email> | !check_email test@example.com |
| `!protect` | Детектор пропавших чатов | !protect [on\|off] | !protect on |

## Игры и развлечения

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!dice` | Кинуть кубик | !dice | !dice |
| `!dart` | Кинуть дротик | !dart | !dart |
| `!basket` | Бросить мяч | !basket | !basket |
| `!football` | Удар по мячу | !football | !football |
| `!bowling` | Боулинг | !bowling | !bowling |
| `!casino` | Игровой автомат | !casino | !casino |
| `!coin` | Подбросить монетку | !coin | !coin |
| `!rand` | Случайное число | !rand [a] [b] | !rand 1 100 |
| `!8ball` | Магический шар | !8ball [вопрос] | !8ball Сегодня будет удача? |
| `!rps` | Камень-ножницы-бумага | !rps [к/н/б] | !rps камень |
| `!slot` | Слот-машина | !slot | !slot |
| `!lucky` | Индекс удачи | !lucky | !lucky |
| `!choose` | Случайный выбор | !choose [вар1, вар2] | !choose пицца, суши |
| `!quiz` | Викторина | !quiz | !quiz |

## RP-команды

| Команда | Описание | Синтаксис | Пример |
|---------|----------|-----------|--------|
| `!rphelp` | Список RP-команд | !rphelp | !rphelp |

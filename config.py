import difflib
import logging
import logging.handlers
import os

from dotenv import load_dotenv

load_dotenv()


def _log_level(raw):
    name = (raw or 'INFO').strip().upper()
    return getattr(logging, name, logging.INFO)


LOG_LEVEL = (os.environ.get('LOG_LEVEL') or 'INFO').strip().upper()
logging.basicConfig(level=_log_level(LOG_LEVEL),
                    format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def _int_env(name, default):
    """Целое из переменной окружения; при ошибке — значение по умолчанию."""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == '':
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(f"{name}={raw!r} — не целое число, использую {default}")
        return default

# Корень проекта: им пользуются блокировка экземпляра и пути к cookies,
# чтобы не зависеть от текущей рабочей директории процесса.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCK_PATH = os.path.join(BASE_DIR, 'bot.lock')
# Лог пишется в файл с ротацией (см. setup_file_logging), чтобы история
# не пропадала после перезапуска на хостинге.
LOG_FILE = os.environ.get('LOG_FILE') or os.path.join(BASE_DIR, 'logs', 'bot.log')

API_ID = os.environ.get('API_ID')
API_HASH = os.environ.get('API_HASH')
PORT = _int_env('PORT', 8080)
HOST = os.environ.get('HOST', '0.0.0.0')
STRING_SESSION = os.environ.get('STRING_SESSION')
OWNER_ID_RAW = os.environ.get('OWNER_ID')
MEDIA_DIR = os.environ.get('MEDIA_DIR', './media')
# Путь к базе. Вынесен в конфиг, чтобы тесты могли подставить временный файл.
# Относительный путь считается от корня проекта, а не от текущей папки
# процесса: иначе при запуске из другой директории открывалась новая пустая БД.
_DB_PATH_RAW = (os.environ.get('DB_PATH') or 'userbot.db').strip() or 'userbot.db'
DB_PATH = (_DB_PATH_RAW if os.path.isabs(_DB_PATH_RAW)
           else os.path.join(BASE_DIR, _DB_PATH_RAW))

# Все переменные окружения, которые читает проект. Нужны для warn_unknown_env:
# опечатка в .env иначе молча даёт значение по умолчанию.
KNOWN_ENV_KEYS = frozenset({
    'API_ID', 'API_HASH', 'OWNER_ID', 'STRING_SESSION',
    'PORT', 'HOST', 'WEB_TOKEN', 'LOG_FILE', 'LOG_LEVEL', 'DB_PATH',
    'MEDIA_DIR', 'MAX_FILE_SIZE_MB', 'BOT_LANG', 'UPDATE_YTDLP',
    'NOTIFY_BOT_TOKEN', 'NOTIFY_CHAT_ID', 'NOTIFY_ONLINE_WATCH',
    'NOTIFY_SESSIONS', 'NOTIFY_PROTECT', 'NOTIFY_PM_DELETE', 'NOTIFY_PM_EDIT',
    'NOTIFY_PM_MEDIA', 'NOTIFY_ERRORS',
    'ONWATCH_MIN_INTERVAL', 'ONWATCH_FIRE_COOLDOWN', 'ONWATCH_REENTRY_MIN_GAP',
    'GEMINI_API_KEY', 'GEMINI_MODEL', 'GEMINI_FALLBACK_MODELS',
    'OPENROUTER_API_KEY', 'OPENROUTER_MODEL', 'AI_TEMPERATURE',
    'AI_MAX_HISTORY', 'AI_AUTO_COOLDOWN', 'AI_TTS_VOICE',
    'AI_HISTORY_PER_PEER', 'AI_HISTORY_TOTAL', 'AI_REACTIONS',
    'PROXY', 'PROXY_LIST', 'YOUTUBE_COOKIES', 'COOKIES_B64',
})


def setup_file_logging(path=None):
    """Добавить запись логов в файл с ротацией (5 МБ × 3 файла).

    Вызывается при запуске бота, а не при импорте: тесты и линтеры не
    должны создавать logs/ в проекте. Возвращает True, если обработчик
    добавлен."""
    target = path or LOG_FILE
    root = logging.getLogger()
    for h in root.handlers:
        if isinstance(h, logging.handlers.RotatingFileHandler) and \
                getattr(h, 'baseFilename', None) == os.path.abspath(target):
            return True
    try:
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            target, maxBytes=5 * 1024 * 1024, backupCount=3, encoding='utf-8')
    except OSError as ex:
        logger.warning(f"Не удалось открыть лог-файл {target}: {ex}")
        return False
    handler.setFormatter(logging.Formatter(
        '%(asctime)s - %(levelname)s - %(name)s - %(message)s'))
    handler.setLevel(_log_level(LOG_LEVEL))
    root.addHandler(handler)
    return True


def warn_unknown_env(env_path=None):
    """Предупредить о неизвестных ключах в .env и возможных опечатках.

    Читает только имена ключей (значения не логируются). Возвращает
    список предупреждений — удобно проверять в тестах."""
    path = env_path or os.path.join(BASE_DIR, '.env')
    warnings = []
    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            lines = f.readlines()
    except OSError:
        return warnings
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key = line.split('=', 1)[0].strip()
        if not key or key.startswith('export '):
            key = key[len('export '):].strip() if key.startswith('export ') else key
        if not key or key in KNOWN_ENV_KEYS:
            continue
        close = difflib.get_close_matches(key, KNOWN_ENV_KEYS, n=1, cutoff=0.7)
        if close:
            msg = f".env: неизвестная переменная {key} — возможно, опечатка, имелось в виду {close[0]}"
        else:
            msg = f".env: неизвестная переменная {key} — бот её не использует"
        warnings.append(msg)
        logger.warning(msg)
    return warnings

def validate_config():
    """Проверка обязательных секретов при запуске, а не при импорте.

    Импорт модулей (тесты, линтеры, генерация документации) не должен
    падать только из-за отсутствия .env. Настоящий запуск бота вызывает
    эту функцию до подключения к Telegram.
    """
    errors = []
    if not API_ID or not str(API_ID).strip().isdigit():
        errors.append('API_ID — числовой ID приложения из my.telegram.org')
    if not API_HASH or not str(API_HASH).strip():
        errors.append('API_HASH — hash приложения из my.telegram.org')
    if not OWNER_ID_RAW or not str(OWNER_ID_RAW).strip().lstrip('-').isdigit():
        errors.append('OWNER_ID — Telegram ID владельца')
    if errors:
        raise ValueError(
            'Неверная конфигурация. Укажите в .env: ' + '; '.join(errors)
        )
    warn_unknown_env()


try:
    OWNER_ID = int(OWNER_ID_RAW) if OWNER_ID_RAW else 0
except (TypeError, ValueError):
    OWNER_ID = 0

PROXY = os.environ.get('PROXY')
PROXY_LIST = [p.strip() for p in os.environ.get('PROXY_LIST', '').split(',') if p.strip()]

MAX_COOLDOWN_ENTRIES = 500
# Лимит отправки: для user-аккаунтов Telegram — до 4 ГБ
MAX_FILE_SIZE_MB = _int_env('MAX_FILE_SIZE_MB', 4096)

# Язык ответов бота: ru (по умолчанию) | en — см. helpers.t()
BOT_LANG = (os.environ.get('BOT_LANG') or 'ru').strip().lower()

# Минимальный шаг опроса ONWATCH для «горячих» целей (сек). Опрос идёт
# батчем (один GetUsers-запрос на все созревшие цели), поэтому 1с — безопасно:
# короткие сессии («вышла на 2 секунды») не должны теряться между опросами.
# Ниже 1с опускать нет смысла (FloodWait и лишний трафик).
def _clamp_interval(raw, default, low, high):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


WATCH_MIN_INTERVAL = _clamp_interval(
    os.environ.get('ONWATCH_MIN_INTERVAL'), 1.0, 1.0, 30.0)

# Строгий режим ONWATCH: уведомление при КАЖДОМ входе в сеть.
# Сессия разрывается по любому наблюдённому exit, поэтому обычный кулдаун
# нужен только против дребезга статуса внутри одной сессии. После реального
# выхода действует минимальный зазор (чтобы event и поллер не дали дубль).
WATCH_FIRE_COOLDOWN = _clamp_interval(
    os.environ.get('ONWATCH_FIRE_COOLDOWN'), 3.0, 0.0, 120.0)
WATCH_REENTRY_MIN_GAP = _clamp_interval(
    os.environ.get('ONWATCH_REENTRY_MIN_GAP'), 1.0, 0.0, 30.0)

# ===== EXTERNAL NOTIFY BOT =====
NOTIFY_BOT_TOKEN = os.environ.get('NOTIFY_BOT_TOKEN')
NOTIFY_CHAT_ID = os.environ.get('NOTIFY_CHAT_ID')


def _bool(v, default=False):
    if v is None:
        return default
    return str(v).strip().lower() in ('1', 'true', 'yes', 'on', 'y')


NOTIFY_ONLINE_WATCH = _bool(os.environ.get('NOTIFY_ONLINE_WATCH'), True)
NOTIFY_SESSIONS = _bool(os.environ.get('NOTIFY_SESSIONS'), True)
NOTIFY_PROTECT = _bool(os.environ.get('NOTIFY_PROTECT'), True)
NOTIFY_PM_DELETE = _bool(os.environ.get('NOTIFY_PM_DELETE'), True)
NOTIFY_PM_EDIT = _bool(os.environ.get('NOTIFY_PM_EDIT'), True)
# сохранение медиа по реплаю/удалению — отдельный флаг (раньше висел
# на NOTIFY_PM_DELETE и ломался вместе с ним)
NOTIFY_PM_MEDIA = _bool(os.environ.get('NOTIFY_PM_MEDIA'), True)
NOTIFY_ERRORS = _bool(os.environ.get('NOTIFY_ERRORS'), True)

# Токен веб-панели /stats: задан — доступ по заголовку X-Token
# (в URL токен не принимаем, чтобы он не попадал в логи);
# пуст — только с localhost.
WEB_TOKEN = os.environ.get('WEB_TOKEN', '').strip()

# ===== AI =====
# Основной провайдер — Gemini (REST, без устаревшего SDK), резервный —
# OpenRouter. Ключи необязательны: без них AI-команды отвечают понятной
# ошибкой, а остальной бот работает как раньше.
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-2.5-flash').strip()
GEMINI_FALLBACK_MODELS = tuple(
    m.strip() for m in os.environ.get('GEMINI_FALLBACK_MODELS', 'gemini-2.0-flash').split(',')
    if m.strip()
)
OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY', '').strip()
OPENROUTER_MODEL = os.environ.get('OPENROUTER_MODEL', 'deepseek/deepseek-chat:free').strip()
try:
    AI_TEMPERATURE = float(os.environ.get('AI_TEMPERATURE', '0.9'))
except (TypeError, ValueError):
    AI_TEMPERATURE = 0.9
AI_TTS_VOICE = os.environ.get('AI_TTS_VOICE', 'ru-RU-SvetlanaNeural').strip()
AI_MAX_HISTORY = _int_env('AI_MAX_HISTORY', 200)
# Сколько секунд не отвечать одному собеседнику повторно (анти-флуд)
AI_AUTO_COOLDOWN = _int_env('AI_AUTO_COOLDOWN', 15)
# Настроен ли хотя бы один провайдер: без ключей не копим историю ЛС.
AI_ENABLED = bool(GEMINI_API_KEY or OPENROUTER_API_KEY)
# Анализ эмодзи-реакций в ЛС (короткий опрос каждые ~25 с)
AI_REACTIONS = _bool(os.environ.get('AI_REACTIONS'), True)
# Ретеншн AI-истории читает storage.py из AI_HISTORY_PER_PEER / AI_HISTORY_TOTAL
# напрямую, чтобы тесты хранилища не зависели от обязательных API_ID/OWNER_ID.

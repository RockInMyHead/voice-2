import asyncio
import base64
import json
import logging
import os
import signal
import struct
import time
from typing import Optional

import websockets
from websockets.server import WebSocketServerProtocol
import httpx
import webrtcvad
from langdetect import detect

from vosk import Model, KaldiRecognizer, SetLogLevel

# Настройка логирования
logger = logging.getLogger("ws")
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

# Оптимизация event loop для Linux
try:
    import uvloop
    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
except ImportError:
    pass  # uvloop не доступен, используем стандартный asyncio

SetLogLevel(-1)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "2700"))
MODEL_PATH = os.getenv("MODEL_PATH", "/Users/artembutko/Desktop/VS/models/vosk-model-small-ru-0.22")
DEFAULT_SAMPLE_RATE = int(os.getenv("SAMPLE_RATE", "16000"))

# LLM API configuration (OpenAI by default)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")  # openai, deepseek, or other
LLM_API_KEY = os.getenv("LLM_API_KEY")
if not LLM_API_KEY:
    raise RuntimeError("LLM_API_KEY is not set")

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com")
OPENAI_BASE_URL = LLM_BASE_URL  # Для совместимости с кодом
OPENAI_API_KEY = LLM_API_KEY  # Для совместимости с кодом
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-3.5-turbo")
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "160"))
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.3"))

# TTS настройки
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "local")  # local (silero) or openai
TTS_BASE_URL = os.getenv("TTS_BASE_URL", "http://127.0.0.1:8002")
TTS_API_KEY = os.getenv("TTS_API_KEY")  # для внешних API
TTS_MODEL = os.getenv("TTS_MODEL", "silero_ru")
TTS_VOICE = os.getenv("TTS_VOICE", "eugene")
TTS_SPEED = float(os.getenv("TTS_SPEED", "0.93"))
TTS_EMOTION = os.getenv("TTS_EMOTION", "neutral")
TTS_PAUSE = float(os.getenv("TTS_PAUSE", "0.12"))
TTS_TIMEOUT = float(os.getenv("TTS_TIMEOUT", "10"))

# Бинарный протокол аудио
MIME_WAV = 1
AUDIO_MAGIC = b"AUD0"

# Health check настройки
HEALTH_PORT = int(os.getenv("HEALTH_PORT", "8081"))

# VAD и endpointing параметры
FRAME_MS = int(os.getenv("FRAME_MS", "20"))          # 10/20/30 ms
VAD_MODE = int(os.getenv("VAD_MODE", "2"))           # 0..3 (0 мягкий, 3 агрессивный)
EARLY_PAUSE_MS = int(os.getenv("EARLY_PAUSE_MS", "350"))   # короткая пауза -> можно стартовать ответ
FINAL_PAUSE_MS = int(os.getenv("FINAL_PAUSE_MS", "1100"))  # длинная пауза -> конец фразы
STABLE_MS = int(os.getenv("STABLE_MS", "350"))            # partial не менялся -> устойчив
PARTIAL_RATE_LIMIT_MS = int(os.getenv("PARTIAL_RATE_LIMIT_MS", "200"))  # не чаще 5 раз/сек
MIN_WORDS_EARLY = int(os.getenv("MIN_WORDS_EARLY", "3"))
MIN_CHARS_EARLY = int(os.getenv("MIN_CHARS_EARLY", "12"))
RESTART_DEBOUNCE_MS = int(os.getenv("RESTART_DEBOUNCE_MS", "1200"))  # чтобы не стартовать на мусоре

# Глобальный HTTP клиент для DeepSeek (keep-alive)
_deepseek_http: httpx.AsyncClient | None = None

# Глобальный HTTP клиент для TTS (keep-alive)
_tts_http: httpx.AsyncClient | None = None

# Опционально: ограничить Origin (продовая гигиена)
ALLOWED_ORIGINS = set(
    o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()
)

# Чтобы event loop не “умирал” на CPU-bound декодинге, гоняем декод в thread pool
DECODE_IN_THREAD = os.getenv("DECODE_IN_THREAD", "1") == "1"

print(f"[boot] loading model: {MODEL_PATH}")
MODEL = Model(MODEL_PATH)
print("[boot] model loaded")


def build_llm_payload(question: str) -> dict:
    """Строит payload для OpenAI API с оптимизациями для скорости"""
    return {
        "model": OPENAI_MODEL,
        "messages": [
            {"role": "system", "content": "Отвечай кратко и по делу. 1-2 предложения. Без рассуждений."},
            {"role": "user", "content": question},
        ],
        "max_tokens": MAX_TOKENS,
        "temperature": TEMPERATURE,
        "stream": True,  # ВКЛЮЧАЕМ STREAMING для минимального TTFT
    }

async def init_openai_http():
    """Инициализирует глобальный HTTP клиент для OpenAI с keep-alive"""
    global _deepseek_http
    if _deepseek_http is None:
        _deepseek_http = httpx.AsyncClient(
            base_url=OPENAI_BASE_URL,
            headers={
                "Authorization": f"Bearer {OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(30.0, connect=5.0),
            http2=True,
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=60.0,
            ),
        )

async def close_openai_http():
    """Закрывает глобальный HTTP клиент для OpenAI"""
    global _deepseek_http
    if _deepseek_http is not None:
        await _deepseek_http.aclose()
        _deepseek_http = None

# TTS HTTP клиент для внешних API
_tts_api_http: httpx.AsyncClient | None = None

async def init_tts_api_http():
    """Инициализирует HTTP клиент для внешних TTS API"""
    global _tts_api_http
    if _tts_api_http is None:
        _tts_api_http = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            http2=True,
            limits=httpx.Limits(
                max_connections=50,
                max_keepalive_connections=20,
                keepalive_expiry=60.0,
            ),
        )

async def close_tts_api_http():
    """Закрывает HTTP клиент для внешних TTS API"""
    global _tts_api_http
    if _tts_api_http is not None:
        await _tts_api_http.aclose()
        _tts_api_http = None

async def init_tts_http():
    """Инициализирует глобальный HTTP клиент для TTS"""
    global _tts_http
    if _tts_http is None:
        _tts_http = httpx.AsyncClient(
            base_url=TTS_BASE_URL,
            timeout=httpx.Timeout(TTS_TIMEOUT, connect=2.0),
            limits=httpx.Limits(
                max_connections=50,
                max_keepalive_connections=10,
                keepalive_expiry=60.0,
            ),
        )

async def close_tts_http():
    """Закрывает глобальный HTTP клиент для TTS"""
    global _tts_http
    if _tts_http is not None:
        await _tts_http.aclose()
        _tts_http = None

async def health_server():
    """Простой health check сервер без внешних зависимостей"""
    async def handle(reader, writer):
        try:
            # Читаем запрос (минимально)
            data = await reader.read(1024)
            if b"GET" in data and b"/health" in data:
                response = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: text/plain\r\n"
                    b"Content-Length: 2\r\n"
                    b"\r\n"
                    b"ok"
                )
            else:
                response = (
                    b"HTTP/1.1 404 Not Found\r\n"
                    b"Content-Type: text/plain\r\n"
                    b"Content-Length: 9\r\n"
                    b"\r\n"
                    b"not found"
                )
            writer.write(response)
            await writer.drain()
        except Exception as e:
            print(f"[HEALTH] Ошибка: {e}")
        finally:
            writer.close()

    try:
        srv = await asyncio.start_server(handle, "0.0.0.0", HEALTH_PORT)
        print(f"[HEALTH] Сервер запущен на порту {HEALTH_PORT}")
        return srv
    except Exception as e:
        print(f"[HEALTH] Не удалось запустить health сервер: {e}")
        return None

async def openai_stream(question: str):
    """
    Streaming генератор для OpenAI API.
    Yield'ит токены по мере генерации для минимального TTFT.
    """
    print(f"[OPENAI] Начинаем streaming для: '{question}'")
    await init_openai_http()
    assert _deepseek_http is not None

    payload = build_llm_payload(question)
    print(f"[OPENAI] Payload ready, streaming...")

    try:
        async with _deepseek_http.stream("POST", "/v1/chat/completions", json=payload) as r:
            print(f"[OPENAI] Response status: {r.status_code}")
            r.raise_for_status()

            async for line in r.aiter_lines():
                if not line:
                    continue
                if line.startswith(":"):
                    # keep-alive comment, игнорируем
                    continue
                if not line.startswith("data:"):
                    continue

                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    print("[OPENAI] Streaming completed")
                    break

                try:
                    chunk = json.loads(data)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue

                    delta = (choices[0].get("delta") or {})
                    text = delta.get("content")
                    if text:
                        print(f"[OPENAI] Yielding token: '{text}'")
                        yield text
                except json.JSONDecodeError:
                    continue  # игнорируем битые чанки
    except Exception as e:
        print(f"[OPENAI] Error in streaming: {e}")
        raise


def build_recognizer(sample_rate: int, phrase_list: Optional[list] = None, words: bool = False) -> KaldiRecognizer:
    if phrase_list:
        # grammar / phrase list: ограничивает словарь, ускоряет/улучшает в узких доменах
        rec = KaldiRecognizer(MODEL, sample_rate, json.dumps(phrase_list, ensure_ascii=False))
    else:
        rec = KaldiRecognizer(MODEL, sample_rate)
    rec.SetWords(bool(words))
    return rec

def now_ms() -> int:
    """Текущее время в миллисекундах"""
    return int(time.time() * 1000)

def frame_bytes(sample_rate: int, frame_ms: int) -> int:
    """Размер фрейма в байтах для mono PCM16"""
    return int(sample_rate * frame_ms / 1000) * 2

def word_count(text: str) -> int:
    """Количество слов в тексте"""
    return len([w for w in text.strip().split() if w])

def is_meaningful(text: str) -> bool:
    """Проверяет, имеет ли текст достаточный смысл для запуска ответа"""
    t = (text or "").strip()
    return (len(t) >= MIN_CHARS_EARLY) and (word_count(t) >= MIN_WORDS_EARLY)

async def call_with_retry(fn, retries=1, backoff=0.2):
    """Простой retry для сетевых вызовов"""
    for attempt in range(retries + 1):
        try:
            return await fn()
        except (httpx.ConnectError, httpx.TimeoutException) as e:
            if attempt == retries:
                raise
            print(f"[RETRY] Попытка {attempt + 1} не удалась: {e}, ждем {backoff}s")
            await asyncio.sleep(backoff)
            backoff *= 2
        except httpx.HTTPStatusError as e:
            # Не ретраим 4xx ошибки
            if e.response.status_code < 500:
                raise
            if attempt == retries:
                raise
            print(f"[RETRY] Попытка {attempt + 1} не удалась: {e}, ждем {backoff}s")
            await asyncio.sleep(backoff)
            backoff *= 2

def split_for_tts(buf: str) -> tuple[list[str], str]:
    """
    Разбивает буфер текста на чанки для TTS.
    Возвращает (готовые_чанки, остаток_буфера).
    """
    N = 120  # Максимальная длина чанка в символах
    seps = [".", "!", "?", "\n"]

    out = []
    while True:
        cut = -1
        # Ищем ближайший разделитель предложений
        for s in seps:
            idx = buf.find(s)
            if idx != -1:
                cut = idx if cut == -1 else min(cut, idx)

        if cut != -1:
            # Нашли разделитель - отрезаем предложение
            chunk = buf[:cut+1].strip()
            buf = buf[cut+1:].lstrip()
            if chunk:
                out.append(chunk)
            continue

        if len(buf) >= N:
            # Буфер слишком большой - отрезаем по лимиту
            chunk = buf[:N].strip()
            buf = buf[N:].lstrip()
            if chunk:
                out.append(chunk)
            continue

        break

    return out, buf

class TTSBackend:
    """Backend для работы с TTS API"""

    def __init__(self):
        self.cache: dict[str, bytes] = {}

    async def warmup_ack(self):
        """Прогреваем и кешируем ACK фразы для быстрого ответа"""
        self.ack_texts = (
            "Понимаю о чем речь.", "Давай разберемся.", "Слушаю внимательно.",
            "Продолжаем разговор.", "Я готов.", "Вникаю в суть.",
            "Разбираюсь в вопросе.", "Анализирую информацию.", "Обрабатываю данные.",
            "Изучаю детали.", "Концентрируюсь на теме.", "Воспринимаю информацию.",
            "Осмысливаю вопрос.", "Принимаю к сведению.", "Извлекаю смысл.",
            "Прорабатываю детали.", "Вникаю в контекст.", "Уясняю задачу.",
            "Принимаю запрос.", "Анализирую ситуацию."
        )
        for txt in self.ack_texts:
            try:
                self.cache[txt] = await self.synthesize_wav(txt)
                print(f"[TTS] ACK кеширован: '{txt}' ({len(self.cache[txt])} bytes)")
            except Exception as e:
                print(f"[TTS] Не удалось прогреть ACK '{txt}': {e}")

    def get_random_ack_text(self):
        """Возвращает случайную ACK фразу"""
        import random
        return random.choice(self.ack_texts)

    def get_random_ack_wav(self):
        """Возвращает случайную ACK фразу и её WAV данные"""
        ack_text = self.get_random_ack_text()
        return ack_text, self.cache.get(ack_text)

    async def _synthesize_openai_tts(self, text: str, lang: Optional[str] = None) -> bytes:
        """Синтезирует речь через OpenAI TTS API"""
        await init_tts_api_http()
        assert _tts_api_http is not None

        # Определение голоса на основе языка
        voice = "alloy"  # default voice
        if lang and lang.startswith('ru'):
            voice = "alloy"  # OpenAI пока не имеет русскоязычных голосов, используем alloy
        elif lang and lang.startswith('en'):
            voice = "alloy"  # или "echo", "fable", "onyx", "nova", "shimmer"

        # Модель для OpenAI TTS
        model = "tts-1"  # или "tts-1-hd" для лучшего качества

        payload = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": "wav",
            "speed": TTS_SPEED
        }

        headers = {
            "Authorization": f"Bearer {TTS_API_KEY}",
            "Content-Type": "application/json"
        }

        try:
            response = await _tts_api_http.post(
                "https://api.openai.com/v1/audio/speech",
                json=payload,
                headers=headers
            )
            response.raise_for_status()
            print(f"[TTS] OpenAI TTS synthesized: '{text[:50]}...' ({len(response.content)} bytes)")
            return response.content
        except Exception as e:
            print(f"[TTS] OpenAI TTS failed: {e}")
            # Fallback to local TTS if available
            if TTS_PROVIDER == "openai":
                raise
            print("[TTS] Falling back to local TTS")
            return await self._synthesize_local_tts(text, lang)

    async def synthesize_wav(self, text: str, lang: Optional[str] = None) -> bytes:
        """Синтезирует WAV из текста с автоопределением языка"""
        # Проверяем кеш
        if text in self.cache:
            return self.cache[text]

        # Выбор провайдера TTS
        if TTS_PROVIDER == "openai":
            return await self._synthesize_openai_tts(text, lang)
        else:
            # Локальный TTS (Silero)
            await init_tts_http()
            assert _tts_http is not None

        # Автоопределение языка если не указан
        if lang is None:
            try:
                lang = detect(text.strip())
                print(f"[TTS] Detected language: {lang} for text: '{text[:50]}...'")
            except Exception as e:
                print(f"[TTS] Language detection failed: {e}, using 'ru' as default")
                lang = "ru"

        return await self._synthesize_local_tts(text, lang)

    async def _synthesize_local_tts(self, text: str, lang: Optional[str] = None) -> bytes:
        """Локальный TTS через Silero"""
        # Основной путь через /tts_wav
        try:
            # Выбор модели и голоса на основе языка
            model_to_use = TTS_MODEL
            voice_to_use = TTS_VOICE

            if lang and lang.startswith('en'):
                if TTS_MODEL == "silero_ru":
                    model_to_use = "silero_en"
                    voice_to_use = "en_0"  # Английский голос по умолчанию
                elif TTS_MODEL == "silero_en":
                    voice_to_use = TTS_VOICE if TTS_VOICE.startswith('en_') else "en_0"
            elif lang and lang.startswith('ru'):
                if TTS_MODEL == "silero_en":
                    model_to_use = "silero_ru"
                    voice_to_use = "eugene"  # Русский голос по умолчанию
                elif TTS_MODEL == "silero_ru":
                    voice_to_use = TTS_VOICE if TTS_VOICE in ["eugene", "aidar", "xenia", "baya", "kseniya"] else "eugene"

            print(f"[TTS] Using model: {model_to_use}, voice: {voice_to_use}, detected lang: {lang}")

            r = await _tts_http.post("/tts_wav", json={
                "text": text,
                "model": model_to_use,
                "voice": voice_to_use,
                "speed": TTS_SPEED,
                "emotion": TTS_EMOTION,
                "pause_between_sentences": TTS_PAUSE,
            })
            r.raise_for_status()
            return r.content
        except Exception as e:
            # Fallback на старый /tts + download
            print(f"[TTS] /tts_wav failed, trying fallback: {e}")
            try:
                rr = await _tts_http.post("/tts", json={
                    "text": text,
                    "model": TTS_MODEL,
                    "voice": TTS_VOICE,
                    "speed": TTS_SPEED,
                    "emotion": TTS_EMOTION,
                    "pause_between_sentences": TTS_PAUSE,
                })
                rr.raise_for_status()
                data = rr.json()
                file_id = data.get("file_id") or data.get("audio_url", "").split("/")[-1].replace(".wav", "")

                if file_id:
                    aa = await _tts_http.get(f"/audio/{file_id}.wav")
                    aa.raise_for_status()
                    return aa.content
                else:
                    raise RuntimeError(f"No file_id in TTS response: {data}")
            except Exception as fallback_e:
                raise RuntimeError(f"TTS synthesis failed: {e}, fallback: {fallback_e}")


async def decode_accept(rec: KaldiRecognizer, chunk: bytes) -> bool:
    if DECODE_IN_THREAD:
        return await asyncio.to_thread(rec.AcceptWaveform, chunk)
    return rec.AcceptWaveform(chunk)


async def safe_send(ws: WebSocketServerProtocol, payload: dict):
    await ws.send(json.dumps(payload, ensure_ascii=False))

async def call_tts_api(text: str) -> str:
    """Вызывает TTS API для озвучки текста - возвращает base64 WAV bytes"""
    try:
        import base64

        tts_url = "http://localhost:8000/tts_wav"
        payload = {
            "text": text,
            "model": "silero_ru",
            "voice": "eugene",
            "speed": 1.05,  # Немного быстрее для realtime
            "emotion": "neutral",
            "pause_between_sentences": 0.12  # Минимальная пауза
        }

        async with httpx.AsyncClient(timeout=30.0) as client:  # Уменьшен таймаут
            response = await client.post(tts_url, json=payload)
            if response.status_code == 200:
                # Возвращаем base64 encoded WAV bytes
                wav_bytes = response.content
                wav_base64 = base64.b64encode(wav_bytes).decode('utf-8')
                return f"data:audio/wav;base64,{wav_base64}"
            else:
                return f"Ошибка TTS: {response.status_code}"
    except Exception as e:
        return f"Ошибка TTS API: {str(e)}"


def should_restart_llm(new_text: str, old_text: str) -> bool:
    """Эвристика: нужно ли перезапускать LLM при изменении текста"""
    new_text = (new_text or "").strip()
    old_text = (old_text or "").strip()
    if not old_text:
        return True
    if new_text == old_text:
        return False

    # 1) существенный рост длины (>30%)
    if len(new_text) > int(len(old_text) * 1.3):
        return True

    # 2) если новая строка сильно "перестроилась"
    # общий префикс меньше половины старого текста
    common = 0
    for a, b in zip(new_text, old_text):
        if a == b:
            common += 1
        else:
            break
    if common < max(1, len(old_text) // 2):
        return True

    return False

# ---------- Интеллектуальный endpointing: функции ----------

def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v

def update_pause_ema(pause_ema_ms: float, pause_ms: float, alpha: float) -> float:
    # учитываем только "внутренние" паузы (запинки), не финальные
    if pause_ms <= 800:
        return pause_ema_ms * (1 - alpha) + pause_ms * alpha
    return pause_ema_ms

def compute_adaptive_thresholds(text: str, wps: float, pause_ema: float) -> tuple[int, int, int]:
    """Расчет адаптивных порогов для FSM endpointing"""
    wc = len(text.strip().split())

    # Базовые пороги от типичной внутрипредложенческой паузы
    tent = max(int(pause_ema * 1.2), 300)
    confirm = max(int(pause_ema * 2.5), 900)
    final = confirm + 500

    # Коррекция по длине фразы
    if wc < 4:
        confirm += 200
        final += 300

    # Коррекция по качеству концовки
    if not is_good_end(text):
        confirm += 300

    # Коррекция по скорости речи
    if wps > 2.5:
        confirm += 100

    return tent, confirm, final

def compute_thresholds(pause_ema_ms: float, tentative_min: int, confirm_min: int, confirm_max: int) -> tuple[int, int]:
    """Устаревшая версия для совместимости"""
    tentative = int(clamp(pause_ema_ms * 1.3, tentative_min, 650))
    confirm = int(clamp(pause_ema_ms * 3.0, confirm_min, confirm_max))
    return tentative, confirm

CONTINUE_WORDS = {
    "что","который","которая","которые","чтобы","потому","потому что",
    "если","когда","почему","зачем","как","где","куда","откуда",
    "и","а","но","или","ли","то","это","вот"
}
FILLERS = {"э","эм","ну","типа","короче","значит","мм"}

# Расширенные словари для continuation penalty
# Эвристики для определения плохих концовок фраз
BAD_ENDINGS = {
    "и", "а", "но", "или", "что", "если", "то", "который", "которая", "которые",
    "чтобы", "потому", "также", "либо", "вот", "это", "так", "как", "где", "куда",
    "откуда", "зачем", "почему", "когда", "тогда", "здесь", "там", "тут"
}

def is_good_end(text: str) -> bool:
    """Проверяет, является ли конец фразы хорошим для завершения"""
    words = text.strip().lower().split()
    if len(words) < 3:
        return False
    return words[-1] not in BAD_ENDINGS

def common_prefix_len(a: str, b: str) -> int:
    """Длина общего префикса двух строк"""
    n = 0
    for x, y in zip(a, b):
        if x == y:
            n += 1
        else:
            break
    return n

def is_tail_jitter(new: str, old: str, max_tail: int = 3) -> bool:
    """Проверяет, является ли изменение только jitter'ом на хвосте"""
    new = (new or "").strip()
    old = (old or "").strip()
    if not old or not new or new == old:
        return False
    cp = common_prefix_len(new, old)
    tail_new = len(new) - cp
    tail_old = len(old) - cp
    return max(tail_new, tail_old) <= max_tail

def update_wps_ema(wps_ema: float, prev_words: int, new_words: int, dt_ms: int, alpha: float = 0.2) -> float:
    """Обновляет EMA скорости речи (слов/сек)"""
    if dt_ms <= 0:
        return wps_ema
    dw = max(0, new_words - prev_words)
    inst = (dw * 1000.0) / dt_ms
    if inst <= 0:
        return wps_ema
    return wps_ema * (1 - alpha) + inst * alpha

def continuation_penalty_ms(text: str) -> int:
    """Штраф на продолжение по лексическому контексту"""
    w = last_word(text)
    if not w:
        return 0
    # жёсткий штраф за явное продолжение
    if w in CONJ or w in PREPOSITIONS:
        return 450
    if w in PARTICLES or w in FILLERS:
        return 300
    # короткие служебные слова на конце
    if len(w) <= 2:
        return 250
    # обрыв на цифре/сокращении часто не конец
    if w.isdigit():
        return 300
    return 0

def last_word(text: str) -> str:
    t = (text or "").strip().lower()
    if not t:
        return ""
    parts = t.split()
    return parts[-1] if parts else ""

def need_stricter_confirm(text: str) -> bool:
    w = last_word(text)
    return (w in CONTINUE_WORDS) or (w in FILLERS)

async def handler(ws: WebSocketServerProtocol):
    print("[HANDLER] Новое WebSocket соединение")

    # Защита от гонок при отправке сообщений
    send_lock = asyncio.Lock()

    async def safe_send_locked(payload: dict):
        """Потокобезопасная отправка WebSocket сообщений"""
        data = json.dumps(payload, ensure_ascii=False)
        async with send_lock:
            await ws.send(data)

    async def send_audio_binary(u_id: int, wav_bytes: bytes):
        """Отправка аудио бинарным фреймом вместо base64"""
        header = struct.pack("<4sIHI", AUDIO_MAGIC, u_id, MIME_WAV, len(wav_bytes))
        async with send_lock:
            await ws.send(header + wav_bytes)

    # Origin check (опционально)
    if ALLOWED_ORIGINS:
        origin = ws.request_headers.get("Origin")
        if not origin or origin not in ALLOWED_ORIGINS:
            await ws.close(code=1008, reason="Origin not allowed")
            return

    sample_rate = DEFAULT_SAMPLE_RATE
    phrase_list = None
    words = False

    rec = build_recognizer(sample_rate, phrase_list=phrase_list, words=words)

    # Инициализация VAD
    vad = webrtcvad.Vad(VAD_MODE)
    fb = frame_bytes(sample_rate, FRAME_MS)
    audio_buf = bytearray()

    # Состояние для VAD и endpointing
    last_voice_ms = now_ms()
    last_partial = ""
    last_partial_change_ms = now_ms()
    last_partial_sent_ms = 0
    early_endpoint_fired = False

    # Состояние для управления turn и ACK
    turn_id = 0
    ack_sent_for_turn = False
    pause_gate_open = True  # gate для триггера старта/рестарта по паузе
    last_restart_ms = 0

    # Состояние LLM конвейера
    utterance_id = 0
    current_llm_task: asyncio.Task | None = None
    llm_started = False
    current_llm_input = ""
    llm_started_at_ms = 0
    llm_first_token_at_ms = 0

    # TTS конвейер
    tts = TTSBackend()
    print("[INIT] Начинаем warmup ACK фраз...")
    await tts.warmup_ack()  # Прогреваем ACK
    print("[INIT] Warmup ACK завершен")

    # Очередь от LLM к TTS
    llm_to_tts_q: asyncio.Queue[tuple[int, str]] = asyncio.Queue(maxsize=5000)
    # tuple: (utterance_id, token_or_marker)
    # пустая строка "" - сигнал завершения

    tts_task: asyncio.Task | None = None

    # --- Barge-in config ---
    BARGE_IN_ENABLED = os.getenv("BARGE_IN_ENABLED", "1") == "1"
    BARGE_IN_MIN_VOICE_MS = int(os.getenv("BARGE_IN_MIN_VOICE_MS", "1000"))   # Увеличено до 1 сек для теста
    BARGE_IN_COOLDOWN_MS = int(os.getenv("BARGE_IN_COOLDOWN_MS", "2000"))    # Увеличен cooldown
    BARGE_IN_IGNORE_AFTER_TTS_MS = int(os.getenv("BARGE_IN_IGNORE_AFTER_TTS_MS", "500"))  # Увеличено
    BARGE_IN_ARM_SILENCE_MS = int(os.getenv("BARGE_IN_ARM_SILENCE_MS", "1000"))  # Увеличено до 1 сек

    # Endpointing интеллектуальные настройки
    TENTATIVE_PAUSE_MIN_MS = int(os.getenv("TENTATIVE_PAUSE_MIN_MS", "350"))
    CONFIRM_PAUSE_MIN_MS = int(os.getenv("CONFIRM_PAUSE_MIN_MS", "1100"))
    CONFIRM_PAUSE_MAX_MS = int(os.getenv("CONFIRM_PAUSE_MAX_MS", "1700"))

    PAUSE_EMA_ALPHA = float(os.getenv("PAUSE_EMA_ALPHA", "0.15"))  # сглаживание

    # --- Output state ---
    active_output_u = 0          # utterance_id, который сейчас озвучивается/генерится
    output_active = False        # идёт ответ (LLM/TTS)
    tts_epoch = 0                # версия потока TTS, чтобы мгновенно "обесценивать" отправки после abort

    # --- Barge-in runtime ---
    voice_run_ms = 0
    last_barge_in_ms = 0
    last_tts_chunk_ms = 0        # когда последний раз отправили аудио (ACK/чанк)

    # --- Barge-in arming state ---
    tts_playing = False          # сервер считает, что сейчас идёт озвучка
    barge_armed = False          # barge-in разрешён только после тишины
    silent_run_ms = 0            # сколько подряд тишины во время output_active

    # --- Intelligent endpointing state ---
    pause_ema_ms = 350.0         # адаптивная оценка "типичной внутрипредложенческой паузы"
    silence_start_ms = 0         # когда началась последняя тишина
    was_voice_prev = False       # предыдущее состояние голоса

    # Скорость речи (WPS - words per second) для динамических порогов
    wps_ema = 2.2  # начальная оценка ~2.2 слов/сек
    prev_wc = 0     # предыдущее количество слов
    prev_wc_ts_ms = 0  # timestamp предыдущего измерения

    # FSM для endpointing (определения окончания фразы)
    endpoint_state = "listening"  # listening | tentative | confirmed | final
    endpoint_tentative_start_ms = 0  # когда вошли в tentative
    endpoint_confirmed_start_ms = 0  # когда вошли в confirmed

    # --- TTS gating: нельзя говорить, пока нет подтверждения конца ---
    tts_allowed_u = 0            # utterance_id, которому разрешено озвучивание

    async def run_llm(u_id: int, prompt_text: str):
        """Запуск LLM streaming для конкретного utterance_id"""
        print(f"[LLM] run_llm started for utterance {u_id}: '{prompt_text}'")
        nonlocal llm_first_token_at_ms

        await safe_send_locked({"type": "nlu_start", "utterance_id": u_id, "text": prompt_text})

        first = True
        try:
            async for tok in openai_stream(prompt_text):
                if first:
                    llm_first_token_at_ms = now_ms()
                    first = False
                    await safe_send_locked({
                        "type": "metric",
                        "utterance_id": u_id,
                        "llm_first_token_ms": llm_first_token_at_ms - llm_started_at_ms
                    })

                await safe_send_locked({"type": "llm_delta", "utterance_id": u_id, "delta": tok})

                # Кладём токен в очередь для TTS
                await llm_to_tts_q.put((u_id, tok))
                print(f"[LLM] Токен '{tok}' добавлен в очередь (size={llm_to_tts_q.qsize()})")

        except asyncio.CancelledError:
            # Корректная отмена
            raise
        except Exception as e:
            await safe_send_locked({"type": "llm_error", "utterance_id": u_id, "error": str(e)})
        finally:
            # Сигнал завершения для TTS
            try:
                await llm_to_tts_q.put((u_id, ""))
            except asyncio.QueueFull:
                print(f"[LLM] Очередь TTS переполнена, не удалось отправить сигнал завершения")

            await safe_send_locked({"type": "llm_end", "utterance_id": u_id})

    async def start_or_restart_llm(new_text: str, reason: str, play_ack: bool = False, allow_tts: bool = False):
        nonlocal utterance_id, current_llm_task, llm_started, current_llm_input, llm_started_at_ms, llm_first_token_at_ms
        nonlocal active_output_u, output_active, tts_epoch, last_tts_chunk_ms, tts_playing, tts_allowed_u

        prev_u = active_output_u  # что сейчас играет

        # новый ответ → barge-in не армим, пока не увидим тишину
        barge_armed = False
        silent_run_ms = 0
        voice_run_ms = 0
        tts_playing = False

        utterance_id += 1
        u_id = utterance_id

        # устанавливаем разрешение на TTS
        if allow_tts:
            tts_allowed_u = u_id
            print(f"[LLM] TTS allowed for utterance {u_id}")
        else:
            tts_allowed_u = 0
            print(f"[LLM] TTS NOT allowed for utterance {u_id}")

        # отменяем предыдущую LLM задачу
        if current_llm_task and not current_llm_task.done():
            current_llm_task.cancel()
            if prev_u:
                await safe_send_locked({"type": "abort", "scope": "llm", "reason": reason, "utterance_id": prev_u})

        # останавливаем предыдущее аудио (ВАЖНО: prev_u)
        if prev_u:
            await safe_send_locked({"type": "abort", "scope": "tts", "reason": reason, "utterance_id": prev_u})

        # обесцениваем текущие отправки TTS
        tts_epoch += 1

        # чистим очередь TTS
        while not llm_to_tts_q.empty():
            try:
                llm_to_tts_q.get_nowait()
            except asyncio.QueueEmpty:
                break

        # активируем новый output
        active_output_u = u_id
        output_active = True

        current_llm_input = new_text
        llm_started = True
        llm_started_at_ms = now_ms()
        llm_first_token_at_ms = 0

        await safe_send_locked({
            "type": "llm_start",
            "utterance_id": u_id,
            "text": current_llm_input
        })

        # ACK звук только если нужно И разрешено озвучивание
        if play_ack and allow_tts:
            try:
                ack_text, ack_wav = tts.get_random_ack_wav()
                if ack_wav is None:
                    # Если кэш не готов, синтезируем на лету
                    ack_text = tts.get_random_ack_text()
                    ack_wav = await call_with_retry(lambda: tts.synthesize_wav(ack_text), retries=1)
                await safe_send_locked({
                    "type": "tts_audio",
                    "utterance_id": u_id,
                    "mime": "audio/wav"
                })
                await send_audio_binary(u_id, ack_wav)
                tts_playing = True
                last_tts_chunk_ms = now_ms()  # anti-echo окно
                print(f"[ACK] Отправлен случайный ACK '{ack_text}' для utterance {u_id}")
            except Exception as e:
                print(f"[ACK] Ошибка ACK: {e}")
                await safe_send_locked({
                    "type": "tts_error",
                    "utterance_id": u_id,
                    "error": f"ACK failed: {str(e)}"
                })

        current_llm_task = asyncio.create_task(run_llm(u_id, current_llm_input))

    async def abort_output(reason: str):
        nonlocal output_active, active_output_u, tts_epoch
        nonlocal voice_run_ms, last_barge_in_ms
        nonlocal tts_playing, barge_armed, silent_run_ms
        nonlocal current_llm_task

        if not output_active or active_output_u == 0:
            return

        u = active_output_u
        output_active = False
        active_output_u = 0
        tts_epoch += 1           # после этого run_tts перестанет отправлять аудио

        # сброс barge-in state, иначе состояние может "залипнуть"
        tts_playing = False
        barge_armed = False
        silent_run_ms = 0
        voice_run_ms = 0
        tts_allowed_u = 0  # сброс разрешения на TTS

        # сброс LLM состояний при abort
        llm_started = False
        current_llm_input = ""

        last_barge_in_ms = now_ms()

        # cancel LLM
        if current_llm_task and not current_llm_task.done():
            current_llm_task.cancel()

        # команда клиенту остановить проигрывание
        await safe_send_locked({"type": "abort", "scope": "llm", "reason": reason, "utterance_id": u})
        await safe_send_locked({"type": "abort", "scope": "tts", "reason": reason, "utterance_id": u})

        # чистим очередь, чтобы хвосты не догоняли
        while not llm_to_tts_q.empty():
            try:
                llm_to_tts_q.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def run_tts():
        """
        Consumer для очереди LLM→TTS.
        Читает токены, собирает в чанки и озвучивает.
        """
        print(f"[TTS] run_tts STARTED")
        nonlocal tts_epoch, active_output_u, output_active, last_tts_chunk_ms, tts_playing, tts_allowed_u
        current_u = 0
        buf = ""
        local_epoch = tts_epoch

        print(f"[TTS] Consumer started with initial epoch {local_epoch}")

        while True:
            print(f"[TTS] Ожидание токена из очереди (epoch={local_epoch}, active={active_output_u})...")
            u_id, tok = await llm_to_tts_q.get()
            print(f"[TTS] Получен токен: utterance={u_id}, token='{tok[:20]}...', queue_size={llm_to_tts_q.qsize()}")

            # Новый utterance - сбрасываем буфер
            if u_id != current_u:
                current_u = u_id
                buf = ""
                local_epoch = tts_epoch  # обновляем эпоху

                # Сигнал старта TTS (ACK теперь отправляется в start_or_restart_llm)
                await safe_send_locked({
                    "type": "tts_start",
                    "utterance_id": current_u,
                    "mime": "audio/wav"
                })

            # Игнорируем токены старых utterance
            if u_id != current_u:
                continue

            # Маркер завершения LLM
            if tok == "":
                print(f"[TTS] Маркер окончания для utterance {current_u}, буфер: '{buf}' (len={len(buf)})")
                # Досылаем остаток буфера
                tail = buf.strip()
                if tail:
                    try:
                        wav = await call_with_retry(lambda: tts.synthesize_wav(tail), retries=1)
                        guard_active = not output_active
                        guard_u = current_u != active_output_u
                        guard_epoch = local_epoch != tts_epoch
                        guard_tts_allowed = (tts_allowed_u != current_u)
                        if guard_active or guard_u or guard_epoch or guard_tts_allowed:
                            # ответ уже прерван или устарел или TTS не разрешено
                            print(f"[TTS] Финальный чанк пропущен: active={output_active}({guard_active}), current_u={current_u} != active_u={active_output_u}({guard_u}), local_epoch={local_epoch} != global_epoch={tts_epoch}({guard_epoch}), tts_allowed_u={tts_allowed_u}({guard_tts_allowed})")
                            pass  # не continue, а pass, так как мы в if tail, а не в цикле
                        else:
                            await safe_send_locked({
                                "type": "tts_audio",
                                "utterance_id": current_u,
                                "mime": "audio/wav"
                            })
                            tts_playing = True
                            await send_audio_binary(current_u, wav)
                            last_tts_chunk_ms = now_ms()
                            print(f"[TTS] Финальный чанк отправлен для utterance {current_u}")
                    except Exception as e:
                        print(f"[TTS] Ошибка финального чанка: {e}")
                        await safe_send_locked({
                            "type": "tts_error",
                            "utterance_id": current_u,
                            "error": f"Final chunk failed: {str(e)}"
                        })

                if current_u == active_output_u:
                    output_active = False
                    active_output_u = 0
                await safe_send_locked({"type": "tts_end", "utterance_id": current_u})
                tts_playing = False

                # СБРОС состояний после завершения utterance
                llm_started = False
                current_llm_input = ""
                tts_allowed_u = 0

                print(f"[TTS] Завершено utterance {current_u}")
                buf = ""
                continue

            # Нормальный токен - добавляем в буфер с фильтром дублирования
            # Фильтруем очевидные дублирования слов
            test_buf = buf + tok
            words = test_buf.split()
            filtered_words = []
            for word in words:
                # Убираем слова, которые повторяются подряд
                if len(filtered_words) == 0 or word != filtered_words[-1]:
                    filtered_words.append(word)
                elif word == filtered_words[-1] and len(word) > 3:  # Для коротких слов дублирование нормально
                    continue  # Пропускаем дублирование длинных слов

            buf = ' '.join(filtered_words)
            print(f"[TTS] Буфер после фильтрации: '{buf}' (len={len(buf)})")

            # Разбиваем на чанки и озвучиваем (только если чанк достаточно большой)
            chunks, buf = split_for_tts(buf)
            print(f"[TTS] Разбито на {len(chunks)} чанков, остаток: '{buf}'")
            for chunk in chunks:
                # Пропускаем слишком маленькие чанки, кроме завершающих предложений
                if len(chunk) < 20 and not chunk.endswith(('.', '!', '?', '\n')):
                    print(f"[TTS] Чанк слишком маленький, откладываем: '{chunk}' (len={len(chunk)})")
                    buf = chunk + ' ' + buf  # Возвращаем обратно в буфер
                    continue
                try:
                    wav = await call_with_retry(lambda: tts.synthesize_wav(chunk), retries=1)
                    guard_active = not output_active
                    guard_u = current_u != active_output_u
                    guard_epoch = local_epoch != tts_epoch
                    guard_tts_allowed = (tts_allowed_u != current_u)
                    print(f"[TTS] Guard check: active={output_active}, current_u={current_u}, active_u={active_output_u}, tts_allowed_u={tts_allowed_u}")
                    if guard_active or guard_u or guard_epoch or guard_tts_allowed:
                        # ответ уже прерван или устарел или TTS не разрешено
                        print(f"[TTS] Чанк пропущен: active={output_active}({guard_active}), current_u={current_u} != active_u={active_output_u}({guard_u}), local_epoch={local_epoch} != global_epoch={tts_epoch}({guard_epoch}), tts_allowed_u={tts_allowed_u}({guard_tts_allowed})")
                        continue
                    print(f"[TTS] Отправка чанка: '{chunk[:30]}...' ({len(wav)} bytes)")
                    await safe_send_locked({
                        "type": "tts_audio",
                        "utterance_id": current_u,
                        "mime": "audio/wav"
                    })
                    tts_playing = True
                    await send_audio_binary(current_u, wav)
                    last_tts_chunk_ms = now_ms()
                    print(f"[TTS] Чанк отправлен: '{chunk[:30]}...' ({len(wav)} bytes)")
                except Exception as e:
                    print(f"[TTS] Ошибка чанка '{chunk[:30]}...': {e}")
                    await safe_send_locked({
                        "type": "tts_error",
                        "utterance_id": current_u,
                        "error": f"Chunk failed: {str(e)}"
                    })

    # Запускаем TTS consumer
    if tts_task is None:
        tts_task = asyncio.create_task(run_tts())
        print("[TTS] Consumer запущен")
    else:
        print("[TTS] Consumer уже запущен")

    await safe_send_locked({
        "event": "ready",
        "sample_rate": sample_rate,
        "frame_ms": FRAME_MS,
        "vad_mode": VAD_MODE,
        "early_pause_ms": EARLY_PAUSE_MS,
        "final_pause_ms": FINAL_PAUSE_MS,
        "stable_ms": STABLE_MS
    })

    # Для cancel предыдущих chat запросов (legacy)
    current_chat_task: asyncio.Task | None = None

    async def run_chat(question: str):
        """Запускает streaming chat с DeepSeek"""
        try:
            print(f"[CHAT] Начинаем обработку вопроса: '{question}'")
            await safe_send(ws, {"type": "chat_start", "question": question})
            print(f"[CHAT] Отправлено chat_start")

            acc = []
            token_count = 0
            async for token in openai_stream(question):
                acc.append(token)
                token_count += 1
                await safe_send(ws, {"type": "chat_delta", "delta": token})

            answer = "".join(acc).strip()
            print(f"[CHAT] Завершено. Токенов: {token_count}, Ответ: '{answer[:100]}...'")

            # Автоматически озвучиваем ответ через TTS
            print(f"[TTS] Отправляем на озвучку: '{answer[:50]}...'")
            audio_data = await call_tts_api(answer)
            print(f"[TTS] Аудио данные получены (длина: {len(audio_data) if audio_data else 0})")

            await safe_send(ws, {"type": "chat_end", "question": question, "answer": answer, "audio_data": audio_data})
        except asyncio.CancelledError:
            print(f"[CHAT] Задача отменена для вопроса: '{question}'")
            # Задача отменена, ничего не делаем
            pass
        except Exception as e:
            print(f"[CHAT] Ошибка при обработке вопроса '{question}': {e}")
            await safe_send(ws, {"type": "chat_error", "error": str(e)})

    try:
        async for msg in ws:
            print(f"[WS] Получено сообщение: {msg[:100]}..." if len(msg) > 100 else f"[WS] Получено сообщение: {msg}")
            # Текстовые команды/конфиг
            if isinstance(msg, str):
                try:
                    data = json.loads(msg)
                    print(f"[WS] Распарсено JSON: {data}")
                except json.JSONDecodeError as e:
                    print(f"[WS] Ошибка парсинга JSON: {e}")
                    continue

                # config: {"config":{"sample_rate":16000, "words":true, "phrase_list":[...]}}
                if "config" in data:
                    cfg = data["config"] or {}
                    new_sr = int(cfg.get("sample_rate", sample_rate))
                    new_words = bool(cfg.get("words", words))
                    new_phrase_list = cfg.get("phrase_list", phrase_list)

                    # Пересоздаём recognizer только если реально меняем параметры
                    if new_sr != sample_rate or new_words != words or new_phrase_list != phrase_list:
                        sample_rate, words, phrase_list = new_sr, new_words, new_phrase_list
                        rec = build_recognizer(sample_rate, phrase_list=phrase_list, words=words)
                        await safe_send(ws, {"event": "reconfigured", "sample_rate": sample_rate})

                # reset: финализировать текущую фразу и продолжить
                if data.get("reset") == 1:
                    final_json = json.loads(rec.FinalResult())
                    await safe_send_locked({"type": "final", **final_json})

                    # ЗАПУСК LLM ПО ФИНАЛЬНОМУ РЕЗУЛЬТАТУ ASR
                    final_text = (final_json.get("text") or "").strip()
                    if final_text:
                        print(f"[FINAL] Processing text: '{final_text}', llm_started: {llm_started}")
                        print(f"[DEBUG] final='{final_text}', llm_started={llm_started}, current_input='{current_llm_input}', active_output_u={active_output_u}, tts_allowed_u={tts_allowed_u}")
                        if not llm_started:
                            # EARLY не сработал — гарантированно стартуем по FINAL
                            print(f"[FINAL] EARLY не сработал, стартуем LLM по final: '{final_text}'")
                            play_ack = not ack_sent_for_turn
                            await start_or_restart_llm(final_text, reason="final_reset_trigger_start", play_ack=play_ack, allow_tts=True)
                            if play_ack:
                                ack_sent_for_turn = True
                            await safe_send_locked({"type": "debug", "msg": "LLM started from reset final", "text": final_text})
                        elif should_restart_llm(final_text, current_llm_input):
                            # LLM уже стартовал по early, но финальный текст уточнил смысл
                            print(f"[FINAL] Рестарт LLM: '{current_llm_input}' -> '{final_text}'")
                            await start_or_restart_llm(final_text, reason="final_reset_changed_restart", play_ack=False, allow_tts=True)
                        else:
                            # LLM уже стартовал по tentative/early, но TTS еще не разрешен - разрешаем
                            if tts_allowed_u == 0 and active_output_u != 0:
                                print(f"[FINAL] Разрешаем TTS для уже работающего LLM: utterance {active_output_u}")
                                tts_allowed_u = active_output_u

                    # Новая пользовательская реплика - сбрасываем состояния turn
                    turn_id += 1
                    ack_sent_for_turn = False
                    llm_started = False
                    current_llm_input = ""
                    pause_gate_open = True

                    # Сброс WPS состояний для новой реплики
                    wps_ema = 2.2
                    prev_wc = 0
                    prev_wc_ts_ms = 0
                    rec = build_recognizer(sample_rate, phrase_list=phrase_list, words=words)
                    last_partial = ""
                    continue

                # partial: имитация ASR partial для тестирования
                if data.get("type") == "partial":
                    partial_text = data.get("partial", "").strip()
                    if partial_text:
                        # Имитируем ASR partial результат
                        last_partial = partial_text
                        last_partial_change_ms = now_ms()

                        part_json = {
                            "partial": partial_text,
                            "result": []
                        }
                        await safe_send_locked({"type": "partial", **part_json})
                        print(f"[ASR] Имитирован ASR partial: '{partial_text}'")
                    continue

                # final: имитация ASR final для тестирования - ВЫЗЫВАЕМ FINAL ENDPOINT ЛОГИКУ
                if data.get("type") == "final":
                    final_text = data.get("text", "").strip()
                    if final_text:
                        # Имитируем ASR final результат
                        final_json = {
                            "text": final_text,
                            "result": []
                        }

                        # ВЫЗЫВАЕМ FINAL ENDPOINT ЛОГИКУ ЗДЕСЬ
                        print(f"[FINAL] Processing text: '{final_text}', llm_started: {llm_started}")

                        if final_text:
                            print(f"[FINAL] Final text is meaningful, processing...")
                            print(f"[DEBUG] final='{final_text}', llm_started={llm_started}, current_input='{current_llm_input}', active_output_u={active_output_u}, tts_allowed_u={tts_allowed_u}")
                            if not llm_started:
                                # EARLY не сработал — гарантированно стартуем по FINAL
                                print(f"[FINAL] EARLY не сработал, стартуем LLM по final: '{final_text}'")
                                play_ack = not ack_sent_for_turn
                                await start_or_restart_llm(final_text, reason="final_trigger_start", play_ack=play_ack, allow_tts=True)
                                if play_ack:
                                    ack_sent_for_turn = True
                                await safe_send_locked({"type": "debug", "msg": "LLM started from JSON final", "text": final_text})
                            elif should_restart_llm(final_text, current_llm_input):
                                # LLM уже стартовал по early, но финальный текст уточнил смысл
                                print(f"[FINAL] Рестарт LLM: '{current_llm_input}' -> '{final_text}'")
                                await start_or_restart_llm(final_text, reason="final_changed_restart", play_ack=False, allow_tts=True)
                            else:
                                # LLM уже стартовал по tentative/early, но TTS еще не разрешен - разрешаем
                                if tts_allowed_u == 0 and active_output_u != 0:
                                    print(f"[FINAL] Разрешаем TTS для уже работающего LLM: utterance {active_output_u}")
                                    tts_allowed_u = active_output_u

                        await safe_send_locked({"type": "final", **final_json})
                        print(f"[TEST] Имитирован ASR final: '{final_text}'")

                        # Новая пользовательская реплика - сбрасываем состояния turn
                        turn_id += 1
                        ack_sent_for_turn = False
                        llm_started = False
                        current_llm_input = ""
                        pause_gate_open = True

                        # Сброс WPS состояний для новой реплики
                        wps_ema = 2.2
                        prev_wc = 0
                        prev_wc_ts_ms = 0

                        # Сброс FSM endpointing состояний
                        endpoint_state = "listening"
                        endpoint_tentative_start_ms = 0
                        endpoint_confirmed_start_ms = 0

                    continue

                # ping: keep-alive от клиента
                if "ping" in data:
                    # Отвечаем pong для keep-alive
                    await safe_send_locked({"pong": data["ping"]})
                    continue

                # eof: финализировать и закрыть
                if data.get("eof") == 1:
                    final_json = json.loads(rec.FinalResult())
                    await safe_send_locked({"type": "final", **final_json})
                    # Новая пользовательская реплика - сбрасываем состояния turn
                    turn_id += 1
                    ack_sent_for_turn = False
                    llm_started = False
                    current_llm_input = ""
                    pause_gate_open = True

                    # Сброс WPS состояний для новой реплики
                    wps_ema = 2.2
                    prev_wc = 0
                    prev_wc_ts_ms = 0
                    await ws.close(code=1000, reason="eof")
                    return

                # chat: отправить вопрос в DeepSeek API с streaming
                if "chat" in data:
                    question = data["chat"].strip()
                    print(f"[CHAT] Получен вопрос: '{question}'")
                    if question:
                        # Отменяем предыдущий LLM запрос если он еще выполняется
                        if current_llm_task and not current_llm_task.done():
                            print(f"[CHAT] Отменяем предыдущий LLM task")
                            current_llm_task.cancel()
                            await safe_send(ws, {"type": "abort", "scope": "llm", "reason": "new_chat"})

                        async def run_llm(q: str):
                            """Запуск LLM streaming для конкретного utterance_id (chat версия)"""
                            nonlocal llm_first_token_at_ms

                            utterance_id = 1  # Для chat запросов используем фиксированный utterance_id
                            await safe_send_locked({"type": "nlu_start", "utterance_id": utterance_id, "text": q})
                            await safe_send_locked({"type": "chat_start", "question": q})

                            first = True
                            acc = []  # Собираем полный ответ
                            try:
                                async for tok in openai_stream(q):
                                    if first:
                                        llm_first_token_at_ms = now_ms()
                                        first = False
                                        await safe_send_locked({
                                            "type": "metric",
                                            "utterance_id": utterance_id,
                                            "llm_first_token_ms": llm_first_token_at_ms - llm_started_at_ms
                                        })

                                    await safe_send_locked({"type": "llm_delta", "utterance_id": utterance_id, "delta": tok})

                                    # Кладём токен в очередь для TTS
                                    try:
                                        await llm_to_tts_q.put((utterance_id, tok))
                                    except asyncio.QueueFull:
                                        print(f"[LLM] Очередь TTS переполнена, пропускаем токен")

                            except asyncio.CancelledError:
                                # Корректная отмена
                                raise
                            except Exception as e:
                                await safe_send_locked({"type": "llm_error", "utterance_id": utterance_id, "error": str(e)})
                            finally:
                                # Сигнал завершения для TTS
                                try:
                                    await llm_to_tts_q.put((utterance_id, ""))
                                except asyncio.QueueFull:
                                    print(f"[LLM] Очередь TTS переполнена, не удалось отправить сигнал завершения")

                                await safe_send_locked({"type": "chat_response", "question": q, "answer": "".join(acc)})
                                await safe_send_locked({"type": "llm_end", "utterance_id": utterance_id})

                        print(f"[CHAT] Запускаем новый LLM task для вопроса: '{question}'")
                        current_llm_task = asyncio.create_task(run_llm(question))
                    else:
                        print(f"[CHAT] Пустой вопрос, пропускаем")
                    continue

                continue

            # Бинарный аудио-чанк: 16-bit mono PCM little-endian
            if isinstance(msg, (bytes, bytearray)):
                print(f"[AUDIO] Получен чанк: {len(msg)} bytes, буфер был: {len(audio_buf)}")
                audio_buf.extend(msg)

                # Обрабатываем аудио по фреймам
                frames_processed = 0
                while len(audio_buf) >= fb:
                    frame = bytes(audio_buf[:fb])
                    del audio_buf[:fb]
                    frames_processed += 1

                    # 1) VAD: определяем речь/тишину
                    is_voice = vad.is_speech(frame, sample_rate)
                    if is_voice:
                        last_voice_ms = now_ms()
                        print(f"[VAD] Речь обнаружена в фрейме {frames_processed}")
                    else:
                        print(f"[VAD] Тишина в фрейме {frames_processed}")

                    # ---------- Обновление статистики пауз для адаптивности ----------
                    if was_voice_prev and (not is_voice):
                        silence_start_ms = now_ms()
                    if (not was_voice_prev) and is_voice and silence_start_ms:
                        pause_ms = now_ms() - silence_start_ms
                        pause_ema_ms = update_pause_ema(pause_ema_ms, pause_ms, PAUSE_EMA_ALPHA)
                        silence_start_ms = 0
                    was_voice_prev = is_voice

                    # ---------- BARGE-IN ARMING (только после тишины) ----------
                    if output_active:
                        if not is_voice:
                            silent_run_ms += FRAME_MS
                            if silent_run_ms >= BARGE_IN_ARM_SILENCE_MS:
                                barge_armed = True
                        else:
                            silent_run_ms = 0
                    else:
                        # если нет активного ответа — сбрасываем
                        barge_armed = False
                        silent_run_ms = 0
                        voice_run_ms = 0

                    # ---------- BARGE-IN (прерывание ответа) ----------
                    if BARGE_IN_ENABLED and output_active and is_voice:
                        now_bi = now_ms()

                        # 1) пока озвучка "идёт" — barge-in запрещён (иначе эхо рубит)
                        if tts_playing:
                            voice_run_ms = 0

                        # 2) ещё не было тишины во время ответа → это хвост пользовательской реплики, НЕ barge-in
                        elif not barge_armed:
                            voice_run_ms = 0

                        # 3) cooldown
                        elif now_bi - last_barge_in_ms < BARGE_IN_COOLDOWN_MS:
                            pass

                        # 4) анти-эхо окно после последнего отправленного аудио
                        elif now_bi - last_tts_chunk_ms < BARGE_IN_IGNORE_AFTER_TTS_MS:
                            voice_run_ms = 0

                        else:
                            voice_run_ms += FRAME_MS
                            if voice_run_ms >= BARGE_IN_MIN_VOICE_MS:
                                await abort_output("barge_in_user_speaking")
                    else:
                        if not is_voice:
                            voice_run_ms = 0

                    # 2) ASR: скармливаем Vosk тот же фрейм
                    ok = await decode_accept(rec, frame)

                    if ok:
                        # Vosk решил, что фраза завершилась (по своей логике)
                        final_json = json.loads(rec.Result())
                        await safe_send_locked({"type": "final", **final_json})

                        # ВАЖНО: Запуск LLM по final из Vosk (rec.Result())
                        final_text = (final_json.get("text") or "").strip()
                        if final_text:
                            print(f"[DEBUG] final='{final_text}', llm_started={llm_started}, current_input='{current_llm_input}', active_output_u={active_output_u}, tts_allowed_u={tts_allowed_u}")
                            if not llm_started:
                                # EARLY не сработал — гарантированно стартуем по final
                                print(f"[FINAL-OK] EARLY не сработал, стартуем LLM по final: '{final_text}'")
                                play_ack = not ack_sent_for_turn
                                await start_or_restart_llm(final_text, reason="final_ok_trigger_start", play_ack=play_ack, allow_tts=True)
                                if play_ack:
                                    ack_sent_for_turn = True
                                await safe_send_locked({"type": "debug", "msg": "LLM started from final OK", "text": final_text})
                            elif should_restart_llm(final_text, current_llm_input):
                                # LLM уже стартовал по early, но финальный текст уточнил смысл
                                print(f"[FINAL-OK] Рестарт LLM: '{current_llm_input}' -> '{final_text}'")
                                await start_or_restart_llm(final_text, reason="final_ok_changed_restart", play_ack=False, allow_tts=True)
                            else:
                                # LLM уже стартовал по tentative/early, но TTS еще не разрешен - разрешаем
                                if tts_allowed_u == 0 and active_output_u != 0:
                                    print(f"[FINAL-OK] Разрешаем TTS для уже работающего LLM: utterance {active_output_u}")
                                    tts_allowed_u = active_output_u

                        # сброс состояний под новую фразу
                        last_partial = ""
                        last_partial_change_ms = now_ms()
                        early_endpoint_fired = False
                        # СБРОС: новая фраза пользователя
                        llm_started = False
                        current_llm_input = ""
                        continue

                    # 3) partial: ограничиваем частоту + отслеживаем стабильность
                    now = now_ms()
                    if now - last_partial_sent_ms >= PARTIAL_RATE_LIMIT_MS:
                        part_json = json.loads(rec.PartialResult())
                        partial = (part_json.get("partial") or "").strip()

                        if partial and partial != last_partial:
                            # Фильтр tail jitter: не сбрасываем стабильность на мелкие изменения хвоста
                            if not is_tail_jitter(partial, last_partial):
                                last_partial_change_ms = now

                                # Обновляем скорость речи
                                curr_wc = word_count(partial)
                                if prev_wc_ts_ms > 0 and curr_wc > prev_wc:
                                    dt = now - prev_wc_ts_ms
                                    wps_ema = update_wps_ema(wps_ema, prev_wc, curr_wc, dt)
                                prev_wc = curr_wc
                                prev_wc_ts_ms = now

                            last_partial = partial
                            await safe_send_locked({"type": "partial", **part_json})
                            last_partial_sent_ms = now


                    # 4) FSM Endpointing логика: listening -> tentative -> confirmed -> final
                    silent_ms = now - last_voice_ms
                    stable_ms = now - last_partial_change_ms

                    # Рассчитываем адаптивные пороги для текущего текста
                    if last_partial:
                        tent_ms, conf_ms, fin_ms = compute_adaptive_thresholds(last_partial, wps_ema, pause_ema_ms)
                    else:
                        tent_ms, conf_ms, fin_ms = 350, 1100, 1600  # дефолтные значения

                    # FSM логика переходов
                    print(f"[ENDPOINT] state={endpoint_state} | silence={silent_ms}ms | stable={stable_ms}ms | text='{last_partial[:50]}...'")

                    if endpoint_state == "listening":
                        # Переход в tentative при достаточной паузе и стабильности
                        if (last_partial and is_meaningful(last_partial) and
                            stable_ms >= 300 and silent_ms >= tent_ms):
                            endpoint_state = "tentative"
                            endpoint_tentative_start_ms = now
                            print(f"[ENDPOINT] → tentative (tent_ms={tent_ms})")

                            await safe_send_locked({
                                "type": "asr_tentative_pause",
                                "text": last_partial,
                                "silent_ms": silent_ms,
                                "stable_ms": stable_ms,
                                "tentative_ms": tent_ms,
                                "confirm_ms": conf_ms
                            })

                            # Стартуем LLM без TTS
                            need_restart = (not llm_started) or should_restart_llm(last_partial, current_llm_input)
                            if need_restart and (now - last_restart_ms >= RESTART_DEBOUNCE_MS):
                                last_restart_ms = now
                                await start_or_restart_llm(last_partial, reason="tentative_pause", play_ack=False, allow_tts=False)

                    elif endpoint_state == "tentative":
                        # Возврат в listening если partial изменился
                        if last_partial and last_partial != part_json.get("partial", ""):
                            endpoint_state = "listening"
                            print("[ENDPOINT] ← listening (partial changed)")
                        # Переход в confirmed при достаточной паузе и хорошем конце
                        elif (silent_ms >= conf_ms and stable_ms >= 500 and
                              last_partial and is_good_end(last_partial)):
                            endpoint_state = "confirmed"
                            endpoint_confirmed_start_ms = now
                            print(f"[ENDPOINT] → confirmed (conf_ms={conf_ms})")

                            await safe_send_locked({
                                "type": "asr_confirmed_end",
                                "text": last_partial,
                                "silent_ms": silent_ms,
                                "stable_ms": stable_ms,
                                "confirm_ms": conf_ms,
                                "tentative_ms": tent_ms,
                                "final_ms": fin_ms,
                                "pause_ema_ms": pause_ema_ms,
                                "wps_ema": wps_ema,
                                "word_count": len(last_partial.strip().split()),
                                "is_good_end": is_good_end(last_partial)
                            })

                            # Если LLM ещё не стартовал — стартуем сразу с allow_tts
                            if not llm_started:
                                play_ack = not ack_sent_for_turn
                                await start_or_restart_llm(last_partial, reason="confirmed_end_start", play_ack=play_ack, allow_tts=True)
                                if play_ack:
                                    ack_sent_for_turn = True
                            else:
                                # LLM уже работает — просто разрешаем озвучивание
                                tts_allowed_u = active_output_u
                                if not ack_sent_for_turn:
                                    try:
                                        ack_text, ack_wav = tts.get_random_ack_wav()
                                        if ack_wav is None:
                                            # Если кэш не готов, синтезируем на лету
                                            ack_text = tts.get_random_ack_text()
                                            ack_wav = await call_with_retry(lambda: tts.synthesize_wav(ack_text), retries=1)
                                        await safe_send_locked({"type": "tts_audio", "utterance_id": active_output_u, "mime": "audio/wav"})
                                        await send_audio_binary(active_output_u, ack_wav)
                                        last_tts_chunk_ms = now
                                        ack_sent_for_turn = True
                                        print(f"[ACK] Отправлен случайный ACK '{ack_text}' для utterance {active_output_u}")
                                    except:
                                        pass

                    elif endpoint_state == "confirmed":
                        # Возврат в listening если partial изменился
                        if last_partial and last_partial != part_json.get("partial", ""):
                            endpoint_state = "listening"
                            print("[ENDPOINT] ← listening (partial changed in confirmed)")
                        # Переход в final при максимальной паузе
                        elif silent_ms >= fin_ms:
                            endpoint_state = "final"
                            print(f"[ENDPOINT] → final (fin_ms={fin_ms})")

                    # Сброс FSM при начале новой речи
                    if is_voice and endpoint_state != "listening":
                        endpoint_state = "listening"
                        print("[ENDPOINT] ← listening (voice detected)")

                    # FINAL ENDPOINT: длинная пауза -> финализируем принудительно
                    # Обрабатывается только по аудио данным (не по JSON)
                    if last_partial and silent_ms >= fin_ms:
                        final_json = json.loads(rec.FinalResult())
                        await safe_send_locked({"type": "final", **final_json})

                        # Проверяем, нужно ли запустить/перезапустить LLM по финальному тексту
                        final_text = (final_json.get("text") or "").strip()
                        print(f"[FINAL] Processing text: '{final_text}', llm_started: {llm_started}, len: {len(final_text)}, words: {word_count(final_text)}")

                        if final_text:
                            print(f"[FINAL] Final text is meaningful, processing...")
                            print(f"[DEBUG] final='{final_text}', llm_started={llm_started}, current_input='{current_llm_input}', active_output_u={active_output_u}, tts_allowed_u={tts_allowed_u}")
                            if not llm_started:
                                # EARLY не сработал — гарантированно стартуем по FINAL
                                print(f"[FINAL] EARLY не сработал, стартуем LLM по final: '{final_text}'")
                                play_ack = not ack_sent_for_turn
                                await start_or_restart_llm(final_text, reason="final_trigger_start", play_ack=play_ack, allow_tts=True)
                                if play_ack:
                                    ack_sent_for_turn = True
                                await safe_send_locked({"type": "debug", "msg": "LLM started from final pause", "text": final_text})
                            elif should_restart_llm(final_text, current_llm_input):
                                # LLM уже стартовал по early, но финальный текст уточнил смысл
                                print(f"[FINAL] Рестарт LLM: '{current_llm_input}' -> '{final_text}'")
                                await start_or_restart_llm(final_text, reason="final_changed_restart", play_ack=False, allow_tts=True)
                            else:
                                # LLM уже стартовал по tentative/early, но TTS еще не разрешен - разрешаем
                                if tts_allowed_u == 0 and active_output_u != 0:
                                    print(f"[FINAL] Разрешаем TTS для уже работающего LLM: utterance {active_output_u}")
                                    tts_allowed_u = active_output_u

                        # Новая пользовательская реплика - сбрасываем состояния turn
                        turn_id += 1
                        ack_sent_for_turn = False
                        llm_started = False  # СБРОС: разрешаем запуск LLM для следующей реплики
                        current_llm_input = ""  # СБРОС: очищаем предыдущий input
                        pause_gate_open = True

                        # Сброс WPS состояний для новой реплики
                        wps_ema = 2.2
                        prev_wc = 0
                        prev_wc_ts_ms = 0

                        # Сброс FSM endpointing состояний
                        endpoint_state = "listening"
                        endpoint_tentative_start_ms = 0
                        endpoint_confirmed_start_ms = 0

                        # пересоздаём recognizer под следующую фразу
                        rec = build_recognizer(sample_rate, phrase_list=phrase_list, words=words)

                        last_partial = ""
                        last_partial_change_ms = now_ms()
                        early_endpoint_fired = False

    except websockets.exceptions.ConnectionClosed as e:
        logger.info(f"WebSocket connection closed normally: {e.code} {e.reason}")
        # Cancel активные tasks при закрытии соединения
        if current_chat_task and not current_chat_task.done():
            current_chat_task.cancel()
        if current_llm_task and not current_llm_task.done():
            current_llm_task.cancel()
        if tts_task and not tts_task.done():
            tts_task.cancel()
        return
    except Exception as e:
        logger.exception("handler crashed with unexpected error")
        # Короткая причина (reason должен быть коротким)
        try:
            await ws.close(code=1011, reason="internal_error")
        except:
            pass
    finally:
        # Отменяем все активные задачи при закрытии соединения
        print("[HANDLER] Закрытие соединения, отменяем задачи")
        if tts_task and not tts_task.done():
            tts_task.cancel()
            print("[HANDLER] TTS task отменен")


async def main():
    print(f"[boot] ws://{HOST}:{PORT}, health:{HEALTH_PORT}")

    # Graceful shutdown event
    stop_event = asyncio.Event()

    def _stop(*_):
        print("[SHUTDOWN] Получен сигнал завершения")
        stop_event.set()

    # Настраиваем обработчики сигналов
    loop = asyncio.get_running_loop()
    for s in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(s, _stop)

    # Инициализируем HTTP клиенты
    await init_openai_http()
    if TTS_PROVIDER == "openai":
        await init_tts_api_http()
    await init_tts_http()

    # Запускаем health сервер
    health_srv = await health_server()

    try:
        # Отключаем compression для минимального CPU overhead и latency
        async with websockets.serve(
            handler,
            HOST,
            PORT,
            compression=None,  # ОТКЛЮЧАЕМ COMPRESSION для скорости
            max_size=4 * 1024 * 1024,  # Уменьшаем лимит для защиты
            ping_interval=None,  # Отключаем ping - используем клиентский keep-alive
            ping_timeout=None,
        ):
            print("[boot] WS сервер запущен, ждем сигнала завершения...")
            await stop_event.wait()
            print("[SHUTDOWN] Начинаем graceful shutdown...")
    finally:
        # Закрываем HTTP клиенты
        await close_openai_http()
        await close_tts_api_http()
        await close_tts_http()

        # Закрываем health сервер
        if health_srv:
            health_srv.close()
            await health_srv.wait_closed()
            print("[SHUTDOWN] Health сервер закрыт")

        print("[SHUTDOWN] Graceful shutdown завершен")


if __name__ == "__main__":
    asyncio.run(main())


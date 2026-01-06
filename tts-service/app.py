import asyncio
import io
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import librosa
import numpy as np
import soundfile as sf
import torch
import torchaudio
from fastapi import BackgroundTasks, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, validator

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Конфигурация моделей TTS
MODEL_CONFIGS = {
    "silero_ru": {
        "repo": "snakers4/silero-models",
        "model": "silero_tts",
        "language": "ru",
        "model_id": "v5_1_ru",
        "voices": ["eugene", "aidar", "xenia", "baya", "kseniya", "random"],
        "default_voice": "eugene",
        "sample_rate": 48000,
        "max_text_length": 5000
    },
    "silero_en": {
        "repo": "snakers4/silero-models",
        "model": "silero_tts",
        "language": "en",
        "model_id": "v3_en",
        "voices": ["en_0", "en_1", "en_2", "en_3", "en_4", "en_5", "en_6", "en_7", "en_8", "en_9", "en_10", "en_11", "en_12", "en_13", "en_14", "en_15", "random"],
        "default_voice": "en_0",
        "sample_rate": 48000,
        "max_text_length": 5000
    },
    "silero_de": {
        "repo": "snakers4/silero-models",
        "model": "silero_tts",
        "language": "de",
        "model_id": "v3_de",
        "voices": ["karlsson", "eva_k", "random"],
        "default_voice": "karlsson",
        "sample_rate": 48000,
        "max_text_length": 5000
    }
}

# Эмоциональные предустановки
EMOTION_PRESETS = {
    "neutral": {"speed": 1.0, "pause": 0.3},
    "happy":   {"speed": 1.1, "pause": 0.2},
    "sad":     {"speed": 0.9, "pause": 0.5},
    "angry":   {"speed": 1.15, "pause": 0.15},
}

# Глобальные переменные
app = FastAPI(title="Universal TTS API Service", version="1.0.0")
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
model_cache = {}
model_lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
tts_semaphore = asyncio.Semaphore(1)

# Директория для временных файлов
TEMP_DIR = Path("temp_audio")
TEMP_DIR.mkdir(exist_ok=True)

# Pydantic модели
class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000, description="Текст для озвучки")
    model: str = Field("silero_ru", description="Модель TTS")
    voice: Optional[str] = Field(None, description="Голос для озвучки")
    speed: Optional[float] = Field(1.0, ge=0.1, le=3.0, description="Скорость речи")
    emotion: Optional[str] = Field("neutral", description="Эмоциональная окраска")
    pause_between_sentences: Optional[float] = Field(0.3, ge=0.0, le=2.0, description="Пауза между предложениями")

    # Временно отключены pydantic валидаторы из-за deprecated warnings
    # @validator('model')
    # def validate_model(cls, v):
    #     if v not in MODEL_CONFIGS:
    #         available = list(MODEL_CONFIGS.keys())
    #         raise ValueError(f"Модель '{v}' не поддерживается. Доступные: {available}")
    #     return v

    # @validator('voice')
    # def validate_voice(cls, v, values):
    #     if 'model' in values and v:
    #         model_config = MODEL_CONFIGS[values['model']]
    #         if v not in model_config['voices']:
    #             raise ValueError(f"Голос '{v}' не поддерживается для модели '{values['model']}'. Доступные: {model_config['voices']}")
    #     return v

    # @validator('emotion')
    # def validate_emotion(cls, v):
    #     if v not in EMOTION_PRESETS:
    #         available = list(EMOTION_PRESETS.keys())
    #         raise ValueError(f"Эмоция '{v}' не поддерживается. Доступные: {available}")
    #     return v

class TTSResponse(BaseModel):
    success: bool
    audio_url: str
    duration: float
    sample_rate: int
    file_size: int

def cleanup_old_files():
    """Очистка старых временных файлов (старше 1 часа)"""
    current_time = time.time()
    for file_path in TEMP_DIR.glob("*.wav"):
        if current_time - file_path.stat().st_mtime > 3600:
            try:
                file_path.unlink()
                logger.info(f"Удален старый файл: {file_path}")
            except Exception as e:
                logger.error(f"Не удалось удалить файл {file_path}: {e}")

def load_model(model_name: str):
    """Загрузка модели TTS (с кэшированием и блокировкой)"""
    if model_name in model_cache:
        return model_cache[model_name]

    with model_lock:
        # Double-check после блокировки
        if model_name in model_cache:
            return model_cache[model_name]

        logger.info(f"Загрузка модели {model_name}...")
        try:
            model_config = MODEL_CONFIGS[model_name]
            model, _ = torch.hub.load(
                repo_or_dir=model_config["repo"],
                model=model_config["model"],
                language=model_config["language"],
                speaker=model_config["model_id"]
            )
            model.to(device)
            model_cache[model_name] = model
            logger.info(f"Модель {model_name} загружена успешно")
            return model
        except Exception as e:
            logger.error(f"Ошибка загрузки модели {model_name}: {e}")
            raise

def split_text_by_sentences(text: str, pause_duration: float) -> List[Dict[str, Any]]:
    """Разбиение текста на предложения с паузами"""
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    result = []
    for i, sentence in enumerate(sentences):
        if sentence.strip():
            result.append({
                "text": sentence.strip(),
                "pause_after": pause_duration if i < len(sentences) - 1 else 0.0
            })
    return result

def generate_audio(text: str, model_name: str, voice: str, speed: float = 1.0,
                  emotion: str = "neutral", pause_between_sentences: float = 0.3):
    """Основная функция генерации аудио"""
    try:
        model_config = MODEL_CONFIGS[model_name]
        model = load_model(model_name)

        # Применение эмоциональных предустановок
        emotion_config = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["neutral"])
        effective_speed = speed * emotion_config["speed"]
        effective_pause = emotion_config["pause"]

        # Разбиение текста на предложения
        sentences = split_text_by_sentences(text, effective_pause)

        # Генерация аудио по предложениям
        audio_parts = []
        sample_rate = model_config["sample_rate"]

        with torch.inference_mode():
            for sentence_info in sentences:
                sentence_text = sentence_info["text"]
                if not sentence_text.strip():
                    continue

                # Генерация аудио для предложения
                sentence_audio = model.apply_tts(
                    text=sentence_text,
                    speaker=voice if voice != "random" else model_config["default_voice"],
                    sample_rate=sample_rate
                )

                # Преобразование в numpy
                if isinstance(sentence_audio, torch.Tensor):
                    sentence_audio = sentence_audio.cpu().numpy()

                audio_parts.append(sentence_audio)

                # Добавление паузы если нужно
                if sentence_info["pause_after"] > 0:
                    pause_samples = int(sample_rate * sentence_info["pause_after"])
                    pause_audio = np.zeros(pause_samples, dtype=np.float32)
                    audio_parts.append(pause_audio)

        # Объединение всех частей
        if audio_parts:
            combined_audio = np.concatenate(audio_parts)
        else:
            combined_audio = np.array([], dtype=np.float32)

        # Применение изменения скорости
        realtime_mode = os.getenv("REALTIME_MODE", "0") == "1"
        if effective_speed != 1.0:
            if realtime_mode:
                # В realtime режиме отключаем дорогой time-stretch
                # Скорость регулируем через параметры модели
                logger.debug("Realtime mode: skipping time-stretch for speed")
            else:
                combined_audio = librosa.effects.time_stretch(combined_audio.astype(np.float32), rate=effective_speed)

        # Dithering и нормализация
        combined_audio = combined_audio.astype(np.float32)

        # Очистка GPU памяти
        if device.type == "cuda":
            torch.cuda.synchronize()
            torch.cuda.empty_cache()

        return combined_audio, sample_rate

    except Exception as e:
        logger.error(f"Ошибка генерации аудио: {e}")
        raise

@app.on_event("startup")
async def startup_event():
    """Инициализация при запуске"""
    logger.info("🚀 Запуск Universal TTS API Service")
    cleanup_old_files()

    # Прогрев моделей для ускорения первого запроса
    logger.info("🔥 Прогрев моделей TTS...")
    for model_name in MODEL_CONFIGS:
        try:
            load_model(model_name)
            logger.info(f"✅ Модель {model_name} прогрета")
        except Exception as e:
            logger.error(f"❌ Не удалось прогреть {model_name}: {e}")

    # Прогрев ACK фраз для ускорения первых запросов
    ACK_TEXTS = ["Понял.", "Секунду.", "Окей."]
    try:
        for ack_text in ACK_TEXTS:
            _ = generate_audio(ack_text, "silero_ru", MODEL_CONFIGS["silero_ru"]["default_voice"],
                             speed=1.05, emotion="neutral", pause_between_sentences=0.12)
        logger.info("✅ ACK фразы прогреты")
    except Exception as e:
        logger.warning(f"ACK прогрев не удался: {e}")

@app.get("/")
async def root():
    """Корневая информация о сервисе"""
    return {
        "service": "Universal TTS API Service",
        "version": "1.0.0",
        "description": "Высокопроизводительный API для преобразования текста в речь",
        "endpoints": {
            "GET /": "Эта информация",
            "GET /health": "Проверка здоровья",
            "GET /models": "Список моделей",
            "POST /tts": "Генерация речи"
        }
    }

@app.get("/health")
async def health_check():
    """Проверка здоровья сервиса"""
    gpu_info = {}
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        gpu_info = {
            "gpu_name": torch.cuda.get_device_name(0),
            "total_gb": props.total_memory // 1024**3,
            "allocated_gb": torch.cuda.memory_allocated(0) // 1024**3,
            "free_gb": (props.total_memory - torch.cuda.memory_reserved(0)) // 1024**3,
        }

    return {
        "status": "healthy",
        "device": str(device),
        "gpu_info": gpu_info,
        "models_loaded": list(model_cache.keys()),
        "temp_files": len(list(TEMP_DIR.glob("*.wav")))
    }

@app.get("/models")
async def get_models():
    """Список доступных моделей"""
    return {
        "models": MODEL_CONFIGS,
        "emotions": list(EMOTION_PRESETS.keys())
    }

@app.post("/tts", response_model=TTSResponse)
async def text_to_speech(request: TTSRequest, background_tasks: BackgroundTasks):
    """Основной эндпоинт озвучки текста"""
    try:
        async with tts_semaphore:
            # Генерация аудио в thread pool
            audio_data, sample_rate = await asyncio.get_event_loop().run_in_executor(
                executor, generate_audio,
                request.text, request.model, request.voice or MODEL_CONFIGS[request.model]["default_voice"],
                request.speed, request.emotion, request.pause_between_sentences
            )

            # Сохранение аудио файла
            file_id = str(uuid.uuid4())
            file_path = TEMP_DIR / f"{file_id}.wav"

            # Сохранение как WAV
            import soundfile as sf
            sf.write(str(file_path), audio_data, sample_rate, subtype='PCM_16')

            # Получение размера файла
            file_size = file_path.stat().st_size
            duration = len(audio_data) / sample_rate

            # Добавление задачи очистки в background
            background_tasks.add_task(cleanup_old_files)

            audio_url = f"/audio/{file_id}.wav"

            logger.info(f"✅ Аудио сгенерировано: {file_id}, длительность: {duration:.2f}s, размер: {file_size} bytes")

            return TTSResponse(
                success=True,
                audio_url=audio_url,
                duration=duration,
                sample_rate=sample_rate,
                file_size=file_size
            )

    except Exception as e:
        logger.error(f"❌ Ошибка генерации TTS: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/audio/{file_id}.wav")
async def get_audio(file_id: str):
    """Скачивание аудиофайла"""
    file_path = TEMP_DIR / f"{file_id}.wav"
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")

    return FileResponse(
        path=str(file_path),
        media_type="audio/wav",
        filename=f"{file_id}.wav"
    )

@app.post("/tts_wav")
async def tts_wav(request: TTSRequest):
    """Быстрый эндпоинт TTS - возвращает WAV байты напрямую"""
    t0 = time.time()

    try:
        # Валидация
        model_name = request.model
        voice = request.voice or MODEL_CONFIGS[model_name]["default_voice"]

        # Realtime профиль
        realtime_mode = os.getenv("REALTIME_MODE", "0") == "1"
        pause = request.pause_between_sentences
        speed = request.speed
        emotion = request.emotion

        if realtime_mode:
            # Минимизируем паузы для скорости
            pause = 0.12 if pause is None else min(pause, 0.15)
            emotion = "neutral" if not emotion else emotion
            speed = 1.05 if speed is None else speed

        # Генерация аудио
        audio_data, sample_rate = await asyncio.get_event_loop().run_in_executor(
            executor, generate_audio,
            request.text, model_name, voice,
            speed or 1.0, emotion or "neutral", pause if pause is not None else 0.3
        )

        # Пакуем WAV в памяти
        buf = io.BytesIO()
        sf.write(buf, audio_data, sample_rate, format="WAV", subtype="PCM_16")
        wav_bytes = buf.getvalue()

        dt_ms = int((time.time() - t0) * 1000)
        logger.info(".2f"                                   f"voice={voice}")

        return Response(content=wav_bytes, media_type="audio/wav")

    except Exception as e:
        logger.error(f"❌ Ошибка генерации TTS WAV: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/cleanup")
async def cleanup_endpoint():
    """Очистка временных файлов"""
    cleanup_old_files()
    return {"message": "Очистка завершена"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)

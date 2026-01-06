# Примеры работы с API голосового ассистента (Python)

import requests
import asyncio
import websockets
import json
import io
from pydub import AudioSegment
from pydub.playback import play

# =============================================================================
# TTS API - Синтез речи
# =============================================================================

def tts_simple(text="Привет, мир!", voice="eugene"):
    """Простая генерация речи"""
    url = "http://localhost:8002/tts_wav"

    data = {
        "text": text,
        "model": "silero_ru",
        "voice": voice,
        "speed": 1.0
    }

    response = requests.post(url, json=data)

    if response.status_code == 200:
        # Сохранить как файл
        with open("output.wav", "wb") as f:
            f.write(response.content)
        print("✓ Аудио сохранено в output.wav")

        # Или воспроизвести сразу
        audio = AudioSegment.from_wav(io.BytesIO(response.content))
        play(audio)
    else:
        print(f"✗ Ошибка: {response.status_code}")

# =============================================================================
# TTS API - Проверка здоровья
# =============================================================================

def check_tts_health():
    """Проверить статус TTS сервиса"""
    response = requests.get("http://localhost:8002/health")
    return response.json()

# =============================================================================
# STT WebSocket - Простой клиент
# =============================================================================

class SimpleSTTClient:
    def __init__(self):
        self.uri = "ws://localhost:2700"

    async def connect_and_test(self):
        """Простое подключение и тест"""
        try:
            async with websockets.connect(self.uri) as websocket:
                # Отправляем конфигурацию
                config = {"config": {"sample_rate": 16000, "words": False}}
                await websocket.send(json.dumps(config))
                print("✓ Подключено к STT")

                # Ждем подтверждения
                response = await websocket.recv()
                data = json.loads(response)
                print(f"✓ Получен ответ: {data.get('event', 'unknown')}")

        except Exception as e:
            print(f"✗ Ошибка подключения: {e}")

# =============================================================================
# Использование
# =============================================================================

if __name__ == "__main__":
    # Пример 1: Генерация речи
    print("🎵 Генерация речи...")
    tts_simple("Привет! Как дела?")

    # Пример 2: Проверка здоровья TTS
    print("\n🏥 Проверка здоровья TTS...")
    health = check_tts_health()
    print(f"Статус: {health.get('status')}")
    print(f"Модели: {health.get('models_loaded')}")

    # Пример 3: STT подключение
    print("\n🎤 Подключение к STT...")
    client = SimpleSTTClient()
    asyncio.run(client.connect_and_test())

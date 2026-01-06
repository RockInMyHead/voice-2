# Руководство по API AI Голосового Ассистента

## Обзор

Проект состоит из трех основных компонентов с REST и WebSocket API:

1. **STT Backend** - WebSocket API для распознавания речи
2. **TTS Service** - REST API для синтеза речи
3. **Frontend** - Веб-интерфейс

## 1. STT Backend API (WebSocket)

### Подключение
```javascript
const ws = new WebSocket('ws://localhost:2700');

// Обязательная конфигурация при подключении
ws.onopen = () => {
    ws.send(JSON.stringify({
        config: {
            sample_rate: 16000,  // 16kHz - оптимально для Vosk
            words: false         // Возвращать ли временные метки слов
        }
    }));
};
```

### Отправка аудио данных

#### Аудио поток (основной режим)
```javascript
// Получение доступа к микрофону
const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
        channelCount: 1,      // Моно
        sampleRate: 16000,    // 16kHz
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true
    }
});

// Создание AudioContext
const audioContext = new AudioContext({ sampleRate: 16000 });
const source = audioContext.createMediaStreamSource(stream);

// Создание PCM Worklet
await audioContext.audioWorklet.addModule('/path/to/pcm-worklet.js');
const workletNode = new AudioWorkletNode(audioContext, 'pcm-worklet');

// Обработка PCM чанков
workletNode.port.onmessage = (event) => {
    const { pcm } = event.data;  // Int16Array с PCM данными
    if (ws.readyState === WebSocket.OPEN) {
        ws.send(pcm);  // Отправка бинарных данных
    }
};

// Подключение
source.connect(workletNode);
```

#### Команды управления
```javascript
// Сброс текущей фразы (финализация)
ws.send(JSON.stringify({ reset: 1 }));

// Завершение сессии
ws.send(JSON.stringify({ eof: 1 }));
```

### Получение данных

#### Типы сообщений

**1. Ready (инициализация успешна)**
```json
{
  "event": "ready",
  "sample_rate": 16000,
  "frame_ms": 20,
  "vad_mode": 2,
  "early_pause_ms": 350,
  "final_pause_ms": 1100,
  "stable_ms": 350
}
```

**2. Partial (промежуточное распознавание)**
```json
{
  "type": "partial",
  "partial": "привет как",
  "result": []
}
```

**3. Final (окончательное распознавание)**
```json
{
  "type": "final",
  "text": "привет как дела",
  "result": []
}
```

**4. LLM ответы**
```json
// Начало генерации
{
  "type": "llm_start",
  "utterance_id": 1,
  "text": "привет как дела"
}

// Streaming дельты
{
  "type": "llm_delta",
  "utterance_id": 1,
  "delta": "Привет! "
}

// Окончание
{
  "type": "llm_end",
  "utterance_id": 1
}
```

**5. TTS аудио**
```json
// Начало TTS
{
  "type": "tts_start",
  "utterance_id": 1,
  "mime": "audio/wav"
}

// Аудио данные (за этим следует бинарный WAV)
{
  "type": "tts_audio",
  "utterance_id": 1,
  "mime": "audio/wav"
}

// Окончание TTS
{
  "type": "tts_end",
  "utterance_id": 1
}
```

### Бинарный протокол TTS

После сообщения `tts_audio` сервер отправляет бинарные WAV данные:
```
[MAGIC 4 байта] [utterance_id 4 байта] [MIME 2 байта] [длина 4 байта] [WAV данные]
```

- **MAGIC**: `b"AUD0"` (0x41554430)
- **utterance_id**: uint32 little-endian
- **MIME**: uint16 (1 = WAV)
- **длина**: uint32 little-endian

## 2. TTS Service API (REST)

Базовый URL: `http://localhost:8002`

### Health Check
```bash
GET /health
```

**Ответ:**
```json
{
  "status": "healthy",
  "device": "cpu",
  "gpu_info": {},
  "models_loaded": ["silero_ru", "silero_en", "silero_de"],
  "temp_files": 0
}
```

### Получение списка моделей
```bash
GET /models
```

**Ответ:**
```json
{
  "models": {
    "silero_ru": {
      "repo": "snakers4/silero-models",
      "model": "silero_tts",
      "language": "ru",
      "model_id": "v5_1_ru",
      "voices": ["eugene", "aidar", "xenia", "baya", "kseniya", "random"],
      "default_voice": "eugene",
      "sample_rate": 48000,
      "max_text_length": 5000
    }
  },
  "emotions": ["neutral", "happy", "sad", "angry"]
}
```

### Генерация речи (с URL файла)
```bash
POST /tts
Content-Type: application/json

{
  "text": "Привет, как дела?",
  "model": "silero_ru",
  "voice": "eugene",
  "speed": 1.0,
  "emotion": "neutral",
  "pause_between_sentences": 0.3
}
```

**Ответ:**
```json
{
  "success": true,
  "audio_url": "/audio/12345678-abcd-1234-5678-123456789abc.wav",
  "duration": 2.34,
  "sample_rate": 48000,
  "file_size": 225280
}
```

### Скачивание аудио файла
```bash
GET /audio/{file_id}.wav
```

### Генерация речи (прямые WAV байты)
```bash
POST /tts_wav
Content-Type: application/json

{
  "text": "Привет, мир!",
  "model": "silero_ru",
  "voice": "eugene",
  "speed": 1.0,
  "emotion": "neutral"
}
```

**Ответ:** Бинарные WAV данные

### Очистка временных файлов
```bash
DELETE /cleanup
```

## 3. Параметры конфигурации

### STT Backend
```bash
# WebSocket порт
PORT=2700

# Health check порт
HEALTH_PORT=8081

# Vosk модель
MODEL_PATH=/path/to/vosk/model

# VAD настройки
VAD_MODE=2
EARLY_PAUSE_MS=350
FINAL_PAUSE_MS=1100

# LLM настройки
LLM_PROVIDER=openai
LLM_API_KEY=your_key
LLM_MODEL=gpt-3.5-turbo

# TTS настройки
TTS_PROVIDER=local
TTS_BASE_URL=http://127.0.0.1:8002
```

### TTS Service
```bash
# Порт сервиса
PORT=8002

# Realtime режим (минимизирует задержки)
REALTIME_MODE=1
```

## 4. Примеры использования

### JavaScript: Полный голосовой ассистент
```javascript
class VoiceAssistant {
    constructor() {
        this.ws = null;
        this.audioContext = null;
        this.isRecording = false;
    }

    async connect() {
        this.ws = new WebSocket('ws://localhost:2700');

        this.ws.onopen = () => {
            this.ws.send(JSON.stringify({
                config: { sample_rate: 16000, words: false }
            }));
        };

        this.ws.onmessage = (event) => {
            if (event.data instanceof ArrayBuffer) {
                this.playAudio(event.data);
            } else {
                const data = JSON.parse(event.data);
                console.log('Получено:', data);
            }
        };
    }

    async startRecording() {
        const stream = await navigator.mediaDevices.getUserMedia({
            audio: { channelCount: 1, sampleRate: 16000 }
        });

        this.audioContext = new AudioContext({ sampleRate: 16000 });
        const source = this.audioContext.createMediaStreamSource(stream);

        await this.audioContext.audioWorklet.addModule('pcm-worklet.js');
        const workletNode = new AudioWorkletNode(this.audioContext, 'pcm-worklet');

        workletNode.port.onmessage = (event) => {
            if (this.ws.readyState === WebSocket.OPEN) {
                this.ws.send(event.data.pcm);
            }
        };

        source.connect(workletNode);
        this.isRecording = true;
    }

    stopRecording() {
        if (this.audioContext) {
            this.audioContext.close();
            this.audioContext = null;
        }
        this.isRecording = false;
    }

    playAudio(data) {
        // Парсинг бинарного протокола и воспроизведение
        const buffer = new Uint8Array(data);
        const wavBytes = buffer.slice(14); // WAV данные после заголовка
        const blob = new Blob([wavBytes], { type: 'audio/wav' });
        const audio = new Audio(URL.createObjectURL(blob));
        audio.play();
    }
}
```

### Python: Генерация речи через TTS API
```python
import requests

def generate_speech(text, voice="eugene"):
    response = requests.post('http://localhost:8002/tts_wav', json={
        "text": text,
        "model": "silero_ru",
        "voice": voice,
        "speed": 1.0,
        "emotion": "neutral"
    })

    if response.status_code == 200:
        with open('output.wav', 'wb') as f:
            f.write(response.content)
        print("Аудио сохранено в output.wav")
    else:
        print(f"Ошибка: {response.status_code}")

# Использование
generate_speech("Привет, мир!")
```

### cURL: Тестирование TTS API
```bash
# Health check
curl http://localhost:8002/health

# Генерация речи
curl -X POST http://localhost:8002/tts_wav \
  -H "Content-Type: application/json" \
  -d '{"text": "Привет, как дела?", "model": "silero_ru", "voice": "eugene"}' \
  --output speech.wav

# Получение списка моделей
curl http://localhost:8002/models
```

## 5. Мониторинг и отладка

### Проверка здоровья сервисов
```bash
# STT Backend
curl http://localhost:8081/health

# TTS Service
curl http://localhost:8002/health
```

### Логи сервера
```bash
# STT Backend логи
tail -f /path/to/stt-vosk/backend/logs/stt.log

# TTS Service логи (в терминале)
```

### WebSocket тестирование
```bash
# Установка websocat
brew install websocat

# Подключение к STT
websocat ws://localhost:2700

# Отправка конфигурации
{"config": {"sample_rate": 16000}}
```

## 6. Производительность

- **STT задержка**: <500мс для распознавания
- **LLM задержка**: <2с для первого токена
- **TTS задержка**: ~100-500мс на фразу
- **Одновременные пользователи**: 10-50 (зависит от оборудования)
- **Качество аудио**: 16kHz PCM для STT, 48kHz WAV для TTS

## 7. Распространенные проблемы

### Проблемы с WebSocket
- **Соединение не устанавливается**: Проверьте порт 2700
- **Нет распознавания**: Проверьте `MODEL_PATH` и модель Vosk
- **LLM не отвечает**: Проверьте `LLM_API_KEY`

### Проблемы с TTS
- **Нет звука**: Проверьте модель и голос
- **Качество низкое**: Используйте `silero_ru` с качественными голосами
- **Долгая генерация**: Включите `REALTIME_MODE=1`

### Сетевые проблемы
- **CORS ошибки**: Добавьте заголовки в frontend
- **Timeout**: Увеличьте таймауты в конфигурации

## 8. Продакшн развертывание

### Docker
```bash
# Сборка образов
docker build -t stt-backend ./stt-vosk/backend
docker build -t tts-service ./tts-service

# Запуск
docker run -p 2700:2700 -p 8081:8081 stt-backend
docker run -p 8002:8002 tts-service
```

### Nginx прокси
```nginx
# WebSocket прокси
location /ws {
    proxy_pass http://127.0.0.1:2700;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
}

# REST API прокси
location /api/tts/ {
    proxy_pass http://127.0.0.1:8002/;
}
```

Это полное руководство по работе с API голосового ассистента! 🚀

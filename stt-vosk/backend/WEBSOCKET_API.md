# WebSocket API для Real-time STT + LLM + TTS

## Подключение

```javascript
const ws = new WebSocket('ws://your-server:2700');

// Обязательная начальная конфигурация
ws.onopen = () => {
    ws.send(JSON.stringify({
        config: {
            sample_rate: 16000,  // 16kHz - оптимально для Vosk
            words: false         // Возвращать ли временные метки слов
        }
    }));
};
```

## Отправка данных

### Аудио данные (основной поток)

Отправляйте сырые PCM аудио данные в реальном времени:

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

// Создание AudioContext для обработки
const audioContext = new AudioContext({ sampleRate: 16000 });
const source = audioContext.createMediaStreamSource(stream);

// Создание Worklet для обработки аудио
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

### Команды управления

```javascript
// Сброс текущей фразы (финализация)
ws.send(JSON.stringify({ reset: 1 }));

// Тестовое сообщение (для отладки)
ws.send(JSON.stringify({
    type: "partial",
    partial: "тестовый текст"
}));

// Завершение сессии
ws.send(JSON.stringify({ eof: 1 }));
```

## Получение данных

### Сообщения от сервера

#### 1. Ready (инициализация успешна)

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

#### 2. Partial (промежуточное распознавание)

```json
{
  "type": "partial",
  "partial": "привет как",
  "result": []
}
```

#### 3. Final (окончательное распознавание)

```json
{
  "type": "final",
  "text": "привет как дела",
  "result": []
}
```

#### 4. LLM ответы

```json
// Начало LLM генерации
{
  "type": "llm_start",
  "utterance_id": 1,
  "text": "привет как дела"
}

// Метрика первого токена
{
  "type": "metric",
  "utterance_id": 1,
  "llm_first_token_ms": 450
}

// Дельта LLM (streaming)
{
  "type": "llm_delta",
  "utterance_id": 1,
  "delta": "Привет! "
}

// Окончание LLM
{
  "type": "llm_end",
  "utterance_id": 1
}
```

#### 5. TTS аудио

```json
// Начало TTS
{
  "type": "tts_start",
  "utterance_id": 1,
  "mime": "audio/wav"
}

// ACK аудио (короткое подтверждение)
{
  "type": "tts_audio",
  "utterance_id": 1,
  "mime": "audio/wav"
}
// За этим следует бинарный WAV файл

// Окончание TTS
{
  "type": "tts_end",
  "utterance_id": 1
}
```

#### 6. Ошибки

```json
{
  "type": "llm_error",
  "utterance_id": 1,
  "error": "API key invalid"
}

{
  "type": "tts_error",
  "utterance_id": 1,
  "error": "TTS synthesis failed"
}
```

#### 7. Управление (abort)

```json
{
  "type": "abort",
  "scope": "llm",  // или "tts"
  "reason": "barge_in_user_speaking",
  "utterance_id": 1
}
```

#### 8. Debug информация

```json
{
  "type": "debug",
  "msg": "LLM started from final pause",
  "text": "привет"
}
```

## Бинарный протокол TTS

После сообщения `tts_audio` сервер отправляет бинарные WAV данные:

```
[4 байта MAGIC] [4 байта utterance_id] [2 байта MIME] [4 байта длина] [WAV данные]
```

- MAGIC: `b"AUD0"` (0x41554430)
- utterance_id: uint32 little-endian
- MIME: uint16 (1 = WAV)
- length: uint32 little-endian
- data: WAV bytes

```javascript
// Обработка бинарных данных
ws.onmessage = (event) => {
    if (event.data instanceof ArrayBuffer || event.data instanceof Blob) {
        // Это бинарные аудио данные
        handleBinaryAudio(event.data);
        return;
    }

    // JSON сообщения
    const data = JSON.parse(event.data);
    handleJsonMessage(data);
};

function handleBinaryAudio(data) {
    const buffer = data instanceof ArrayBuffer ? new Uint8Array(data) : data;

    // Проверка MAGIC
    if (buffer.length < 14 || !buffer.slice(0, 4).every((b, i) => b === [65, 85, 68, 48][i])) {
        console.error('Invalid audio magic');
        return;
    }

    // Парсинг заголовка
    const view = new DataView(buffer.buffer);
    const utteranceId = view.getUint32(4, true);  // little-endian
    const mimeId = view.getUint16(8, true);
    const payloadLen = view.getUint32(10, true);

    if (mimeId !== 1) {  // MIME_WAV = 1
        console.error('Unsupported MIME:', mimeId);
        return;
    }

    // Извлечение WAV данных
    const wavBytes = buffer.slice(14, 14 + payloadLen);

    // Воспроизведение
    playAudio(wavBytes);
}
```

## PCM Worklet (обязателен)

Создайте файл `pcm-worklet.js`:

```javascript
class PCMWorklet extends AudioWorkletProcessor {
    process(inputs, outputs, parameters) {
        const input = inputs[0];
        if (!input || !input[0]) return true;

        const channelData = input[0];
        const pcm = new Int16Array(channelData.length);

        for (let i = 0; i < channelData.length; i++) {
            pcm[i] = Math.max(-32768, Math.min(32767, channelData[i] * 32768));
        }

        this.port.postMessage({ pcm: pcm });
        return true;
    }
}

registerProcessor('pcm-worklet', PCMWorklet);
```

## Полный пример интеграции

```javascript
class VoiceAssistant {
    constructor(serverUrl = 'ws://localhost:2700') {
        this.ws = null;
        this.audioContext = null;
        this.stream = null;
        this.workletNode = null;
        this.serverUrl = serverUrl;
        this.currentUtteranceId = 0;
        this.audioQueue = [];
        this.isPlaying = false;
    }

    async connect() {
        this.ws = new WebSocket(this.serverUrl);

        this.ws.onopen = () => {
            console.log('Connected to voice assistant');
            // Отправка конфигурации
            this.ws.send(JSON.stringify({
                config: { sample_rate: 16000, words: false }
            }));
        };

        this.ws.onmessage = (event) => {
            if (event.data instanceof ArrayBuffer) {
                this.handleBinaryAudio(event.data);
            } else {
                this.handleJsonMessage(JSON.parse(event.data));
            }
        };

        this.ws.onclose = () => {
            console.log('Disconnected from voice assistant');
        };

        this.ws.onerror = (error) => {
            console.error('WebSocket error:', error);
        };
    }

    async startRecording() {
        this.stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                channelCount: 1,
                sampleRate: 16000,
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true
            }
        });

        this.audioContext = new AudioContext({ sampleRate: 16000 });
        const source = this.audioContext.createMediaStreamSource(this.stream);

        await this.audioContext.audioWorklet.addModule('pcm-worklet.js');
        this.workletNode = new AudioWorkletNode(this.audioContext, 'pcm-worklet');

        this.workletNode.port.onmessage = (event) => {
            if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                this.ws.send(event.data.pcm);
            }
        };

        source.connect(this.workletNode);
        console.log('Recording started');
    }

    stopRecording() {
        if (this.workletNode) {
            this.workletNode.disconnect();
            this.workletNode = null;
        }
        if (this.stream) {
            this.stream.getTracks().forEach(track => track.stop());
            this.stream = null;
        }
        if (this.audioContext) {
            this.audioContext.close();
            this.audioContext = null;
        }
        console.log('Recording stopped');
    }

    handleJsonMessage(data) {
        switch (data.type) {
            case 'partial':
                console.log('Partial:', data.partial);
                break;
            case 'final':
                console.log('Final:', data.text);
                break;
            case 'llm_start':
                console.log('LLM started for utterance', data.utterance_id);
                break;
            case 'llm_delta':
                console.log('LLM delta:', data.delta);
                break;
            case 'llm_end':
                console.log('LLM ended');
                break;
            case 'tts_start':
                console.log('TTS started');
                break;
            case 'tts_end':
                console.log('TTS ended');
                break;
            case 'abort':
                console.log('Aborted:', data.scope, data.reason);
                break;
            default:
                console.log('Unknown message type:', data.type, data);
        }
    }

    handleBinaryAudio(data) {
        const buffer = new Uint8Array(data);
        // Парсинг бинарного протокола (см. выше)
        // Воспроизведение аудио
        this.playAudio(buffer.slice(14)); // WAV данные после заголовка
    }

    playAudio(wavBytes) {
        const blob = new Blob([wavBytes], { type: 'audio/wav' });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.play();
    }

    disconnect() {
        this.stopRecording();
        if (this.ws) {
            this.ws.close();
            this.ws = null;
        }
    }
}

// Использование
const assistant = new VoiceAssistant();
await assistant.connect();

// При нажатии кнопки "Говорить"
await assistant.startRecording();

// При отпускании кнопки
assistant.stopRecording();
```

## Настройки сервера

### Переменные окружения

```bash
# LLM
LLM_PROVIDER=openai
LLM_API_KEY=your_key
LLM_MODEL=gpt-3.5-turbo

# TTS
TTS_PROVIDER=local  # или openai
TTS_API_KEY=your_tts_key

# Audio
MODEL_PATH=/path/to/vosk/model
```

### Кастомизация

- **LLM промпт**: Измените системное сообщение в `build_llm_payload()`
- **ACK фразы**: Измените массив в `warmup_ack()`
- **VAD настройки**: Измените пороги в переменных окружения
- **TTS голос**: Измените `TTS_VOICE` и `TTS_MODEL`

## Отладка

### Логи сервера

```bash
tail -f logs/stt.log
```

### Тестирование

```bash
# Health check
curl http://localhost:8081/health

# Простой WebSocket тест
websocat ws://localhost:2700
# Затем отправьте JSON: {"config": {"sample_rate": 16000}}
```

Этот API позволяет полностью интегрировать voice assistant в любой frontend проект с поддержкой real-time STT, LLM и TTS! 🎯

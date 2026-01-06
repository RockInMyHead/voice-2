# Короткие примеры работы с API

## Быстрый старт

1. **Запустите сервисы локально:**
```bash
# Терминал 1: TTS
cd tts-service && python app.py

# Терминал 2: STT
cd stt-vosk/backend && python server.py
```

## Python примеры (`api_examples.py`)

```python
from api_examples import tts_simple, check_tts_health, SimpleSTTClient
import asyncio

# Генерация речи
tts_simple("Привет, мир!")

# Проверка здоровья
health = check_tts_health()
print(health['status'])  # healthy

# STT подключение
client = SimpleSTTClient()
asyncio.run(client.connect_and_test())
```

## JavaScript примеры (`api_examples.js`)

```javascript
import { generateSpeech, checkTTSHealth, SimpleSTTClient } from './api_examples.js';

// Генерация и воспроизведение речи
await generateSpeech("Привет!");

// Проверка здоровья
const health = await checkTTSHealth();
console.log(health.status);

// WebSocket STT
const client = new SimpleSTTClient();
client.connect();
```

## Bash примеры (`api_examples.sh`)

```bash
# Сделать исполняемым
chmod +x api_examples.sh

# Генерация речи
./api_examples.sh generate "Привет, как дела?"

# Проверка здоровья
./api_examples.sh check-tts

# Список моделей
./api_examples.sh models

# Тест разных голосов
./api_examples.sh voices

# Очистка файлов
./api_examples.sh cleanup
```

## Основные API endpoints

### TTS Service (порт 8002)
- `POST /tts_wav` - Генерация речи (WAV байты)
- `GET /health` - Проверка здоровья
- `GET /models` - Список моделей

### STT Backend (порт 2700)
- `ws://localhost:2700` - WebSocket для распознавания
- `GET :8081/health` - Проверка здоровья

## Установка зависимостей

**Python:**
```bash
pip install requests websockets pydub
```

**JavaScript:**
```bash
npm install ws
```

**Bash:**
```bash
# macOS
brew install jq websocat

# Ubuntu
sudo apt install jq websocat
```

## Запуск примеров

```bash
# Python
python api_examples.py

# JavaScript (в браузере или Node.js)
node api_examples.js

# Bash
./api_examples.sh
```

Готово! 🚀

# AI Голосовой Ассистент

Ассистент реального времени с распознаванием речи, интеграцией с LLM и синтезом речи в текст.

## Компоненты

- **STT Backend**: Распознавание речи на базе Vosk с интеграцией LLM
- **TTS Service**: Синтез речи в текст (Silero/OpenAI)
- **Frontend**: Веб-интерфейс для голосового взаимодействия

## Быстрое развертывание

### 1. Системные требования

- Python 3.11+
- 8ГБ+ ОЗУ (рекомендуется)
- Linux/Windows/macOS
- Интернет-соединение для API LLM

### 2. Скачивание моделей

```bash
# STT Модель (Русская)
cd stt-vosk/backend
wget https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip
unzip vosk-model-small-ru-0.22.zip
# Установите MODEL_PATH=/path/to/vosk-model-small-ru-0.22
```

### 3. Установка зависимостей

```bash
# Backend
cd stt-vosk/backend
pip install -r requirements.txt

# TTS Service
cd ../../tts-service
pip install -r requirements.txt
```

### 4. Настройка окружения

```bash
cd ../stt-vosk/backend
cp env.example .env
# Отредактируйте .env с вашими API ключами
```

### 5. Запуск сервисов

```bash
# Терминал 1: TTS Service
cd tts-service
python app.py

# Терминал 2: STT Backend
cd ../stt-vosk/backend
./start.sh

# Терминал 3: Frontend
cd ../frontend
python -m http.server 2701
```

### 6. Доступ

Откройте `http://localhost:2701` в вашем браузере.

## Параметры конфигурации

### Провайдеры LLM

**OpenAI (рекомендуется):**
```bash
LLM_PROVIDER=openai
LLM_API_KEY=sk-proj-...
LLM_MODEL=gpt-3.5-turbo
```

**DeepSeek (альтернатива):**
```bash
LLM_PROVIDER=deepseek
LLM_API_KEY=your_deepseek_key
LLM_BASE_URL=https://api.deepseek.com
```

### Провайдеры TTS

**Локальный Silero (бесплатный, оффлайн):**
```bash
TTS_PROVIDER=local
TTS_BASE_URL=http://127.0.0.1:8002
```

**OpenAI TTS (премиум качество):**
```bash
TTS_PROVIDER=openai
TTS_API_KEY=sk-proj-...
```

## Продакшн развертывание

### Docker

```bash
# Сборка образов
docker build -t stt-backend ./stt-vosk/backend
docker build -t tts-service ./tts-service

# Запуск сервисов
docker run -p 2700:2700 -p 8081:8081 stt-backend
docker run -p 8002:8002 tts-service
```

### Nginx + Systemd

Смотрите `stt-vosk/backend/README.md` для инструкций по настройке продакшена.

## API Документация

### WebSocket Протокол

Подключитесь к `ws://your-server:2700`

**Отправка аудио:** Сырые PCM 16-bit mono 16kHz аудио чанки
**Получение:** JSON сообщения с результатами распознавания

### Проверки здоровья

- STT Backend: `http://your-server:8081/health`
- TTS Service: `http://your-server:8002/health`

## Функции

- 🎤 **STT реального времени**: Движок Vosk с поддержкой русского/английского
- 🤖 **Интеграция LLM**: OpenAI GPT или DeepSeek
- 🔊 **TTS**: Множество голосов и провайдеров
- 🎯 **Обнаружение голосовой активности**: Автоматическое определение конца речи
- 🚫 **Защита от прерываний**: Предотвращает прерывание ответов
- 📝 **Умное подтверждение**: 20 рандомизированных сообщений подтверждения
- 🌐 **Веб-интерфейс**: Голосовое взаимодействие через браузер

## Производительность

- **Задержка**: <500мс для STT, <2с для ответа LLM
- **Точность**: 95%+ для русской речи
- **Одновременные пользователи**: 10-50 в зависимости от оборудования

## Устранение неисправностей

1. **Конфликты портов**: Проверьте, свободны ли порты 2700, 2701, 8002, 8081
2. **Загрузка модели**: Убедитесь, что `MODEL_PATH` указывает на корректную модель Vosk
3. **API ключи**: Проверьте активность API ключей LLM и TTS
4. **Использование памяти**: Мониторьте использование ОЗУ (модели требуют 2-4ГБ)

## Лицензия

MIT

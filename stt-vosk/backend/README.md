# STT-Vosk Backend

Real-time Speech-to-Text backend with LLM integration and TTS.

## Features

- 🎤 **STT**: Vosk-based speech recognition (Russian + English)
- 🤖 **LLM**: OpenAI GPT-3.5-turbo (configurable)
- 🔊 **TTS**: Silero (local) or OpenAI TTS API
- 🎯 **Real-time**: WebSocket streaming
- 🎚️ **Voice Activity Detection**: Automatic endpointing
- 🚫 **Barge-in**: Intelligent interruption handling
- 📝 **ACK Messages**: 20 randomized confirmation phrases

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Download Vosk Model

```bash
# Download Russian model (recommended)
wget https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip
unzip vosk-model-small-ru-0.22.zip
```

### 3. Configure Environment

```bash
cp env.example .env
# Edit .env with your API keys and paths
```

Required environment variables:
```bash
LLM_API_KEY=your_openai_api_key
MODEL_PATH=/path/to/vosk-model-small-ru-0.22
```

### 4. Start Server

```bash
# Using startup script
./start.sh

# Or manually
export LLM_API_KEY=your_key
export MODEL_PATH=/path/to/model
python server.py
```

## Configuration

### LLM Providers

**OpenAI (default):**
```bash
LLM_PROVIDER=openai
LLM_API_KEY=sk-...
LLM_MODEL=gpt-3.5-turbo  # or gpt-4-turbo
```

**DeepSeek:**
```bash
LLM_PROVIDER=deepseek
LLM_API_KEY=your_deepseek_key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
```

### TTS Providers

**Local Silero (default):**
```bash
TTS_PROVIDER=local
TTS_BASE_URL=http://127.0.0.1:8002
TTS_MODEL=silero_ru  # silero_ru, silero_en, silero_de
TTS_VOICE=eugene     # depends on model
```

**OpenAI TTS API:**
```bash
TTS_PROVIDER=openai
TTS_API_KEY=sk-...
# Uses OpenAI TTS API with voices: alloy, echo, fable, onyx, nova, shimmer
```

## API Usage

### WebSocket Connection

```javascript
const ws = new WebSocket('ws://localhost:2700');

// Send audio data
ws.send(audioChunk);

// Receive responses
ws.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.type === 'final') {
        console.log('Recognized:', data.text);
    }
};
```

### Health Check

```bash
curl http://localhost:8081/health
# Returns: ok
```

## Production Deployment

### System Requirements

- Python 3.11+
- 4GB+ RAM
- Linux/Windows/macOS
- Microphone/webcam for testing

### Docker Deployment (optional)

```dockerfile
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
EXPOSE 2700 8081

CMD ["./start.sh"]
```

### Nginx Reverse Proxy (recommended)

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location /ws {
        proxy_pass http://127.0.0.1:2700;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 86400;
    }

    location /health {
        proxy_pass http://127.0.0.1:8081/health;
    }
}
```

## Troubleshooting

### Common Issues

1. **Model not found**: Check `MODEL_PATH` in `.env`
2. **API key errors**: Verify `LLM_API_KEY` is correct
3. **TTS fails**: Check TTS service is running (`TTS_BASE_URL`)
4. **Port conflicts**: Change `PORT` and `HEALTH_PORT`

### Logs

Server logs are output to console. Check for:
- `[TTS] ACK кеширован` - ACK phrases cached
- `[OPENAI] Начинаем streaming` - LLM requests
- WebSocket connection/disconnection messages

### Performance Tuning

- **Vosk models**: `small` for speed, `large` for accuracy
- **LLM models**: GPT-3.5-turbo for speed, GPT-4 for quality
- **TTS**: Local Silero for offline, OpenAI for quality

## Architecture

```
┌─────────────────┐    WebSocket    ┌─────────────────┐
│   Frontend      │◄──────────────►│   Backend       │
│   (Browser)     │                │   (Python)      │
└─────────────────┘                └─────────────────┘
                                         │
                    ┌────────────────────┼────────────────────┐
                    │                    │                    │
            ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
            │    Vosk      │    │   OpenAI     │    │   TTS API    │
            │   (Local)    │    │   (Cloud)    │    │  (Local/API) │
            └──────────────┘    └──────────────┘    └──────────────┘
```

## License

MIT License

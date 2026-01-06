# AI Voice Assistant

Real-time voice assistant with speech recognition, LLM integration, and text-to-speech synthesis.

## Components

- **STT Backend**: Vosk-based speech recognition with LLM integration
- **TTS Service**: Text-to-speech synthesis (Silero/OpenAI)
- **Frontend**: Web interface for voice interaction

## Quick Deployment

### 1. System Requirements

- Python 3.11+
- 8GB+ RAM (recommended)
- Linux/Windows/macOS
- Internet connection for LLM APIs

### 2. Download Models

```bash
# STT Model (Russian)
cd stt-vosk/backend
wget https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip
unzip vosk-model-small-ru-0.22.zip
# Set MODEL_PATH=/path/to/vosk-model-small-ru-0.22
```

### 3. Install Dependencies

```bash
# Backend
cd stt-vosk/backend
pip install -r requirements.txt

# TTS Service
cd ../../tts-service
pip install -r requirements.txt
```

### 4. Configure Environment

```bash
cd ../stt-vosk/backend
cp env.example .env
# Edit .env with your API keys
```

### 5. Start Services

```bash
# Terminal 1: TTS Service
cd tts-service
python app.py

# Terminal 2: STT Backend
cd ../stt-vosk/backend
./start.sh

# Terminal 3: Frontend
cd ../frontend
python -m http.server 2701
```

### 6. Access

Open `http://localhost:2701` in your browser.

## Configuration Options

### LLM Providers

**OpenAI (recommended):**
```bash
LLM_PROVIDER=openai
LLM_API_KEY=sk-proj-...
LLM_MODEL=gpt-3.5-turbo
```

**DeepSeek (alternative):**
```bash
LLM_PROVIDER=deepseek
LLM_API_KEY=your_deepseek_key
LLM_BASE_URL=https://api.deepseek.com
```

### TTS Providers

**Local Silero (free, offline):**
```bash
TTS_PROVIDER=local
TTS_BASE_URL=http://127.0.0.1:8002
```

**OpenAI TTS (premium quality):**
```bash
TTS_PROVIDER=openai
TTS_API_KEY=sk-proj-...
```

## Production Deployment

### Docker

```bash
# Build images
docker build -t stt-backend ./stt-vosk/backend
docker build -t tts-service ./tts-service

# Run services
docker run -p 2700:2700 -p 8081:8081 stt-backend
docker run -p 8002:8002 tts-service
```

### Nginx + Systemd

See `stt-vosk/backend/README.md` for production setup instructions.

## API Documentation

### WebSocket Protocol

Connect to `ws://your-server:2700`

**Send audio:** Raw PCM 16-bit mono 16kHz audio chunks
**Receive:** JSON messages with recognition results

### Health Checks

- STT Backend: `http://your-server:8081/health`
- TTS Service: `http://your-server:8002/health`

## Features

- 🎤 **Real-time STT**: Vosk engine with Russian/English support
- 🤖 **LLM Integration**: OpenAI GPT or DeepSeek
- 🔊 **TTS**: Multiple voices and providers
- 🎯 **Voice Activity Detection**: Automatic speech endpointing
- 🚫 **Barge-in Protection**: Prevents interrupting responses
- 📝 **Smart ACK**: 20 randomized confirmation messages
- 🌐 **Web Interface**: Browser-based voice interaction

## Performance

- **Latency**: <500ms for STT, <2s for LLM response
- **Accuracy**: 95%+ for Russian speech
- **Concurrent users**: 10-50 depending on hardware

## Troubleshooting

1. **Port conflicts**: Check if ports 2700, 2701, 8002, 8081 are free
2. **Model loading**: Ensure `MODEL_PATH` points to valid Vosk model
3. **API keys**: Verify LLM and TTS API keys are active
4. **Memory usage**: Monitor RAM usage (models need 2-4GB)

## License

MIT

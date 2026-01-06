#!/bin/bash

# STT-Vosk Backend Production Startup Script

echo "🚀 Starting STT-Vosk Backend..."

# Load environment variables
if [ -f ".env" ]; then
    echo "📄 Loading .env file..."
    export $(grep -v '^#' .env | xargs)
fi

# Check required environment variables
if [ -z "$LLM_API_KEY" ]; then
    echo "❌ Error: LLM_API_KEY is not set"
    echo "Please set your LLM API key in .env file or environment"
    exit 1
fi

if [ -z "$MODEL_PATH" ]; then
    echo "❌ Error: MODEL_PATH is not set"
    echo "Please set the path to Vosk model in .env file or environment"
    exit 1
fi

# Check if model exists
if [ ! -d "$MODEL_PATH" ]; then
    echo "❌ Error: Model directory $MODEL_PATH does not exist"
    echo "Please download Vosk model and set correct MODEL_PATH"
    exit 1
fi

# Set default values if not set
export LLM_PROVIDER=${LLM_PROVIDER:-openai}
export LLM_BASE_URL=${LLM_BASE_URL:-https://api.openai.com}
export LLM_MODEL=${LLM_MODEL:-gpt-3.5-turbo}

export TTS_PROVIDER=${TTS_PROVIDER:-local}
export TTS_BASE_URL=${TTS_BASE_URL:-http://127.0.0.1:8002}
export TTS_MODEL=${TTS_MODEL:-silero_ru}
export TTS_VOICE=${TTS_VOICE:-eugene}
export TTS_SPEED=${TTS_SPEED:-0.93}

export HOST=${HOST:-0.0.0.0}
export PORT=${PORT:-2700}
export HEALTH_PORT=${HEALTH_PORT:-8081}

echo "📋 Configuration:"
echo "  LLM: $LLM_PROVIDER ($LLM_MODEL)"
echo "  TTS: $TTS_PROVIDER ($TTS_MODEL)"
echo "  Model: $MODEL_PATH"
echo "  Server: $HOST:$PORT"
echo "  Health: $HOST:$HEALTH_PORT"

# Start the server
echo "🎯 Starting server..."
exec python server.py

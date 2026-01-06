#!/bin/bash

# Примеры работы с API голосового ассистента (Bash)

# =============================================================================
# TTS API - Синтез речи
# =============================================================================

# Генерация речи и сохранение в файл
function generate_speech() {
    local text="${1:-Привет, мир!}"
    local voice="${2:-eugene}"

    echo "🎵 Генерация речи: $text"

    curl -X POST http://localhost:8002/tts_wav \
         -H "Content-Type: application/json" \
         -d "{\"text\": \"$text\", \"model\": \"silero_ru\", \"voice\": \"$voice\"}" \
         --output speech.wav --silent

    if [ $? -eq 0 ]; then
        echo "✓ Аудио сохранено в speech.wav"
        # Воспроизвести (macOS)
        afplay speech.wav 2>/dev/null &
    else
        echo "✗ Ошибка генерации речи"
    fi
}

# Получить информацию о файле
function generate_speech_info() {
    local text="$1"

    curl -X POST http://localhost:8002/tts \
         -H "Content-Type: application/json" \
         -d "{\"text\": \"$text\", \"model\": \"silero_ru\"}" \
         --silent | jq .
}

# =============================================================================
# Проверки здоровья
# =============================================================================

# Проверить TTS сервис
function check_tts() {
    echo "🏥 Проверка TTS сервиса..."
    curl -s http://localhost:8002/health | jq .
}

# Проверить STT сервис
function check_stt() {
    echo "🎤 Проверка STT сервиса..."
    curl -s http://localhost:8081/health
}

# =============================================================================
# Информация о моделях
# =============================================================================

# Получить список моделей TTS
function list_models() {
    echo "📋 Доступные модели TTS:"
    curl -s http://localhost:8002/models | jq '.models | keys[]'
}

# Получить эмоции
function list_emotions() {
    echo "😊 Доступные эмоции:"
    curl -s http://localhost:8002/models | jq '.emotions[]'
}

# =============================================================================
# WebSocket тест (простой)
# =============================================================================

# Тест подключения к WebSocket (требуется websocat)
function test_websocket() {
    if ! command -v websocat &> /dev/null; then
        echo "❌ Требуется websocat: brew install websocat"
        return 1
    fi

    echo "🔌 Тестирование WebSocket подключения..."
    echo '{"config": {"sample_rate": 16000}}' | websocat ws://localhost:2700
}

# =============================================================================
# Комплексные примеры
# =============================================================================

# Генерация приветствия с разными голосами
function test_voices() {
    local text="Привет! Я голосовой ассистент."

    for voice in eugene aidar xenia; do
        echo "🎭 Тестирование голоса: $voice"
        generate_speech "$text" "$voice"
        sleep 2
    done
}

# Генерация с разными эмоциями
function test_emotions() {
    local text="Как дела?"

    for emotion in neutral happy sad angry; do
        echo "😀 Тестирование эмоции: $emotion"
        curl -X POST http://localhost:8002/tts_wav \
             -H "Content-Type: application/json" \
             -d "{\"text\": \"$text\", \"model\": \"silero_ru\", \"emotion\": \"$emotion\"}" \
             --output "emotion_$emotion.wav" --silent
        echo "✓ Сохранено: emotion_$emotion.wav"
    done
}

# =============================================================================
# Очистка
# =============================================================================

# Очистить временные файлы TTS
function cleanup_tts() {
    echo "🧹 Очистка временных файлов TTS..."
    curl -X DELETE http://localhost:8002/cleanup --silent
    echo "✓ Очистка завершена"
}

# =============================================================================
# Использование
# =============================================================================

# Примеры команд:
# ./api_examples.sh generate_speech "Привет, как дела?"
# ./api_examples.sh check_tts
# ./api_examples.sh list_models
# ./api_examples.sh test_voices
# ./api_examples.sh cleanup_tts

# Если скрипт запущен напрямую
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    case "$1" in
        "generate")
            generate_speech "${2:-Привет!}" "${3:-eugene}"
            ;;
        "info")
            generate_speech_info "${2:-Тестовый текст}"
            ;;
        "check-tts")
            check_tts
            ;;
        "check-stt")
            check_stt
            ;;
        "models")
            list_models
            ;;
        "emotions")
            list_emotions
            ;;
        "voices")
            test_voices
            ;;
        "emotions-test")
            test_emotions
            ;;
        "websocket")
            test_websocket
            ;;
        "cleanup")
            cleanup_tts
            ;;
        *)
            echo "🎯 Использование:"
            echo "  $0 generate [текст] [голос]    - Генерация речи"
            echo "  $0 info [текст]               - Информация о генерации"
            echo "  $0 check-tts                  - Проверка TTS"
            echo "  $0 check-stt                  - Проверка STT"
            echo "  $0 models                     - Список моделей"
            echo "  $0 emotions                   - Список эмоций"
            echo "  $0 voices                     - Тест голосов"
            echo "  $0 emotions-test              - Тест эмоций"
            echo "  $0 websocket                  - Тест WebSocket"
            echo "  $0 cleanup                    - Очистка файлов"
            ;;
    esac
fi

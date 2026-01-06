// Примеры работы с API голосового ассистента (JavaScript)

// =============================================================================
// TTS API - Синтез речи
// =============================================================================

// Простая генерация речи
async function generateSpeech(text = "Привет, мир!") {
    const response = await fetch('http://localhost:8002/tts_wav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            text: text,
            model: "silero_ru",
            voice: "eugene",
            speed: 1.0
        })
    });

    if (response.ok) {
        const audioBlob = await response.blob();
        const audioUrl = URL.createObjectURL(audioBlob);
        const audio = new Audio(audioUrl);
        audio.play();
        console.log('✓ Речь сгенерирована и воспроизведена');
    } else {
        console.error('✗ Ошибка генерации речи');
    }
}

// Скачать аудио файл
async function downloadSpeech(text) {
    const response = await fetch('http://localhost:8002/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            text: text,
            model: "silero_ru",
            voice: "eugene"
        })
    });

    const data = await response.json();
    if (data.success) {
        // Скачать файл
        const link = document.createElement('a');
        link.href = `http://localhost:8002${data.audio_url}`;
        link.download = 'speech.wav';
        link.click();
        console.log('✓ Файл скачивается...');
    }
}

// =============================================================================
// TTS API - Проверка здоровья
// =============================================================================

async function checkTTSHealth() {
    const response = await fetch('http://localhost:8002/health');
    const data = await response.json();
    console.log('🏥 TTS статус:', data);
    return data;
}

// Получить список моделей
async function getModels() {
    const response = await fetch('http://localhost:8002/models');
    const data = await response.json();
    console.log('📋 Доступные модели:', data.models);
    return data;
}

// =============================================================================
// STT WebSocket - Простой клиент
// =============================================================================

class SimpleSTTClient {
    constructor() {
        this.ws = null;
        this.isConnected = false;
    }

    connect() {
        if (this.ws) return;

        this.ws = new WebSocket('ws://localhost:2700');

        this.ws.onopen = () => {
            console.log('✓ Подключено к STT');
            this.isConnected = true;

            // Отправляем конфигурацию
            this.ws.send(JSON.stringify({
                config: { sample_rate: 16000, words: false }
            }));
        };

        this.ws.onmessage = (event) => {
            if (typeof event.data === 'string') {
                const data = JSON.parse(event.data);
                console.log('📨 Получено:', data);

                // Обработка разных типов сообщений
                if (data.type === 'final') {
                    console.log('🎯 Финальный текст:', data.text);
                }
            }
        };

        this.ws.onclose = () => {
            console.log('✗ Отключено от STT');
            this.isConnected = false;
        };

        this.ws.onerror = (error) => {
            console.error('❌ Ошибка WebSocket:', error);
        };
    }

    disconnect() {
        if (this.ws) {
            this.ws.close();
            this.ws = null;
        }
    }

    // Отправка тестового текста (для отладки)
    sendTestText(text) {
        if (this.ws && this.isConnected) {
            this.ws.send(JSON.stringify({
                type: "partial",
                partial: text
            }));
        }
    }
}

// =============================================================================
// Голосовой ввод (микрофон)
// =============================================================================

class VoiceInput {
    constructor(sttClient) {
        this.sttClient = sttClient;
        this.mediaRecorder = null;
        this.audioContext = null;
        this.isRecording = false;
    }

    async startRecording() {
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: {
                    channelCount: 1,
                    sampleRate: 16000,
                    echoCancellation: true
                }
            });

            this.audioContext = new AudioContext({ sampleRate: 16000 });
            const source = this.audioContext.createMediaStreamSource(stream);

            // Загружаем PCM worklet
            await this.audioContext.audioWorklet.addModule('pcm-worklet.js');
            const workletNode = new AudioWorkletNode(this.audioContext, 'pcm-worklet');

            workletNode.port.onmessage = (event) => {
                if (this.sttClient.ws && this.sttClient.isConnected) {
                    this.sttClient.ws.send(event.data.pcm);
                }
            };

            source.connect(workletNode);
            this.isRecording = true;
            console.log('🎤 Запись начата');

        } catch (error) {
            console.error('❌ Ошибка доступа к микрофону:', error);
        }
    }

    stopRecording() {
        if (this.audioContext) {
            this.audioContext.close();
            this.audioContext = null;
        }
        this.isRecording = false;
        console.log('🎤 Запись остановлена');
    }
}

// =============================================================================
// Использование
// =============================================================================

// Пример 1: Генерация речи
document.getElementById('speak-btn')?.addEventListener('click', () => {
    generateSpeech("Привет! Я голосовой ассистент.");
});

// Пример 2: Проверка здоровья
document.getElementById('health-btn')?.addEventListener('click', async () => {
    await checkTTSHealth();
});

// Пример 3: Полный голосовой интерфейс
let sttClient = null;
let voiceInput = null;

document.getElementById('connect-btn')?.addEventListener('click', () => {
    sttClient = new SimpleSTTClient();
    sttClient.connect();
});

document.getElementById('record-btn')?.addEventListener('click', () => {
    if (!voiceInput) {
        voiceInput = new VoiceInput(sttClient);
    }

    if (voiceInput.isRecording) {
        voiceInput.stopRecording();
    } else {
        voiceInput.startRecording();
    }
});

// Экспорт для использования в других файлах
window.VoiceAPI = {
    generateSpeech,
    downloadSpeech,
    checkTTSHealth,
    getModels,
    SimpleSTTClient,
    VoiceInput
};

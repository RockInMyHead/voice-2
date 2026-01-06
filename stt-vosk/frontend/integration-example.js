/**
 * Voice Assistant WebSocket Integration
 * Простой пример интеграции с STT backend
 */

class VoiceAssistantIntegration {
    constructor(options = {}) {
        this.serverUrl = options.serverUrl || 'ws://localhost:2700';
        this.onPartial = options.onPartial || (() => {});
        this.onFinal = options.onFinal || (() => {});
        this.onLLMDelta = options.onLLMDelta || (() => {});
        this.onAudio = options.onAudio || (() => {});
        this.onError = options.onError || (() => {});

        this.ws = null;
        this.audioContext = null;
        this.stream = null;
        this.workletNode = null;
        this.isRecording = false;
    }

    /**
     * Подключение к серверу
     */
    async connect() {
        return new Promise((resolve, reject) => {
            this.ws = new WebSocket(this.serverUrl);

            this.ws.onopen = () => {
                console.log('Connected to voice assistant');
                // Отправка обязательной конфигурации
                this.ws.send(JSON.stringify({
                    config: { sample_rate: 16000, words: false }
                }));
                resolve();
            };

            this.ws.onmessage = (event) => this.handleMessage(event);
            this.ws.onclose = () => console.log('Disconnected');
            this.ws.onerror = (error) => {
                console.error('WebSocket error:', error);
                reject(error);
            };
        });
    }

    /**
     * Обработка сообщений от сервера
     */
    handleMessage(event) {
        if (event.data instanceof ArrayBuffer) {
            this.handleBinaryAudio(event.data);
            return;
        }

        const data = JSON.parse(event.data);

        switch (data.type) {
            case 'partial':
                this.onPartial(data.partial);
                break;
            case 'final':
                this.onFinal(data.text);
                break;
            case 'llm_delta':
                this.onLLMDelta(data.delta);
                break;
            case 'tts_audio':
                // Ожидаем бинарные данные после этого сообщения
                break;
            case 'llm_error':
            case 'tts_error':
                this.onError(data.error);
                break;
            default:
                console.log('Unknown message:', data);
        }
    }

    /**
     * Обработка бинарных аудио данных
     */
    handleBinaryAudio(data) {
        const buffer = new Uint8Array(data);

        // Проверка MAGIC (AUD0)
        if (buffer.length < 14 || !buffer.slice(0, 4).every((b, i) => b === [65, 85, 68, 48][i])) {
            return;
        }

        // Парсинг заголовка
        const view = new DataView(buffer.buffer);
        const utteranceId = view.getUint32(4, true);
        const mimeId = view.getUint16(8, true);
        const payloadLen = view.getUint32(10, true);

        if (mimeId !== 1) return; // Только WAV

        const wavBytes = buffer.slice(14, 14 + payloadLen);
        this.onAudio(wavBytes, utteranceId);
    }

    /**
     * Начало записи и отправки аудио
     */
    async startRecording() {
        if (this.isRecording) return;

        try {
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

            // Загрузка PCM worklet (должен быть доступен по пути /pcm-worklet.js)
            await this.audioContext.audioWorklet.addModule('/pcm-worklet.js');
            this.workletNode = new AudioWorkletNode(this.audioContext, 'pcm-worklet');

            this.workletNode.port.onmessage = (event) => {
                if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                    this.ws.send(event.data.pcm);
                }
            };

            source.connect(this.workletNode);
            this.isRecording = true;
            console.log('Recording started');

        } catch (error) {
            console.error('Failed to start recording:', error);
            throw error;
        }
    }

    /**
     * Остановка записи
     */
    stopRecording() {
        if (!this.isRecording) return;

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

        this.isRecording = false;
        console.log('Recording stopped');
    }

    /**
     * Сброс текущей фразы (финализация)
     */
    reset() {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify({ reset: 1 }));
        }
    }

    /**
     * Отключение
     */
    disconnect() {
        this.stopRecording();
        if (this.ws) {
            this.ws.close();
            this.ws = null;
        }
    }
}

// Пример использования
function initVoiceAssistant() {
    const assistant = new VoiceAssistantIntegration({
        onPartial: (text) => {
            document.getElementById('partial').textContent = text;
        },
        onFinal: (text) => {
            document.getElementById('final').textContent += text + '\n';
        },
        onLLMDelta: (delta) => {
            document.getElementById('llm-output').textContent += delta;
        },
        onAudio: (wavBytes, utteranceId) => {
            // Воспроизведение аудио
            const blob = new Blob([wavBytes], { type: 'audio/wav' });
            const url = URL.createObjectURL(blob);
            const audio = new Audio(url);
            audio.play();
        },
        onError: (error) => {
            console.error('Assistant error:', error);
        }
    });

    // Подключение
    assistant.connect().then(() => {
        console.log('Voice assistant ready');
    });

    // Кнопки управления
    document.getElementById('start-btn').onclick = () => assistant.startRecording();
    document.getElementById('stop-btn').onclick = () => assistant.stopRecording();
    document.getElementById('reset-btn').onclick = () => assistant.reset();

    return assistant;
}

// HTML структура
/*
<div id="voice-assistant">
    <button id="start-btn">🎤 Начать</button>
    <button id="stop-btn">⏹️ Остановить</button>
    <button id="reset-btn">🔄 Сброс</button>

    <div>
        <strong>Partial:</strong> <span id="partial"></span>
    </div>

    <div>
        <strong>Final:</strong>
        <pre id="final"></pre>
    </div>

    <div>
        <strong>LLM:</strong> <span id="llm-output"></span>
    </div>
</div>

<script src="pcm-worklet.js"></script>
<script src="integration-example.js"></script>
<script>
    document.addEventListener('DOMContentLoaded', () => {
        initVoiceAssistant();
    });
</script>
*/

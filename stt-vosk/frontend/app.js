let ws = null;
let audioCtx = null;
let stream = null;
let workletNode = null;

// Создаем WebSocket соединение сразу при загрузке
function initWebSocket() {
  if (ws) return; // Уже подключен

  console.log('Создаем WebSocket соединение...');
  ws = new WebSocket(WS_URL);
  ws.binaryType = "arraybuffer";

  ws.onopen = () => {
    console.log('WebSocket подключен');
    // конфиг: sample_rate обязателен, чтобы сервер корректно инициализировался
    ws.send(JSON.stringify({ config: { sample_rate: 16000, words: false } }));
    console.log('Конфиг отправлен');
    setStatus("ws connected");
    updateWSStatus();
  };

  ws.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer || ev.data instanceof Blob) {
      // Бинарный фрейм - аудио данные
      handleBinaryAudio(ev.data);
      return;
    }

    // Текстовый фрейм - JSON событие
    const msg = JSON.parse(ev.data);

    if (msg.event === "ready") {
      console.log('WS Ready with VAD params:', {
        sample_rate: msg.sample_rate,
        frame_ms: msg.frame_ms,
        vad_mode: msg.vad_mode,
        early_pause_ms: msg.early_pause_ms,
        final_pause_ms: msg.final_pause_ms,
        stable_ms: msg.stable_ms
      });

      // Запускаем keep-alive ping каждые 30 секунд
      setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          console.log('Отправка keep-alive ping');
          try {
            ws.send(JSON.stringify({ ping: Date.now() }));
          } catch (e) {
            console.error('Ошибка отправки ping:', e);
          }
        } else {
          console.log('WebSocket не готов для ping, readyState:', ws ? ws.readyState : 'null');
        }
      }, 30000);

      console.log('WebSocket ready обработан, соединение активно');
      return;
    }

    if (msg.event === "reconfigured") return;

    if (msg.type === "partial") {
      partialEl.textContent = msg.partial || "";
    }

    if (msg.type === "asr_early_endpoint") {
      console.log('🎯 Early endpoint:', msg.text);
      partialEl.style.color = "#4caf50"; // Зеленый для раннего endpoint
      partialEl.style.fontWeight = "bold";
      // Здесь можно автоматически запустить LLM/TTS
    }

    if (msg.type === "asr_final_endpoint") {
      console.log('🏁 Final endpoint');
      partialEl.style.color = ""; // Сбрасываем цвет
      partialEl.style.fontWeight = "";
    }

    if (msg.type === "final") {
      const text = msg.text || "";
      if (text.trim()) {
        appendFinal(text.trim());
        // НЕ отправляем авто-вопрос здесь - он отправляется через early endpoint
        console.log('Final ASR result:', text.trim());
      }
      partialEl.textContent = "";
    }




    if (msg.type === "llm_delta") {
      console.log('LLM delta:', msg.delta);
      // Если это первый delta, создаем сообщение DeepSeek
      if (!lastDeepSeekMessage) {
        lastDeepSeekMessage = addChatMessage("DeepSeek: ", false, true);
      }
      // Добавляем delta к сообщению DeepSeek
      updateLastDeepSeekMessage(msg.delta);
    }

    if (msg.type === "llm_end") {
      console.log('LLM end');
      // Финализируем ответ DeepSeek
      finalizeDeepSeekMessage();
      askBtn.disabled = false;
      askBtn.textContent = "Спросить";
    }

    if (msg.type === "llm_error") {
      console.log('LLM error:', msg.error);
      addChatMessage(`Ошибка DeepSeek: ${msg.error}`);
      askBtn.disabled = false;
      askBtn.textContent = "Спросить";
    }

    if (msg.type === "nlu_start") {
      console.log('NLU start:', msg.utterance_id, msg.text);
      // Показываем, что начался анализ
    }

    if (msg.type === "llm_start") {
      console.log('LLM start:', msg.utterance_id, msg.text);
      currentUtteranceId = msg.utterance_id;
      currentUtt = msg.utterance_id;  // для аудио плеера
      // Сбрасываем предыдущее сообщение
      if (lastDeepSeekMessage) {
        lastDeepSeekMessage.style.borderLeft = "none";
        lastDeepSeekMessage = null;
      }
    }

    if (msg.type === "llm_delta") {
      console.log('LLM delta:', msg.utterance_id, msg.delta);
      // Игнорируем старые utterance_id
      if (msg.utterance_id !== currentUtteranceId) {
        console.log('Ignoring old utterance_id:', msg.utterance_id, 'current:', currentUtteranceId);
        return;
      }

      // Если это первый delta, создаем сообщение DeepSeek
      if (!lastDeepSeekMessage) {
        lastDeepSeekMessage = addChatMessage("DeepSeek: ", false, true);
      }
      // Добавляем delta к сообщению DeepSeek
      updateLastDeepSeekMessage(msg.delta);
    }

    if (msg.type === "llm_end") {
      console.log('LLM end:', msg.utterance_id);
      // Игнорируем старые utterance_id
      if (msg.utterance_id !== currentUtteranceId) {
        return;
      }

      // Финализируем ответ DeepSeek
      finalizeDeepSeekMessage();
      askBtn.disabled = false;
      askBtn.textContent = "Спросить";
    }

    if (msg.type === "llm_error") {
      console.log('LLM error:', msg.utterance_id, msg.error);
      // Игнорируем старые utterance_id
      if (msg.utterance_id !== currentUtteranceId) {
        return;
      }

      addChatMessage(`Ошибка DeepSeek: ${msg.error}`);
      askBtn.disabled = false;
      askBtn.textContent = "Спросить";
    }

    if (msg.type === "metric") {
      console.log('Metric:', msg.utterance_id, 'first_token_ms:', msg.llm_first_token_ms);
    }

    if (msg.type === "tts_start") {
      console.log('TTS start:', msg.utterance_id);
      currentUtt = msg.utterance_id;  // для аудио плеера
      // Останавливаем предыдущее аудио при новом utterance
      if (msg.utterance_id !== currentUtteranceId) {
        stopPlayback("new tts utterance");
        currentUtteranceId = msg.utterance_id;
      }
    }

    if (msg.type === "tts_chunk") {
      console.log('TTS chunk:', msg.utterance_id, 'size:', msg.audio_b64.length, 'chars');
      // Игнорируем чанки старых utterance
      if (msg.utterance_id === currentUtteranceId) {
        playAudio(msg.audio_b64);
      } else {
        console.log('Ignoring old TTS chunk:', msg.utterance_id, 'current:', currentUtteranceId);
      }
    }

    if (msg.type === "tts_end") {
      console.log('TTS end:', msg.utterance_id);
      // Игнорируем завершения старых utterance
      if (msg.utterance_id === currentUtteranceId) {
        console.log('TTS sequence completed');
      }
    }

    if (msg.type === "tts_error") {
      console.log('TTS error:', msg.utterance_id, msg.error);
      // Игнорируем ошибки старых utterance
      if (msg.utterance_id === currentUtteranceId) {
        addChatMessage(`❌ Ошибка TTS: ${msg.error}`);
      }
    }

    if (msg.type === "nlu_start") {
      console.log('NLU start:', msg.utterance_id, msg.text);
      // Показываем индикацию обработки
      addChatMessage(`🤔 Обработка вопроса: "${msg.text}"...`);
    }

    if (msg.pong) {
      console.log('Получен pong:', msg.pong);
      return;
    }

    if (msg.type === "abort") {
      console.log('Abort:', msg.scope, msg.reason);
      if (msg.scope === "llm") {
        addChatMessage(`⏹️ Запрос прерван: ${msg.reason}`);
        // Сбрасываем streaming состояние только если это текущий utterance
        if (lastDeepSeekMessage) {
          lastDeepSeekMessage.style.borderLeft = "none";
          lastDeepSeekMessage = null;
        }
      } else if (msg.scope === "tts") {
        console.log("TTS abort for utterance:", msg.utterance_id, msg.reason);
        // останавливаем только если это текущий utterance
        if (msg.utterance_id === currentUtt || currentUtt === 0) {
          stopPlayback("abort tts: " + msg.reason);
          currentUtt = 0;
        }
      }
    }

    if (msg.type === "llm_error") {
      console.log('LLM error:', msg.error);
      // Игнорируем ошибки старых utterance
      if (msg.utterance_id === currentUtteranceId) {
        addChatMessage(`❌ Ошибка DeepSeek: ${msg.error}`);
        finalizeDeepSeekMessage();
        askBtn.disabled = false;
        askBtn.textContent = "Спросить";
      }
    }

    if (msg.type === "debug") {
      console.log('🐛 DEBUG:', msg.msg, msg.text);
      // Показываем debug сообщение в чате
      addChatMessage(`🐛 ${msg.msg}: "${msg.text}"`);
    }
  };

  ws.onclose = (event) => {
    console.log('WebSocket закрыт', {
      code: event.code,
      reason: event.reason,
      wasClean: event.wasClean,
      timestamp: new Date().toISOString()
    });

    setStatus("ws closed");
    updateWSStatus();
  };

  ws.onerror = (error) => {
    console.error('WebSocket ошибка:', error);
    setStatus("ws error");
    updateWSStatus();
  };
}

const btnStart = document.getElementById("btnStart");
const btnStop = document.getElementById("btnStop");
const statusEl = document.getElementById("status");
const wsStatusEl = document.getElementById("wsStatus");
const partialEl = document.getElementById("partial");
const finalEl = document.getElementById("final");
const questionInput = document.getElementById("questionInput");
const askBtn = document.getElementById("askBtn");
const testBtn = document.getElementById("testBtn");
const chatHistory = document.getElementById("chatHistory");

const WS_URL = `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.hostname}:2700`;

function setStatus(s) { statusEl.textContent = s; }

function updateWSStatus() {
  if (!ws) {
    wsStatusEl.textContent = "WS: disconnected";
    wsStatusEl.style.background = "#ffcccc";
    wsStatusEl.style.color = "#cc0000";
    return;
  }

  const states = {
    0: { text: "WS: connecting", bg: "#fff3cd", color: "#856404" },
    1: { text: "WS: connected", bg: "#d4edda", color: "#155724" },
    2: { text: "WS: closing", bg: "#fff3cd", color: "#856404" },
    3: { text: "WS: closed", bg: "#f8d7da", color: "#721c24" }
  };

  const state = states[ws.readyState] || { text: "WS: unknown", bg: "#e2e3e5", color: "#383d41" };
  wsStatusEl.textContent = state.text;
  wsStatusEl.style.background = state.bg;
  wsStatusEl.style.color = state.color;
}

function appendFinal(text) {
  if (!text) return;
  finalEl.textContent += (finalEl.textContent ? "\n" : "") + text;
}

let lastDeepSeekMessage = null;
let currentUtteranceId = 0;

// Безопасный аудио плеер с токеном актуальности
let playbackToken = 0;          // увеличиваем при abort
let currentUtt = 0;
let currentAudio = null;
let currentUrl = null;           // текущий blob URL
let queue = [];
let isPlaying = false;

// AudioContext для обхода autoplay restrictions
let audioContext = null;

// AbortController для отмены pending event listeners на abort
let audioAbortCtrl = null;

// Бинарный протокол аудио
const AUDIO_MAGIC = new Uint8Array([65, 85, 68, 48]); // "AUD0"
const MIME_WAV = 1;

function addChatMessage(message, isUser = false, isStreaming = false) {
  const messageDiv = document.createElement("div");
  messageDiv.style.margin = "5px 0";
  messageDiv.style.padding = "8px";
  messageDiv.style.borderRadius = "5px";

  if (isUser) {
    messageDiv.style.background = "#e3f2fd";
    messageDiv.style.textAlign = "right";
  } else {
    messageDiv.style.background = "#f5f5f5";
    if (isStreaming) {
      // Помечаем streaming сообщение DeepSeek
      lastDeepSeekMessage = messageDiv;
      messageDiv.style.borderLeft = "3px solid #4caf50";
    }
  }

  messageDiv.textContent = message;
  chatHistory.appendChild(messageDiv);
  chatHistory.scrollTop = chatHistory.scrollHeight;
  return messageDiv;
}

function updateLastDeepSeekMessage(delta) {
  if (lastDeepSeekMessage) {
    lastDeepSeekMessage.textContent += delta;
    chatHistory.scrollTop = chatHistory.scrollHeight;
  }
}

function finalizeDeepSeekMessage() {
  if (lastDeepSeekMessage) {
    // Убираем индикацию streaming
    lastDeepSeekMessage.style.borderLeft = "none";
    lastDeepSeekMessage = null;
  }
}

function stopPlayback(reason = "") {
  playbackToken++;

  // Отменяем все pending event listeners
  if (audioAbortCtrl) {
    try { audioAbortCtrl.abort(); } catch {}
    audioAbortCtrl = null;
  }

  queue = [];
  isPlaying = false;
  currentUtt = 0;

  if (currentAudio) {
    try { currentAudio.pause(); } catch {}
    try { currentAudio.src = ""; } catch {}
    try { currentAudio.load(); } catch {} // помогает сбросить состояние в Safari/Chromium
    currentAudio = null;
  }

  if (currentUrl) {
    try { URL.revokeObjectURL(currentUrl); } catch {}
    currentUrl = null;
  }

  if (reason) console.log("[AUDIO] stopped:", reason);
}

function enqueueWav(uttId, wavBytes) {
  queue.push({ uttId, wavBytes, token: playbackToken });
  if (!isPlaying) playNext();
}

function playNext() {
  if (queue.length === 0) { isPlaying = false; return; }

  const item = queue.shift();
  const { uttId, wavBytes, token } = item;

  // если за время ожидания был abort — пропускаем
  if (token !== playbackToken) { playNext(); return; }

  // играем только актуальный utterance (если вы так решили)
  if (currentUtt !== 0 && uttId !== currentUtt) { playNext(); return; }

  isPlaying = true;
  currentUtt = uttId;

  // Отменяем предыдущие pending callbacks перед стартом нового
  if (audioAbortCtrl) {
    try { audioAbortCtrl.abort(); } catch {}
  }
  audioAbortCtrl = new AbortController();
  const { signal } = audioAbortCtrl;

  const blob = new Blob([wavBytes], { type: "audio/wav" });
  const url = URL.createObjectURL(blob);
  currentUrl = url;

  const audio = new Audio(url);
  currentAudio = audio;
  audio.volume = 0.8;

  const localToken = playbackToken;

  const cleanup = () => {
    if (currentAudio === audio) currentAudio = null;
    if (currentUrl === url) {
      try { URL.revokeObjectURL(url); } catch {}
      currentUrl = null;
    }
  };

  audio.addEventListener("canplaythrough", async () => {
    // abort или новый токен — ничего не делаем
    if (signal.aborted) return;
    if (localToken !== playbackToken) return;

    // Пытаемся resume AudioContext если нужно
    if (audioContext && audioContext.state === 'suspended') {
      try {
        await audioContext.resume();
        console.log('[AUDIO] AudioContext resumed');
      } catch (e) {
        console.warn('[AUDIO] AudioContext resume failed:', e);
      }
    }

    // вызываем play() на локальном audio
    audio.play().catch((e) => {
      console.warn("[AUDIO] play failed:", e);
      if (e.name === "NotAllowedError") {
        console.warn("[AUDIO] Autoplay blocked - user interaction required");
        // Добавляем обработчик клика для возобновления
        const resumeHandler = async () => {
          try {
            await audio.play();
            console.log('[AUDIO] Playback resumed after user interaction');
            document.removeEventListener('click', resumeHandler);
          } catch (e2) {
            console.warn('[AUDIO] Resume failed:', e2);
          }
        };
        document.addEventListener('click', resumeHandler);
        // Показываем сообщение пользователю
        addChatMessage("🔊 Нажмите на страницу для включения звука");
      }
    });
  }, { once: true, signal });

  audio.addEventListener("ended", () => {
    if (signal.aborted) return;
    cleanup();
    isPlaying = false;
    currentUtt = 0;  // СБРОС: разрешаем следующий utterance
    playNext();
  }, { once: true, signal });

  audio.addEventListener("error", (e) => {
    if (signal.aborted) return;
    console.warn("[AUDIO] error:", e);
    cleanup();
    isPlaying = false;
    currentUtt = 0;  // СБРОС на случай ошибки
    playNext();
  }, { once: true, signal });
}

function handleBinaryAudio(data) {
  try {
    // Конвертируем в Uint8Array если нужно
    const buffer = data instanceof ArrayBuffer ? new Uint8Array(data) : data;

    // Проверяем magic (первые 4 байта)
    if (buffer.length < 14 || !buffer.slice(0, 4).every((b, i) => b === AUDIO_MAGIC[i])) {
      console.error('Invalid audio magic:', buffer.slice(0, 4));
      return;
    }

    // Парсим заголовок
    const view = new DataView(buffer.buffer);
    const utteranceId = view.getUint32(4, true); // little-endian
    const mimeId = view.getUint16(8, true);
    const payloadLen = view.getUint32(10, true);

    if (mimeId !== MIME_WAV) {
      console.error('Unsupported MIME:', mimeId);
      return;
    }

    // Извлекаем WAV данные (после 14 байт заголовка)
    const wavBytes = buffer.slice(14, 14 + payloadLen);

    // Проверяем utterance_id
    if (utteranceId !== currentUtteranceId) {
      console.log('Ignoring old binary audio:', utteranceId, 'current:', currentUtteranceId);
      return;
    }

    console.log(`Binary audio received: utterance=${utteranceId}, size=${wavBytes.length} bytes`);
    enqueueWav(utteranceId, wavBytes);

  } catch (e) {
    console.error('Error parsing binary audio:', e);
  }
}

// Инициализируем WebSocket при загрузке страницы
initWebSocket();

btnStart.onclick = async () => {
  // Инициализируем AudioContext для обхода autoplay restrictions
  if (!audioContext) {
    try {
      audioContext = new (window.AudioContext || window.webkitAudioContext)();
      if (audioContext.state === 'suspended') {
        await audioContext.resume();
      }
      console.log('[AUDIO] AudioContext initialized');
    } catch (e) {
      console.warn('[AUDIO] AudioContext init failed:', e);
    }
  }

  if (!ws || ws.readyState !== WebSocket.OPEN) {
    console.log('WebSocket не готов, пытаемся переподключиться...');
    initWebSocket();
    // Ждем подключения
    await new Promise(resolve => setTimeout(resolve, 1000));
  }

  if (!ws || ws.readyState !== WebSocket.OPEN) {
    console.error('Не удалось подключить WebSocket');
    setStatus("ws connection failed");
    return;
  }

  btnStart.disabled = true;
  btnStop.disabled = false;
  partialEl.textContent = "";
  finalEl.textContent = "";
  setStatus("starting...");

  // mic
  stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  audioCtx = new AudioContext(); // браузер часто даёт 48kHz — ресемплим в worklet
  const source = audioCtx.createMediaStreamSource(stream);

  await audioCtx.audioWorklet.addModule("./pcm-worklet.js");
  workletNode = new AudioWorkletNode(audioCtx, "pcm-worklet");

  // ультра-дешёвый VAD: если тишина > 800ms — reset (финализируем фразу)
  let silenceMs = 0;
  const silenceThreshold = 0.004; // подберите под вашу акустику
  const frameMs = 100;

  workletNode.port.onmessage = (e) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;

    const { pcm, avgAbs } = e.data;

    // отправляем PCM чанки бинарём
    ws.send(pcm);

    // VAD - финализируем фразу при тишине 800ms
    if (avgAbs < silenceThreshold) {
      silenceMs += frameMs;
      if (silenceMs >= 800) {
        ws.send(JSON.stringify({ reset: 1 }));
        silenceMs = 0;
      }
    } else {
      silenceMs = 0;
    }
  };

  source.connect(workletNode);
  setStatus("recording");
};

btnStop.onclick = async () => {
  btnStop.disabled = true;
  btnStart.disabled = false;

  try {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ eof: 1 }));
    }
  } catch {}

  // Останавливаем только аудио, WebSocket оставляем для тестирования
  try { workletNode?.disconnect(); } catch {}
  workletNode = null;

  try {
    stream?.getTracks()?.forEach(t => t.stop());
  } catch {}
  stream = null;

  try { await audioCtx?.close(); } catch {}
  audioCtx = null;

  setStatus("stopped (ws active)");
};

// Обработчик кнопки "Спросить"
askBtn.onclick = async () => {
  const question = questionInput.value.trim();
  if (!question || !ws || ws.readyState !== WebSocket.OPEN) return;

  addChatMessage(`Вы: ${question}`, true);
  askBtn.disabled = true;
  askBtn.textContent = "Ожидание...";

  try {
    ws.send(JSON.stringify({ chat: question }));
    questionInput.value = "";
  } catch (e) {
    addChatMessage("Ошибка отправки вопроса");
    askBtn.disabled = false;
    askBtn.textContent = "Спросить";
  }
};

// Тестовая кнопка для проверки DeepSeek
testBtn.onclick = async () => {
  console.log('=== ТЕСТ DEEPSEEK НАЧАТ ===');
  updateWSStatus(); // Обновляем статус перед проверкой
  console.log('WebSocket exists:', !!ws);
  console.log('WebSocket readyState:', ws ? ws.readyState : 'NO_WS');

  if (!ws || ws.readyState !== WebSocket.OPEN) {
    console.error('WebSocket не подключен! readyState:', ws ? ws.readyState : 'undefined');
    addChatMessage(`❌ Ошибка: WebSocket не подключен (${wsStatusEl.textContent})`);
    return;
  }

  console.log('Отправляем тестовый запрос...');
  const testMessage = 'Привет, DeepSeek! Это тест.';
  addChatMessage(`🎯 Тестовый вопрос: ${testMessage}`, true);

  try {
    const message = JSON.stringify({ chat: testMessage });
    console.log('Отправляемое сообщение:', message);
    ws.send(message);
    console.log('Сообщение отправлено успешно');
  } catch (error) {
    console.error('Ошибка отправки:', error);
    addChatMessage(`❌ Ошибка отправки: ${error.message}`);
  }
};

// Обработка Enter в поле ввода
questionInput.onkeypress = (e) => {
  if (e.key === "Enter") {
    askBtn.click();
  }
};

// Инициализация при загрузке страницы
document.addEventListener('DOMContentLoaded', () => {
  console.log('Страница загружена, инициализируем WebSocket...');
  updateWSStatus(); // Показываем начальный статус
  initWebSocket();
});


#!/bin/bash

# AI Voice Assistant Production Deployment Script

set -e

echo "🚀 Starting AI Voice Assistant Deployment..."

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Function to print colored output
print_status() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if running as root (for system services)
if [[ $EUID -eq 0 ]]; then
   print_error "Do not run this script as root"
   exit 1
fi

# Check system requirements
print_status "Checking system requirements..."

# Check Python version
if ! command -v python3 &> /dev/null; then
    print_error "Python 3 is not installed"
    exit 1
fi

PYTHON_VERSION=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))')
if python3 -c 'import sys; exit(0 if sys.version_info >= (3, 11) else 1)'; then
    print_status "Python $PYTHON_VERSION ✓"
else
    print_error "Python 3.11+ required. Current: $PYTHON_VERSION"
    exit 1
fi

# Check available memory
MEM_GB=$(free -g | awk 'NR==2{printf "%.0f", $2}')
if [ $MEM_GB -lt 8 ]; then
    print_warning "Recommended 8GB+ RAM. Current: ${MEM_GB}GB"
fi

# Create necessary directories
print_status "Creating directories..."
mkdir -p models
mkdir -p logs

# Download Vosk model if not exists
if [ ! -d "models/vosk-model-small-ru-0.22" ]; then
    print_status "Downloading Vosk model..."
    cd models
    wget -q --show-progress https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip
    unzip -q vosk-model-small-ru-0.22.zip
    rm vosk-model-small-ru-0.22.zip
    cd ..
    print_status "Model downloaded ✓"
else
    print_status "Model already exists ✓"
fi

# Setup virtual environment
if [ ! -d "venv" ]; then
    print_status "Creating virtual environment..."
    python3 -m venv venv
fi

# Activate virtual environment
source venv/bin/activate

# Install backend dependencies
print_status "Installing backend dependencies..."
cd stt-vosk/backend
pip install -q -r requirements.txt

# Install TTS dependencies
print_status "Installing TTS dependencies..."
cd ../../tts-service
pip install -q -r requirements.txt

cd ..

# Check for .env file
if [ ! -f "stt-vosk/backend/.env" ]; then
    print_warning "Creating .env file from template..."
    cp stt-vosk/backend/env.example stt-vosk/backend/.env
    print_error "Please edit stt-vosk/backend/.env with your API keys before starting services!"
    print_error "Required: LLM_API_KEY"
    print_error "Optional: TTS_API_KEY (if using OpenAI TTS)"
fi

# Create systemd services (optional)
if command -v systemctl &> /dev/null; then
    print_status "Setting up systemd services..."

    # TTS Service
    sudo tee /etc/systemd/system/tts-service.service > /dev/null <<EOF
[Unit]
Description=TTS Service
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$(pwd)/tts-service
Environment=PATH=$(pwd)/venv/bin
ExecStart=$(pwd)/venv/bin/python app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

    # STT Backend Service
    sudo tee /etc/systemd/system/stt-backend.service > /dev/null <<EOF
[Unit]
Description=STT Backend Service
After=network.target tts-service.service

[Service]
Type=simple
User=$USER
WorkingDirectory=$(pwd)/stt-vosk/backend
Environment=PATH=$(pwd)/venv/bin
EnvironmentFile=$(pwd)/stt-vosk/backend/.env
ExecStart=$(pwd)/venv/bin/python server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

    # Frontend Service
    sudo tee /etc/systemd/system/voice-frontend.service > /dev/null <<EOF
[Unit]
Description=Voice Assistant Frontend
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$(pwd)/stt-vosk/frontend
ExecStart=$(pwd)/venv/bin/python -m http.server 2701
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

    sudo systemctl daemon-reload
    print_status "Systemd services created"
    print_status "To enable: sudo systemctl enable tts-service stt-backend voice-frontend"
    print_status "To start: sudo systemctl start tts-service stt-backend voice-frontend"
fi

# Create manual startup script
cat > start-services.sh << 'EOF'
#!/bin/bash
echo "Starting AI Voice Assistant services..."

# Function to start service in background
start_service() {
    local name=$1
    local command=$2
    local log_file=$3

    echo "Starting $name..."
    nohup $command > logs/$log_file 2>&1 &
    echo $! > $name.pid
    sleep 2
}

# Kill existing processes
pkill -f "python.*server.py" || true
pkill -f "python.*app.py" || true
pkill -f "http.server.*2701" || true

# Start services
mkdir -p logs

# TTS Service
cd tts-service
start_service "tts-service" "python app.py" "tts.log"
cd ..

# STT Backend
cd stt-vosk/backend
start_service "stt-backend" "python server.py" "stt.log"
cd ..

# Frontend
cd stt-vosk/frontend
start_service "voice-frontend" "python -m http.server 2701" "frontend.log"
cd ..

echo "Services started!"
echo "Check logs in ./logs/ directory"
echo "Access at: http://localhost:2701"
EOF

chmod +x start-services.sh

# Create stop script
cat > stop-services.sh << 'EOF'
#!/bin/bash
echo "Stopping AI Voice Assistant services..."

# Kill by PIDs
for pid_file in *.pid; do
    if [ -f "$pid_file" ]; then
        pid=$(cat $pid_file)
        if kill -0 $pid 2>/dev/null; then
            echo "Stopping $(basename $pid_file .pid) (PID: $pid)"
            kill $pid
        fi
        rm $pid_file
    fi
done

# Fallback kill
pkill -f "python.*server.py" || true
pkill -f "python.*app.py" || true
pkill -f "http.server.*2701" || true

echo "Services stopped"
EOF

chmod +x stop-services.sh

print_status "Deployment completed! 🎉"
echo ""
print_status "Next steps:"
echo "1. Edit stt-vosk/backend/.env with your API keys"
echo "2. Run: ./start-services.sh"
echo "3. Open: http://localhost:2701"
echo ""
print_status "Manual control:"
echo "Start: ./start-services.sh"
echo "Stop: ./stop-services.sh"
echo "Logs: tail -f logs/*.log"
echo ""
if command -v systemctl &> /dev/null; then
    print_status "Systemd control:"
    echo "Enable: sudo systemctl enable tts-service stt-backend voice-frontend"
    echo "Start: sudo systemctl start tts-service stt-backend voice-frontend"
    echo "Status: sudo systemctl status tts-service stt-backend voice-frontend"
fi

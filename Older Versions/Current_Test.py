#!/usr/bin/env python3
"""
Rigol DL3021 Bridge Server
Provides both TCP and HTTP/WebSocket interfaces for controlling the Rigol DC Load.

Features:
- TCP Server (port 5025): SCPI command bridge compatible with existing scripts
- Web Server (port 8080): User-friendly web interface for manual control
- Real-time monitoring with live updates
- Configurable constant current mode with optional time duration

Usage:
    python rigol_bridge_server.py

Access web interface at: http://localhost:8080
"""

import socket
import json
import threading
import time
from datetime import datetime
from flask import Flask, request, jsonify, render_template_string
from flask_socketio import SocketIO, emit
import pyvisa

# =============================================================================
# RIGOL DEVICE MANAGER
# =============================================================================

class RigolDevice:
    """Manages connection and communication with Rigol DC Load"""

    def __init__(self, resource_string=None):
        self.rm = pyvisa.ResourceManager()
        self.instrument = None
        self.resource_string = resource_string
        self.lock = threading.Lock()

    def connect(self, resource_string=None):
        """Connect to the Rigol device"""
        if resource_string:
            self.resource_string = resource_string

        with self.lock:
            try:
                if self.resource_string:
                    self.instrument = self.rm.open_resource(self.resource_string)
                else:
                    # Auto-detect Rigol device
                    resources = self.rm.list_resources()
                    rigol_resources = [r for r in resources if 'RIGOL' in r.upper() or 'DL30' in r.upper()]

                    if not rigol_resources:
                        raise Exception("No Rigol device found. Available: " + str(resources))

                    self.instrument = self.rm.open_resource(rigol_resources[0])
                    self.resource_string = rigol_resources[0]

                # Test connection
                idn = self.instrument.query('*IDN?')
                return True, f"Connected to {idn.strip()}"

            except Exception as e:
                return False, str(e)

    def send_command(self, command):
        """Send SCPI command to device"""
        with self.lock:
            try:
                if not self.instrument:
                    return {'success': False, 'error': 'Not connected to device'}

                if command.endswith('?'):
                    response = self.instrument.query(command).strip()
                    return {'success': True, 'response': response}
                else:
                    self.instrument.write(command)
                    return {'success': True, 'response': 'OK'}

            except Exception as e:
                return {'success': False, 'error': str(e)}

    def get_measurements(self):
        """Get current voltage, current, and power readings"""
        try:
            volt_result = self.send_command(':MEAS:VOLT?')
            curr_result = self.send_command(':MEAS:CURR?')

            if volt_result['success'] and curr_result['success']:
                voltage = float(volt_result['response'])
                current = float(curr_result['response'])
                power = voltage * current

                return {
                    'success': True,
                    'voltage': voltage,
                    'current': current,
                    'power': power,
                    'timestamp': datetime.now().isoformat()
                }
            else:
                return {'success': False, 'error': 'Failed to read measurements'}

        except Exception as e:
            return {'success': False, 'error': str(e)}

    def disconnect(self):
        """Disconnect from device"""
        with self.lock:
            try:
                if self.instrument:
                    self.instrument.close()
                    self.instrument = None
                return True
            except:
                return False


# =============================================================================
# TCP SCPI BRIDGE SERVER
# =============================================================================

class TCPBridgeServer:
    """TCP server that mimics the Raspberry Pi SCPI bridge"""

    def __init__(self, rigol_device, port=5025):
        self.port = port
        self.rigol = rigol_device
        self.running = False
        self.server_thread = None

    def handle_client(self, client_socket, addr):
        """Handle commands from a single TCP client"""
        print(f"[TCP] Client connected: {addr}")

        try:
            while self.running:
                data = client_socket.recv(1024).decode('utf-8').strip()

                if not data:
                    break

                if data == 'QUIT':
                    client_socket.send(json.dumps({'success': True}).encode() + b'\n')
                    break

                # Send command to Rigol
                result = self.rigol.send_command(data)

                # Send JSON response
                response = json.dumps(result) + '\n'
                client_socket.send(response.encode('utf-8'))

        except Exception as e:
            print(f"[TCP] Client error: {e}")
        finally:
            client_socket.close()
            print(f"[TCP] Client disconnected: {addr}")

    def run(self):
        """Start the TCP server"""
        self.running = True
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('0.0.0.0', self.port))
        server.listen(5)

        print(f"[TCP] SCPI Bridge Server listening on port {self.port}")
        print(f"[TCP] Compatible with existing Python scripts")

        while self.running:
            try:
                server.settimeout(1.0)
                try:
                    client, addr = server.accept()
                    thread = threading.Thread(target=self.handle_client, args=(client, addr))
                    thread.daemon = True
                    thread.start()
                except socket.timeout:
                    continue
            except Exception as e:
                if self.running:
                    print(f"[TCP] Server error: {e}")

        server.close()

    def start(self):
        """Start server in background thread"""
        self.server_thread = threading.Thread(target=self.run)
        self.server_thread.daemon = True
        self.server_thread.start()

    def stop(self):
        """Stop the server"""
        self.running = False


# =============================================================================
# WEB SERVER & API
# =============================================================================

# HTML Template for Web Interface
HTML_TEMPLATE = '''
<!DOCTYPE html>
<html>
<head>
    <title>Rigol DC Load Control</title>
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <script src="https://cdn.socket.io/4.5.4/socket.io.min.js"></script>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        
        .container {
            max-width: 1200px;
            margin: 0 auto;
        }
        
        .header {
            background: white;
            padding: 20px 30px;
            border-radius: 10px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            margin-bottom: 20px;
        }
        
        .header h1 {
            color: #333;
            margin-bottom: 10px;
        }
        
        .connection-status {
            display: inline-block;
            padding: 5px 15px;
            border-radius: 20px;
            font-size: 14px;
            font-weight: bold;
        }
        
        .status-connected {
            background: #10b981;
            color: white;
        }
        
        .status-disconnected {
            background: #ef4444;
            color: white;
        }
        
        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(350px, 1fr));
            gap: 20px;
            margin-bottom: 20px;
        }
        
        .card {
            background: white;
            padding: 25px;
            border-radius: 10px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        }
        
        .card h2 {
            color: #333;
            margin-bottom: 20px;
            font-size: 20px;
            border-bottom: 2px solid #667eea;
            padding-bottom: 10px;
        }
        
        .form-group {
            margin-bottom: 20px;
        }
        
        label {
            display: block;
            margin-bottom: 8px;
            color: #555;
            font-weight: 500;
        }
        
        input, select {
            width: 100%;
            padding: 10px;
            border: 2px solid #ddd;
            border-radius: 5px;
            font-size: 16px;
            transition: border-color 0.3s;
        }
        
        input:focus, select:focus {
            outline: none;
            border-color: #667eea;
        }
        
        .input-group {
            display: flex;
            gap: 10px;
        }
        
        .input-group input {
            flex: 1;
        }
        
        .input-group span {
            display: flex;
            align-items: center;
            padding: 0 15px;
            background: #f3f4f6;
            border: 2px solid #ddd;
            border-radius: 5px;
            color: #666;
            font-weight: 500;
        }
        
        button {
            padding: 12px 30px;
            font-size: 16px;
            font-weight: bold;
            border: none;
            border-radius: 5px;
            cursor: pointer;
            transition: all 0.3s;
            width: 100%;
        }
        
        .btn-primary {
            background: #667eea;
            color: white;
        }
        
        .btn-primary:hover {
            background: #5568d3;
            transform: translateY(-2px);
            box-shadow: 0 4px 8px rgba(0,0,0,0.2);
        }
        
        .btn-danger {
            background: #ef4444;
            color: white;
        }
        
        .btn-danger:hover {
            background: #dc2626;
            transform: translateY(-2px);
            box-shadow: 0 4px 8px rgba(0,0,0,0.2);
        }
        
        .btn-success {
            background: #10b981;
            color: white;
        }
        
        .btn-success:hover {
            background: #059669;
        }
        
        button:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            transform: none !important;
        }
        
        .readings {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 15px;
            margin-top: 20px;
        }
        
        .reading {
            text-align: center;
            padding: 15px;
            background: #f9fafb;
            border-radius: 8px;
            border: 2px solid #e5e7eb;
        }
        
        .reading-label {
            color: #666;
            font-size: 14px;
            margin-bottom: 5px;
        }
        
        .reading-value {
            color: #333;
            font-size: 28px;
            font-weight: bold;
        }
        
        .reading-unit {
            color: #666;
            font-size: 18px;
            font-weight: normal;
        }
        
        .load-status {
            padding: 15px;
            border-radius: 5px;
            margin-bottom: 20px;
            text-align: center;
            font-weight: bold;
            font-size: 16px;
        }
        
        .load-on {
            background: #dcfce7;
            color: #166534;
            border: 2px solid #86efac;
        }
        
        .load-off {
            background: #fee2e2;
            color: #991b1b;
            border: 2px solid #fca5a5;
        }
        
        .timer {
            text-align: center;
            padding: 20px;
            background: #f9fafb;
            border-radius: 8px;
            margin-top: 20px;
        }
        
        .timer-value {
            font-size: 48px;
            font-weight: bold;
            color: #667eea;
            font-family: 'Courier New', monospace;
        }
        
        .checkbox-group {
            display: flex;
            align-items: center;
            margin-bottom: 15px;
        }
        
        .checkbox-group input[type="checkbox"] {
            width: auto;
            margin-right: 10px;
        }
        
        .message {
            padding: 12px;
            border-radius: 5px;
            margin-bottom: 15px;
            display: none;
        }
        
        .message.error {
            background: #fee2e2;
            color: #991b1b;
            border: 1px solid #fca5a5;
        }
        
        .message.success {
            background: #dcfce7;
            color: #166534;
            border: 1px solid #86efac;
        }
        
        @media (max-width: 768px) {
            .grid {
                grid-template-columns: 1fr;
            }
            
            .readings {
                grid-template-columns: 1fr;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>⚡ Rigol DC Load Control Panel</h1>
            <span id="connectionStatus" class="connection-status status-disconnected">Disconnected</span>
        </div>
        
        <div class="grid">
            <!-- Control Panel -->
            <div class="card">
                <h2>Load Configuration</h2>
                
                <div id="message" class="message"></div>
                
                <div class="form-group">
                    <label>Function Mode</label>
                    <select id="functionMode">
                        <option value="CC">Constant Current (CC)</option>
                        <option value="CV">Constant Voltage (CV)</option>
                        <option value="CR">Constant Resistance (CR)</option>
                        <option value="CP">Constant Power (CP)</option>
                    </select>
                </div>
                
                <div class="form-group">
                    <label>Current Setting</label>
                    <div class="input-group">
                        <input type="number" id="currentValue" step="0.001" min="0" max="30" value="1.0">
                        <span>A</span>
                    </div>
                </div>
                
                <div class="form-group">
                    <label>Current Range</label>
                    <select id="currentRange">
                        <option value="LOW">Low (Better accuracy for &lt;3A)</option>
                        <option value="HIGH">High (Up to 30A)</option>
                    </select>
                </div>
                
                <div class="checkbox-group">
                    <input type="checkbox" id="enableDuration">
                    <label for="enableDuration" style="margin-bottom: 0;">Enable Time Duration</label>
                </div>
                
                <div class="form-group">
                    <label>Duration</label>
                    <div class="input-group">
                        <input type="number" id="durationValue" step="1" min="1" value="60" disabled>
                        <span>sec</span>
                    </div>
                </div>
                
                <button class="btn-primary" onclick="applyConfiguration()">Apply Configuration</button>
            </div>
            
            <!-- Load Control -->
            <div class="card">
                <h2>Load Control</h2>
                
                <div id="loadStatus" class="load-status load-off">LOAD OFF</div>
                
                <div class="readings">
                    <div class="reading">
                        <div class="reading-label">Voltage</div>
                        <div class="reading-value" id="voltageReading">0.000 <span class="reading-unit">V</span></div>
                    </div>
                    <div class="reading">
                        <div class="reading-label">Current</div>
                        <div class="reading-value" id="currentReading">0.000 <span class="reading-unit">A</span></div>
                    </div>
                    <div class="reading">
                        <div class="reading-label">Power</div>
                        <div class="reading-value" id="powerReading">0.000 <span class="reading-unit">W</span></div>
                    </div>
                </div>
                
                <div class="timer">
                    <div class="reading-label">Elapsed Time</div>
                    <div class="timer-value" id="elapsedTime">00:00:00</div>
                </div>
                
                <button id="startButton" class="btn-success" onclick="startLoad()" style="margin-top: 20px;">
                    ▶ Start Load
                </button>
                <button id="stopButton" class="btn-danger" onclick="stopLoad()" style="margin-top: 10px; display: none;">
                    ⏹ Stop Load
                </button>
            </div>
        </div>
    </div>
    
    <script>
        const socket = io();
        let loadActive = false;
        let startTime = null;
        let timerInterval = null;
        let durationSeconds = null;
        
        // Connection status
        socket.on('connect', () => {
            document.getElementById('connectionStatus').textContent = 'Connected';
            document.getElementById('connectionStatus').className = 'connection-status status-connected';
        });
        
        socket.on('disconnect', () => {
            document.getElementById('connectionStatus').textContent = 'Disconnected';
            document.getElementById('connectionStatus').className = 'connection-status status-disconnected';
        });
        
        // Real-time measurements
        socket.on('measurements', (data) => {
            if (data.success) {
                document.getElementById('voltageReading').innerHTML = 
                    data.voltage.toFixed(3) + ' <span class="reading-unit">V</span>';
                document.getElementById('currentReading').innerHTML = 
                    data.current.toFixed(3) + ' <span class="reading-unit">A</span>';
                document.getElementById('powerReading').innerHTML = 
                    data.power.toFixed(3) + ' <span class="reading-unit">W</span>';
            }
        });
        
        // Enable/disable duration input
        document.getElementById('enableDuration').addEventListener('change', (e) => {
            document.getElementById('durationValue').disabled = !e.target.checked;
        });
        
        // Apply configuration
        function applyConfiguration() {
            const mode = document.getElementById('functionMode').value;
            const current = parseFloat(document.getElementById('currentValue').value);
            const range = document.getElementById('currentRange').value;
            
            fetch('/api/configure', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    mode: mode,
                    current: current,
                    range: range
                })
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    showMessage('Configuration applied successfully', 'success');
                } else {
                    showMessage('Error: ' + data.error, 'error');
                }
            });
        }
        
        // Start load
        function startLoad() {
            const enableDuration = document.getElementById('enableDuration').checked;
            const duration = enableDuration ? parseInt(document.getElementById('durationValue').value) : null;
            
            fetch('/api/start', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    duration: duration
                })
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    loadActive = true;
                    durationSeconds = duration;
                    startTime = Date.now();
                    startTimer();
                    updateLoadStatus(true);
                    showMessage('Load started', 'success');
                } else {
                    showMessage('Error: ' + data.error, 'error');
                }
            });
        }
        
        // Stop load
        function stopLoad() {
            fetch('/api/stop', {method: 'POST'})
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    loadActive = false;
                    stopTimer();
                    updateLoadStatus(false);
                    showMessage('Load stopped', 'success');
                } else {
                    showMessage('Error: ' + data.error, 'error');
                }
            });
        }
        
        // Timer functions
        function startTimer() {
            timerInterval = setInterval(() => {
                const elapsed = Math.floor((Date.now() - startTime) / 1000);
                updateTimerDisplay(elapsed);
                
                // Check duration timeout
                if (durationSeconds && elapsed >= durationSeconds) {
                    stopLoad();
                    showMessage('Duration completed - load stopped', 'success');
                }
            }, 100);
        }
        
        function stopTimer() {
            if (timerInterval) {
                clearInterval(timerInterval);
                timerInterval = null;
            }
        }
        
        function updateTimerDisplay(seconds) {
            const h = Math.floor(seconds / 3600);
            const m = Math.floor((seconds % 3600) / 60);
            const s = seconds % 60;
            
            document.getElementById('elapsedTime').textContent = 
                String(h).padStart(2, '0') + ':' + 
                String(m).padStart(2, '0') + ':' + 
                String(s).padStart(2, '0');
        }
        
        function updateLoadStatus(active) {
            const statusDiv = document.getElementById('loadStatus');
            const startBtn = document.getElementById('startButton');
            const stopBtn = document.getElementById('stopButton');
            
            if (active) {
                statusDiv.textContent = 'LOAD ON';
                statusDiv.className = 'load-status load-on';
                startBtn.style.display = 'none';
                stopBtn.style.display = 'block';
            } else {
                statusDiv.textContent = 'LOAD OFF';
                statusDiv.className = 'load-status load-off';
                startBtn.style.display = 'block';
                stopBtn.style.display = 'none';
            }
        }
        
        function showMessage(text, type) {
            const msg = document.getElementById('message');
            msg.textContent = text;
            msg.className = 'message ' + type;
            msg.style.display = 'block';
            setTimeout(() => {
                msg.style.display = 'none';
            }, 5000);
        }
    </script>
</body>
</html>
'''

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*")

# Global Rigol device instance
rigol_device = RigolDevice()

# Background monitoring thread
monitoring_active = False
load_active = False

def monitoring_loop():
    """Background thread for real-time measurements"""
    while True:
        if monitoring_active:
            measurements = rigol_device.get_measurements()
            socketio.emit('measurements', measurements)
        time.sleep(0.2)  # 5 Hz update rate

# Start monitoring thread
monitor_thread = threading.Thread(target=monitoring_loop)
monitor_thread.daemon = True
monitor_thread.start()

@app.route('/')
def index():
    """Serve the web interface"""
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/connect', methods=['POST'])
def api_connect():
    """Connect to Rigol device"""
    global monitoring_active
    data = request.json or {}
    resource = data.get('resource')

    success, message = rigol_device.connect(resource)

    if success:
        monitoring_active = True

    return jsonify({'success': success, 'message': message})

@app.route('/api/configure', methods=['POST'])
def api_configure():
    """Configure the DC load"""
    data = request.json
    mode = data.get('mode', 'CC')
    current = data.get('current', 1.0)
    range_setting = data.get('range', 'LOW')

    # Turn off load first
    rigol_device.send_command(':INP OFF')
    time.sleep(0.2)

    # Set function mode
    result = rigol_device.send_command(f':SOUR:FUNC {mode}')
    if not result['success']:
        return jsonify(result)

    # Set current range
    rigol_device.send_command(f':SOUR:CURR:RANG {range_setting}')

    # Set current value
    result = rigol_device.send_command(f':SOUR:CURR {current}')

    return jsonify(result)

@app.route('/api/start', methods=['POST'])
def api_start():
    """Start the load"""
    global load_active

    result = rigol_device.send_command(':INP ON')

    if result['success']:
        load_active = True

    return jsonify(result)

@app.route('/api/stop', methods=['POST'])
def api_stop():
    """Stop the load"""
    global load_active

    result = rigol_device.send_command(':INP OFF')

    if result['success']:
        load_active = False

    return jsonify(result)

@app.route('/api/command', methods=['POST'])
def api_command():
    """Send raw SCPI command"""
    data = request.json
    command = data.get('command')

    if not command:
        return jsonify({'success': False, 'error': 'No command provided'})

    result = rigol_device.send_command(command)
    return jsonify(result)

@app.route('/api/measurements', methods=['GET'])
def api_measurements():
    """Get current measurements"""
    return jsonify(rigol_device.get_measurements())


# =============================================================================
# MAIN APPLICATION
# =============================================================================

def main():
    """Main application entry point"""
    print("=" * 70)
    print("Rigol DL3021 Bridge Server")
    print("=" * 70)

    # Try to connect to Rigol device
    print("\n[INIT] Searching for Rigol device...")
    success, message = rigol_device.connect()

    if success:
        print(f"[INIT] ✓ {message}")
        global monitoring_active
        monitoring_active = True
    else:
        print(f"[INIT] ⚠ {message}")
        print("[INIT] Server will start, but device connection is needed.")
        print("[INIT] Use web interface to connect manually.")

    # Start TCP bridge server
    print("\n[INIT] Starting TCP SCPI Bridge Server...")
    tcp_server = TCPBridgeServer(rigol_device, port=5025)
    tcp_server.start()

    # Start web server
    print("[INIT] Starting Web Server...")
    print("\n" + "=" * 70)
    print("Server Status:")
    print("=" * 70)
    print(f"  TCP SCPI Server:  tcp://localhost:5025")
    print(f"  Web Interface:    http://localhost:8080")
    print("=" * 70)
    print("\nPress Ctrl+C to stop the server\n")

    try:
        socketio.run(app, host='0.0.0.0', port=8080, debug=False, allow_unsafe_werkzeug=True)
    except KeyboardInterrupt:
        print("\n\n[SHUTDOWN] Stopping server...")
        tcp_server.stop()
        rigol_device.send_command(':INP OFF')
        rigol_device.disconnect()
        print("[SHUTDOWN] ✓ Server stopped")


if __name__ == '__main__':
    main()
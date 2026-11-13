#!/usr/bin/env python3
"""
Rigol DL3021 Bridge Server with Temperature Monitoring
Provides both TCP and HTTP/WebSocket interfaces for controlling the Rigol DC Load.

Features:
- TCP Server (port 5025): SCPI command bridge compatible with existing scripts
- Web Server (port 8080): User-friendly web interface for manual control
- Real-time monitoring with live updates
- Configurable constant current mode with optional time duration
- Temperature monitoring from serial device with configurable cutoffs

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
import serial
import serial.tools.list_ports
import csv

# CSV Logging globals
logging_enabled = False
log_file = None
log_writer = None

# =============================================================================
# TEMPERATURE MONITOR
# =============================================================================

class TemperatureMonitor:
    """Monitors temperature from serial device"""
    
    def __init__(self):
        self.serial_port = None
        self.connected = False
        self.temp1 = None
        self.temp2 = None
        self.device_time = None
        self.last_update = None
        self.lock = threading.Lock()
        self.monitoring_thread = None
        self.running = False
        
    def list_serial_ports(self):
        """List available serial ports"""
        ports = serial.tools.list_ports.comports()
        return [{'port': p.device, 'description': p.description} for p in ports]
    
    def connect(self, port, baudrate=9600):
        """Connect to temperature device"""
        with self.lock:
            try:
                if self.serial_port and self.serial_port.is_open:
                    self.serial_port.close()
                
                self.serial_port = serial.Serial(port, baudrate, timeout=1)
                self.connected = True
                
                # Start monitoring thread
                self.running = True
                self.monitoring_thread = threading.Thread(target=self._monitor_loop)
                self.monitoring_thread.daemon = True
                self.monitoring_thread.start()
                
                return True, f"Connected to {port}"
            except Exception as e:
                self.connected = False
                return False, str(e)
    
    def disconnect(self):
        """Disconnect from temperature device"""
        self.running = False
        with self.lock:
            try:
                if self.serial_port and self.serial_port.is_open:
                    self.serial_port.close()
                self.connected = False
                return True
            except:
                return False
    
    def _monitor_loop(self):
        """Background thread to read temperature data"""
        while self.running:
            try:
                if self.serial_port and self.serial_port.is_open:
                    # Read line from serial port
                    line = self.serial_port.readline().decode('utf-8').strip()
                    
                    if line:
                        # Parse: "XX.XXXXX, XX.XXXXX, time"
                        parts = [p.strip() for p in line.split(',')]
                        
                        if len(parts) >= 3:
                            with self.lock:
                                try:
                                    self.temp1 = float(parts[0])
                                    self.temp2 = float(parts[1])
                                    self.device_time = float(parts[2])
                                    self.last_update = datetime.now()
                                except ValueError:
                                    pass  # Invalid data, skip
                
                time.sleep(0.1)  # 10 Hz polling
                
            except Exception as e:
                print(f"[TEMP] Error reading serial: {e}")
                with self.lock:
                    self.connected = False
                time.sleep(1)
    
    def get_data(self):
        """Get current temperature data"""
        with self.lock:
            return {
                'connected': self.connected,
                'temp1': self.temp1,
                'temp2': self.temp2,
                'device_time': self.device_time,
                'last_update': self.last_update.isoformat() if self.last_update else None
            }
    
    def check_cutoffs(self, temp1_cutoff=None, temp2_cutoff=None):
        """Check if any temperature cutoffs are exceeded"""
        with self.lock:
            if temp1_cutoff is not None and self.temp1 is not None:
                if self.temp1 >= temp1_cutoff:
                    return True, f"Temperature 1 cutoff exceeded: {self.temp1:.2f}°C >= {temp1_cutoff}°C"
            
            if temp2_cutoff is not None and self.temp2 is not None:
                if self.temp2 >= temp2_cutoff:
                    return True, f"Temperature 2 cutoff exceeded: {self.temp2:.2f}°C >= {temp2_cutoff}°C"
            
            return False, None


# =============================================================================
# RIGOL DEVICE MANAGER
# =============================================================================

class RigolDevice:
    """Manages connection and communication with Rigol DC Load"""
    def list_serial_ports(self):
        """List available serial ports"""
        ports = serial.tools.list_ports.comports()
        return [
            {'port': p.device, 'description': p.description}
            for p in ports
            if p.description and p.description.lower() != 'n/a'
        ]

    def __init__(self, resource_string=None):
        self.rm = pyvisa.ResourceManager()
        self.instrument = None
        self.resource_string = resource_string
        self.lock = threading.Lock()

    def connect(self, resource_string=None):
        """Connect to Rigol via VISA or Serial (ASRL)"""

        with self.lock:
            try:
                # If a COM port was passed (like "COM4")
                if resource_string and resource_string.upper().startswith("COM"):
                    visa_resource = f"ASRL{resource_string[3:]}::INSTR"
                    self.instrument = self.rm.open_resource(visa_resource)

                    # Serial settings for DL3021
                    self.instrument.baud_rate = 9600
                    self.instrument.data_bits = 8
                    self.instrument.stop_bits = 1
                    self.instrument.parity = pyvisa.constants.Parity.none
                    self.instrument.read_termination = '\n'
                    self.instrument.write_termination = '\n'

                    self.resource_string = visa_resource

                elif resource_string:
                    # Normal VISA resource
                    self.instrument = self.rm.open_resource(resource_string)
                    self.resource_string = resource_string

                else:
                    # Auto-detect USB instruments only
                    resources = self.rm.list_resources()
                    usb_resources = [r for r in resources if r.startswith("USB")]
                    if not usb_resources:
                        raise Exception("No USB Rigol device found.")
                    self.instrument = self.rm.open_resource(usb_resources[0])
                    self.resource_string = usb_resources[0]

                idn = self.instrument.query('*IDN?')
                return True, f"Connected to {idn.strip()}"

            except Exception as e:
                self.instrument = None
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
# CSV LOGGING FUNCTIONS
# =============================================================================

def start_logging():
    """Start CSV logging to a new file"""
    global logging_enabled, log_file, log_writer
    if logging_enabled:
        return
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = f"dc_load_log_{timestamp}.csv"
    log_file = open(filename, 'w', newline='')
    log_writer = csv.writer(log_file)
    log_writer.writerow(['timestamp', 'voltage (V)', 'current (A)', 'power (W)', 'temp1 (°F)', 'temp2 (°F)'])
    logging_enabled = True
    print(f"[LOG] Started logging to {filename}")

def stop_logging():
    """Stop CSV logging"""
    global logging_enabled, log_file, log_writer
    if not logging_enabled:
        return
    if log_file:
        log_file.close()
    logging_enabled = False
    log_file = None
    log_writer = None
    print("[LOG] Stopped logging")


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
            background-color: #0d0c0c;
            background-image: radial-gradient(ellipse 80% 35% at 75% 50%, #a60f0f, transparent);
            min-height: 100vh;
            padding: 20px;
        }
        
        .container {
            max-width: 1400px;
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
        
        .status-badges {
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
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
            grid-template-columns: minmax(360px, 1fr) minmax(360px, 1fr) minmax(280px, 420px);
            gap: 20px;
            margin-bottom: 20px;
            align-items: start;
        }

        .card-column {
            display: grid;
            gap: 20px;
            width: 100%;
            max-width: 420px;
            justify-self: start;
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
        
        .btn-secondary {
            background: #6b7280;
            color: white;
        }
        
        .btn-secondary:hover {
            background: #4b5563;
        }
        
        button:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            transform: none !important;
        }
        
        .readings {
            display: flex;
            flex-wrap: nowrap;
            align-items: flex-start;
            justify-content: space-between;
            gap: 15px;
            margin-top: 20px;
        }
        
        .reading {
            display: inline-grid;
            text-align: center;
            padding: 10px 14px;
            background: #f9fafb;
            border-radius: 8px;
            border: 2px solid #e5e7eb;
            flex: 1 1 0;
            min-width: 0;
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
        
        .temp-reading {
            background: #fef3c7;
            border-color: #fbbf24;
        }
        
        .temp-reading.warning {
            background: #fee2e2;
            border-color: #ef4444;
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
        
        .message.warning {
            background: #fef3c7;
            color: #92400e;
            border: 1px solid #fbbf24;
        }
        
        .temp-cutoff-group {
            background: #f9fafb;
            padding: 15px;
            border-radius: 5px;
            margin-top: 10px;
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
            <h1>Rigol DC Load Control Panel</h1>
            <div class="status-badges">
                <span id="rigolStatus" class="connection-status status-disconnected">Rigol: Disconnected</span>
                <span id="tempStatus" class="connection-status status-disconnected">Temp: Disconnected</span>
            </div>
            <div style="margin-top: 15px;">
                <label>Select Rigol COM Port (Should connect by default, if it doesn't, look for the odd one out COM port)</label>
                <select id="rigolSerialPort">
                    <option value="">Select port...</option>
                </select>
                <button class="btn-secondary" onclick="connectRigol()" style="margin-top:10px;">
                    Connect Rigol
                </button>
            </div>
        </div>
        
        <div class="grid">
            <!-- Load Configuration -->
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
                
                <div id="setpointFields">
                    <!-- Populated dynamically by updateSetpointUI() -->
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
            
            <!-- Temperature Monitoring -->
            <div class="card">
                <h2>Temperature Monitoring</h2>
                
                <div class="form-group">
                    <label>Serial Port (Will not connect by default)</label>
                    <select id="serialPort">
                        <option value="">Select port...</option>
                    </select>
                </div>
                
                <button class="btn-secondary" onclick="connectTemperature()" id="connectTempBtn">Connect</button>
                <button class="btn-danger" onclick="disconnectTemperature()" id="disconnectTempBtn" style="display: none; margin-top: 10px;">Disconnect</button>
                
                <div style="margin-top: 20px;">
                    <div class="checkbox-group">
                        <input type="checkbox" id="enableTemp1Cutoff">
                        <label for="enableTemp1Cutoff" style="margin-bottom: 0;">Enable Temp 1 Cutoff</label>
                    </div>
                    
                    <div class="temp-cutoff-group" id="temp1CutoffGroup" style="display: none;">
                        <label>Temperature 1 Cutoff</label>
                        <div class="input-group">
                            <input type="number" id="temp1Cutoff" step="0.1" value="50.0">
                            <span>°C</span>
                        </div>
                    </div>
                </div>
                
                <div style="margin-top: 15px;">
                    <div class="checkbox-group">
                        <input type="checkbox" id="enableTemp2Cutoff">
                        <label for="enableTemp2Cutoff" style="margin-bottom: 0;">Enable Temp 2 Cutoff</label>
                    </div>
                    
                    <div class="temp-cutoff-group" id="temp2CutoffGroup" style="display: none;">
                        <label>Temperature 2 Cutoff</label>
                        <div class="input-group">
                            <input type="number" id="temp2Cutoff" step="0.1" value="50.0">
                            <span>°C</span>
                        </div>
                    </div>
                </div>
                
                <div class="readings" style="margin-top: 20px; grid-template-columns: 1fr 1fr;">
                    <div class="reading temp-reading" id="temp1Reading">
                        <div class="reading-label">Temperature 1</div>
                        <div class="reading-value">--- <span class="reading-unit">°C</span></div>
                    </div>
                    <div class="reading temp-reading" id="temp2Reading">
                        <div class="reading-label">Temperature 2</div>
                        <div class="reading-value">--- <span class="reading-unit">°C</span></div>
                    </div>
                </div>
            </div>
            
            <div class="card-column">
                <!-- CSV Logging -->
                <div class="card">
                    <h2>CSV Logging</h2>
                    
                    <div id="loggingStatus" class="connection-status status-disconnected">Logging: Off</div>
                    
                    <button id="startLoggingBtn" class="btn-success" onclick="startLogging()" style="margin-top: 10px;">
                        ▶ Start Logging
                    </button>
                    <button id="stopLoggingBtn" class="btn-danger" onclick="stopLogging()" style="margin-top: 10px; display: none;">
                        ⏹ Stop Logging
                    </button>
                    
                    <div style="margin-top: 10px; font-size: 0.9em; color: #666;">
                        Logs timestamp, voltage, current, power, and temperatures to CSV file.
                    </div>
                </div>
                
                <!-- Load Control -->
                <div class="card">
                    <h2>Load Control</h2>
                    
                    <div id="loadStatus" class="load-status load-off">LOAD OFF</div>
                    
                    <div class="readings">
                        <div class="reading">
                            <div class="reading-label">Voltage</div>
                            <div class="reading-value" id="voltageReading">0.00 <span class="reading-unit">V</span></div>
                        </div>
                        <div class="reading">
                            <div class="reading-label">Current</div>
                            <div class="reading-value" id="currentReading">0.00 <span class="reading-unit">A</span></div>
                        </div>
                        <div class="reading">
                            <div class="reading-label">Power</div>
                            <div class="reading-value" id="powerReading">0.00 <span class="reading-unit">W</span></div>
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
    </div>
    
    <script>
        const socket = io();
        let loadActive = false;
        let startTime = null;
        let timerInterval = null;
        let durationSeconds = null;
        let temp1CutoffValue = null;
        let temp2CutoffValue = null;
        
        // Connection status
        socket.on('connect', () => {
            console.log('WebSocket connected');
            loadSerialPorts();
        });
        
        socket.on('disconnect', () => {
            console.log('WebSocket disconnected');
        });
        
        // Rigol connection status
        socket.on('rigol_status', (data) => {
            const statusEl = document.getElementById('rigolStatus');
            if (data.connected) {
                statusEl.textContent = 'Rigol: Connected';
                statusEl.className = 'connection-status status-connected';
            } else {
                statusEl.textContent = 'Rigol: Disconnected';
                statusEl.className = 'connection-status status-disconnected';
            }
        });
        
        // Temperature status
        socket.on('temp_status', (data) => {
            const statusEl = document.getElementById('tempStatus');
            if (data.connected) {
                statusEl.textContent = 'Temp: Connected';
                statusEl.className = 'connection-status status-connected';
            } else {
                statusEl.textContent = 'Temp: Disconnected';
                statusEl.className = 'connection-status status-disconnected';
            }
        });
        
        // Real-time measurements
        socket.on('measurements', (data) => {
            if (data.success) {
                document.getElementById('voltageReading').innerHTML = 
                    data.voltage.toFixed(2) + ' <span class="reading-unit">V</span>';
                document.getElementById('currentReading').innerHTML = 
                    data.current.toFixed(2) + ' <span class="reading-unit">A</span>';
                document.getElementById('powerReading').innerHTML = 
                    data.power.toFixed(2) + ' <span class="reading-unit">W</span>';
            }
        });
        
        // Temperature data
        socket.on('temperature', (data) => {
            const temp1El = document.getElementById('temp1Reading');
            const temp2El = document.getElementById('temp2Reading');
            
            if (data.temp1 !== null && data.temp1 !== undefined) {
                temp1El.querySelector('.reading-value').innerHTML = 
                    data.temp1.toFixed(2) + ' <span class="reading-unit">°C</span>';
                
                // Check if approaching cutoff
                if (temp1CutoffValue && data.temp1 >= temp1CutoffValue * 0.95) {
                    temp1El.classList.add('warning');
                } else {
                    temp1El.classList.remove('warning');
                }
            } else {
                temp1El.querySelector('.reading-value').innerHTML = '--- <span class="reading-unit">°C</span>';
                temp1El.classList.remove('warning');
            }
            
            if (data.temp2 !== null && data.temp2 !== undefined) {
                temp2El.querySelector('.reading-value').innerHTML = 
                    data.temp2.toFixed(2) + ' <span class="reading-unit">°C</span>';
                
                // Check if approaching cutoff
                if (temp2CutoffValue && data.temp2 >= temp2CutoffValue * 0.95) {
                    temp2El.classList.add('warning');
                } else {
                    temp2El.classList.remove('warning');
                }
            } else {
                temp2El.querySelector('.reading-value').innerHTML = '--- <span class="reading-unit">°C</span>';
                temp2El.classList.remove('warning');
            }
        });
        
        // Temperature cutoff triggered
        socket.on('temp_cutoff', (data) => {
            loadActive = false;
            stopTimer();
            updateLoadStatus(false);
            showMessage('🌡️ ' + data.message, 'warning');
        });
        
        // Load serial ports
        function loadSerialPorts() {
            fetch('/api/serial_ports')
                .then(r => r.json())
                .then(data => {
                    const select = document.getElementById('serialPort');
                    select.innerHTML = '<option value="">Select port...</option>';
                    
                    data.ports.forEach(port => {
                        const option = document.createElement('option');
                        option.value = port.port;
                        option.textContent = `${port.port} - ${port.description}`;
                        select.appendChild(option);
                    });
                });
        }
        
        // Connect to temperature device
        function connectTemperature() {
            const port = document.getElementById('serialPort').value;
            if (!port) {
                showMessage('Please select a serial port', 'error');
                return;
            }
            
            fetch('/api/temp_connect', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({port: port})
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    showMessage('Temperature monitor connected', 'success');
                    document.getElementById('connectTempBtn').style.display = 'none';
                    document.getElementById('disconnectTempBtn').style.display = 'block';
                } else {
                    showMessage('Error: ' + data.error, 'error');
                }
            });
        }
        
        function connectRigol() {
            const resource = document.getElementById('rigolSerialPort').value;

            if (!resource) {
                showMessage('Please select a Rigol device', 'error');
                return;
            }

            fetch('/api/rigol_connect', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({port: resource})
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    showMessage('Rigol connected successfully', 'success');
                } else {
                    showMessage('Error: ' + data.message, 'error');
                }
            });
        }
        
        // Disconnect from temperature device
        function disconnectTemperature() {
            fetch('/api/temp_disconnect', {method: 'POST'})
                .then(r => r.json())
                .then(data => {
                    showMessage('Temperature monitor disconnected', 'success');
                    document.getElementById('connectTempBtn').style.display = 'block';
                    document.getElementById('disconnectTempBtn').style.display = 'none';
                });
        }
        
        // Enable/disable duration input
        document.getElementById('enableDuration').addEventListener('change', (e) => {
            document.getElementById('durationValue').disabled = !e.target.checked;
        });
        
        function updateSetpointUI(mode) {
            const container = document.getElementById('setpointFields');
            const configs = {
                CC: {
                    label: 'Current Setting', unit: 'A',
                    max: 40, step: 0.001,
                    range: { label: 'Current Range', low: 'Low (Better accuracy for 0–4 A)', high: 'High (4–40 A)' },
                    voltLimit: { default: 155, max: 155 },
                    currLimit: { default: 70, max: 70 }
                },
                CV: {
                    label: 'Voltage Setting', unit: 'V',
                    max: 150, step: 0.001,
                    range: { label: 'Voltage Setting Range', low: 'Low (Better accuracy for 0–15 V)', high: 'High (15–150 V)' },
                    voltLimit: { default: 155, max: 155 },
                    currLimit: { default: 70, max: 70 }
                },
                CR: {
                    label: 'Resistance Setting', unit: 'Ω',
                    max: 15000, step: 0.1,
                    range: { label: 'Resistance Range', low: 'Low (Better accuracy for 0–15 Ω)', high: 'High (15–15k Ω)' },
                    voltLimit: { default: 10, max: 155 },
                    currLimit: { default: 70, max: 70 }
                },
                CP: {
                    label: 'Power Setting', unit: 'W',
                    max: 200, step: 0.1,
                    range: null,
                    voltLimit: { default: 155, max: 155 },
                    currLimit: { default: 70, max: 70 }
                }
            };
            const cfg = configs[mode];
            let html = `
                <div class="form-group">
                    <label>${cfg.label}</label>
                    <div class="input-group">
                        <input type="number" id="setValue" step="${cfg.step}" min="0" max="${cfg.max}" value="1.0">
                        <span>${cfg.unit}</span>
                    </div>
                </div>`;
            if (cfg.range) {
                html += `
                <div class="form-group">
                    <label>${cfg.range.label}</label>
                    <select id="currentRange">
                        <option value="LOW">${cfg.range.low}</option>
                        <option value="HIGH">${cfg.range.high}</option>
                    </select>
                </div>`;
            }
            html += `
                <div class="form-group">
                    <label>Voltage Limit</label>
                    <div class="input-group">
                        <input type="number" id="voltLimit" step="0.1" min="0" max="${cfg.voltLimit.max}" value="${cfg.voltLimit.default}">
                        <span>V</span>
                    </div>
                </div>
                <div class="form-group">
                    <label>Current Limit</label>
                    <div class="input-group">
                        <input type="number" id="currLimit" step="0.1" min="0" max="${cfg.currLimit.max}" value="${cfg.currLimit.default}">
                        <span>A</span>
                    </div>
                </div>`;
            container.innerHTML = html;
        }

        document.getElementById('functionMode').addEventListener('change', (e) => {
            updateSetpointUI(e.target.value);
        });

        // Enable/disable temp cutoffs
        document.getElementById('enableTemp1Cutoff').addEventListener('change', (e) => {
            document.getElementById('temp1CutoffGroup').style.display = e.target.checked ? 'block' : 'none';
        });
        
        document.getElementById('enableTemp2Cutoff').addEventListener('change', (e) => {
            document.getElementById('temp2CutoffGroup').style.display = e.target.checked ? 'block' : 'none';
        });
        
        // Apply configuration
        function applyConfiguration() {
            const mode = document.getElementById('functionMode').value;
            const value = parseFloat(document.getElementById('setValue').value);
            const rangeEl = document.getElementById('currentRange');
            const range = rangeEl ? rangeEl.value : null;
            const voltLimit = parseFloat(document.getElementById('voltLimit').value);
            const currLimit = parseFloat(document.getElementById('currLimit').value);
            
            fetch('/api/configure', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    mode: mode,
                    value: value,
                    range: range,
                    volt_limit: voltLimit,
                    curr_limit: currLimit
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
            
            const enableTemp1 = document.getElementById('enableTemp1Cutoff').checked;
            const temp1Cutoff = enableTemp1 ? parseFloat(document.getElementById('temp1Cutoff').value) : null;
            
            const enableTemp2 = document.getElementById('enableTemp2Cutoff').checked;
            const temp2Cutoff = enableTemp2 ? parseFloat(document.getElementById('temp2Cutoff').value) : null;
            
            // Store cutoff values for warning detection
            temp1CutoffValue = temp1Cutoff;
            temp2CutoffValue = temp2Cutoff;
            
            fetch('/api/start', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    duration: duration,
                    temp1_cutoff: temp1Cutoff,
                    temp2_cutoff: temp2Cutoff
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
        
        function loadRigolSerialPorts() {
            fetch('/api/rigol_serial_ports')
                .then(r => r.json())
                .then(data => {
                    const select = document.getElementById('rigolSerialPort');
                    const current = select.value;
                    select.innerHTML = '<option value="">Select port...</option>';

                    if (data.ports.length === 0) {
                        select.innerHTML += '<option value="" disabled>No VISA devices found</option>';
                    }

                    data.ports.forEach(port => {
                        const option = document.createElement('option');
                        option.value = port.port;
                        option.textContent = port.port;
                        if (port.port === current) option.selected = true;
                        select.appendChild(option);
                    });
                });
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
        
        // Logging functions
        function startLogging() {
            fetch('/api/start_logging', {method: 'POST'})
            .then(r => r.json())
            .then(data => {
                updateLoggingStatus();
                showMessage('CSV logging started', 'success');
            });
        }
        
        function stopLogging() {
            fetch('/api/stop_logging', {method: 'POST'})
            .then(r => r.json())
            .then(data => {
                updateLoggingStatus();
                showMessage('CSV logging stopped', 'success');
            });
        }
        
        function updateLoggingStatus() {
            fetch('/api/logging_status')
            .then(r => r.json())
            .then(data => {
                const statusEl = document.getElementById('loggingStatus');
                const startBtn = document.getElementById('startLoggingBtn');
                const stopBtn = document.getElementById('stopLoggingBtn');
                
                if (data.enabled) {
                    statusEl.textContent = 'Logging: On';
                    statusEl.className = 'connection-status status-connected';
                    startBtn.style.display = 'none';
                    stopBtn.style.display = 'block';
                } else {
                    statusEl.textContent = 'Logging: Off';
                    statusEl.className = 'connection-status status-disconnected';
                    startBtn.style.display = 'block';
                    stopBtn.style.display = 'none';
                }
            });
        }
        
        // Initialize on load
        let portCheckInterval = null;
        
        function startPortChecking() {
            if (portCheckInterval) return; // Already running
            portCheckInterval = setInterval(() => {
                const rigolConnected = document.getElementById('rigolStatus').classList.contains('status-connected');
                const tempConnected = document.getElementById('tempStatus').classList.contains('status-connected');
                
                if (!rigolConnected) loadRigolSerialPorts();
                if (!tempConnected) loadSerialPorts();
                
                // If both are connected, stop checking
                if (rigolConnected && tempConnected) {
                    stopPortChecking();
                }
            }, 1500);
        }
        
        function stopPortChecking() {
            if (portCheckInterval) {
                clearInterval(portCheckInterval);
                portCheckInterval = null;
            }
        }
        
        window.addEventListener('load', () => {
            loadSerialPorts();
            loadRigolSerialPorts();
            updateSetpointUI('CC');
            updateLoggingStatus();
            startPortChecking();
        });
        
        // Update port checking when connection status changes
        socket.on('rigol_status', (data) => {
            const rigolConnected = data.connected;
            const tempConnected = document.getElementById('tempStatus').classList.contains('status-connected');
            
            if (rigolConnected && tempConnected) {
                stopPortChecking();
            } else if (!portCheckInterval) {
                startPortChecking();
            }
        });
        
        socket.on('temp_status', (data) => {
            const tempConnected = data.connected;
            const rigolConnected = document.getElementById('rigolStatus').classList.contains('status-connected');
            
            if (rigolConnected && tempConnected) {
                stopPortChecking();
            } else if (!portCheckInterval) {
                startPortChecking();
            }
        });
    </script>
</body>
</html>
'''

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*")

# Web socket handler
@socketio.on('connect')
def handle_socket_connect():
    print("[WS] Client connected")

    # Send current Rigol status
    socketio.emit('rigol_status', {
        'connected': rigol_device.instrument is not None
    })

    # Send current temperature status
    socketio.emit('temp_status', {
        'connected': temp_monitor.connected
    })

# Global device instances
rigol_device = RigolDevice()
temp_monitor = TemperatureMonitor()

# Background monitoring thread
monitoring_active = False
load_active = False
temp1_cutoff = None
temp2_cutoff = None

def monitoring_loop():
    """Background thread for real-time measurements and temperature monitoring"""
    global load_active, monitoring_active
    rigol_was_connected = False
    temp_was_connected = False
    
    while True:
        if monitoring_active:
            # Check Rigol connection
            measurements = rigol_device.get_measurements()
            rigol_connected = measurements['success']
            
            # If Rigol was connected but now isn't, emit disconnect
            if rigol_was_connected and not rigol_connected:
                socketio.emit('rigol_status', {'connected': False})
                monitoring_active = False  # Stop monitoring if Rigol disconnects
            rigol_was_connected = rigol_connected
            
            socketio.emit('measurements', measurements)
            
            # Send temperature data
            temp_data = temp_monitor.get_data()
            temp_connected = temp_data['connected']
            
            # If temperature was connected but now isn't, emit disconnect
            if temp_was_connected and not temp_connected:
                socketio.emit('temp_status', {'connected': False})
            temp_was_connected = temp_connected
            
            socketio.emit('temperature', temp_data)
            
            # CSV Logging
            if logging_enabled and log_writer and measurements['success']:
                now = datetime.now().isoformat()
                temp1 = temp_data.get('temp1')
                temp2 = temp_data.get('temp2')
                log_writer.writerow([now, measurements['voltage'], measurements['current'], measurements['power'], temp1, temp2])
            
            # Check temperature cutoffs if load is active
            if load_active and (temp1_cutoff is not None or temp2_cutoff is not None):
                exceeded, message = temp_monitor.check_cutoffs(temp1_cutoff, temp2_cutoff)
                if exceeded:
                    # Stop the load
                    rigol_device.send_command(':INP OFF')
                    socketio.emit('temp_cutoff', {'message': message})
                    load_active = False
        
        time.sleep(0.2)  # 5 Hz update rate

# Start monitoring thread
monitor_thread = threading.Thread(target=monitoring_loop)
monitor_thread.daemon = True
monitor_thread.start()

@app.route('/')
def index():
    """Serve the web interface"""
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/serial_ports', methods=['GET'])
def api_serial_ports():
    """Get list of available serial ports"""
    ports = temp_monitor.list_serial_ports()
    return jsonify({'ports': ports})

@app.route('/api/rigol_serial_ports', methods=['GET'])
def api_rigol_serial_ports():
    """List available VISA resources for Rigol connection"""
    try:
        resources = rigol_device.rm.list_resources()
        ports = [{'port': r, 'description': r} for r in resources]
    except Exception as e:
        ports = []
    return jsonify({'ports': ports})

@app.route('/api/rigol_connect', methods=['POST'])
def api_rigol_connect():
    global monitoring_active

    data = request.json
    port = data.get('port')

    success, message = rigol_device.connect(port)

    if success:
        monitoring_active = True
        socketio.emit('rigol_status', {'connected': True})
    else:
        socketio.emit('rigol_status', {'connected': False})

    return jsonify({'success': success, 'message': message})

@app.route('/api/temp_connect', methods=['POST'])
def api_temp_connect():
    """Connect to temperature monitoring device"""
    data = request.json
    port = data.get('port')
    baudrate = data.get('baudrate', 9600)
    
    success, message = temp_monitor.connect(port, baudrate)
    
    if success:
        socketio.emit('temp_status', {'connected': True})
    
    return jsonify({'success': success, 'message': message})

@app.route('/api/temp_disconnect', methods=['POST'])
def api_temp_disconnect():
    """Disconnect from temperature device"""
    success = temp_monitor.disconnect()
    
    if success:
        socketio.emit('temp_status', {'connected': False})
    
    return jsonify({'success': success})

@app.route('/api/connect', methods=['POST'])
def api_connect():
    """Connect to Rigol device"""
    global monitoring_active
    data = request.json or {}
    resource = data.get('resource')
    
    success, message = rigol_device.connect(resource)
    
    if success:
        monitoring_active = True
        socketio.emit('rigol_status', {'connected': True})
    
    return jsonify({'success': success, 'message': message})

@app.route('/api/configure', methods=['POST'])
def api_configure():
    def api_configure():
        """Configure the DC load"""
    data = request.json
    mode = data.get('mode', 'CC')

    value = data.get('value', 1.0)
    range_setting = data.get('range', 'LOW')
    volt_limit = data.get('volt_limit', None)
    curr_limit = data.get('curr_limit', None)

    # Turn off load first
    rigol_device.send_command(':INP OFF')
    time.sleep(0.2)

    # :SOUR:FUNC requires full word, not CC/CV/CR/CP
    func_map = {
        'CC': 'CURRent',
        'CV': 'VOLTage',
        'CR': 'RESistance',
        'CP': 'POWer',
    }
    result = rigol_device.send_command(f':SOUR:FUNC {func_map[mode]}')
    if not result['success']:
        return jsonify(result)

    # Set range
    if mode == 'CC' and range_setting:
        range_value = 4 if range_setting == 'LOW' else 40
        rigol_device.send_command(f':SOUR:CURR:RANG {range_value}')
    elif mode == 'CR' and range_setting:
        range_value = 15 if range_setting == 'LOW' else 15000
        rigol_device.send_command(f':SOUR:RES:RANG {range_value}')
    elif mode == 'CV' and range_setting:
        range_value = 15 if range_setting == 'LOW' else 150
        rigol_device.send_command(f':SOUR:VOLT:RANG {range_value}')

    # Voltage and current limits — each mode has its own VLIMt/ILIMt register
    if volt_limit is not None:
        vlim_map = {
            'CC': f':SOUR:CURR:VLIM {volt_limit}',
            'CV': f':SOUR:VOLT:VLIM {volt_limit}',
            'CR': f':SOUR:RES:VLIM {volt_limit}',
            'CP': f':SOUR:POW:VLIM {volt_limit}',
        }
        rigol_device.send_command(vlim_map[mode])

    if curr_limit is not None:
        ilim_map = {
            'CC': f':SOUR:CURR:ILIM {curr_limit}',
            'CV': f':SOUR:VOLT:ILIM {curr_limit}',
            'CR': f':SOUR:RES:ILIM {curr_limit}',
            'CP': f':SOUR:POW:ILIM {curr_limit}',
        }
        rigol_device.send_command(ilim_map[mode])

    # Setpoint — correct long-form SCPI
    scpi_map = {
        'CC': f':SOUR:CURR:LEV:IMM {value}',
        'CV': f':SOUR:VOLT:LEV:IMM {value}',
        'CR': f':SOUR:RES:LEV:IMM {value}',
        'CP': f':SOUR:POW:LEV:IMM {value}',
    }
    result = rigol_device.send_command(scpi_map[mode])

    return jsonify(result)

@app.route('/api/start', methods=['POST'])
def api_start():
    """Start the load"""
    global load_active, temp1_cutoff, temp2_cutoff
    
    data = request.json or {}
    temp1_cutoff = data.get('temp1_cutoff')
    temp2_cutoff = data.get('temp2_cutoff')
    
    result = rigol_device.send_command(':INP ON')
    
    if result['success']:
        load_active = True
    
    return jsonify(result)

@app.route('/api/stop', methods=['POST'])
def api_stop():
    """Stop the load"""
    global load_active, temp1_cutoff, temp2_cutoff
    
    result = rigol_device.send_command(':INP OFF')
    
    if result['success']:
        load_active = False
        temp1_cutoff = None
        temp2_cutoff = None
    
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

@app.route('/api/temperature', methods=['GET'])
def api_temperature():
    """Get current temperature data"""
    return jsonify(temp_monitor.get_data())

@app.route('/api/start_logging', methods=['POST'])
def api_start_logging():
    """Start CSV logging"""
    start_logging()
    return jsonify({'status': 'logging started'})

@app.route('/api/stop_logging', methods=['POST'])
def api_stop_logging():
    """Stop CSV logging"""
    stop_logging()
    return jsonify({'status': 'logging stopped'})

@app.route('/api/logging_status', methods=['GET'])
def api_logging_status():
    """Get logging status"""
    return jsonify({'enabled': logging_enabled})


# =============================================================================
# MAIN APPLICATION
# =============================================================================

def main():
    """Main application entry point"""
    print("=" * 70)
    print("Rigol DL3021 Bridge Server with Temperature Monitoring")
    print("=" * 70)
    
    # Try to connect to Rigol device
    print("\n[INIT] Searching for Rigol device...")
    success, message = rigol_device.connect()
    
    if success:
        print(f"[INIT] ✓ {message}")
        global monitoring_active
        monitoring_active = True
        socketio.emit('rigol_status', {'connected': True})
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
    print(f"  Local Web Interface:    http://localhost:8080")
    print(f"Check 'Running on' below for address to connect from outside computer")
    print("=" * 70)
    print("\nFeatures:")
    print("  • DC Load Control (CC/CV/CR/CP modes)")
    print("  • Temperature Monitoring from Serial Device")
    print("  • Configurable Temperature Cutoffs")
    print("  • Real-time Monitoring via WebSocket")
    print("=" * 70)
    print("\nPress Ctrl+C to stop the server\n")
    
    try:
        socketio.run(app, host='0.0.0.0', port=8080, debug=False, allow_unsafe_werkzeug=True)
    except KeyboardInterrupt:
        print("\n\n[SHUTDOWN] Stopping server...")
        tcp_server.stop()
        rigol_device.send_command(':INP OFF')
        rigol_device.disconnect()
        temp_monitor.disconnect()
        print("[SHUTDOWN] ✓ Server stopped")


if __name__ == '__main__':
    main()

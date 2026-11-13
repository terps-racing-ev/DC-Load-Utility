# Rigol DL3021 Bridge Server

A complete bridge server that allows any computer to connect to a Rigol DL3021 DC Electronic Load and control it via:
- **TCP SCPI Server** (port 5025) - Compatible with existing scripts
- **Web Interface** (port 8080) - User-friendly GUI for manual control

## Features

✅ **Dual Interface**
- TCP server mimics Raspberry Pi SCPI bridge (drop-in replacement)
- Modern web interface with real-time monitoring
- Both interfaces can run simultaneously

✅ **DC Load Control**
- Constant Current (CC), Voltage (CV), Resistance (CR), Power (CP) modes
- Configurable current (0-30A) with high/low range selection
- Optional time duration with automatic stop
- Real-time voltage, current, and power readings

✅ **Safety Features**
- Automatically turns off load before configuration
- Clean shutdown on Ctrl+C
- Thread-safe SCPI command handling

## Installation

### 1. Install Python Dependencies

```bash
pip install -r requirements.txt
```

### 2. Connect Your Rigol DL3021

Connect the Rigol DL3021 to your computer via USB.

### 3. Verify Connection (Optional)

```python
import pyvisa
rm = pyvisa.ResourceManager()
print(rm.list_resources())  # Should show your Rigol device
```

## Usage

### Start the Server

```bash
python rigol_bridge_server.py
```

You should see:
```
======================================================================
Rigol DL3021 Bridge Server
======================================================================

[INIT] Searching for Rigol device...
[INIT] ✓ Connected to RIGOL TECHNOLOGIES,DL3021,DL3XXXXXXX,V1.0

[INIT] Starting TCP SCPI Bridge Server...
[TCP] SCPI Bridge Server listening on port 5025
[TCP] Compatible with existing Python scripts

[INIT] Starting Web Server...

======================================================================
Server Status:
======================================================================
  TCP SCPI Server:  tcp://localhost:5025
  Web Interface:    http://localhost:8080
======================================================================

Press Ctrl+C to stop the server
```

### Use the Web Interface

1. Open your browser to `http://localhost:8080`
2. Configure the load:
   - Select function mode (CC, CV, CR, CP)
   - Set current value (e.g., 1.0A)
   - Choose current range (LOW for <3A, HIGH for up to 30A)
   - Optionally enable time duration
3. Click "Apply Configuration"
4. Click "▶ Start Load" to begin
5. Monitor real-time voltage, current, power, and elapsed time
6. Click "⏹ Stop Load" to stop manually (or wait for duration timeout)

### Use from Python Scripts

Your existing script works **without any changes**! Just point it to this computer instead of the Raspberry Pi:

```python
import socket
import json

# Connect to bridge server
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.connect(('localhost', 5025))  # or use computer's IP address

# Send SCPI command
sock.send('*IDN?\n'.encode())
response = json.loads(sock.recv(4096).decode())
print(response['response'])

# Configure and start load
sock.send(':SOUR:FUNC CC\n'.encode())
sock.recv(4096)

sock.send(':SOUR:CURR 1.0\n'.encode())
sock.recv(4096)

sock.send(':INP ON\n'.encode())
sock.recv(4096)

# Read measurements
sock.send(':MEAS:VOLT?\n'.encode())
volt = json.loads(sock.recv(4096).decode())
print(f"Voltage: {volt['response']}V")

sock.send(':MEAS:CURR?\n'.encode())
curr = json.loads(sock.recv(4096).decode())
print(f"Current: {curr['response']}A")

# Stop load
sock.send(':INP OFF\n'.encode())
sock.recv(4096)

sock.send('QUIT\n'.encode())
sock.close()
```

### Access from Other Computers

Replace `localhost` with your computer's IP address:

**Web Interface:**
```
http://192.168.1.100:8080
```

**Python Script:**
```python
sock.connect(('192.168.1.100', 5025))
```

## API Endpoints

The web server provides these REST API endpoints:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Web interface HTML |
| `/api/connect` | POST | Connect to device |
| `/api/configure` | POST | Configure load settings |
| `/api/start` | POST | Start the load |
| `/api/stop` | POST | Stop the load |
| `/api/command` | POST | Send raw SCPI command |
| `/api/measurements` | GET | Get current readings |

### Example API Usage

```bash
# Configure the load
curl -X POST http://localhost:8080/api/configure \
  -H "Content-Type: application/json" \
  -d '{"mode": "CC", "current": 1.5, "range": "LOW"}'

# Start the load
curl -X POST http://localhost:8080/api/start

# Get measurements
curl http://localhost:8080/api/measurements

# Stop the load
curl -X POST http://localhost:8080/api/stop

# Send raw SCPI command
curl -X POST http://localhost:8080/api/command \
  -H "Content-Type: application/json" \
  -d '{"command": "*IDN?"}'
```

## Common SCPI Commands

| Command | Description |
|---------|-------------|
| `*IDN?` | Get device identification |
| `:INP ON` | Turn load ON |
| `:INP OFF` | Turn load OFF |
| `:SOUR:FUNC CC` | Set Constant Current mode |
| `:SOUR:FUNC CV` | Set Constant Voltage mode |
| `:SOUR:CURR 1.0` | Set current to 1.0A |
| `:SOUR:CURR:RANG LOW` | Set low current range |
| `:MEAS:VOLT?` | Read voltage |
| `:MEAS:CURR?` | Read current |
| `:MEAS:POW?` | Read power |

## Architecture

```
┌─────────────────┐
│   Web Browser   │ ──HTTP/WebSocket──┐
└─────────────────┘                    │
                                       ▼
┌─────────────────┐              ┌──────────────────┐
│ Python Scripts  │ ──TCP/JSON──▶│  Bridge Server   │
└─────────────────┘              │  (This Program)  │
                                 └──────────────────┘
┌─────────────────┐                    │
│  Other Clients  │ ──TCP/JSON────────┘
└─────────────────┘                    │
                                       ▼ PyVISA/USB
                                 ┌──────────────────┐
                                 │  Rigol DL3021    │
                                 │  DC Load         │
                                 └──────────────────┘
```

## Troubleshooting

**Problem: "No Rigol device found"**
- Ensure the Rigol is connected via USB
- Try running: `python -c "import pyvisa; print(pyvisa.ResourceManager().list_resources())"`
- Install USB drivers if needed

**Problem: "Port already in use"**
- Change ports in the code (search for `5025` and `8080`)
- Or stop the conflicting service

**Problem: Web interface shows "Disconnected"**
- Check console for error messages
- Verify PyVISA can see the device
- Try manually connecting via the web interface

**Problem: Existing scripts don't work**
- Make sure you're connecting to the correct IP/port
- Check that the server is running
- Verify JSON response format matches expectations

## Safety Notes

⚠️ **Always:**
- Monitor your load while testing
- Set appropriate current limits for your device under test
- Use proper connections and wiring
- The load automatically turns OFF on server shutdown

## License

This is a utility tool for controlling test equipment. Use at your own risk.

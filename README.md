# Temperature Monitoring Feature Guide


## Quick Start Guide

1. Ensure Rigol Electronic Load is plugged into the computer, if you want to use temperature monitoring ensure that device is plugged in too
2. Navigate to the folder that the program is housed in, folder is **Rigol_Web_Server**. Currently the **DC Load Utilities Folder**
3. Run the program: **python3 rigol_bridge_server.py** This will activate the webserver. Within this the http address for the local and external webserver will appear when this address is typed in a browser. To login to the external you will need to be on the same wifi as the laptop, "umd-cypress"
4. Ensure the computer will not go to sleep mid-test, this may stop rigol control and csv logging

- The local address will always be listed under *Local Web Interface*, but it is http://localhost:8080
- The external address will be one of the *Running on*, it is currently http://10.0.1.134:8080


## Overview

A program that acts as a bridge between the Rigol DL3021 DC Electronic Load an anyones computer that would like to control it through a web interface.
Features include:
- Web interface for control of the Rigol, including all modes (*Constant Current*, *Constant Voltage*, *Constant Resistance*, and *Constant Power*), all settings within these modes are customizable within the web interface
- Time duration for load
- Temperature monitoring and cutoff
- Log to CSV option (timestamp, current, voltage, power, and 2 temperatures are logged), saved to the local directory where the *rigol_bridge_program* is stored. **The csv logs only when the option is selected and doesn't stop till unselected**
## Temperature Device Format

The arduino temperature uses two thermistors to monitor temperature, and outputs them over serial is a CSV ready format:
```
XX.XXXXX, XX.XXXXX, time
```

Where:
- **First value**: Temperature 1 (in Celsius)
- **Second value**: Temperature 2 (in Celsius)  
- **Third value**: Device runtime (Time the program has been running in millisecond)

## Setup Instructions

### 1. Install Additional Dependency

```bash
pip install -r requirements_with_temp.txt
```

This adds `pyserial` for serial communication.

### 2. Connect The Rigol and the Temperature Monitor 
**Rigol:**
Connect the Rigol to the USB serial port on the computer running the bridge server. When searching for it in the COM port list look for the COM port that is different from the others, currently looks like "*UBS0...*"

**Arduino:**
Connect the arduino temperature monitor monitor to the USB serial port on the computer running the bridge server. When finding it in the COM port list it is usually listed as *Arduino UNO*

### 3. Start the Server

```bash
python rigol_bridge_server.py
```

### 4. Configure Temperature Monitoring (Web Interface)

1. Open `http://localhost:8080` or external page using `http://10.0.1.134:8080`
2. In the **"Temperature Monitoring"** panel:
   - Click the **"Serial Port"** dropdown
   - Select your temperature device's port (Usually shows as "Arduino...")
   - Click **"Connect"**
   - You should see the status change to "Temp: Connected" (green badge)
   - Real-time temperature readings will appear

### 5. Configure Temperature Cutoffs

- Check the ☑ for what cutoff you would like
- Enter cutoff temperature in Celcius
- Temperature will be listed in real time during the load, when temperature reaches 95% of cutoff, the box turns red

### 6. Start Load with Temperature Monitoring

1. Configure your load (mode, current/voltage..., cutoffs etc.)
2. Click "Apply Configuration"
3. Enable and set temperature cutoffs as desired
4. If CSV logging is desired enable this option
5. Click "▶ Start Load"
6. When done with test turn off csv logging

The load will now run with temperature monitoring active and logging to csv.

## How It Works

### Automatic Cutoff

When a temperature cutoff is triggered:

1. **Load immediately turns OFF**
2. **Warning message appears**: "🌡️ Temperature X cutoff exceeded: XX.XX°C >= YY.YY°C"
3. **Timer stops**
4. **Load status shows "LOAD OFF"**

This happens **automatically** - you don't need to manually stop the load.

## Example Use Cases

### Battery Discharge Testing
```
Temperature 1: Battery cell temperature
Temperature 2: Ambient temperature
Cutoff: Stop at 45°C to prevent damage
```

### Power Supply Testing
```
Temperature 1: Power supply heatsink
Temperature 2: Internal PCB temperature
Cutoff: Stop at 70°C for safety
```

### Component Testing
```
Temperature 1: Device under test
Temperature 2: Load resistor temperature
Cutoff: Stop at component's max rated temp
```

## Troubleshooting

### "No serial ports available"

**Windows:**
- Install driver for your USB-to-serial adapter
- Check Device Manager for COM port number

**Linux:**
- Run: `ls /dev/ttyUSB* /dev/ttyACM*`
- Add user to dialout group: `sudo usermod -a -G dialout $USER`
- Log out and back in

**Mac:**
- Run: `ls /dev/tty.*`
- Install FTDI or CH340 drivers if needed

### "Either the Rigol or the temperature monitoring won't show up"
- This is usually caused by the program not refreshing the COM ports, simply ensure the devices are plugged in and restart the program

### "Connected but no temperature readings"

- Check baud rate (default is 9600, common rates: 9600, 19200, 38400, 115200)
- Verify temperature device is actually sending data
- Check data format matches: `XX.XXXXX, XX.XXXXX, time`
- Use a serial terminal program to verify output first

### "Temperature readings show ---"

- Device hasn't sent valid data yet (wait a few seconds)
- Data format doesn't match expected format
- Serial connection lost - try disconnecting and reconnecting

### "Cutoff triggered too early"

- Temperature readings may have noise/spikes
- Consider adding a small buffer to your cutoff value
- Check if your temperature sensor is properly calibrated
- There were occasional issues with temp1 on the arduino temperature monitoring device, one of the analog connections on the external board may need to be resoldered

### Baud Rate Issues

If data looks garbled or doesn't appear, you may need to change the baud rate. Edit the server code:

```python
# In api_temp_connect function, change:
baudrate = data.get('baudrate', 9600)

# To match your device, e.g.:
baudrate = data.get('baudrate', 115200)
```

Or modify the web interface to include a baudrate selector.

## API Usage

### Connect to Temperature Device via REST API

```bash
curl -X POST http://localhost:8080/api/temp_connect \
  -H "Content-Type: application/json" \
  -d '{"port": "/dev/ttyUSB0", "baudrate": 9600}'
```

### Get Temperature Data

```bash
curl http://localhost:8080/api/temperature
```

Response:
```json
{
  "connected": true,
  "temp1": 35.67,
  "temp2": 42.89,
  "device_time": 1234.5,
  "last_update": "2024-02-20T12:34:56.789"
}
```

### Start Load with Temperature Cutoffs

```bash
curl -X POST http://localhost:8080/api/start \
  -H "Content-Type: application/json" \
  -d '{
    "duration": null,
    "temp1_cutoff": 50.0,
    "temp2_cutoff": 60.0
  }'
```

### Start Load Without Temperature Cutoffs

```bash
curl -X POST http://localhost:8080/api/start \
  -H "Content-Type: application/json" \
  -d '{
    "duration": 300,
    "temp1_cutoff": null,
    "temp2_cutoff": null
  }'
```

## Python Script Example

```python
import socket
import json
import time

# Connect to bridge
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.connect(('localhost', 5025))

# Configure load for 2A constant current
sock.send(b':SOUR:FUNC CC\n')
sock.recv(4096)

sock.send(b':SOUR:CURR 2.0\n')
sock.recv(4096)

# Start load (temperature monitoring is handled by web server)
sock.send(b':INP ON\n')
sock.recv(4096)

# Monitor for 60 seconds or until manually stopped
for i in range(60):
    # Read voltage
    sock.send(b':MEAS:VOLT?\n')
    volt = json.loads(sock.recv(4096).decode())
    
    # Read current
    sock.send(b':MEAS:CURR?\n')
    curr = json.loads(sock.recv(4096).decode())
    
    print(f"V: {volt['response']}V, I: {curr['response']}A")
    time.sleep(1)

# Stop load
sock.send(b':INP OFF\n')
sock.recv(4096)

sock.close()
```

Note: Temperature monitoring and cutoffs are configured via the web interface or REST API, not via SCPI commands.

## WebSocket Events

For real-time monitoring in custom web applications:

```javascript
const socket = io('http://localhost:8080');

// Temperature updates (5 Hz)
socket.on('temperature', (data) => {
    console.log(`Temp1: ${data.temp1}°C, Temp2: ${data.temp2}°C`);
});

// Temperature cutoff triggered
socket.on('temp_cutoff', (data) => {
    console.log(`CUTOFF: ${data.message}`);
    // Load has been automatically stopped
});

// Temperature device connection status
socket.on('temp_status', (data) => {
    console.log(`Temp sensor: ${data.connected ? 'Connected' : 'Disconnected'}`);
});
```

## Safety Notes

⚠️ **Important Safety Information**

1. **Temperature cutoffs are fail-safes** - Always monitor your test manually
2. **Serial communication can fail** - Don't rely solely on temperature cutoffs for critical safety
3. **Calibrate your sensors** - Verify temperature readings are accurate
4. **Test your setup** - Verify cutoffs trigger properly before unattended operation
5. **Multiple safety layers** - Consider using duration limits AND temperature cutoffs together

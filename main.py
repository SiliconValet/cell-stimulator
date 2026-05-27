from machine import Pin, I2C
import time
import sys
import json
import _thread
import uselect

# --- Hardware configuration ---
DEFAULT_TARGET_CURRENT_UA = 30
MAX_TARGET_CURRENT_UA = (3.3 / 50000) * 1_000_000
R_SENSE_OHMS = 50000
PULSE_MS = 10

I2C_SCL = 5
I2C_SDA = 4
MCP4725_ADDR = 0x62
MCP4725_ADDR_CANDIDATES = (0x60, 0x61, 0x62, 0x63)
INA226_ADDR = 0x40
INA226_ADDR_CANDIDATES = (0x40, 0x41, 0x44, 0x45)
INA226_SHUNT_OHMS = 0.1
I2C_FREQ_CANDIDATES = (400_000, 100_000)

H_BRIDGE_PINS = (10, 11, 12, 13)

# --- Runtime state ---
running = False
frequency_hz = 1.0
target_current_ua = DEFAULT_TARGET_CURRENT_UA
state_lock = _thread.allocate_lock()
last_phase = "idle"
hardware_ok = False
boot_error = None
ina226_present = False
mcp4725_present = False
i2c_devices = []
i2c_freq_hz = 0
mcp4725_addr = MCP4725_ADDR
ina226_addr = INA226_ADDR

i2c = None
switches = []
ina226 = None
dac_value = 0

# Cooperative stimulation scheduler (0 = start cycle, 1/2/3 = pulse waits)
stim_step = 0
stim_deadline_ms = 0
cycle_start_ms = 0


def send_json(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    try:
        sys.stdout.flush()
    except AttributeError:
        pass


class INA226:
    REG_CONFIG = 0x00
    REG_SHUNT = 0x01
    REG_BUS = 0x02
    REG_CALIB = 0x05
    REG_CURRENT = 0x04

    def __init__(self, i2c_bus, address=0x40, shunt_ohms=0.1, max_current_a=0.08):
        self.i2c = i2c_bus
        self.address = address
        self.shunt_ohms = shunt_ohms
        self._write_u16(self.REG_CONFIG, 0x4127)
        cal = int(0.00512 / (max_current_a * shunt_ohms))
        self._write_u16(self.REG_CALIB, cal)

    def _write_u16(self, register, value):
        self.i2c.writeto(self.address, bytes([register, (value >> 8) & 0xFF, value & 0xFF]))

    def _read_u16(self, register):
        data = bytearray(2)
        self.i2c.writeto(self.address, bytes([register]))
        self.i2c.readfrom_into(self.address, data)
        value = (data[0] << 8) | data[1]
        if value & 0x8000:
            value -= 0x10000
        return value

    def read_bus_voltage_v(self):
        raw = self._read_u16(self.REG_BUS)
        return (raw * 1.25) / 1000.0

    def read_current_ua(self):
        raw = self._read_u16(self.REG_CURRENT)
        return (raw * 2.5) / self.shunt_ohms


def compute_dac_value(current_ua):
    v_target = (current_ua / 1_000_000) * R_SENSE_OHMS
    v_target = max(0.0, min(v_target, 3.3))
    return int((v_target / 3.3) * 4095)


def set_dac_voltage(val):
    global mcp4725_addr
    if i2c is None or not mcp4725_present:
        return
    buf = bytearray(2)
    buf[0] = (val >> 8) & 0xFF
    buf[1] = val & 0xFF
    try:
        i2c.writeto(mcp4725_addr, buf)
    except OSError:
        pass


def scan_i2c_bus(bus):
    try:
        return sorted(bus.scan())
    except OSError:
        return []


def probe_mcp4725(bus, devices):
    global mcp4725_addr
    candidates = [a for a in MCP4725_ADDR_CANDIDATES if a in devices]
    if not candidates:
        candidates = list(MCP4725_ADDR_CANDIDATES)
    for addr in candidates:
        try:
            bus.writeto(addr, bytes([0x00, 0x00]))
            mcp4725_addr = addr
            return True
        except OSError:
            pass
    return False


def probe_ina226(bus, devices):
    global ina226_addr
    candidates = [a for a in INA226_ADDR_CANDIDATES if a in devices]
    if not candidates:
        candidates = list(INA226_ADDR_CANDIDATES)
    for addr in candidates:
        try:
            sensor = INA226(bus, addr, INA226_SHUNT_OHMS)
            ina226_addr = addr
            return sensor
        except OSError:
            pass
    return None


def i2c_debug_payload():
    return {
        "type": "i2c_debug",
        "i2c_devices": [hex(a) for a in i2c_devices],
        "i2c_freq_hz": i2c_freq_hz,
        "i2c_sda_pin": I2C_SDA,
        "i2c_scl_pin": I2C_SCL,
        "mcp4725_present": mcp4725_present,
        "mcp4725_addr": hex(mcp4725_addr) if mcp4725_present else None,
        "ina226_present": ina226_present,
        "ina226_addr": hex(ina226_addr) if ina226_present else None,
        "expected_mcp4725": [hex(a) for a in MCP4725_ADDR_CANDIDATES],
        "expected_ina226": [hex(a) for a in INA226_ADDR_CANDIDATES],
    }


def _set_switches(a, b, c, d):
    if len(switches) < 4:
        return
    switches[0].value(a)
    switches[1].value(b)
    switches[2].value(c)
    switches[3].value(d)


def _set_phase(name):
    global last_phase, dac_value
    with state_lock:
        if name == "anodic":
            set_dac_voltage(dac_value)
            _set_switches(1, 0, 0, 1)
        elif name == "cathodic":
            set_dac_voltage(dac_value)
            _set_switches(0, 1, 1, 0)
        elif name == "active_ground":
            set_dac_voltage(0)
            _set_switches(0, 1, 0, 1)
        else:
            set_dac_voltage(0)
            _set_switches(0, 0, 0, 0)
        last_phase = name


def phase_idle():
    _set_phase("idle")


def reset_stimulation_scheduler():
    global stim_step, stim_deadline_ms, cycle_start_ms
    stim_step = 0
    stim_deadline_ms = 0
    cycle_start_ms = 0


def tick_stimulation():
    global stim_step, stim_deadline_ms, cycle_start_ms, running, frequency_hz

    now = time.ticks_ms()
    with state_lock:
        active = running
        hz = frequency_hz

    if not active:
        if stim_step != 0 or last_phase != "idle":
            phase_idle()
            reset_stimulation_scheduler()
        return

    period_ms = max(int(1000 / hz), PULSE_MS * 2 + 1)

    if stim_step == 0:
        cycle_start_ms = now
        _set_phase("anodic")
        stim_step = 1
        stim_deadline_ms = time.ticks_add(now, PULSE_MS)
    elif stim_step == 1 and time.ticks_diff(now, stim_deadline_ms) >= 0:
        _set_phase("cathodic")
        stim_step = 2
        stim_deadline_ms = time.ticks_add(now, PULSE_MS)
    elif stim_step == 2 and time.ticks_diff(now, stim_deadline_ms) >= 0:
        _set_phase("active_ground")
        elapsed = time.ticks_diff(now, cycle_start_ms)
        wait_ms = period_ms - elapsed
        if wait_ms > 0:
            stim_step = 3
            stim_deadline_ms = time.ticks_add(now, wait_ms)
        else:
            stim_step = 0
    elif stim_step == 3 and time.ticks_diff(now, stim_deadline_ms) >= 0:
        stim_step = 0


def read_telemetry():
    global ina226_present
    current_ua = 0.0
    voltage_mv = 0.0
    if ina226 is not None:
        try:
            current_ua = ina226.read_current_ua()
            voltage_mv = ina226.read_bus_voltage_v() * 1000.0
        except OSError:
            pass

    with state_lock:
        return {
            "type": "telemetry",
            "current_ua": round(current_ua, 3),
            "voltage_mv": round(voltage_mv, 3),
            "phase": last_phase,
            "running": running,
            "frequency_hz": round(frequency_hz, 3),
            "target_current_ua": round(target_current_ua, 3),
            "ina226_present": ina226_present,
            "mcp4725_present": mcp4725_present,
            "i2c_devices": [hex(a) for a in i2c_devices],
            "timestamp_ms": time.ticks_ms(),
        }


def init_hardware():
    global i2c, switches, ina226, dac_value, hardware_ok, boot_error
    global ina226_present, mcp4725_present, i2c_devices, i2c_freq_hz

    ina226_present = False
    mcp4725_present = False
    i2c_devices = []
    i2c_freq_hz = 0

    try:
        switches = [Pin(pin, Pin.OUT) for pin in H_BRIDGE_PINS]
    except OSError as exc:
        boot_error = f"GPIO init failed: {exc}"
        hardware_ok = False
        return

    bus = None
    devices = []
    for freq in I2C_FREQ_CANDIDATES:
        try:
            bus = I2C(0, scl=Pin(I2C_SCL), sda=Pin(I2C_SDA), freq=freq)
            devices = scan_i2c_bus(bus)
            i2c_freq_hz = freq
            if devices:
                break
        except OSError:
            bus = None
            devices = []

    if bus is None:
        boot_error = "I2C bus init failed on GP4/GP5"
        hardware_ok = False
        return

    i2c = bus
    i2c_devices = devices

    if not devices:
        boot_error = (
            "I2C scan found no devices on GP4(SDA)/GP5(SCL). "
            "Check wiring, pull-ups, and shared ground."
        )

    mcp4725_present = probe_mcp4725(i2c, devices)
    ina226 = probe_ina226(i2c, devices)
    ina226_present = ina226 is not None

    if not mcp4725_present and not ina226_present and devices:
        boot_error = (
            f"I2C devices at {[hex(a) for a in devices]} but not MCP4725/INA226. "
            "Check ADDR jumpers (DAC 0x62/0x63, INA226 0x40)."
        )
    elif not mcp4725_present and devices:
        boot_error = f"MCP4725 not found; scan={[hex(a) for a in devices]}"
    elif not ina226_present and devices:
        boot_error = f"INA226 not found; scan={[hex(a) for a in devices]}"
    elif not devices:
        pass  # boot_error already set
    else:
        boot_error = None

    dac_value = compute_dac_value(target_current_ua)
    hardware_ok = True


def handle_command(line):
    global running, frequency_hz, target_current_ua, dac_value

    try:
        message = json.loads(line)
    except (ValueError, TypeError):
        send_json({"type": "error", "message": "Invalid JSON"})
        return

    cmd = message.get("cmd")
    if cmd == "start":
        if not hardware_ok:
            send_json({"type": "error", "message": boot_error or "Hardware not initialized"})
            return
        with state_lock:
            running = True
        reset_stimulation_scheduler()
        send_json({"type": "ack", "cmd": "start", "running": True})
    elif cmd == "stop":
        with state_lock:
            running = False
        reset_stimulation_scheduler()
        phase_idle()
        send_json({"type": "ack", "cmd": "stop", "running": False})
    elif cmd == "set_frequency":
        hz = float(message.get("hz", 1.0))
        hz = max(0.1, min(hz, 20.0))
        with state_lock:
            frequency_hz = hz
        send_json({"type": "ack", "cmd": "set_frequency", "frequency_hz": hz})
    elif cmd == "set_current":
        current_ua = float(message.get("ua", DEFAULT_TARGET_CURRENT_UA))
        current_ua = max(1.0, min(current_ua, MAX_TARGET_CURRENT_UA))
        with state_lock:
            target_current_ua = current_ua
            dac_value = compute_dac_value(current_ua)
        send_json({"type": "ack", "cmd": "set_current", "target_current_ua": round(current_ua, 3)})
    elif cmd == "get_status":
        send_json(read_telemetry())
    elif cmd == "i2c_scan":
        send_json(i2c_debug_payload())
    else:
        send_json({"type": "error", "message": f"Unknown command: {cmd}"})


_cmd_buffer = ""


def drain_serial_commands(poll):
    global _cmd_buffer
    while poll.poll(0):
        chunk = sys.stdin.read(64)
        if not chunk:
            break
        _cmd_buffer += chunk
        while "\n" in _cmd_buffer:
            line, _cmd_buffer = _cmd_buffer.split("\n", 1)
            line = line.strip()
            if line:
                handle_command(line)


init_hardware()
if hardware_ok:
    phase_idle()

_boot_dbg = i2c_debug_payload()
_boot_dbg.pop("type", None)
send_json(
    {
        "type": "boot",
        "message": "Biowell stimulator ready" if hardware_ok else "Biowell stimulator booted with errors",
        "running": False,
        "frequency_hz": frequency_hz,
        "target_current_ua": target_current_ua,
        "ina226_present": ina226_present,
        "mcp4725_present": mcp4725_present,
        "hardware_ok": hardware_ok,
        "boot_error": boot_error,
        **_boot_dbg,
    }
)

stdin_poll = uselect.poll()
stdin_poll.register(sys.stdin, uselect.POLLIN)

last_telemetry_ms = 0
while True:
    # Service host commands before stimulation/telemetry.
    while stdin_poll.poll(0):
        drain_serial_commands(stdin_poll)

    tick_stimulation()

    now = time.ticks_ms()
    if time.ticks_diff(now, last_telemetry_ms) >= 100:
        send_json(read_telemetry())
        last_telemetry_ms = now

    time.sleep_ms(2)

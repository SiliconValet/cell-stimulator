"""
Run on the Pico (Thonny → Run) to debug I2C without main.py.
Expects MCP4725 + INA226 on GP4 (SDA) and GP5 (SCL).

Idle lines should read HIGH (1). If either reads 0, the bus is stuck low.
"""

from machine import Pin, I2C

I2C_SDA = 4
I2C_SCL = 5

MCP4725_ADDR_CANDIDATES = (0x60, 0x61, 0x62, 0x63)
INA226_ADDR_CANDIDATES = (0x40, 0x41, 0x44, 0x45)


def check_idle_lines():
    print("\n--- idle line levels (expect SDA=1, SCL=1) ---")
    for pull_name, pull in (("none", None), ("pull-up", Pin.PULL_UP)):
        sda = Pin(I2C_SDA, Pin.IN, pull)
        scl = Pin(I2C_SCL, Pin.IN, pull)
        print(
            "  {}: SDA(GP{})={} SCL(GP{})={}".format(
                pull_name, I2C_SDA, sda.value(), I2C_SCL, scl.value()
            )
        )
        if sda.value() == 0:
            print("    SDA stuck LOW -> wiring short, bad breakout, or wrong pin")
        if scl.value() == 0:
            print("    SCL stuck LOW -> wiring short, bad breakout, or wrong pin")


def scan_bus(freq, use_pullups):
    label = "pull-ups ON" if use_pullups else "pull-ups OFF"
    print("\n--- {} @ {} Hz ---".format(label, freq))
    pull = Pin.PULL_UP if use_pullups else None
    try:
        bus = I2C(
            0,
            scl=Pin(I2C_SCL, pull=pull),
            sda=Pin(I2C_SDA, pull=pull),
            freq=freq,
        )
    except OSError as exc:
        print("  init failed:", exc)
        return []

    try:
        devices = sorted(bus.scan())
    except OSError as exc:
        print("  scan failed:", exc)
        return []

    if not devices:
        print("  no devices found")
        return devices

    for addr in devices:
        print("  0x{:02X}".format(addr))

    for name, candidates in (
        ("MCP4725", MCP4725_ADDR_CANDIDATES),
        ("INA226", INA226_ADDR_CANDIDATES),
    ):
        hits = [a for a in candidates if a in devices]
        if hits:
            print("  {} OK at {}".format(name, [hex(a) for a in hits]))
        else:
            print("  {} not at expected {}".format(name, [hex(a) for a in candidates]))
    return devices


print("Biowell I2C diagnostic")
print("Configured: GP{} = SDA, GP{} = SCL (I2C0)".format(I2C_SDA, I2C_SCL))
print("Pico physical pins: GP4 = pin 6, GP5 = pin 7 on the board header")

check_idle_lines()

found_any = False
for use_pullups in (True, False):
    for freq in (100_000, 400_000):
        devices = scan_bus(freq, use_pullups)
        if devices:
            found_any = True

if not found_any:
    print("\n=== No devices on GP4/GP5 — hardware checklist ===")
    print("1. Common GND: Pico GND to each breakout GND")
    print("2. Power: MCP4725 VIN and INA226 V+ to Pico 3V3(OUT) — not 5V unless level-shifted")
    print("3. SDA -> GP4, SCL -> GP5 (not swapped)")
    print("4. Use breakout SDA/SCL pins, not STEMMA QT alone unless QT routes to those wires")
    print("5. If idle SDA or SCL = 0 above, fix stuck bus before scanning again")
    print("6. Try one board at a time on the bus")
    print("7. Optional: 4.7k from SDA to 3V3 and SCL to 3V3 if cables are long")

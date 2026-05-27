Biowell Micro-Stimulator: Build Guide

This document contains the complete Bill of Materials (BOM), pin-to-pin breadboard wiring instructions, MicroPython code, and the SPICE Netlist to build the Improved Howland Current Pump and Active Grounding H-Bridge.

1. Bill of Materials (BOM)

Digital & Control (Hobbyist Suppliers like Adafruit/SparkFun)

Microcontroller: Raspberry Pi Pico (with pre-soldered headers).

DAC (Target Setter): Adafruit MCP4725 Breakout Board (12-bit I2C).

Telemetry (Safety Monitor): Adafruit INA226 Breakout Board.

Precision Analog (Distributors like DigiKey/Mouser)

Op-Amp (The Pump): LT1013CP (Texas Instruments, 8-pin DIP package).

Analog Switches (H-Bridge): ADG442BNZ (Analog Devices, 16-pin DIP package).

Isolated Power Supply: NMA0512SC (Murata) OR TMA 512D (Traco Power) - 5V to +/-12V SIP module.

Precision Resistors: * 4x 10kΩ Resistors (0.1% tolerance)

1x 50kΩ Resistor (0.1% tolerance) - Used as $R_{sense}$

2. Breadboard Wiring Instructions

Note: Always double-check your specific IC datasheets for exact pin numbers, as they can occasionally vary by manufacturer.

Step 1: Power Distribution

Connect the Pi Pico VBUS (5V) and GND to the input pins of your Isolated DC-DC Converter (NMA0512SC).

The DC-DC Converter will output three isolated pins: +12V, Isolated GND (0V), and -12V.

Route the Isolated GND to the main ground rail of your breadboard.

Connect +12V to the V+ / VCC pin of the LT1013 Op-Amp (Pin 8) and the ADG442 Switch IC (Pin 13).

Connect -12V to the V- / VEE pin of the LT1013 Op-Amp (Pin 4) and the ADG442 Switch IC (Pin 4).

Connect Isolated GND to the GND pin of the ADG442 (Pin 5). (Note: Pin 12 is NC. The ADG442 logic inputs trigger at 2.4V, so your Pi Pico's 3.3V GPIO pins can control it directly).

Step 2: The DAC (Target Setter)

Connect the MCP4725 Breakout VIN to Pico 3.3V and GND to Pico GND.

Connect the I2C lines: MCP4725 SDA to Pico GP4 and SCL to Pico GP5.

The MCP4725 VOUT pin is your target voltage signal.

Step 3: The Improved Howland Current Pump

We will use "Op-Amp A" (Pins 1, 2, and 3) on the dual LT1013 chip.

R1 (10k): Connect one end to Isolated GND and the other end to the Op-Amp Inverting Input (-) (Pin 2).

R2 (10k): Connect one end to the Op-Amp Inverting Input (-) (Pin 2) and the other end to the Op-Amp Output (Pin 1).

R3 (10k): Connect one end to the DAC VOUT and the other end to the Op-Amp Non-Inverting Input (+) (Pin 3).

$R_{sense}$ (50k): Connect one end to the Op-Amp Output (Pin 1) and the other end to a new, empty row on your breadboard. Let's call this Node A.

R4 (10k): Connect one end to Node A and the other end back to the Op-Amp Non-Inverting Input (+) (Pin 3).

Node A is your Constant Current Output Node.

Step 4: The H-Bridge (Active Grounding)

The ADG442 has 4 switches (S1, S2, S3, S4). Each switch has a Source (S), Drain (D), and digital Input (IN) pin.

Logic Connections: Connect ADG442 IN1, IN2, IN3, and IN4 (Pins 1, 16, 9, 8) to four separate GPIO pins on your Pi Pico (e.g., GP10, GP11, GP12, GP13).

Pump to Switches: Connect Node A (from Step 3) to the input sides of Switch 1 and Switch 3 (Pins 2 and 10 on the ADG442).

Ground to Switches: Connect Isolated GND to the input sides of Switch 2 and Switch 4 (Pins 15 and 7).

Biowell Positive Lead: Tie the outputs of Switch 1 and Switch 2 together (Pins 3 and 14). Connect this junction to the positive platinum electrode of your biowell.

Biowell Negative Lead: Tie the outputs of Switch 3 and Switch 4 together (Pins 11 and 6). Connect this junction to the negative platinum electrode of your biowell.

Step 5: Telemetry (Optional but Required by Protocol)

Connect the INA226 VIN+ to the Biowell Positive Lead and VIN- to the Biowell Negative Lead.

Connect its I2C lines (SDA, SCL) to the same Pi Pico I2C pins used for the DAC.

#include <Arduino.h>
#include <Mouse.h>
#include <Keyboard.h>

// Command flags
#define FLAG_MOVE 0           // Mouse movement
#define FLAG_CLICK_LEFT 1     // Left mouse button click
#define FLAG_CLICK_RIGHT 2    // Right mouse button click
#define FLAG_SCROLL 3         // Mouse wheel scroll
#define FLAG_KEYPRESS 4       // Key press
#define FLAG_KEYRELEASE 5     // Key release
#define FLAG_MOUSEPRESS 6     // Mouse button press
#define FLAG_MOUSERELEASE 7   // Mouse button release

// Preamble that makes the protocol more reliable
#define PREAMBLE 0xDC

// Data packet size (without the preamble)
#define PACKET_SIZE 9      // 1 (flag) + 2 (x) + 2 (y) + 2 (key) + 2 (modifier) = 9 bytes
#define FULL_PACKET_SIZE 10 // 1 (preamble) + 9 (data) = 10 bytes

// Buffer for incoming data
byte inputBuffer[FULL_PACKET_SIZE];
int bufferIndex = 0;
bool packetStarted = false;

void processCommand(byte flag, int16_t x, int16_t y, uint16_t key, uint16_t modifier);
void safeMouseMove(int16_t x, int16_t y);

void setup() {
    Serial.begin(115200);
    Mouse.begin();
    Keyboard.begin();
}

void loop() {
    // Read data from the serial port
    while (Serial.available() > 0) {
        byte incomingByte = Serial.read();

        // A packet starts only while no other packet is being read.
        // Otherwise a 0xDC byte inside an int16 payload breaks the framing.
        if (!packetStarted) {
            if (incomingByte == PREAMBLE) {
                bufferIndex = 0;
                packetStarted = true;
                inputBuffer[bufferIndex++] = incomingByte;
            }
            continue;
        }

        inputBuffer[bufferIndex++] = incomingByte;

        // Process the packet once the buffer is full
        if (bufferIndex == FULL_PACKET_SIZE) {
            // Extract the data from the buffer
            byte flag = inputBuffer[1];  // the first byte after the preamble is the command flag

            // Read X (16 bits)
            int16_t x = inputBuffer[2] | (inputBuffer[3] << 8);

            // Read Y (16 bits)
            int16_t y = inputBuffer[4] | (inputBuffer[5] << 8);

            // Read key (16 bits)
            uint16_t key = inputBuffer[6] | (inputBuffer[7] << 8);

            // Read modifier (16 bits)
            uint16_t modifier = inputBuffer[8] | (inputBuffer[9] << 8);

            // Process the command directly
            processCommand(flag, x, y, key, modifier);

            // Reset the flags and the buffer
            packetStarted = false;
            bufferIndex = 0;
        }
    }
}

void safeMouseMove(int16_t x, int16_t y) {
    while (x != 0 || y != 0) {
        int8_t stepX = constrain(x, -64, 64);
        int8_t stepY = constrain(y, -64, 64);
        Mouse.move(stepX, stepY);
        x -= stepX;
        y -= stepY;
        delay(1);
    }
}

// Command handler: performs the action without additional logic
void processCommand(byte flag, int16_t x, int16_t y, uint16_t key, uint16_t modifier) {
    switch(flag) {
        case FLAG_MOVE:
            // Mouse movement
            safeMouseMove(x, y);
            break;
            
        case FLAG_CLICK_LEFT:
            // Left mouse button click
            Mouse.click(MOUSE_LEFT);
            break;
            
        case FLAG_CLICK_RIGHT:
            // Right mouse button click
            Mouse.click(MOUSE_RIGHT);
            break;
            
        case FLAG_SCROLL:
            // Mouse wheel scroll (y is used as the scroll value)
            Mouse.move(0, 0, y);
            break;
            
        case FLAG_KEYPRESS:
            // Handle a key press, whatever its type
            Keyboard.press(key);
            break;
            
        case FLAG_KEYRELEASE:
            // Handle a key release, whatever its type
            Keyboard.release(key);
            break;
            
        case FLAG_MOUSEPRESS:
            // Mouse button press
            if (key == MOUSE_LEFT) {
                Mouse.press(MOUSE_LEFT);
            } else if (key == MOUSE_RIGHT) {
                Mouse.press(MOUSE_RIGHT);
            } else if (key == MOUSE_MIDDLE) {
                Mouse.press(MOUSE_MIDDLE);
            }
            break;
            
        case FLAG_MOUSERELEASE:
            // Mouse button release
            if (key == MOUSE_LEFT) {
                Mouse.release(MOUSE_LEFT);
            } else if (key == MOUSE_RIGHT) {
                Mouse.release(MOUSE_RIGHT);
            } else if (key == MOUSE_MIDDLE) {
                Mouse.release(MOUSE_MIDDLE);
            }
            break;
    }
}

#include "ScrephHID.h"

#include <avr/interrupt.h>
#include <avr/wdt.h>
#include <string.h>

#ifndef SCREPH_RECOVERY_BOOT_MS
#define SCREPH_RECOVERY_BOOT_MS 0
#endif

namespace {

const uint8_t REQUEST_MAGIC = 0xA7;
const uint8_t RESPONSE_MAGIC = 0x7A;
const uint8_t PROTOCOL_VERSION = 1;

const uint8_t COMMAND_MOVE = 0;
const uint8_t COMMAND_CLICK_LEFT = 1;
const uint8_t COMMAND_CLICK_RIGHT = 2;
const uint8_t COMMAND_SCROLL = 3;
const uint8_t COMMAND_KEY_PRESS = 4;
const uint8_t COMMAND_KEY_RELEASE = 5;
const uint8_t COMMAND_MOUSE_PRESS = 6;
const uint8_t COMMAND_MOUSE_RELEASE = 7;
const uint8_t COMMAND_HELLO = 0xF0;
const uint8_t COMMAND_HEARTBEAT = 0xF1;
const uint8_t COMMAND_RELEASE_ALL = 0xF2;
const uint8_t COMMAND_ENTER_BOOTLOADER = 0xF3;

const uint8_t STATUS_OK = 0;
const uint8_t STATUS_BAD_FRAME = 1;
const uint8_t STATUS_UNSUPPORTED_COMMAND = 2;
const uint8_t STATUS_INPUT_REJECTED = 3;

const uint16_t CAPABILITIES = 0x001F; // keyboard, mouse, ACK, watchdog, boot command
const unsigned long INPUT_WATCHDOG_MS = 2000;
const int16_t MAX_MOUSE_REPORT_STEP = 5;

unsigned long lastHostContact = 0;
#if SCREPH_RECOVERY_BOOT_MS > 0
bool hostContactSeen = false;
#endif

uint8_t crc8(const uint8_t *data, uint8_t length) {
    uint8_t crc = 0;
    for (uint8_t index = 0; index < length; ++index) {
        crc ^= data[index];
        for (uint8_t bit = 0; bit < 8; ++bit) {
            crc = crc & 0x80 ? static_cast<uint8_t>((crc << 1) ^ 0x07)
                             : static_cast<uint8_t>(crc << 1);
        }
    }
    return crc;
}

int16_t readInt16(const uint8_t *data) {
    return static_cast<int16_t>(
        static_cast<uint16_t>(data[0]) |
        (static_cast<uint16_t>(data[1]) << 8));
}

uint16_t readUInt16(const uint8_t *data) {
    return static_cast<uint16_t>(data[0]) |
        (static_cast<uint16_t>(data[1]) << 8);
}

void sendResponse(uint8_t sequence, uint8_t command, uint8_t status) {
    uint8_t response[SCREPH_CONTROL_REPORT_SIZE];
    memset(response, 0, sizeof(response));
    response[0] = RESPONSE_MAGIC;
    response[1] = PROTOCOL_VERSION;
    response[2] = sequence;
    response[3] = status;
    response[4] = command;
    response[5] = static_cast<uint8_t>(CAPABILITIES & 0xFF);
    response[6] = static_cast<uint8_t>(CAPABILITIES >> 8);
    response[SCREPH_CONTROL_REPORT_SIZE - 1] =
        crc8(response, SCREPH_CONTROL_REPORT_SIZE - 1);
    ScrephHID.sendControlReport(response);
}

void safeMouseMove(int16_t x, int16_t y) {
    while (x != 0 || y != 0) {
        // Small reports stay below the common Windows acceleration threshold
        // (6) and make relative motion deterministic with EPP left enabled.
        const int8_t stepX = static_cast<int8_t>(
            constrain(x, -MAX_MOUSE_REPORT_STEP, MAX_MOUSE_REPORT_STEP));
        const int8_t stepY = static_cast<int8_t>(
            constrain(y, -MAX_MOUSE_REPORT_STEP, MAX_MOUSE_REPORT_STEP));
        ScrephHID.moveMouse(stepX, stepY);
        x -= stepX;
        y -= stepY;
        // Pace additional reports, without delaying the command ACK after
        // its final report. Delivery is still verified by the host cursor.
        if (x != 0 || y != 0) delay(1);
    }
}

void safeMouseScroll(int16_t amount) {
    while (amount != 0) {
        const int8_t step = static_cast<int8_t>(constrain(amount, -127, 127));
        ScrephHID.moveMouse(0, 0, step);
        amount -= step;
        delay(1);
    }
}

uint8_t executeCommand(
    uint8_t command, int16_t x, int16_t y, uint16_t key, uint16_t modifier) {
    (void)modifier;
    switch (command) {
        case COMMAND_MOVE:
            safeMouseMove(x, y);
            return STATUS_OK;
        case COMMAND_CLICK_LEFT:
            ScrephHID.pressMouse(1);
            ScrephHID.releaseMouse(1);
            return STATUS_OK;
        case COMMAND_CLICK_RIGHT:
            ScrephHID.pressMouse(2);
            ScrephHID.releaseMouse(2);
            return STATUS_OK;
        case COMMAND_SCROLL:
            safeMouseScroll(y);
            return STATUS_OK;
        case COMMAND_KEY_PRESS:
            return ScrephHID.pressKey(key) ? STATUS_OK : STATUS_INPUT_REJECTED;
        case COMMAND_KEY_RELEASE:
            return ScrephHID.releaseKey(key) ? STATUS_OK : STATUS_INPUT_REJECTED;
        case COMMAND_MOUSE_PRESS:
            if ((key & ~0x07U) != 0 || key == 0) return STATUS_INPUT_REJECTED;
            ScrephHID.pressMouse(static_cast<uint8_t>(key));
            return STATUS_OK;
        case COMMAND_MOUSE_RELEASE:
            if ((key & ~0x07U) != 0 || key == 0) return STATUS_INPUT_REJECTED;
            ScrephHID.releaseMouse(static_cast<uint8_t>(key));
            return STATUS_OK;
        case COMMAND_HELLO:
        case COMMAND_HEARTBEAT:
            return STATUS_OK;
        case COMMAND_RELEASE_ALL:
            ScrephHID.releaseAllInput();
            return STATUS_OK;
        case COMMAND_ENTER_BOOTLOADER:
            ScrephHID.releaseAllInput();
            return STATUS_OK;
        default:
            return STATUS_UNSUPPORTED_COMMAND;
    }
}

void enterBootloader() {
    delay(40);
    USBDevice.detach();
    delay(10);
    cli();
    *reinterpret_cast<volatile uint16_t *>(MAGIC_KEY_POS) = MAGIC_KEY;
    wdt_enable(WDTO_120MS);
    while (true) {}
}

void processControlReport(uint8_t *report) {
    const uint8_t sequence = report[2];
    const uint8_t command = report[3];
    if (report[0] != REQUEST_MAGIC || report[1] != PROTOCOL_VERSION ||
        report[SCREPH_CONTROL_REPORT_SIZE - 1] !=
            crc8(report, SCREPH_CONTROL_REPORT_SIZE - 1)) {
        sendResponse(sequence, command, STATUS_BAD_FRAME);
        return;
    }

    lastHostContact = millis();
#if SCREPH_RECOVERY_BOOT_MS > 0
    hostContactSeen = true;
#endif
    const int16_t x = readInt16(report + 4);
    const int16_t y = readInt16(report + 6);
    const uint16_t key = readUInt16(report + 8);
    const uint16_t modifier = readUInt16(report + 10);
    const uint8_t status = executeCommand(command, x, y, key, modifier);
    sendResponse(sequence, command, status);
    if (command == COMMAND_ENTER_BOOTLOADER && status == STATUS_OK) {
        enterBootloader();
    }
}

} // namespace

void setup() {
    wdt_disable();
    ScrephHID.begin();
    lastHostContact = millis();
}

void loop() {
    uint8_t report[SCREPH_CONTROL_REPORT_SIZE];
    while (ScrephHID.readControlReport(report)) {
        processControlReport(report);
    }
    if (ScrephHID.hasActiveInput() &&
        static_cast<unsigned long>(millis() - lastHostContact) > INPUT_WATCHDOG_MS) {
        ScrephHID.releaseAllInput();
    }
#if SCREPH_RECOVERY_BOOT_MS > 0
    if (!hostContactSeen && millis() > SCREPH_RECOVERY_BOOT_MS) {
        enterBootloader();
    }
#endif
}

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
const uint8_t STATUS_USB_WRITE_FAILED = 4;

const uint16_t CAP_MOVE_LIMIT = 0x0020;
const uint16_t CAP_EXECUTION_US = 0x0040;
const uint16_t CAPABILITIES = 0x001F | CAP_MOVE_LIMIT | CAP_EXECUTION_US;
const unsigned long INPUT_WATCHDOG_MS = 2000;
const int16_t MAX_MOUSE_REPORT_STEP = 9;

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

void sendResponse(uint8_t sequence, uint8_t command, uint8_t status, uint32_t executionUs) {
    uint8_t response[SCREPH_CONTROL_REPORT_SIZE];
    memset(response, 0, sizeof(response));
    response[0] = RESPONSE_MAGIC;
    response[1] = PROTOCOL_VERSION;
    response[2] = sequence;
    response[3] = status;
    response[4] = command;
    response[5] = static_cast<uint8_t>(CAPABILITIES & 0xFF);
    response[6] = static_cast<uint8_t>(CAPABILITIES >> 8);
    response[7] = MAX_MOUSE_REPORT_STEP;
    for (uint8_t i = 0; i < 4; ++i) {
        response[8 + i] = static_cast<uint8_t>(executionUs >> (8 * i));
    }
    response[SCREPH_CONTROL_REPORT_SIZE - 1] =
        crc8(response, SCREPH_CONTROL_REPORT_SIZE - 1);
    ScrephHID.sendControlReport(response);
}

bool safeMouseMove(int16_t x, int16_t y) {
    while (x != 0 || y != 0) {
        // The host negotiates this per-axis bound and verifies cursor feedback.
        const int8_t stepX = static_cast<int8_t>(
            constrain(x, -MAX_MOUSE_REPORT_STEP, MAX_MOUSE_REPORT_STEP));
        const int8_t stepY = static_cast<int8_t>(
            constrain(y, -MAX_MOUSE_REPORT_STEP, MAX_MOUSE_REPORT_STEP));
        if (!ScrephHID.moveMouse(stepX, stepY)) return false;
        x -= stepX;
        y -= stepY;
        // Pace additional reports, without delaying the command ACK after
        // its final report. Delivery is still verified by the host cursor.
        if (x != 0 || y != 0) delay(1);
    }
    return true;
}

bool safeMouseScroll(int16_t amount) {
    while (amount != 0) {
        const int8_t step = static_cast<int8_t>(constrain(amount, -127, 127));
        if (!ScrephHID.moveMouse(0, 0, step)) return false;
        amount -= step;
        delay(1);
    }
    return true;
}

uint8_t executeCommand(
    uint8_t command, int16_t x, int16_t y, uint16_t key, uint16_t modifier) {
    (void)modifier;
    // A later report must never carry an unconfirmed press into a new action.
    // Explicit cleanup, watchdog and connection management remain available.
    if (ScrephHID.needsRelease() && command <= COMMAND_MOUSE_RELEASE) {
        if (command == COMMAND_KEY_RELEASE || command == COMMAND_MOUSE_RELEASE) {
            return ScrephHID.releaseAllInput() ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        }
        return STATUS_USB_WRITE_FAILED;
    }
    switch (command) {
        case COMMAND_MOVE:
            return safeMouseMove(x, y) ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        case COMMAND_CLICK_LEFT:
        case COMMAND_CLICK_RIGHT: {
            const uint8_t button = command == COMMAND_CLICK_LEFT ? 1 : 2;
            const bool pressed = ScrephHID.pressMouse(button);
            const bool released = ScrephHID.releaseMouse(button);
            return pressed && released ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        }
        case COMMAND_SCROLL:
            return safeMouseScroll(y) ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        case COMMAND_KEY_PRESS:
        case COMMAND_KEY_RELEASE: {
            const bool ok = command == COMMAND_KEY_PRESS ? ScrephHID.pressKey(key) : ScrephHID.releaseKey(key);
            if (ok) return STATUS_OK;
            return ScrephHID.needsRelease() ? STATUS_USB_WRITE_FAILED : STATUS_INPUT_REJECTED;
        }
        case COMMAND_MOUSE_PRESS:
            if ((key & ~0x07U) != 0 || key == 0) return STATUS_INPUT_REJECTED;
            return ScrephHID.pressMouse(static_cast<uint8_t>(key)) ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        case COMMAND_MOUSE_RELEASE:
            if ((key & ~0x07U) != 0 || key == 0) return STATUS_INPUT_REJECTED;
            return ScrephHID.releaseMouse(static_cast<uint8_t>(key)) ? STATUS_OK : STATUS_USB_WRITE_FAILED;
        case COMMAND_HELLO:
        case COMMAND_HEARTBEAT:
            return STATUS_OK;
        case COMMAND_RELEASE_ALL:
        case COMMAND_ENTER_BOOTLOADER:
            return ScrephHID.releaseAllInput() ? STATUS_OK : STATUS_USB_WRITE_FAILED;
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
        sendResponse(sequence, command, STATUS_BAD_FRAME, 0);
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
    const uint32_t started = micros();
    const uint8_t status = executeCommand(command, x, y, key, modifier);
    sendResponse(sequence, command, status, micros() - started);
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
        lastHostContact = millis();
    }
#if SCREPH_RECOVERY_BOOT_MS > 0
    if (!hostContactSeen && millis() > SCREPH_RECOVERY_BOOT_MS) {
        enterBootloader();
    }
#endif
}

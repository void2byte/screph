#include "ScrephHID.h"

#include <avr/pgmspace.h>
#include <util/atomic.h>
#include <string.h>

namespace {

const uint8_t HID_DESCRIPTOR_TYPE = 0x21;
const uint8_t HID_REPORT_DESCRIPTOR_TYPE = 0x22;
const uint8_t HID_GET_REPORT = 0x01;
const uint8_t HID_GET_IDLE = 0x02;
const uint8_t HID_SET_REPORT = 0x09;
const uint8_t HID_SET_IDLE = 0x0A;
const uint8_t KEYBOARD_REPORT_ID = 1;
const uint8_t MOUSE_REPORT_ID = 2;
const uint8_t CONTROL_REPORT_ID = 3;

struct HidDescriptor {
    uint8_t length;
    uint8_t descriptorType;
    uint16_t hidVersion;
    uint8_t countryCode;
    uint8_t descriptorCount;
    uint8_t reportDescriptorType;
    uint16_t reportDescriptorLength;
} __attribute__((packed));

struct SingleEndpointHidInterface {
    InterfaceDescriptor interface;
    HidDescriptor hid;
    EndpointDescriptor endpoint;
} __attribute__((packed));

struct ControlHidInterface {
    InterfaceDescriptor interface;
    HidDescriptor hid;
    EndpointDescriptor outEndpoint;
    EndpointDescriptor inEndpoint;
} __attribute__((packed));

const uint8_t inputDescriptor[] PROGMEM = {
    0x05, 0x01,       // Usage Page (Generic Desktop)
    0x09, 0x06,       // Usage (Keyboard)
    0xA1, 0x01,       // Collection (Application)
    0x85, KEYBOARD_REPORT_ID,
    0x05, 0x07,       // Usage Page (Keyboard)
    0x19, 0xE0,       // Usage Minimum (Left Control)
    0x29, 0xE7,       // Usage Maximum (Right GUI)
    0x15, 0x00,
    0x25, 0x01,
    0x75, 0x01,
    0x95, 0x08,
    0x81, 0x02,       // Input (Data, Variable, Absolute)
    0x95, 0x01,
    0x75, 0x08,
    0x81, 0x03,       // Reserved byte
    0x95, 0x05,
    0x75, 0x01,
    0x05, 0x08,       // Usage Page (LEDs)
    0x19, 0x01,
    0x29, 0x05,
    0x91, 0x02,       // Output (LED state)
    0x95, 0x01,
    0x75, 0x03,
    0x91, 0x03,
    0x95, 0x06,
    0x75, 0x08,
    0x15, 0x00,
    0x25, 0x73,
    0x05, 0x07,
    0x19, 0x00,
    0x29, 0x73,
    0x81, 0x00,       // Six-key array
#if SCREPH_FEATURE_CONTROL
    // Feature reports use endpoint zero and remain inside the keyboard
    // top-level collection. This is the least visible control-channel option.
    0x06, 0x60, 0xFF, // Usage Page (Vendor 0xFF60)
    0x85, CONTROL_REPORT_ID,
    0x15, 0x00,
    0x26, 0xFF, 0x00,
    0x75, 0x08,
    0x95, SCREPH_CONTROL_REPORT_SIZE,
    0x09, 0x62,
    0xB1, 0x02,       // Feature (Data, Variable, Absolute)
#elif SCREPH_EMBEDDED_CONTROL
    // The command channel is a non-top-level report inside the keyboard
    // collection. Windows therefore exposes only keyboard and mouse
    // collections while hidapi can address report ID 3 on the same path.
    0x06, 0x60, 0xFF, // Usage Page (Vendor 0xFF60)
    0x85, CONTROL_REPORT_ID,
    0x15, 0x00,
    0x26, 0xFF, 0x00,
    0x75, 0x08,
    0x95, SCREPH_CONTROL_REPORT_SIZE,
    0x09, 0x62,
    0x91, 0x02,       // Output report
    0x95, SCREPH_CONTROL_REPORT_SIZE,
    0x09, 0x63,
    0x81, 0x02,       // Input report
#endif
    0xC0,
    0x05, 0x01,
    0x09, 0x02,
    0xA1, 0x01,
    0x85, MOUSE_REPORT_ID,
    0x09, 0x01,
    0xA1, 0x00,
    0x05, 0x09,
    0x19, 0x01,
    0x29, 0x03,
    0x15, 0x00,
    0x25, 0x01,
    0x95, 0x03,
    0x75, 0x01,
    0x81, 0x02,
    0x95, 0x01,
    0x75, 0x05,
    0x81, 0x03,
    0x05, 0x01,
    0x09, 0x30,
    0x09, 0x31,
    0x09, 0x38,
    0x15, 0x81,
    0x25, 0x7F,
    0x75, 0x08,
    0x95, 0x03,
    0x81, 0x06,
    0xC0,
    0xC0
};

#if !SCREPH_EMBEDDED_CONTROL && !SCREPH_FEATURE_CONTROL
const uint8_t controlDescriptor[] PROGMEM = {
    0x06, 0x60, 0xFF, // Usage Page (Vendor 0xFF60)
    0x09, 0x61,       // Usage 0x61
    0xA1, 0x01,
    0x15, 0x00,
    0x26, 0xFF, 0x00,
    0x75, 0x08,
    0x95, SCREPH_CONTROL_REPORT_SIZE,
    0x09, 0x62,
    0x91, 0x02,       // Output report
    0x95, SCREPH_CONTROL_REPORT_SIZE,
    0x09, 0x63,
    0x81, 0x02,       // Input report
    0xC0
};
#endif

// Encoded as USB usage with bit 7 requesting Left Shift. The layout mirrors
// Arduino KeyboardLayout_en_US while avoiding the standard combined HID module.
const uint8_t asciiMap[95] PROGMEM = {
    0x2C, 0x9E, 0xB4, 0xA0, 0xA1, 0xA2, 0xA4, 0x34,
    0xA6, 0xA7, 0xA5, 0xAE, 0x36, 0x2D, 0x37, 0x38,
    0x27, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24,
    0x25, 0x26, 0xB3, 0x33, 0xB6, 0x2E, 0xB7, 0xB8,
    0x9F, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A,
    0x8B, 0x8C, 0x8D, 0x8E, 0x8F, 0x90, 0x91, 0x92,
    0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9A,
    0x9B, 0x9C, 0x9D, 0x2F, 0x31, 0x30, 0xA3, 0xAD,
    0x35, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A,
    0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12,
    0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A,
    0x1B, 0x1C, 0x1D, 0xAF, 0xB1, 0xB0, 0xB5
};

} // namespace

ScrephHID_ ScrephHID;

ScrephHID_::ScrephHID_()
#if SCREPH_FEATURE_CONTROL
    : PluggableUSBModule(1, 1, epTypes), explicitModifiers(0), mouseButtons(0),
#elif SCREPH_EMBEDDED_CONTROL
    : PluggableUSBModule(2, 1, epTypes), explicitModifiers(0), mouseButtons(0),
#else
    : PluggableUSBModule(3, 2, epTypes), explicitModifiers(0), mouseButtons(0),
#endif
      keyboardIdle(0), mouseIdle(0), keyboardLeds(0)
#if SCREPH_FEATURE_CONTROL
      , featureRequestPending(false)
#endif
      {
#if SCREPH_FEATURE_CONTROL
    epTypes[0] = EP_TYPE_INTERRUPT_IN;
    memset(featureRequest, 0, sizeof(featureRequest));
    memset(featureResponse, 0, sizeof(featureResponse));
#elif SCREPH_EMBEDDED_CONTROL
    epTypes[0] = EP_TYPE_INTERRUPT_OUT;
    epTypes[1] = EP_TYPE_INTERRUPT_IN;
#else
    epTypes[0] = EP_TYPE_INTERRUPT_IN;
    epTypes[1] = EP_TYPE_INTERRUPT_OUT;
    epTypes[2] = EP_TYPE_INTERRUPT_IN;
#endif
    memset(&keyboardReport, 0, sizeof(keyboardReport));
    memset(keyModifiers, 0, sizeof(keyModifiers));
    PluggableUSB().plug(this);
}

void ScrephHID_::begin() {}

int ScrephHID_::getInterface(uint8_t *interfaceCount) {
    const uint8_t inputInterface = pluggedInterface;
#if !SCREPH_EMBEDDED_CONTROL && !SCREPH_FEATURE_CONTROL
    const uint8_t controlInterface = pluggedInterface + 1;
#endif

#if SCREPH_FEATURE_CONTROL
    const SingleEndpointHidInterface input = {
        D_INTERFACE(inputInterface, 1, USB_DEVICE_CLASS_HUMAN_INTERFACE, 0, 0),
        {9, HID_DESCRIPTOR_TYPE, 0x0111, 0, 1, HID_REPORT_DESCRIPTOR_TYPE,
         sizeof(inputDescriptor)},
        D_ENDPOINT(USB_ENDPOINT_IN(inputEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT,
                   16, 1)
    };
    *interfaceCount += 1;
    return USB_SendControl(0, &input, sizeof(input));
#elif SCREPH_EMBEDDED_CONTROL
    const ControlHidInterface input = {
        D_INTERFACE(inputInterface, 2, USB_DEVICE_CLASS_HUMAN_INTERFACE, 0, 0),
        {9, HID_DESCRIPTOR_TYPE, 0x0111, 0, 1, HID_REPORT_DESCRIPTOR_TYPE,
         sizeof(inputDescriptor)},
        D_ENDPOINT(USB_ENDPOINT_OUT(inputOutEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT,
                   64, 1),
        D_ENDPOINT(USB_ENDPOINT_IN(inputEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT,
                   64, 1)
    };
    *interfaceCount += 1;
    return USB_SendControl(0, &input, sizeof(input));
#else
    // Keep the core CDC interfaces at MI_00/MI_01. The official Leonardo INF
    // binds usbser specifically there, so placing a keyboard at MI_00 prevents
    // Windows from loading hidclass for it. Keyboard and mouse share one HID
    // endpoint with report IDs, leaving the final two endpoints for control.
    const SingleEndpointHidInterface input = {
        D_INTERFACE(inputInterface, 1, USB_DEVICE_CLASS_HUMAN_INTERFACE, 0, 0),
        {9, HID_DESCRIPTOR_TYPE, 0x0111, 0, 1, HID_REPORT_DESCRIPTOR_TYPE,
         sizeof(inputDescriptor)},
        D_ENDPOINT(USB_ENDPOINT_IN(inputEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT, 16, 1)
    };
    const ControlHidInterface control = {
        D_INTERFACE(controlInterface, 2, USB_DEVICE_CLASS_HUMAN_INTERFACE, 0, 0),
        {9, HID_DESCRIPTOR_TYPE, 0x0111, 0, 1, HID_REPORT_DESCRIPTOR_TYPE,
         sizeof(controlDescriptor)},
        D_ENDPOINT(USB_ENDPOINT_OUT(controlOutEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT,
                   SCREPH_CONTROL_REPORT_SIZE, 1),
        D_ENDPOINT(USB_ENDPOINT_IN(controlInEndpoint()), USB_ENDPOINT_TYPE_INTERRUPT,
                   SCREPH_CONTROL_REPORT_SIZE, 1)
    };

    *interfaceCount += 2;
    int sent = USB_SendControl(0, &input, sizeof(input));
    sent += USB_SendControl(0, &control, sizeof(control));
    return sent;
#endif
}

int ScrephHID_::getDescriptor(USBSetup &setupRequest) {
    if (setupRequest.bmRequestType != REQUEST_DEVICETOHOST_STANDARD_INTERFACE ||
        setupRequest.wValueH != HID_REPORT_DESCRIPTOR_TYPE) {
        return 0;
    }
    if (setupRequest.wIndex == pluggedInterface) {
        return USB_SendControl(TRANSFER_PGM, inputDescriptor, sizeof(inputDescriptor));
    }
#if !SCREPH_EMBEDDED_CONTROL && !SCREPH_FEATURE_CONTROL
    if (setupRequest.wIndex == pluggedInterface + 1) {
        return USB_SendControl(TRANSFER_PGM, controlDescriptor, sizeof(controlDescriptor));
    }
#endif
    return 0;
}

bool ScrephHID_::setup(USBSetup &setupRequest) {
    if (setupRequest.wIndex < pluggedInterface ||
#if SCREPH_EMBEDDED_CONTROL || SCREPH_FEATURE_CONTROL
        setupRequest.wIndex > pluggedInterface) {
#else
        setupRequest.wIndex > pluggedInterface + 1) {
#endif
        return false;
    }
    const uint8_t relativeInterface = static_cast<uint8_t>(setupRequest.wIndex - pluggedInterface);
    const uint8_t reportId = setupRequest.wValueL;
    uint8_t *idle = reportId == MOUSE_REPORT_ID ? &mouseIdle : &keyboardIdle;

    if (setupRequest.bmRequestType == REQUEST_DEVICETOHOST_CLASS_INTERFACE) {
#if SCREPH_FEATURE_CONTROL
        if (setupRequest.bRequest == HID_GET_REPORT &&
            reportId == CONTROL_REPORT_ID) {
            uint8_t packet[SCREPH_CONTROL_REPORT_SIZE + 1];
            packet[0] = CONTROL_REPORT_ID;
            memcpy(packet + 1, featureResponse, SCREPH_CONTROL_REPORT_SIZE);
            return USB_SendControl(0, packet, sizeof(packet)) == sizeof(packet);
        }
#endif
        if (setupRequest.bRequest == HID_GET_IDLE && relativeInterface == 0) {
            return USB_SendControl(0, idle, 1) == 1;
        }
        if (setupRequest.bRequest == HID_GET_REPORT) {
            return true;
        }
    }
    if (setupRequest.bmRequestType == REQUEST_HOSTTODEVICE_CLASS_INTERFACE) {
#if SCREPH_FEATURE_CONTROL
        if (setupRequest.bRequest == HID_SET_REPORT &&
            reportId == CONTROL_REPORT_ID && setupRequest.wLength >= 32) {
            uint8_t packet[SCREPH_CONTROL_REPORT_SIZE + 1];
            memset(packet, 0, sizeof(packet));
            const int received = USB_RecvControl(
                packet, min(static_cast<int>(setupRequest.wLength),
                            static_cast<int>(sizeof(packet))));
            if (received == SCREPH_CONTROL_REPORT_SIZE) {
                memcpy(featureRequest, packet, SCREPH_CONTROL_REPORT_SIZE);
                featureRequestPending = true;
                return true;
            }
            if (received == static_cast<int>(sizeof(packet)) &&
                packet[0] == CONTROL_REPORT_ID) {
                memcpy(featureRequest, packet + 1, SCREPH_CONTROL_REPORT_SIZE);
                featureRequestPending = true;
                return true;
            }
            return false;
        }
#endif
        if (setupRequest.bRequest == HID_SET_IDLE && relativeInterface == 0) {
            *idle = setupRequest.wValueH;
            return true;
        }
        if (setupRequest.bRequest == HID_SET_REPORT && relativeInterface == 0 &&
            setupRequest.wLength >= 1) {
            USB_RecvControl(&keyboardLeds, 1);
            return true;
        }
    }
    return false;
}

uint8_t ScrephHID_::getShortName(char *name) {
    name[0] = 'S';
    name[1] = 'C';
    name[2] = 'H';
    return 3;
}

bool ScrephHID_::readControlReport(uint8_t *report) {
#if SCREPH_FEATURE_CONTROL
    bool ready = false;
    // USB setup runs in an ISR. Copy one complete request and clear its flag
    // together so an interrupt cannot overwrite or lose part of the frame.
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        if (featureRequestPending) {
            memcpy(report, featureRequest, SCREPH_CONTROL_REPORT_SIZE);
            featureRequestPending = false;
            ready = true;
        }
    }
    return ready;
#elif SCREPH_EMBEDDED_CONTROL
    const int available = USB_Available(controlOutEndpoint());
    if (available <= 0) {
        return false;
    }
    uint8_t packet[SCREPH_CONTROL_REPORT_SIZE + 1];
    const int received = USB_Recv(
        controlOutEndpoint(), packet,
        min(available, static_cast<int>(sizeof(packet))));
    if (received == 2 && packet[0] == KEYBOARD_REPORT_ID) {
        keyboardLeds = packet[1];
        return false;
    }
    if (received != static_cast<int>(sizeof(packet)) ||
        packet[0] != CONTROL_REPORT_ID) {
        return false;
    }
    memcpy(report, packet + 1, SCREPH_CONTROL_REPORT_SIZE);
    return true;
#else
    if (USB_Available(controlOutEndpoint()) < SCREPH_CONTROL_REPORT_SIZE) {
        return false;
    }
    return USB_Recv(controlOutEndpoint(), report, SCREPH_CONTROL_REPORT_SIZE) ==
        SCREPH_CONTROL_REPORT_SIZE;
#endif
}

bool ScrephHID_::sendControlReport(const uint8_t *report) {
#if SCREPH_FEATURE_CONTROL
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        memcpy(featureResponse, report, SCREPH_CONTROL_REPORT_SIZE);
    }
    return true;
#elif SCREPH_EMBEDDED_CONTROL
    uint8_t packet[SCREPH_CONTROL_REPORT_SIZE + 1];
    packet[0] = CONTROL_REPORT_ID;
    memcpy(packet + 1, report, SCREPH_CONTROL_REPORT_SIZE);
    return USB_Send(controlInEndpoint() | TRANSFER_RELEASE, packet,
                    sizeof(packet)) == sizeof(packet);
#else
    return USB_Send(controlInEndpoint() | TRANSFER_RELEASE, report,
                    SCREPH_CONTROL_REPORT_SIZE) == SCREPH_CONTROL_REPORT_SIZE;
#endif
}

bool ScrephHID_::translateArduinoKey(
    uint16_t arduinoKey, uint8_t &usage, uint8_t &modifier) {
    modifier = 0;
    if (arduinoKey >= 136 && arduinoKey <= 255) {
        usage = static_cast<uint8_t>(arduinoKey - 136);
        return usage != 0 && usage <= 0x73;
    }
    if (arduinoKey >= 128 && arduinoKey <= 135) {
        usage = 0;
        modifier = static_cast<uint8_t>(1U << (arduinoKey - 128));
        return true;
    }
    if (arduinoKey < 32 || arduinoKey > 126) {
        return false;
    }
    uint8_t encoded = pgm_read_byte(asciiMap + arduinoKey - 32);
    usage = encoded & 0x7F;
    if (encoded & 0x80) {
        modifier = 0x02;
    }
    return usage != 0;
}

bool ScrephHID_::pressKey(uint16_t arduinoKey) {
    uint8_t usage = 0;
    uint8_t modifier = 0;
    if (!translateArduinoKey(arduinoKey, usage, modifier)) {
        return false;
    }
    if (usage != 0) {
        for (uint8_t index = 0; index < 6; ++index) {
            if (keyboardReport.keys[index] == usage) {
                keyModifiers[index] |= modifier;
                return sendKeyboardReport();
            }
        }
        for (uint8_t index = 0; index < 6; ++index) {
            if (keyboardReport.keys[index] == 0) {
                keyboardReport.keys[index] = usage;
                keyModifiers[index] = modifier;
                return sendKeyboardReport();
            }
        }
        return false;
    }
    explicitModifiers |= modifier;
    return sendKeyboardReport();
}

bool ScrephHID_::releaseKey(uint16_t arduinoKey) {
    uint8_t usage = 0;
    uint8_t modifier = 0;
    if (!translateArduinoKey(arduinoKey, usage, modifier)) {
        return false;
    }
    if (usage != 0) {
        for (uint8_t index = 0; index < 6; ++index) {
            if (keyboardReport.keys[index] == usage) {
                keyboardReport.keys[index] = 0;
                keyModifiers[index] = 0;
            }
        }
    } else {
        explicitModifiers &= static_cast<uint8_t>(~modifier);
    }
    return sendKeyboardReport();
}

bool ScrephHID_::releaseAllKeys() {
    explicitModifiers = 0;
    memset(keyModifiers, 0, sizeof(keyModifiers));
    memset(&keyboardReport, 0, sizeof(keyboardReport));
    return sendKeyboardReport();
}

bool ScrephHID_::sendKeyboardReport() {
    keyboardReport.modifiers = explicitModifiers;
    for (uint8_t index = 0; index < 6; ++index) {
        keyboardReport.modifiers |= keyModifiers[index];
    }
    uint8_t report[1 + sizeof(keyboardReport)];
    report[0] = KEYBOARD_REPORT_ID;
    memcpy(report + 1, &keyboardReport, sizeof(keyboardReport));
    keyboardPending = USB_Send(inputEndpoint() | TRANSFER_RELEASE, report, sizeof(report)) != sizeof(report);
    return !keyboardPending;
}

bool ScrephHID_::moveMouse(int8_t x, int8_t y, int8_t wheel) {
    return sendMouseReport(x, y, wheel);
}

bool ScrephHID_::pressMouse(uint8_t buttons) {
    mouseButtons |= buttons & 0x07;
    return sendMouseReport(0, 0, 0);
}

bool ScrephHID_::releaseMouse(uint8_t buttons) {
    mouseButtons &= static_cast<uint8_t>(~buttons);
    return sendMouseReport(0, 0, 0);
}

bool ScrephHID_::releaseAllMouse() {
    mouseButtons = 0;
    return sendMouseReport(0, 0, 0);
}

bool ScrephHID_::sendMouseReport(int8_t x, int8_t y, int8_t wheel) {
    uint8_t report[5] = {
        MOUSE_REPORT_ID,
        mouseButtons,
        static_cast<uint8_t>(x),
        static_cast<uint8_t>(y),
        static_cast<uint8_t>(wheel)
    };
    mousePending = USB_Send(inputEndpoint() | TRANSFER_RELEASE, report, sizeof(report)) != sizeof(report);
    return !mousePending;
}

bool ScrephHID_::releaseAllInput() {
    // Always release both, including when the first endpoint write failed.
    const bool keys = releaseAllKeys();
    const bool mouse = releaseAllMouse();
    return keys && mouse;
}

bool ScrephHID_::hasActiveInput() const {
    if (keyboardPending || mousePending || keyboardReport.modifiers != 0 || mouseButtons != 0) {
        return true;
    }
    for (uint8_t index = 0; index < 6; ++index) {
        if (keyboardReport.keys[index] != 0) {
            return true;
        }
    }
    return false;
}

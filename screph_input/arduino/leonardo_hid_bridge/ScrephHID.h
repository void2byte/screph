#pragma once

#include <Arduino.h>
#include <PluggableUSB.h>
#include <USBAPI.h>

#if !defined(USBCON)
#error "Screph HID bridge requires a board with native USB"
#endif

#ifndef SCREPH_EMBEDDED_CONTROL
#define SCREPH_EMBEDDED_CONTROL 0
#endif
#ifndef SCREPH_FEATURE_CONTROL
#define SCREPH_FEATURE_CONTROL 0
#endif
#if SCREPH_EMBEDDED_CONTROL && SCREPH_FEATURE_CONTROL
#error "Choose only one embedded Screph control transport"
#endif

static const uint8_t SCREPH_CONTROL_REPORT_SIZE = 32;

struct ScrephKeyboardReport {
    uint8_t modifiers;
    uint8_t reserved;
    uint8_t keys[6];
} __attribute__((packed));

class ScrephHID_ : public PluggableUSBModule {
public:
    ScrephHID_();

    void begin();
    bool readControlReport(uint8_t *report);
    bool sendControlReport(const uint8_t *report);

    bool pressKey(uint16_t arduinoKey);
    bool releaseKey(uint16_t arduinoKey);
    bool releaseAllKeys();

    bool moveMouse(int8_t x, int8_t y, int8_t wheel = 0);
    bool pressMouse(uint8_t buttons);
    bool releaseMouse(uint8_t buttons);
    bool releaseAllMouse();
    bool releaseAllInput();
    bool needsRelease() const { return keyboardPending || mousePending; }
    bool hasActiveInput() const;

protected:
    int getInterface(uint8_t *interfaceCount) override;
    int getDescriptor(USBSetup &setup) override;
    bool setup(USBSetup &setup) override;
    uint8_t getShortName(char *name) override;

private:
    bool translateArduinoKey(uint16_t arduinoKey, uint8_t &usage, uint8_t &modifier);
    bool sendKeyboardReport();
    bool sendMouseReport(int8_t x, int8_t y, int8_t wheel);

#if SCREPH_FEATURE_CONTROL
    uint8_t inputEndpoint() const { return pluggedEndpoint; }
#elif SCREPH_EMBEDDED_CONTROL
    uint8_t inputOutEndpoint() const { return pluggedEndpoint; }
    uint8_t inputEndpoint() const { return pluggedEndpoint + 1; }
    uint8_t controlOutEndpoint() const { return inputOutEndpoint(); }
    uint8_t controlInEndpoint() const { return inputEndpoint(); }
#else
    uint8_t inputEndpoint() const { return pluggedEndpoint; }
    uint8_t controlOutEndpoint() const { return pluggedEndpoint + 1; }
    uint8_t controlInEndpoint() const { return pluggedEndpoint + 2; }
#endif

#if SCREPH_FEATURE_CONTROL
    uint8_t epTypes[1];
#elif SCREPH_EMBEDDED_CONTROL
    uint8_t epTypes[2];
#else
    uint8_t epTypes[3];
#endif
    ScrephKeyboardReport keyboardReport;
    uint8_t explicitModifiers;
    uint8_t keyModifiers[6];
    uint8_t mouseButtons;
    uint8_t keyboardIdle;
    uint8_t mouseIdle;
    uint8_t keyboardLeds;
    // The host may still see a held key or button after a failed release.
    bool keyboardPending = false;
    bool mousePending = false;
#if SCREPH_FEATURE_CONTROL
    uint8_t featureRequest[SCREPH_CONTROL_REPORT_SIZE];
    uint8_t featureResponse[SCREPH_CONTROL_REPORT_SIZE];
    volatile bool featureRequestPending;
#endif
};

extern ScrephHID_ ScrephHID;

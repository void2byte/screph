#pragma once

/* OS-independent report construction; shared verbatim with the host C harness.
 * Reports include their ID byte as required by HID_XFER_PACKET. */
#define SCREPH_VHF_KEYBOARD_ID 1
#define SCREPH_VHF_MOUSE_ID 2
#define SCREPH_VHF_KEYBOARD_LENGTH 9
#define SCREPH_VHF_MOUSE_LENGTH 8

typedef struct _SCREPH_VHF_STATE {
    unsigned char Modifiers;
    unsigned char Keys[6];
    unsigned char Buttons;
} SCREPH_VHF_STATE;

static const unsigned char ScrephVhfReportDescriptor[] = {
    0x05,0x01, 0x09,0x06, 0xA1,0x01, 0x85,0x01, /* Keyboard, report 1 */
    0x05,0x07, 0x19,0xE0, 0x29,0xE7, 0x15,0x00, 0x25,0x01,
    0x75,0x01, 0x95,0x08, 0x81,0x02, /* 8 modifiers */
    0x75,0x08, 0x95,0x01, 0x81,0x01, /* reserved */
    0x19,0x00, 0x29,0x73, 0x15,0x00, 0x25,0x73,
    0x75,0x08, 0x95,0x06, 0x81,0x00, 0xC0, /* 6-key array */
    0x05,0x01, 0x09,0x02, 0xA1,0x01, 0x85,0x02, /* Mouse, report 2 */
    0x09,0x01, 0xA1,0x00, 0x05,0x09, 0x19,0x01, 0x29,0x03,
    0x15,0x00, 0x25,0x01, 0x75,0x01, 0x95,0x03, 0x81,0x02,
    0x75,0x05, 0x95,0x01, 0x81,0x01, /* button padding */
    0x05,0x01, 0x09,0x30, 0x09,0x31, /* X,Y */
    0x16,0x01,0x80, 0x26,0xFF,0x7F, 0x75,0x10, 0x95,0x02, 0x81,0x06,
    0x09,0x38, 0x15,0x81, 0x25,0x7F, 0x75,0x08, 0x95,0x01, 0x81,0x06,
    0x05,0x0C, 0x0A,0x38,0x02, /* Consumer AC Pan, horizontal wheel */
    0x15,0x81, 0x25,0x7F, 0x75,0x08, 0x95,0x01, 0x81,0x06,
    0xC0,0xC0
};

/* Windows scan set 1 (not raw PS/2 set 2) -> USB HID keyboard usage.
 * Zero entries are deliberately unsupported; no guessed layout substitution.
 * E1/Pause is not expressible by protocol v1's boolean E0 field. */
static unsigned char ScrephVhfUsage(int scan, int extended)
{
    static const unsigned char base[128] = {
        0,0x29,0x1E,0x1F,0x20,0x21,0x22,0x23,0x24,0x25,0x26,0x27,0x2D,0x2E,0x2A,0x2B,
        0x14,0x1A,0x08,0x15,0x17,0x1C,0x18,0x0C,0x12,0x13,0x2F,0x30,0x28,0xE0,0x04,0x16,
        0x07,0x09,0x0A,0x0B,0x0D,0x0E,0x0F,0x33,0x34,0x35,0xE1,0x31,0x1D,0x1B,0x06,0x19,
        0x05,0x11,0x10,0x36,0x37,0x38,0xE5,0x55,0xE2,0x2C,0x39,0x3A,0x3B,0x3C,0x3D,0x3E,
        0x3F,0x40,0x41,0x42,0x43,0x53,0x47,0x5F,0x60,0x61,0x56,0x5C,0x5D,0x5E,0x57,0x59,
        0x5A,0x5B,0x62,0x63,0,0,0x64,0x44,0x45
    };
    if (scan <= 0 || scan >= 128 || (extended != 0 && extended != 1)) return 0;
    if (!extended) return base[scan];
    switch (scan) {
    case 0x1C: return 0x58; /* keypad enter */
    case 0x1D: return 0xE4;
    case 0x35: return 0x54;
    case 0x37: return 0x46; /* Print Screen */
    case 0x38: return 0xE6;
    case 0x47: return 0x4A;
    case 0x48: return 0x52;
    case 0x49: return 0x4B;
    case 0x4B: return 0x50;
    case 0x4D: return 0x4F;
    case 0x4F: return 0x4D;
    case 0x50: return 0x51;
    case 0x51: return 0x4E;
    case 0x52: return 0x49;
    case 0x53: return 0x4C;
    case 0x5B: return 0xE3;
    case 0x5C: return 0xE7;
    case 0x5D: return 0x65;
    default: return 0;
    }
}

/* Returns 0 for unsupported/invalid input or 6-key overflow. Caller works on a
 * candidate copy and commits only after successful VHF submission. */
static int ScrephVhfSetKey(SCREPH_VHF_STATE *state, int scan, int extended, int down)
{
    unsigned char usage = ScrephVhfUsage(scan, extended);
    int index, freeIndex = -1;
    if (!usage || (down != 0 && down != 1)) return 0;
    if (usage >= 0xE0 && usage <= 0xE7) {
        unsigned char mask = (unsigned char)(1u << (usage - 0xE0));
        if (down) state->Modifiers |= mask;
        else state->Modifiers &= (unsigned char)~mask;
        return 1;
    }
    for (index = 0; index < 6; ++index) {
        if (state->Keys[index] == usage) {
            if (!down) state->Keys[index] = 0;
            return 1;
        }
        if (state->Keys[index] == 0) freeIndex = index;
    }
    if (!down) return 1;
    if (freeIndex < 0) return 0;
    state->Keys[freeIndex] = usage;
    return 1;
}

static void ScrephVhfKeyboardReport(const SCREPH_VHF_STATE *state, unsigned char report[9])
{
    int index;
    report[0] = SCREPH_VHF_KEYBOARD_ID;
    report[1] = state->Modifiers;
    report[2] = 0;
    for (index = 0; index < 6; ++index) report[index + 3] = state->Keys[index];
}

static int ScrephVhfMouseReport(const SCREPH_VHF_STATE *state, int x, int y,
                              int wheel, int pan, unsigned char report[8])
{
    if (x < -32767 || x > 32767 || y < -32767 || y > 32767 ||
        wheel < -127 || wheel > 127 || pan < -127 || pan > 127) return 0;
    report[0] = SCREPH_VHF_MOUSE_ID;
    report[1] = state->Buttons;
    report[2] = (unsigned char)(unsigned int)x;
    report[3] = (unsigned char)((unsigned int)x >> 8);
    report[4] = (unsigned char)(unsigned int)y;
    report[5] = (unsigned char)((unsigned int)y >> 8);
    report[6] = (unsigned char)wheel;
    report[7] = (unsigned char)pan;
    return 1;
}

static int ScrephVhfHasHeldState(const SCREPH_VHF_STATE *state)
{
    int index;
    if (state->Modifiers || state->Buttons) return 1;
    for (index = 0; index < 6; ++index)
        if (state->Keys[index]) return 1;
    return 0;
}

/* NTSTATUS-compatible signed result: nonnegative means accepted. Keeping the
 * submit boundary explicit lets the host harness exercise actual retirement
 * and orphan recovery with partial delivery, without touching a HID device. */
typedef long (*SCREPH_VHF_REPORT_SUBMIT)(void *context, unsigned char *report,
                                       unsigned long length);

static long ScrephVhfReleaseReports(SCREPH_VHF_STATE *state,
                                   SCREPH_VHF_REPORT_SUBMIT submit, void *context)
{
    SCREPH_VHF_STATE neutral = {0};
    unsigned char keyboard[SCREPH_VHF_KEYBOARD_LENGTH], mouse[SCREPH_VHF_MOUSE_LENGTH];
    long keyboardStatus, mouseStatus;
    int index;
    ScrephVhfKeyboardReport(&neutral, keyboard);
    (void)ScrephVhfMouseReport(&neutral, 0, 0, 0, 0, mouse);
    /* Always attempt both, including after failure of the first collection. */
    keyboardStatus = submit(context, keyboard, sizeof(keyboard));
    mouseStatus = submit(context, mouse, sizeof(mouse));
    if (keyboardStatus >= 0) {
        state->Modifiers = 0;
        for (index = 0; index < 6; ++index) state->Keys[index] = 0;
    }
    if (mouseStatus >= 0) state->Buttons = 0;
    return keyboardStatus < 0 ? keyboardStatus : mouseStatus;
}

static int ScrephVhfRecoverOrphanedState(SCREPH_VHF_STATE *state,
                                        unsigned char *releaseFailed, int hasOwner,
                                        SCREPH_VHF_REPORT_SUBMIT submit, void *context)
{
    if (hasOwner || (!*releaseFailed && !ScrephVhfHasHeldState(state))) return 0;
    *releaseFailed = (unsigned char)(ScrephVhfReleaseReports(state, submit, context) < 0);
    return 1;
}

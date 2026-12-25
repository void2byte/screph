#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../automation_runtime/manager_gui/gui_automation/InputEmulationLibrary/windows_native/native_driver/vhf/vhf_reports.h"

typedef struct _SUBMIT_PROBE {
    int FailedId;
    int Calls;
} SUBMIT_PROBE;

static long SubmitNeutral(void *opaque, unsigned char *report, unsigned long length)
{
    SUBMIT_PROBE *probe = (SUBMIT_PROBE *)opaque;
    unsigned long index;
    assert(report[0] == ((probe->Calls % 2) == 0 ? 1 : 2));
    assert(length == (report[0] == 1 ? 9u : 8u));
    for (index = 1; index < length; ++index) assert(report[index] == 0);
    ++probe->Calls;
    return report[0] == probe->FailedId ? -1 : 0;
}

static void CheckOrphanRecovery(void)
{
    SCREPH_VHF_STATE state = {0};
    SUBMIT_PROBE probe = {1, 0};
    unsigned char releaseFailed;
    assert(!ScrephVhfHasHeldState(&state));
    assert(ScrephVhfSetKey(&state, 0x1D, 0, 1));
    assert(ScrephVhfSetKey(&state, 0x1E, 0, 1));
    state.Buttons = 1;
    /* FileCleanup attempted both collections, but the keyboard failed. */
    releaseFailed = (unsigned char)(ScrephVhfReleaseReports(&state, SubmitNeutral, &probe) < 0);
    assert(releaseFailed && probe.Calls == 2);
    assert(state.Modifiers && ScrephVhfHasHeldState(&state) && state.Buttons == 0);
    /* The owner is now gone: failed retries must retain admission blocking. */
    assert(ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(releaseFailed && probe.Calls == 4 && ScrephVhfHasHeldState(&state));
    probe.FailedId = 0;
    assert(ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(!releaseFailed && probe.Calls == 6 && !ScrephVhfHasHeldState(&state));
    assert(!ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(probe.Calls == 6); /* no gratuitous input once drain is proven */
    /* A failed submit can have taken effect without committing local state. */
    releaseFailed = 1;
    probe.FailedId = 2;
    assert(ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(releaseFailed && !ScrephVhfHasHeldState(&state) && probe.Calls == 8);
    probe.FailedId = 0;
    assert(ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(!releaseFailed && probe.Calls == 10);
    /* A stale no-owner state is also recovered even if its failure flag is clear. */
    state.Buttons = 4;
    assert(!ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 1, SubmitNeutral, &probe));
    assert(state.Buttons == 4 && probe.Calls == 10); /* active ownership is respected */
    assert(ScrephVhfRecoverOrphanedState(&state, &releaseFailed, 0, SubmitNeutral, &probe));
    assert(!releaseFailed && !ScrephVhfHasHeldState(&state) && probe.Calls == 12);
}

int main(void)
{
    SCREPH_VHF_STATE state = {0}, candidate;
    unsigned char keyboard[9], mouse[8];
    int index;
    const int keys[7] = {0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22};
    assert(sizeof(int) == 4);
    assert(ScrephVhfUsage(0x1E, 0) == 0x04); /* physical A */
    assert(ScrephVhfUsage(0x10, 0) == 0x14); /* physical Q */
    assert(ScrephVhfUsage(0x1C, 0) == 0x28);
    assert(ScrephVhfUsage(0x1C, 1) == 0x58);
    assert(ScrephVhfUsage(0x48, 0) == 0x60); /* keypad vs cursor */
    assert(ScrephVhfUsage(0x48, 1) == 0x52);
    assert(ScrephVhfUsage(0x37, 1) == 0x46);
    assert(ScrephVhfUsage(0, 0) == 0);
    assert(ScrephVhfUsage(0x80, 0) == 0);
    assert(ScrephVhfUsage(0x1E, 2) == 0);
    assert(ScrephVhfUsage(0x45, 1) == 0); /* no invented Pause mapping */
    assert(!ScrephVhfSetKey(&state, 0x1E, 0, 2));
    assert(ScrephVhfSetKey(&state, 0x1D, 0, 1));
    assert(ScrephVhfSetKey(&state, 0x38, 1, 1));
    assert(state.Modifiers == 0x41); /* left Ctrl + right Alt */
    for (index = 0; index < 6; ++index)
        assert(ScrephVhfSetKey(&state, keys[index], 0, 1));
    assert(ScrephVhfSetKey(&state, keys[0], 0, 1)); /* repeat is idempotent */
    candidate = state;
    assert(!ScrephVhfSetKey(&state, keys[6], 0, 1)); /* never drop old key */
    assert(memcmp(&candidate, &state, sizeof(state)) == 0);
    ScrephVhfKeyboardReport(&state, keyboard);
    assert(keyboard[0] == 1 && keyboard[1] == 0x41 && keyboard[2] == 0);
    for (index = 0; index < 6; ++index) assert(keyboard[index + 3] != 0);
    assert(ScrephVhfSetKey(&state, keys[0], 0, 0));
    assert(ScrephVhfSetKey(&state, keys[0], 0, 0));
    assert(ScrephVhfSetKey(&state, keys[6], 0, 1));
    assert(ScrephVhfSetKey(&state, 0x1D, 0, 0));
    assert(state.Modifiers == 0x40);
    state.Buttons = 5;
    assert(ScrephVhfMouseReport(&state, -32767, 32767, -127, 127, mouse));
    assert(mouse[0] == 2 && mouse[1] == 5);
    assert(mouse[2] == 1 && mouse[3] == 0x80);
    assert(mouse[4] == 0xFF && mouse[5] == 0x7F);
    assert(mouse[6] == 0x81 && mouse[7] == 0x7F);
    assert(!ScrephVhfMouseReport(&state, -32768, 0, 0, 0, mouse));
    assert(!ScrephVhfMouseReport(&state, 32768, 0, 0, 0, mouse));
    assert(!ScrephVhfMouseReport(&state, 0, 0, 128, 0, mouse));
    assert(!ScrephVhfMouseReport(&state, 0, 0, 0, -128, mouse));
    memset(&state, 0, sizeof(state));
    ScrephVhfKeyboardReport(&state, keyboard);
    assert(ScrephVhfMouseReport(&state, 0, 0, 0, 0, mouse));
    for (index = 1; index < 9; ++index) assert(keyboard[index] == 0);
    for (index = 1; index < 8; ++index) assert(mouse[index] == 0);
    CheckOrphanRecovery();
    /* Emit exact production descriptor for independent Windows HID parser QA. */
    for (index = 0; index < (int)sizeof(ScrephVhfReportDescriptor); ++index)
        printf("%02x", ScrephVhfReportDescriptor[index]);
    printf("\nVHF report/state host checks passed\n");
    return 0;
}

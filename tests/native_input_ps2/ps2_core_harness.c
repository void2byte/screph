#include <stdio.h>
#include "ntddk.h"
#include "screph_input_protocol.h"

#if SCREPH_PS2_KEYBOARD
typedef KEYBOARD_INPUT_DATA SCREPH_PS2_INPUT_DATA, *PSCREPH_PS2_INPUT_DATA;
#else
typedef MOUSE_INPUT_DATA SCREPH_PS2_INPUT_DATA, *PSCREPH_PS2_INPUT_DATA;
#endif
#include "screph_ps2_state.h"

static BOOLEAN ScrephPs2ReadyLocked(PSCREPH_PS2_DEVICE_CONTEXT context)
{
    return context->InjectionEnabled && context->UpperConnectData.ClassService != NULL;
}
#include "screph_ps2_core.h"

static SCREPH_PS2_DEVICE_CONTEXT state;
static char owner1, owner2;

static VOID reset(void)
{
    memset(&state, 0, sizeof(state));
    state.InjectionEnabled = TRUE;
    state.UpperConnectData.ClassService = &owner1;
    state.UnitId = 7;
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner1, 100) == STATUS_SUCCESS);
}

static NTSTATUS command(USHORT kind, LONG a, LONG b, LONG c, LONG d)
{
    SCREPH_INPUT_COMMAND_PACKET packet = {0};
    packet.Command = kind;
    packet.Arguments[0] = a;
    packet.Arguments[1] = b;
    packet.Arguments[2] = c;
    packet.Arguments[3] = d;
    return ScrephPs2ProcessCommand(&state, &packet);
}

static NTSTATUS down(void)
{
#if SCREPH_PS2_KEYBOARD
    return command(ScrephInputKeyScan, 30, 0, 1, 0);
#else
    return command(ScrephInputMouseButton, 1, 1, 0, 0);
#endif
}

static VOID check_release(const SCREPH_PS2_INPUT_DATA *packet)
{
    assert(packet->UnitId == state.UnitId);
#if SCREPH_PS2_KEYBOARD
    assert(packet->Flags & KEY_BREAK);
#else
    assert(packet->ButtonFlags & MOUSE_LEFT_BUTTON_UP);
#endif
}

static VOID ownership_and_validation(void)
{
    reset();
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner2, 101) == STATUS_SHARING_VIOLATION);
    assert(command(ScrephInputPing, 0, 0, 0, 0) == STATUS_SUCCESS);
    assert(command(ScrephInputPing, 1, 0, 0, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputReleaseAll, 0, 0, 0, 1) == STATUS_INVALID_PARAMETER);
    assert(command(99, 0, 0, 0, 0) == STATUS_NOT_SUPPORTED);
#if SCREPH_PS2_KEYBOARD
    assert(command(ScrephInputKeyScan, 128, 0, 1, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputKeyScan, 30, -1, 1, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputKeyScan, 30, 0, 2, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputMoveRelative, 1, 1, 0, 0) == STATUS_NOT_SUPPORTED);
#else
    assert(command(ScrephInputMoveRelative, 128, 0, 0, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputMouseButton, 4, 1, 0, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputMouseWheel, 274, 0, 0, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputMouseWheel, 0, 0, 0, 0) == STATUS_INVALID_PARAMETER);
    assert(command(ScrephInputMoveRelative, 1, 1, 1, 0) == STATUS_INVALID_PARAMETER);
#endif
    assert(state.QueueCount == 0);
    ScrephPs2ReleaseOwnerLocked(&state, &owner2);
    assert(state.Owner == &owner1);
    ScrephPs2ReleaseOwnerLocked(&state, &owner1);
    assert(state.QueueCount == 0); /* Readiness-only open/close has no input. */
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner2, 200) == STATUS_SUCCESS);
}

static VOID pressure_and_release(void)
{
    ULONG index;
    reset();
#if SCREPH_PS2_KEYBOARD
    for (index = 0; index < 254; ++index) {
        assert(command(ScrephInputKeyScan, (LONG)(index % 127 + 1),
            (LONG)(index / 127), 1, 0) == STATUS_SUCCESS);
    }
    assert(down() == STATUS_SUCCESS);
    assert(down() == STATUS_SUCCESS);
#else
    assert(command(ScrephInputMouseButton, 1, 1, 0, 0) == STATUS_SUCCESS);
    assert(command(ScrephInputMouseButton, 2, 1, 0, 0) == STATUS_SUCCESS);
    assert(command(ScrephInputMouseButton, 3, 1, 0, 0) == STATUS_SUCCESS);
    for (index = 3; index < 256; ++index) {
        assert(command(ScrephInputMoveRelative, 1, -1, 0, 0) == STATUS_SUCCESS);
    }
#endif
    assert(state.QueueCount == SCREPH_PS2_NORMAL_QUEUE_LIMIT);
    assert(down() == STATUS_BUFFER_OVERFLOW);
    ScrephPs2ReleaseOwnerLocked(&state, &owner1);
#if SCREPH_PS2_KEYBOARD
    assert(state.QueueCount == 510);
    for (index = 256; index < 510; ++index) check_release(&state.Packets[index]);
#else
    assert(state.QueueCount == 257);
    check_release(&state.Packets[256]);
    assert(state.Packets[256].ButtonFlags ==
        (MOUSE_LEFT_BUTTON_UP | MOUSE_RIGHT_BUTTON_UP | MOUSE_MIDDLE_BUTTON_UP));
#endif
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner2, 200) == STATUS_SHARING_VIOLATION);
    ScrephPs2RetirePacketsLocked(&state, state.QueueCount, state.QueueCount);
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner2, 200) == STATUS_SUCCESS);
}

static VOID lease_and_suspend_cancellation(void)
{
    reset();
    assert(down() == STATUS_SUCCESS);
    assert(!ScrephPs2ExpireLeaseLocked(&state, 100 + SCREPH_PS2_LEASE_TIMEOUT_100NS - 1));
    /* A callback owns its batch while expiry arrives. Retire its accepted
     * prefix before replacing the rest of the revoked session. */
    state.InjectionRunning = TRUE;
    assert(ScrephPs2ExpireLeaseLocked(&state, 100 + SCREPH_PS2_LEASE_TIMEOUT_100NS));
    assert(state.CancelPending && state.QueueCount == 1);
    assert(command(ScrephInputPing, 0, 0, 0, 0) == STATUS_DEVICE_NOT_READY);
    assert(down() == STATUS_DEVICE_NOT_READY);
    ScrephPs2RetirePacketsLocked(&state, 1, 1);
    ScrephPs2CancelPendingLocked(&state);
    assert(state.QueueCount == 1);
    check_release(&state.Packets[state.QueueHead]);
    assert(command(ScrephInputReleaseAll, 0, 0, 0, 0) == STATUS_SUCCESS);
    assert(state.QueueCount == 1); /* idempotent cleanup after expiry */
    ScrephPs2RetirePacketsLocked(&state, 1, 1);
    state.InjectionRunning = FALSE;
    ScrephPs2ReleaseOwnerLocked(&state, &owner1);
    assert(ScrephPs2AcquireOwnerLocked(&state, &owner2, 300) == STATUS_SUCCESS);
    assert(down() == STATUS_SUCCESS);
    /* Suspend with unconsumed work: no press can replay after resume. */
    state.InjectionEnabled = FALSE;
    state.SessionInvalidated = TRUE;
    ScrephPs2CancelPendingLocked(&state);
    assert(state.QueueCount == 0);
    state.InjectionEnabled = TRUE;
    assert(down() == STATUS_DEVICE_NOT_READY);
    assert(command(ScrephInputReleaseAll, 0, 0, 0, 0) == STATUS_SUCCESS);
}

static VOID partial_consumption_and_wrap(void)
{
    reset();
    state.QueueHead = SCREPH_PS2_QUEUE_CAPACITY - 1;
    assert(down() == STATUS_SUCCESS);
    assert(command(ScrephInputReleaseAll, 0, 0, 0, 0) == STATUS_SUCCESS);
    assert(state.QueueCount == 2);
    ScrephPs2RetirePacketsLocked(&state, 0, 2);
    assert(state.QueueCount == 2 && state.QueueHead == SCREPH_PS2_QUEUE_CAPACITY - 1);
    ScrephPs2RetirePacketsLocked(&state, 1, 2);
    assert(state.QueueCount == 1 && state.QueueHead == 0);
    check_release(&state.Packets[0]);
    /* Held intent is neutral but accepted down still needs release on cancel. */
    ScrephPs2CancelPendingLocked(&state);
    assert(state.QueueCount == 1);
    check_release(&state.Packets[0]);
    ScrephPs2RetirePacketsLocked(&state, 1, 1);
    assert(state.QueueCount == 0);
#if !SCREPH_PS2_KEYBOARD
    state.QueueCount = 255;
    assert(command(ScrephInputMouseWheel, 1, 1, 0, 0) == STATUS_BUFFER_OVERFLOW);
    assert(state.QueueCount == 255); /* Two-axis wheel admission is atomic. */
#endif
}

static VOID admission_deadline_without_timer(void)
{
    SCREPH_INPUT_COMMAND_PACKET packet = {0};
    ULONGLONG before, deadline;
    reset();
    packet.Command = ScrephInputPing;
    ScrephPs2ReleaseOwnerLocked(&state, &owner1);
    assert(ScrephPs2ProcessOwnedCommandLocked(&state, NULL, &packet, 101) == STATUS_ACCESS_DENIED);
    reset();
    assert(ScrephPs2ProcessOwnedCommandLocked(&state, &owner2, &packet, 101) == STATUS_ACCESS_DENIED);
    assert(state.LastActivity == 100);
    before = state.LastActivity + SCREPH_PS2_LEASE_TIMEOUT_100NS - 1;
    assert(ScrephPs2ProcessOwnedCommandLocked(&state, &owner1, &packet, before) == STATUS_SUCCESS);
    assert(state.LastActivity == before);
    assert(down() == STATUS_SUCCESS);
    ScrephPs2RetirePacketsLocked(&state, 1, 1);
    deadline = state.LastActivity + SCREPH_PS2_LEASE_TIMEOUT_100NS;
    /* No watchdog callback has run. Admission itself must expire the lease. */
    assert(ScrephPs2ProcessOwnedCommandLocked(&state, &owner1, &packet, deadline) == STATUS_DEVICE_NOT_READY);
    assert(state.SessionInvalidated && state.LastActivity == before);
    assert(state.QueueCount == 1);
    check_release(&state.Packets[state.QueueHead]);
    assert(down() == STATUS_DEVICE_NOT_READY);
    packet.Command = ScrephInputReleaseAll;
    assert(ScrephPs2ProcessOwnedCommandLocked(&state, &owner1, &packet, deadline + 1) == STATUS_SUCCESS);
    assert(state.LastActivity == before && state.QueueCount == 1);
}

int main(void)
{
    ownership_and_validation();
    pressure_and_release();
    lease_and_suspend_cancellation();
    partial_consumption_and_wrap();
    admission_deadline_without_timer();
    puts("PS/2 core: ownership, validation, pressure, release, lease, suspend, partial/wrap passed");
    return 0;
}

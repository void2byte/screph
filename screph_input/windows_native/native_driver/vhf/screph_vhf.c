#include <ntddk.h>
#include <wdf.h>
#include <hidport.h>
#include <vhf.h>
#include "../screph_input_protocol.h"
#include "vhf_reports.h"

typedef struct _SCREPH_VHF_CONTEXT {
    WDFWAITLOCK Lock;
    WDFTIMER Watchdog;
    VHFHANDLE Vhf;
    BOOLEAN Powered;
    WDFFILEOBJECT OwnerFile;
    BOOLEAN Faulted;
    BOOLEAN ReleaseFailed;
    ULONGLONG LastCommandTime;
    SCREPH_VHF_STATE State;
} SCREPH_VHF_CONTEXT, *PSCREPH_VHF_CONTEXT;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(SCREPH_VHF_CONTEXT, ScrephVhfContext);

DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD ScrephVhfDeviceAdd;
EVT_WDF_DEVICE_D0_ENTRY ScrephVhfD0Entry;
EVT_WDF_DEVICE_D0_EXIT ScrephVhfD0Exit;
EVT_WDF_DEVICE_FILE_CREATE ScrephVhfFileCreate;
EVT_WDF_FILE_CLEANUP ScrephVhfFileCleanup;
EVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL ScrephVhfIoControl;
EVT_WDF_OBJECT_CONTEXT_CLEANUP ScrephVhfDeviceCleanup;
EVT_WDF_TIMER ScrephVhfWatchdog;

/* All VHF calls and state changes hold the passive wait lock. VHF owns report
 * buffering (no ReadyForNextReadReport callback): it copies the transfer buffer
 * before VhfReadReportSubmit returns. No outstanding pointer into this stack. */
static long ScrephVhfSubmit(void *opaqueContext, UCHAR *report, unsigned long length)
{
    PSCREPH_VHF_CONTEXT context = (PSCREPH_VHF_CONTEXT)opaqueContext;
    HID_XFER_PACKET packet;
    RtlZeroMemory(&packet, sizeof(packet));
    packet.reportId = report[0];
    packet.reportBuffer = report;
    packet.reportBufferLen = length;
    return VhfReadReportSubmit(context->Vhf, &packet);
}

static NTSTATUS ScrephVhfRelease(PSCREPH_VHF_CONTEXT context)
{
    if (context->Vhf == NULL) return STATUS_DEVICE_NOT_READY;
    return ScrephVhfReleaseReports(&context->State, ScrephVhfSubmit, context);
}

static VOID ScrephVhfExpireLocked(PSCREPH_VHF_CONTEXT context)
{
    if (!context->Powered || context->Vhf == NULL) return;
    /* FileCleanup can retire the owner before neutral reports are accepted.
     * Keep retrying that idempotent drain independently of lease expiry. */
    if (ScrephVhfRecoverOrphanedState(&context->State, &context->ReleaseFailed,
                                    context->OwnerFile != NULL, ScrephVhfSubmit, context))
        return;
    if (context->OwnerFile != NULL &&
        KeQueryInterruptTime() - context->LastCommandTime >= 20000000ULL) {
        context->Faulted = TRUE;
        if (ScrephVhfHasHeldState(&context->State) || context->ReleaseFailed)
            context->ReleaseFailed = !NT_SUCCESS(ScrephVhfRelease(context));
    }
}

static VOID ScrephVhfDeleteLocked(PSCREPH_VHF_CONTEXT context)
{
    if (context->Vhf != NULL) {
        (void)ScrephVhfRelease(context);
        /* No new submit can start while this lock is held. TRUE is required
         * by current VHF DDI; deletion executes at PASSIVE_LEVEL. Child removal
         * also retires state when a neutral report cannot be submitted. */
        VhfDelete(context->Vhf, TRUE);
        context->Vhf = NULL;
    }
    RtlZeroMemory(&context->State, sizeof(context->State));
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driverObject, PUNICODE_STRING registryPath)
{
    WDF_DRIVER_CONFIG config;
    WDF_DRIVER_CONFIG_INIT(&config, ScrephVhfDeviceAdd);
    return WdfDriverCreate(driverObject, registryPath, WDF_NO_OBJECT_ATTRIBUTES,
                           &config, WDF_NO_HANDLE);
}

NTSTATUS ScrephVhfDeviceAdd(WDFDRIVER driver, PWDFDEVICE_INIT deviceInit)
{
    DECLARE_CONST_UNICODE_STRING(name, L"\\Device\\ScrephVhfInput");
    DECLARE_CONST_UNICODE_STRING(link, L"\\DosDevices\\ScrephVhfInput");
    DECLARE_CONST_UNICODE_STRING(sddl, L"D:P(A;;GA;;;SY)(A;;GA;;;BA)");
    WDF_OBJECT_ATTRIBUTES attributes, childAttributes;
    WDF_FILEOBJECT_CONFIG fileConfig;
    WDF_PNPPOWER_EVENT_CALLBACKS pnp;
    WDF_IO_QUEUE_CONFIG queue;
    WDF_TIMER_CONFIG timer;
    WDFDEVICE device;
    PSCREPH_VHF_CONTEXT context;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(driver);
    PAGED_CODE();
    WdfDeviceInitSetDeviceType(deviceInit, FILE_DEVICE_UNKNOWN);
    WdfDeviceInitSetExclusive(deviceInit, TRUE);
    WdfDeviceInitSetCharacteristics(deviceInit, FILE_DEVICE_SECURE_OPEN, FALSE);
    status = WdfDeviceInitAssignName(deviceInit, &name);
    if (!NT_SUCCESS(status)) return status;
    status = WdfDeviceInitAssignSDDLString(deviceInit, &sddl);
    if (!NT_SUCCESS(status)) return status;
    WDF_FILEOBJECT_CONFIG_INIT(&fileConfig, ScrephVhfFileCreate,
                              WDF_NO_EVENT_CALLBACK, ScrephVhfFileCleanup);
    WDF_OBJECT_ATTRIBUTES_INIT(&attributes);
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    WdfDeviceInitSetFileObjectConfig(deviceInit, &fileConfig, &attributes);
    WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&pnp);
    pnp.EvtDeviceD0Entry = ScrephVhfD0Entry;
    pnp.EvtDeviceD0Exit = ScrephVhfD0Exit;
    WdfDeviceInitSetPnpPowerEventCallbacks(deviceInit, &pnp);
    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attributes, SCREPH_VHF_CONTEXT);
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    attributes.SynchronizationScope = WdfSynchronizationScopeNone;
    attributes.EvtCleanupCallback = ScrephVhfDeviceCleanup;
    status = WdfDeviceCreate(&deviceInit, &attributes, &device);
    if (!NT_SUCCESS(status)) return status;
    context = ScrephVhfContext(device);
    WDF_OBJECT_ATTRIBUTES_INIT(&childAttributes);
    childAttributes.ParentObject = device;
    status = WdfWaitLockCreate(&childAttributes, &context->Lock);
    if (!NT_SUCCESS(status)) return status;
    WDF_TIMER_CONFIG_INIT(&timer, ScrephVhfWatchdog);
    timer.AutomaticSerialization = FALSE;
    childAttributes.ExecutionLevel = WdfExecutionLevelPassive;
    status = WdfTimerCreate(&timer, &childAttributes, &context->Watchdog);
    if (!NT_SUCCESS(status)) return status;
    status = WdfDeviceCreateSymbolicLink(device, &link);
    if (!NT_SUCCESS(status)) return status;
    WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&queue, WdfIoQueueDispatchSequential);
    queue.PowerManaged = WdfFalse; /* admission checks Powered under the lock */
    queue.EvtIoDeviceControl = ScrephVhfIoControl;
    return WdfIoQueueCreate(device, &queue, WDF_NO_OBJECT_ATTRIBUTES, WDF_NO_HANDLE);
}

NTSTATUS ScrephVhfD0Entry(WDFDEVICE device, WDF_POWER_DEVICE_STATE previousState)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(device);
    VHF_CONFIG config;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(previousState);
    WdfWaitLockAcquire(context->Lock, NULL);
    VHF_CONFIG_INIT(&config, WdfDeviceWdmGetDeviceObject(device),
                   (USHORT)sizeof(ScrephVhfReportDescriptor),
                   (PUCHAR)ScrephVhfReportDescriptor);
    config.VersionNumber = 1;
    status = VhfCreate(&config, &context->Vhf);
    if (NT_SUCCESS(status)) status = VhfStart(context->Vhf);
    if (NT_SUCCESS(status)) {
        context->Powered = TRUE;
        context->ReleaseFailed = FALSE;
        /* An old handle across suspend remains revoked until closed. */
        context->Faulted = context->OwnerFile != NULL;
    } else ScrephVhfDeleteLocked(context);
    WdfWaitLockRelease(context->Lock);
    if (NT_SUCCESS(status)) WdfTimerStart(context->Watchdog, WDF_REL_TIMEOUT_IN_MS(250));
    return status;
}

NTSTATUS ScrephVhfD0Exit(WDFDEVICE device, WDF_POWER_DEVICE_STATE targetState)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(device);
    UNREFERENCED_PARAMETER(targetState);
    WdfWaitLockAcquire(context->Lock, NULL);
    context->Powered = FALSE;
    context->Faulted = TRUE; /* resume requires a fresh exclusive session */
    ScrephVhfDeleteLocked(context);
    WdfWaitLockRelease(context->Lock);
    WdfTimerStop(context->Watchdog, TRUE);
    return STATUS_SUCCESS;
}

VOID ScrephVhfDeviceCleanup(WDFOBJECT device)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(device);
    if (context->Lock == NULL) return; /* WdfDeviceAdd failed before lock setup */
    WdfWaitLockAcquire(context->Lock, NULL);
    context->Powered = FALSE;
    ScrephVhfDeleteLocked(context);
    WdfWaitLockRelease(context->Lock);
    if (context->Watchdog != NULL) WdfTimerStop(context->Watchdog, TRUE);
}

VOID ScrephVhfWatchdog(WDFTIMER timer)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(WdfTimerGetParentObject(timer));
    WdfWaitLockAcquire(context->Lock, NULL);
    if (context->Powered) {
        ScrephVhfExpireLocked(context); /* PING cannot revive an expired handle */
        WdfTimerStart(timer, WDF_REL_TIMEOUT_IN_MS(250));
    }
    WdfWaitLockRelease(context->Lock);
}

VOID ScrephVhfFileCreate(WDFDEVICE device, WDFREQUEST request, WDFFILEOBJECT file)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(device);
    NTSTATUS status;
    WdfWaitLockAcquire(context->Lock, NULL);
    if (!context->Powered) status = STATUS_DEVICE_NOT_READY;
    else if (context->OwnerFile != NULL) status = STATUS_SHARING_VIOLATION;
    else if (context->ReleaseFailed || ScrephVhfHasHeldState(&context->State))
        status = STATUS_DEVICE_NOT_READY;
    else {
        context->OwnerFile = file;
        context->Faulted = FALSE;
        context->LastCommandTime = KeQueryInterruptTime();
        status = STATUS_SUCCESS;
    }
    WdfWaitLockRelease(context->Lock);
    WdfRequestComplete(request, status);
}

VOID ScrephVhfFileCleanup(WDFFILEOBJECT file)
{
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(WdfFileObjectGetDevice(file));
    WdfWaitLockAcquire(context->Lock, NULL);
    if (context->OwnerFile == file) {
        if (context->Vhf != NULL && (ScrephVhfHasHeldState(&context->State) || context->ReleaseFailed))
            context->ReleaseFailed = !NT_SUCCESS(ScrephVhfRelease(context));
        context->OwnerFile = NULL;
        context->Faulted = TRUE;
    }
    WdfWaitLockRelease(context->Lock);
}

static NTSTATUS ScrephVhfCommandLocked(PSCREPH_VHF_CONTEXT context,
                                      const SCREPH_INPUT_COMMAND_PACKET *command)
{
    const LONG *a = command->Arguments;
    SCREPH_VHF_STATE candidate = context->State;
    UCHAR report[SCREPH_VHF_KEYBOARD_LENGTH];
    ULONG length = SCREPH_VHF_MOUSE_LENGTH;
    NTSTATUS status;
    if (!context->Powered || context->OwnerFile == NULL || context->Vhf == NULL)
        return STATUS_DEVICE_NOT_READY;
    ScrephVhfExpireLocked(context);
    if (context->Faulted && command->Command != ScrephInputReleaseAll)
        return STATUS_DEVICE_NOT_READY;
    switch (command->Command) {
    case ScrephInputPing:
    case ScrephInputReleaseAll:
        if (a[0] || a[1] || a[2] || a[3]) return STATUS_INVALID_PARAMETER;
        if (command->Command == ScrephInputPing) return STATUS_SUCCESS;
        status = ScrephVhfRelease(context);
        context->ReleaseFailed = !NT_SUCCESS(status);
        if (!NT_SUCCESS(status)) context->Faulted = TRUE;
        return status;
    case ScrephInputMoveRelative:
        if (a[2] || a[3] || !ScrephVhfMouseReport(&candidate, a[0], a[1], 0, 0, report))
            return STATUS_INVALID_PARAMETER;
        break;
    case ScrephInputMouseWheel:
        if (a[2] || a[3] || !ScrephVhfMouseReport(&candidate, 0, 0, a[0], a[1], report))
            return STATUS_INVALID_PARAMETER;
        break;
    case ScrephInputMouseButton:
        if (a[0] < 1 || a[0] > 3 || (a[1] != 0 && a[1] != 1) || a[2] || a[3])
            return STATUS_INVALID_PARAMETER;
        if (a[1]) candidate.Buttons |= (UCHAR)(1u << (a[0] - 1));
        else candidate.Buttons &= (UCHAR)~(1u << (a[0] - 1));
        (void)ScrephVhfMouseReport(&candidate, 0, 0, 0, 0, report);
        break;
    case ScrephInputKeyScan:
        if (a[3] || !ScrephVhfSetKey(&candidate, a[0], a[1], a[2]))
            return STATUS_INVALID_PARAMETER;
        ScrephVhfKeyboardReport(&candidate, report);
        length = SCREPH_VHF_KEYBOARD_LENGTH;
        break;
    default: return STATUS_NOT_SUPPORTED;
    }
    status = ScrephVhfSubmit(context, report, length);
    if (NT_SUCCESS(status)) context->State = candidate;
    else {
        context->Faulted = TRUE; /* uncertain delivery is never blindly retried */
        context->ReleaseFailed = TRUE; /* failed submit can have had an effect */
    }
    return status;
}

VOID ScrephVhfIoControl(WDFQUEUE queue, WDFREQUEST request, size_t outputLength,
                       size_t inputLength, ULONG controlCode)
{
    SCREPH_INPUT_COMMAND_PACKET command;
    PSCREPH_INPUT_COMMAND_PACKET input;
    PSCREPH_INPUT_ACK_PACKET output;
    PSCREPH_VHF_CONTEXT context = ScrephVhfContext(WdfIoQueueGetDevice(queue));
    NTSTATUS status;
    if (controlCode != IOCTL_SCREPH_INPUT_COMMAND) {
        WdfRequestComplete(request, STATUS_INVALID_DEVICE_REQUEST);
        return;
    }
    if (inputLength != sizeof(command) || outputLength != sizeof(*output)) {
        WdfRequestComplete(request, STATUS_INFO_LENGTH_MISMATCH);
        return;
    }
    status = WdfRequestRetrieveInputBuffer(request, sizeof(command), (PVOID *)&input, NULL);
    if (!NT_SUCCESS(status)) { WdfRequestComplete(request, status); return; }
    command = *input; /* METHOD_BUFFERED: snapshot before writing the aliased ACK */
    status = WdfRequestRetrieveOutputBuffer(request, sizeof(*output), (PVOID *)&output, NULL);
    if (!NT_SUCCESS(status)) { WdfRequestComplete(request, status); return; }
    if (command.Magic != SCREPH_INPUT_PROTOCOL_MAGIC ||
        command.Version != SCREPH_INPUT_PROTOCOL_VERSION) status = STATUS_REVISION_MISMATCH;
    else {
        WdfWaitLockAcquire(context->Lock, NULL);
        if (WdfRequestGetFileObject(request) != context->OwnerFile)
            status = STATUS_ACCESS_DENIED;
        else {
            status = ScrephVhfCommandLocked(context, &command);
            if (NT_SUCCESS(status)) context->LastCommandTime = KeQueryInterruptTime();
        }
        WdfWaitLockRelease(context->Lock);
    }
    output->Magic = SCREPH_INPUT_PROTOCOL_MAGIC;
    output->Version = SCREPH_INPUT_PROTOCOL_VERSION;
    output->Command = command.Command;
    output->Sequence = command.Sequence;
    output->Status = status;
    /* IOCTL completion proves ACK delivery only; command NTSTATUS is in ACK. */
    WdfRequestCompleteWithInformation(request, STATUS_SUCCESS, sizeof(*output));
}

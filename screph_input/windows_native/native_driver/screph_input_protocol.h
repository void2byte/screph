#pragma once

/* Shared DeviceIoControl contract for Screph VHF and PS/2 test drivers. */

#include <ntddk.h>

#define SCREPH_INPUT_PROTOCOL_MAGIC 0x31564953UL
#define SCREPH_INPUT_PROTOCOL_VERSION 1
#define SCREPH_INPUT_IOCTL_FUNCTION 0x800

#define IOCTL_SCREPH_INPUT_COMMAND                                           \
    CTL_CODE(FILE_DEVICE_UNKNOWN, SCREPH_INPUT_IOCTL_FUNCTION, METHOD_BUFFERED, \
             FILE_READ_DATA | FILE_WRITE_DATA)

typedef enum _SCREPH_INPUT_COMMAND {
    ScrephInputPing = 1,
    ScrephInputMoveRelative = 2,
    ScrephInputMouseButton = 3,
    ScrephInputMouseWheel = 4,
    ScrephInputKeyScan = 5,
    ScrephInputReleaseAll = 6,
} SCREPH_INPUT_COMMAND;

#pragma pack(push, 1)
typedef struct _SCREPH_INPUT_COMMAND_PACKET {
    ULONG Magic;
    USHORT Version;
    USHORT Command;
    ULONG Sequence;
    LONG Arguments[4];
} SCREPH_INPUT_COMMAND_PACKET, *PSCREPH_INPUT_COMMAND_PACKET;

typedef struct _SCREPH_INPUT_ACK_PACKET {
    ULONG Magic;
    USHORT Version;
    USHORT Command;
    ULONG Sequence;
    LONG Status;
} SCREPH_INPUT_ACK_PACKET, *PSCREPH_INPUT_ACK_PACKET;
#pragma pack(pop)

C_ASSERT(sizeof(SCREPH_INPUT_COMMAND_PACKET) == 28);
C_ASSERT(sizeof(SCREPH_INPUT_ACK_PACKET) == 16);

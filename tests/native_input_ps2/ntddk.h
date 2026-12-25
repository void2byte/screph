#pragma once

/* Host-only ABI shim: production command/state/queue code is included unchanged. */
#include <assert.h>
#include <stdint.h>
#include <string.h>

typedef uint8_t BOOLEAN;
typedef uint16_t USHORT;
typedef int16_t SHORT;
typedef uint32_t ULONG;
typedef int32_t LONG;
typedef int32_t NTSTATUS;
typedef uint64_t ULONGLONG;
typedef void VOID;
typedef void *WDFDEVICE;
typedef void *WDFFILEOBJECT;
typedef void *WDFSPINLOCK;
typedef void *WDFDPC;
typedef void *WDFTIMER;
typedef struct { void *ClassService; void *ClassDeviceObject; } CONNECT_DATA;

#define TRUE 1
#define FALSE 0
#ifndef _In_
#define _In_
#define _Inout_
#define _Out_
#endif
#define C_ASSERT(expr) _Static_assert(expr, #expr)
#define NT_ASSERT assert
#define NT_SUCCESS(status) ((NTSTATUS)(status) >= 0)
#define UNREFERENCED_PARAMETER(value) ((void)(value))
#define RtlZeroMemory(target, size) memset(target, 0, size)
#define RtlCopyMemory memcpy
#define STATUS_SUCCESS ((NTSTATUS)0)
#define STATUS_BUFFER_OVERFLOW ((NTSTATUS)0x80000005u)
#define STATUS_INVALID_PARAMETER ((NTSTATUS)0xc000000du)
#define STATUS_NOT_SUPPORTED ((NTSTATUS)0xc00000bbu)
#define STATUS_DEVICE_NOT_READY ((NTSTATUS)0xc00000a3u)
#define STATUS_SHARING_VIOLATION ((NTSTATUS)0xc0000043u)
#define STATUS_ACCESS_DENIED ((NTSTATUS)0xc0000022u)
#define FILE_DEVICE_UNKNOWN 0x22
#define METHOD_BUFFERED 0
#define FILE_READ_DATA 1
#define FILE_WRITE_DATA 2
#define CTL_CODE(type, function, method, access) \
    (((type) << 16) | ((access) << 14) | ((function) << 2) | (method))

#define KEY_E0 2
#define KEY_BREAK 1
#define MOUSE_MOVE_RELATIVE 0
#define MOUSE_LEFT_BUTTON_DOWN 1
#define MOUSE_LEFT_BUTTON_UP 2
#define MOUSE_RIGHT_BUTTON_DOWN 4
#define MOUSE_RIGHT_BUTTON_UP 8
#define MOUSE_MIDDLE_BUTTON_DOWN 16
#define MOUSE_MIDDLE_BUTTON_UP 32
#define MOUSE_WHEEL 0x400
#define MOUSE_HWHEEL 0x800

typedef struct {
    USHORT UnitId, MakeCode, Flags, Reserved;
    ULONG ExtraInformation;
} KEYBOARD_INPUT_DATA;
typedef struct {
    USHORT UnitId, Flags, ButtonFlags, ButtonData;
    ULONG RawButtons;
    LONG LastX, LastY;
    ULONG ExtraInformation;
} MOUSE_INPUT_DATA;

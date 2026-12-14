#ifndef KERNEL_PANIC_IPC_PROTOCOL_H
#define KERNEL_PANIC_IPC_PROTOCOL_H

#include <stdint.h>

#define IPC_REQUEST_MAGIC UINT32_C(0x4b504950)
#define IPC_REPLY_MAGIC UINT32_C(0x4b505250)
#define IPC_ADDEND 7
#define IPC_CLIENT_COUNT 2
#define IPC_SERVER_MAX_STARTUP_DELAY_SECONDS 60

struct ipc_request {
    uint32_t magic;
    int32_t value;
};

struct ipc_reply {
    uint32_t magic;
    int32_t value;
};

#endif

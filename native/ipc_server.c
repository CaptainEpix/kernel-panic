#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <unistd.h>

#include "ipc_protocol.h"

static const char *server_pid_file;

static int parse_server_options(int argc, char **argv, unsigned int *delay,
                                const char **pid_file)
{
    int index = 1;

    *delay = 0;
    *pid_file = NULL;
    while (index < argc) {
        if (strcmp(argv[index], "--startup-delay") == 0 && index + 1 < argc) {
            char *end = NULL;
            long parsed;

            errno = 0;
            parsed = strtol(argv[index + 1], &end, 10);
            if (errno != 0 || end == argv[index + 1] || *end != '\0' ||
                parsed < 0 || parsed > IPC_SERVER_MAX_STARTUP_DELAY_SECONDS) {
                fprintf(stderr, "startup delay must be between 0 and %d seconds\n",
                        IPC_SERVER_MAX_STARTUP_DELAY_SECONDS);
                return -1;
            }
            *delay = (unsigned int)parsed;
            index += 2;
            continue;
        }
        if (strcmp(argv[index], "--pid-file") == 0 && index + 1 < argc &&
            argv[index + 1][0] != '\0' && *pid_file == NULL) {
            *pid_file = argv[index + 1];
            index += 2;
            continue;
        }
        fprintf(stderr, "usage: %s [--startup-delay seconds] [--pid-file path]\n",
                argv[0]);
        return -1;
    }

    return 0;
}

static int write_pid_file(const char *path)
{
    FILE *stream = fopen(path, "w");
    int failed = 0;

    if (stream == NULL) {
        perror("opening server pid file");
        return -1;
    }
    if (fprintf(stream, "%ld\n", (long)getpid()) < 0) {
        failed = 1;
    }
    if (fclose(stream) != 0) {
        failed = 1;
    }
    if (failed) {
        perror("writing server pid file");
        return -1;
    }
    return 0;
}

static void remove_pid_file(void)
{
    if (server_pid_file != NULL && unlink(server_pid_file) == -1 && errno != ENOENT) {
        perror("removing server pid file");
    }
}

int main(int argc, char **argv)
{
    unsigned int startup_delay;
    const char *pid_file;
    int channel_id;
    int handled = 0;
    int disconnected = 0;
    int client_scoids[IPC_CLIENT_COUNT] = {-1, -1};

    if (parse_server_options(argc, argv, &startup_delay, &pid_file) != 0) {
        return 2;
    }

    alarm(120);
    if (pid_file != NULL) {
        server_pid_file = pid_file;
        if (atexit(remove_pid_file) != 0) {
            perror("atexit");
            return 1;
        }
        if (write_pid_file(pid_file) != 0) {
            return 1;
        }
    }
    if (startup_delay != 0) {
        sleep(startup_delay);
    }

    channel_id = ChannelCreate(_NTO_CHF_DISCONNECT);
    if (channel_id == -1) {
        perror("ChannelCreate");
        return 1;
    }

    printf("READY pid=%ld chid=%d\n", (long)getpid(), channel_id);
    fflush(stdout);

    while (handled < IPC_CLIENT_COUNT || disconnected < IPC_CLIENT_COUNT) {
        union {
            struct _pulse pulse;
            struct ipc_request request;
        } incoming;
        struct ipc_reply reply;
        struct _msg_info message_info;
        rcvid_t receive_id;

        receive_id = MsgReceive(channel_id, &incoming, sizeof(incoming), &message_info);
        if (receive_id == -1) {
            if (errno == EINTR) {
                continue;
            }
            perror("MsgReceive");
            ChannelDestroy(channel_id);
            return 1;
        }
        if (receive_id == 0) {
            if (incoming.pulse.code == _PULSE_CODE_DISCONNECT) {
                int client_index;
                int expected_client = 0;

                for (client_index = 0; client_index < IPC_CLIENT_COUNT; ++client_index) {
                    if (client_scoids[client_index] == incoming.pulse.scoid) {
                        client_scoids[client_index] = -1;
                        expected_client = 1;
                        break;
                    }
                }
                if (ConnectDetach(incoming.pulse.scoid) == -1) {
                    perror("ConnectDetach (server side)");
                    ChannelDestroy(channel_id);
                    return 1;
                }
                if (expected_client) {
                    ++disconnected;
                    printf("SERVER disconnect=%d scoid=%d\n",
                           disconnected, incoming.pulse.scoid);
                    fflush(stdout);
                }
            }
            continue;
        }
        if (handled >= IPC_CLIENT_COUNT) {
            if (MsgError(receive_id, EBUSY) == -1) {
                perror("MsgError");
                ChannelDestroy(channel_id);
                return 1;
            }
            continue;
        }
        if (message_info.msglen != sizeof(incoming.request) ||
            message_info.srcmsglen != sizeof(incoming.request) ||
            incoming.request.magic != IPC_REQUEST_MAGIC ||
            incoming.request.value > INT32_MAX - IPC_ADDEND) {
            if (MsgError(receive_id, EINVAL) == -1) {
                perror("MsgError");
                ChannelDestroy(channel_id);
                return 1;
            }
            continue;
        }

        client_scoids[handled] = message_info.scoid;
        reply.magic = IPC_REPLY_MAGIC;
        reply.value = incoming.request.value + IPC_ADDEND;
        if (MsgReply(receive_id, EOK, &reply, sizeof(reply)) == -1) {
            perror("MsgReply");
            ChannelDestroy(channel_id);
            return 1;
        }

        ++handled;
        printf("SERVER request=%d input=%d result=%d\n",
               handled, incoming.request.value, reply.value);
        fflush(stdout);
    }

    alarm(0);
    if (ChannelDestroy(channel_id) == -1) {
        perror("ChannelDestroy");
        return 1;
    }
    return 0;
}

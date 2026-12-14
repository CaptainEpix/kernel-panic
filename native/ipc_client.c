#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#include "ipc_protocol.h"

static const char *client_pid_file;

static int write_pid_file(const char *path)
{
    FILE *stream = fopen(path, "w");
    int failed = 0;

    if (stream == NULL) {
        perror("opening client pid file");
        return -1;
    }
    if (fprintf(stream, "%ld\n", (long)getpid()) < 0) {
        failed = 1;
    }
    if (fclose(stream) != 0) {
        failed = 1;
    }
    if (failed) {
        perror("writing client pid file");
        return -1;
    }
    return 0;
}

static void remove_pid_file(void)
{
    if (client_pid_file != NULL && unlink(client_pid_file) == -1 && errno != ENOENT) {
        perror("removing client pid file");
    }
}

static int parse_long(const char *text, long minimum, long maximum, long *value)
{
    char *end = NULL;
    long parsed;

    errno = 0;
    parsed = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || parsed < minimum ||
        parsed > maximum) {
        return -1;
    }
    *value = parsed;
    return 0;
}

int main(int argc, char **argv)
{
    long server_pid;
    long channel_id;
    long value;
    int connection_id;
    const char *pid_file = NULL;
    struct timespec send_started;
    struct timespec send_finished;
    int64_t roundtrip_elapsed_ns;
    uint64_t roundtrip_ns;
    struct ipc_request request;
    struct ipc_reply reply;

    if ((argc != 4 && argc != 6) ||
        (argc == 6 && (strcmp(argv[4], "--pid-file") != 0 || argv[5][0] == '\0')) ||
        parse_long(argv[1], 1, LONG_MAX, &server_pid) != 0 ||
        parse_long(argv[2], 0, INT_MAX, &channel_id) != 0 ||
        parse_long(argv[3], INT32_MIN, INT32_MAX - IPC_ADDEND, &value) != 0) {
        fprintf(stderr, "usage: %s server-pid channel-id integer [--pid-file path]\n",
                argv[0]);
        return 2;
    }

    alarm(30);
    if (argc == 6) {
        pid_file = argv[5];
        client_pid_file = pid_file;
        if (atexit(remove_pid_file) != 0) {
            perror("atexit");
            return 1;
        }
        if (write_pid_file(pid_file) != 0) {
            return 1;
        }
    }
    connection_id = ConnectAttach(0, (pid_t)server_pid, (int)channel_id,
                                 _NTO_SIDE_CHANNEL, 0);
    if (connection_id == -1) {
        perror("ConnectAttach");
        return 1;
    }

    request.magic = IPC_REQUEST_MAGIC;
    request.value = (int32_t)value;
    reply.magic = 0;
    reply.value = 0;
    if (clock_gettime(CLOCK_MONOTONIC, &send_started) == -1) {
        perror("clock_gettime before MsgSend");
        ConnectDetach(connection_id);
        return 1;
    }
    if (MsgSend(connection_id, &request, sizeof(request), &reply,
                sizeof(reply)) == -1) {
        perror("MsgSend");
        ConnectDetach(connection_id);
        return 1;
    }
    if (clock_gettime(CLOCK_MONOTONIC, &send_finished) == -1) {
        perror("clock_gettime after MsgSend");
        ConnectDetach(connection_id);
        return 1;
    }
    roundtrip_elapsed_ns =
        ((int64_t)send_finished.tv_sec - (int64_t)send_started.tv_sec) *
            1000000000LL +
        ((int64_t)send_finished.tv_nsec - (int64_t)send_started.tv_nsec);
    if (roundtrip_elapsed_ns < 0) {
        fprintf(stderr, "monotonic clock moved backwards during MsgSend\n");
        ConnectDetach(connection_id);
        return 1;
    }
    roundtrip_ns = (uint64_t)roundtrip_elapsed_ns;
    if (reply.magic != IPC_REPLY_MAGIC ||
        reply.value != request.value + IPC_ADDEND) {
        fprintf(stderr, "invalid reply magic=%u value=%d for input=%d\n",
                reply.magic, reply.value, request.value);
        ConnectDetach(connection_id);
        return 1;
    }

    printf("CLIENT pid=%ld input=%d result=%d ipc_roundtrip_ns=%llu\n",
           (long)getpid(), request.value, reply.value,
           (unsigned long long)roundtrip_ns);
    fflush(stdout);
    if (ConnectDetach(connection_id) == -1) {
        perror("ConnectDetach");
        return 1;
    }
    return 0;
}

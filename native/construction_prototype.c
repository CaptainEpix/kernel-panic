#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#define WORKER_COUNT 6
#define EVENT_LIMIT 128
#define PRIORITY_MIN 10
#define PRIORITY_MAX 50
#define LOCKED_RANGE_END UINT64_C(2000000)
#define LOCKED_EXPECTED_SUM UINT64_C(2000001000000)
#define WORKLOAD_WATCHDOG_SECONDS 25
#define MESSAGE_MAGIC UINT32_C(0x4b504632)

struct message {
    uint32_t magic;
    uint32_t slot;
    uint64_t value;
};

struct reply {
    uint32_t magic;
    int32_t status;
};

struct event_record {
    char worker_id[24];
    char event[32];
    char detail[64];
    uint64_t t_ns;
    uint64_t value;
    uint64_t duration_ns;
    int requested_priority;
    int actual_priority;
    int policy;
};

struct shared_state {
    pthread_mutex_t resource;
    uint64_t results[2];
    int ready_count;
    int release_workers;
    int result_mask;
    int failed;
};

struct worker_context {
    const char *id;
    int priority;
    int policy;
    int endpoint_index;
};

static const char *g_run_id;
static const char *g_pid_file;
static int g_channel_ids[2] = {-1, -1};
static int g_connections[2] = {-1, -1};
static struct shared_state g_shared;
static pthread_mutex_t g_state_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_state_changed = PTHREAD_COND_INITIALIZER;
static pthread_mutex_t g_event_lock = PTHREAD_MUTEX_INITIALIZER;
static struct event_record g_events[EVENT_LIMIT];
static size_t g_event_count;
static volatile sig_atomic_t g_stop_requested;
static volatile uint64_t g_observer_sink;
static long g_test_stall_ms;
static uint64_t g_worker_results[2];
static int g_event_overflow;
static int g_startup_event_emitted;

static uint64_t monotonic_ns(void)
{
    struct timespec now;

    if (clock_gettime(CLOCK_MONOTONIC, &now) == -1) {
        return 0;
    }
    return (uint64_t)now.tv_sec * UINT64_C(1000000000) + (uint64_t)now.tv_nsec;
}

static int valid_identifier(const char *value, size_t maximum_length)
{
    size_t index;
    size_t length = strlen(value);

    if (length == 0 || length > maximum_length) {
        return 0;
    }
    for (index = 0; index < length; ++index) {
        char ch = value[index];
        if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
              (ch >= '0' && ch <= '9') || ch == '_' || ch == '-')) {
            return 0;
        }
    }
    return 1;
}

static int parse_long(const char *text, long minimum, long maximum, long *value)
{
    char *end = NULL;
    long parsed;

    errno = 0;
    parsed = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || parsed < minimum || parsed > maximum) {
        return -1;
    }
    *value = parsed;
    return 0;
}

static int parse_policy(const char *text, int *policy)
{
    if (strcmp(text, "FIFO") == 0) {
        *policy = SCHED_FIFO;
        return 0;
    }
    if (strcmp(text, "RR") == 0) {
        *policy = SCHED_RR;
        return 0;
    }
    return -1;
}

static const char *policy_name(int policy)
{
    if (policy == SCHED_FIFO) {
        return "SCHED_FIFO";
    }
    if (policy == SCHED_RR) {
        return "SCHED_RR";
    }
    return "UNKNOWN";
}

static int record_event(const char *worker_id, const char *event, const char *detail,
                        uint64_t value, uint64_t duration_ns, int requested_priority)
{
    struct event_record *record;
    struct sched_param parameters;
    int actual_priority = -1;
    int policy = -1;

    if (pthread_getschedparam(pthread_self(), &policy, &parameters) == 0) {
        actual_priority = parameters.sched_curpriority;
    }
    pthread_mutex_lock(&g_event_lock);
    if (g_event_count >= EVENT_LIMIT) {
        g_event_overflow = 1;
        pthread_mutex_unlock(&g_event_lock);
        return -1;
    }
    record = &g_events[g_event_count++];
    (void)snprintf(record->worker_id, sizeof(record->worker_id), "%s", worker_id);
    (void)snprintf(record->event, sizeof(record->event), "%s", event);
    (void)snprintf(record->detail, sizeof(record->detail), "%s", detail);
    record->t_ns = monotonic_ns();
    record->value = value;
    record->duration_ns = duration_ns;
    record->requested_priority = requested_priority;
    record->actual_priority = actual_priority;
    record->policy = policy;
    pthread_mutex_unlock(&g_event_lock);
    return 0;
}

static void watchdog_handler(int signal_number)
{
    (void)signal_number;
    g_stop_requested = 1;
}

static int install_watchdog(void)
{
    struct sigaction action;

    memset(&action, 0, sizeof(action));
    action.sa_handler = watchdog_handler;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) == -1) {
        return -1;
    }
    alarm(WORKLOAD_WATCHDOG_SECONDS);
    return 0;
}

static int write_pid_file(const char *path)
{
    FILE *stream;
    int failed;

    if (strcmp(path, "workload.pid") != 0) {
        return -1;
    }
    stream = fopen(path, "w");
    if (stream == NULL) {
        return -1;
    }
    failed = fprintf(stream, "%ld\n", (long)getpid()) < 0;
    if (fclose(stream) != 0) {
        failed = 1;
    }
    return failed ? -1 : 0;
}

static void remove_pid_file(void)
{
    if (g_pid_file != NULL) {
        (void)unlink(g_pid_file);
    }
}

static struct timespec realtime_deadline(unsigned int seconds)
{
    struct timespec deadline;

    (void)clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += seconds;
    return deadline;
}

static int worker_start_gate(struct worker_context *worker)
{
    int result;

    (void)record_event(worker->id, "WORKER_READY", "start_gate", 0, 0,
                       worker->priority);
    (void)record_event(worker->id, "SCHED_OBSERVED", policy_name(worker->policy),
                       0, 0, worker->priority);
    result = pthread_mutex_lock(&g_state_lock);
    if (result != 0) {
        return -1;
    }
    ++g_shared.ready_count;
    pthread_cond_broadcast(&g_state_changed);
    while (!g_shared.release_workers && !g_shared.failed && !g_stop_requested) {
        (void)pthread_cond_wait(&g_state_changed, &g_state_lock);
    }
    result = g_shared.failed || g_stop_requested ? -1 : 0;
    pthread_mutex_unlock(&g_state_lock);
    if (result == 0) {
        (void)record_event(worker->id, "WORKER_RELEASED", "common_release", 0, 0,
                           worker->priority);
    }
    return result;
}

static void signal_worker_failure(void)
{
    pthread_mutex_lock(&g_state_lock);
    g_shared.failed = 1;
    pthread_cond_broadcast(&g_state_changed);
    pthread_mutex_unlock(&g_state_lock);
}

static void *iterative_sum_worker(void *argument)
{
    struct worker_context *worker = (struct worker_context *)argument;
    volatile uint64_t sum = 0;
    uint64_t started;
    struct message request;
    struct reply response;
    int status;
    uint64_t value;

    if (worker_start_gate(worker) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    started = monotonic_ns();
    (void)record_event(worker->id, "CPU_START", "sum_range", LOCKED_RANGE_END, 0,
                       worker->priority);
    for (value = 1; value <= LOCKED_RANGE_END && !g_stop_requested; ++value) {
        sum += value;
    }
    if (g_stop_requested) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "watchdog", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    g_worker_results[0] = sum;
    (void)record_event(worker->id, "CPU_COMPLETE", "sum_range", LOCKED_RANGE_END,
                       monotonic_ns() - started, worker->priority);
    request.magic = MESSAGE_MAGIC;
    request.slot = 0;
    request.value = g_worker_results[0];
    (void)record_event(worker->id, "IPC_SEND_ATTEMPT", "loop_endpoint",
                       request.value, 0, worker->priority);
    status = MsgSend(g_connections[0], &request, sizeof(request), &response,
                     sizeof(response));
    if (status == -1 || response.magic != MESSAGE_MAGIC || response.status != 0) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "loop_message", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "IPC_COMPLETE", "loop_endpoint", request.value,
                       0, worker->priority);
    (void)record_event(worker->id, "WORKER_COMPLETE", "ok", request.value, 0,
                       worker->priority);
    return NULL;
}

static void *formula_sum_worker(void *argument)
{
    struct worker_context *worker = (struct worker_context *)argument;
    uint64_t started;
    uint64_t sum;
    struct message request;
    struct reply response;
    int status;

    if (worker_start_gate(worker) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    started = monotonic_ns();
    (void)record_event(worker->id, "CPU_START", "arithmetic_series", 3, 0,
                       worker->priority);
    sum = (LOCKED_RANGE_END * (LOCKED_RANGE_END + UINT64_C(1))) / UINT64_C(2);
    (void)record_event(worker->id, "CPU_COMPLETE", "arithmetic_series", 3,
                       monotonic_ns() - started, worker->priority);
    g_worker_results[1] = sum;
    request.magic = MESSAGE_MAGIC;
    request.slot = 1;
    request.value = sum;
    (void)record_event(worker->id, "IPC_SEND_ATTEMPT", "formula_endpoint", sum, 0,
                       worker->priority);
    status = MsgSend(g_connections[1], &request, sizeof(request), &response,
                     sizeof(response));
    if (status == -1 || response.magic != MESSAGE_MAGIC || response.status != 0) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "formula_message", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "IPC_COMPLETE", "formula_endpoint", sum, 0,
                       worker->priority);
    (void)record_event(worker->id, "WORKER_COMPLETE", "ok", sum, 0,
                       worker->priority);
    return NULL;
}

static void *result_receiver_worker(void *argument)
{
    struct worker_context *worker = (struct worker_context *)argument;
    struct message request;
    struct reply response;
    struct _msg_info info;
    rcvid_t receive_id;
    int slot = worker->endpoint_index;
    int result;

    if (worker_start_gate(worker) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    memset(&request, 0, sizeof(request));
    receive_id = MsgReceive(g_channel_ids[slot], &request, sizeof(request), &info);
    if (receive_id == -1 || request.magic != MESSAGE_MAGIC || request.slot != (uint32_t)slot) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "invalid_message", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "MESSAGE_RECEIVED",
                       slot == 0 ? "loop_endpoint" : "formula_endpoint",
                       request.value, 0, worker->priority);
    (void)record_event(worker->id, "MUTEX_ATTEMPT", "checksum_slots", 0, 0,
                       worker->priority);
    result = pthread_mutex_lock(&g_shared.resource);
    if (result != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "MUTEX_ACQUIRED", "checksum_slots", 0, 0,
                       worker->priority);
    g_shared.results[slot] = request.value;
    pthread_mutex_unlock(&g_shared.resource);
    (void)record_event(worker->id, "MUTEX_RELEASED", "checksum_slots", 0, 0,
                       worker->priority);
    pthread_mutex_lock(&g_state_lock);
    g_shared.result_mask |= 1 << slot;
    pthread_cond_broadcast(&g_state_changed);
    pthread_mutex_unlock(&g_state_lock);
    response.magic = MESSAGE_MAGIC;
    response.status = 0;
    if (MsgReply(receive_id, EOK, &response, sizeof(response)) == -1) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "message_reply", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "MESSAGE_REPLY", "ack", request.value, 0,
                       worker->priority);
    (void)record_event(worker->id, "WORKER_COMPLETE", "ok", request.value, 0,
                       worker->priority);
    return NULL;
}

static void *verifier_worker(void *argument)
{
    struct worker_context *worker = (struct worker_context *)argument;
    struct timespec deadline = realtime_deadline(10);
    uint64_t loop_value;
    uint64_t formula_value;
    int wait_result = 0;
    int equivalent;

    if (worker_start_gate(worker) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    pthread_mutex_lock(&g_state_lock);
    while (g_shared.result_mask != 3 && !g_shared.failed && !g_stop_requested &&
           wait_result == 0) {
        wait_result = pthread_cond_timedwait(&g_state_changed, &g_state_lock, &deadline);
    }
    if (g_shared.result_mask != 3 || g_shared.failed || g_stop_requested) {
        pthread_mutex_unlock(&g_state_lock);
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "verification_timeout", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    pthread_mutex_unlock(&g_state_lock);
    (void)record_event(worker->id, "MUTEX_ATTEMPT", "checksum_slots", 0, 0,
                       worker->priority);
    if (pthread_mutex_lock(&g_shared.resource) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "MUTEX_ACQUIRED", "checksum_slots", 0, 0,
                       worker->priority);
    loop_value = g_shared.results[0];
    formula_value = g_shared.results[1];
    equivalent = loop_value == formula_value && formula_value == LOCKED_EXPECTED_SUM;
    pthread_mutex_unlock(&g_shared.resource);
    (void)record_event(worker->id, "MUTEX_RELEASED", "checksum_slots", 0, 0,
                       worker->priority);
    pthread_mutex_lock(&g_state_lock);
    g_shared.failed = !equivalent;
    pthread_cond_broadcast(&g_state_changed);
    pthread_mutex_unlock(&g_state_lock);
    (void)record_event(worker->id, equivalent ? "FUNCTION_PASS" : "FUNCTION_FAIL",
                       "locked_expected_sum", loop_value, 0, worker->priority);
    (void)record_event(worker->id, "WORKER_COMPLETE", equivalent ? "ok" : "mismatch",
                       formula_value, 0, worker->priority);
    return (void *)(intptr_t)!equivalent;
}

static void *observer_worker(void *argument)
{
    struct worker_context *worker = (struct worker_context *)argument;
    struct timespec delay;
    volatile uint64_t work = 0;
    uint64_t index;
    uint64_t started;

    if (worker_start_gate(worker) != 0) {
        signal_worker_failure();
        return (void *)(intptr_t)1;
    }
    if (g_test_stall_ms > 0) {
        delay.tv_sec = g_test_stall_ms / 1000;
        delay.tv_nsec = (g_test_stall_ms % 1000) * 1000000L;
        while (nanosleep(&delay, &delay) == -1 && errno == EINTR && !g_stop_requested) {
        }
    }
    started = monotonic_ns();
    (void)record_event(worker->id, "CPU_START", "bounded_observer", 50000, 0,
                       worker->priority);
    for (index = 0; index < 50000 && !g_stop_requested; ++index) {
        work += (index ^ UINT64_C(0x5a5a));
    }
    g_observer_sink = work;
    if (g_stop_requested) {
        signal_worker_failure();
        (void)record_event(worker->id, "WORKER_ERROR", "watchdog", 0, 0,
                           worker->priority);
        return (void *)(intptr_t)1;
    }
    (void)record_event(worker->id, "CPU_COMPLETE", "bounded_observer", 50000,
                       monotonic_ns() - started, worker->priority);
    (void)record_event(worker->id, "WORKER_COMPLETE", "ok", g_observer_sink, 0,
                       worker->priority);
    return NULL;
}

static int validate_priority(int priority, int policy)
{
    int minimum = sched_get_priority_min(policy);
    int maximum = sched_get_priority_max(policy);

    return minimum != -1 && maximum != -1 && priority >= PRIORITY_MIN &&
           priority <= PRIORITY_MAX && priority >= minimum && priority <= maximum;
}

static int create_worker(pthread_t *thread, struct worker_context *worker,
                         void *(*entry)(void *))
{
    pthread_attr_t attributes;
    struct sched_param parameters;
    int result;

    if (!validate_priority(worker->priority, worker->policy)) {
        return -1;
    }
    result = pthread_attr_init(&attributes);
    if (result != 0) {
        return result;
    }
    result = pthread_attr_setinheritsched(&attributes, PTHREAD_EXPLICIT_SCHED);
    if (result == 0) {
        result = pthread_attr_setschedpolicy(&attributes, worker->policy);
    }
    memset(&parameters, 0, sizeof(parameters));
    parameters.sched_priority = worker->priority;
    if (result == 0) {
        result = pthread_attr_setschedparam(&attributes, &parameters);
    }
    if (result == 0) {
        (void)record_event(worker->id, "WORKER_CREATE", policy_name(worker->policy),
                           (uint64_t)worker->priority, 0, worker->priority);
        result = pthread_create(thread, &attributes, entry, worker);
    }
    (void)pthread_attr_destroy(&attributes);
    return result;
}

static void emit_event_record(const struct event_record *event)
{
    (void)printf("{\"schema_version\":2,\"record_type\":\"event\","
                 "\"run_id\":\"%s\",\"worker_id\":\"%s\","
                 "\"event\":\"%s\",\"t_ns\":%llu,"
                 "\"requested_priority\":%d,\"actual_priority\":%d,"
                 "\"policy\":\"%s\",\"detail\":\"%s\","
                 "\"value\":%llu,\"duration_ns\":%llu}\n",
                 g_run_id, event->worker_id, event->event,
                 (unsigned long long)event->t_ns, event->requested_priority,
                 event->actual_priority, policy_name(event->policy), event->detail,
                 (unsigned long long)event->value,
                 (unsigned long long)event->duration_ns);
}

static void emit_events(void)
{
    size_t index = g_startup_event_emitted ? 1 : 0;

    for (; index < g_event_count; ++index) {
        emit_event_record(&g_events[index]);
    }
    (void)printf("{\"schema_version\":2,\"record_type\":\"functional_result\","
                 "\"run_id\":\"%s\",\"range_end\":%llu,"
                 "\"expected\":%llu,\"iterative\":%llu,\"formula\":%llu,"
                 "\"equivalent\":%s,\"worker_count\":%d,\"endpoint_count\":2,"
                 "\"shared_resource\":\"checksum_slots\",\"event_overflow\":%s}\n",
                 g_run_id, (unsigned long long)LOCKED_RANGE_END,
                 (unsigned long long)LOCKED_EXPECTED_SUM,
                 (unsigned long long)g_worker_results[0],
                 (unsigned long long)g_worker_results[1],
                 g_worker_results[0] == LOCKED_EXPECTED_SUM &&
                 g_worker_results[1] == LOCKED_EXPECTED_SUM ? "true" : "false",
                 WORKER_COUNT, g_event_overflow ? "true" : "false");
    (void)fflush(stdout);
}

int main(int argc, char **argv)
{
    static const char *worker_ids[WORKER_COUNT] = {
        "loop_calc", "formula_calc", "loop_sink", "formula_sink", "verifier", "observer"
    };
    struct worker_context workers[WORKER_COUNT];
    pthread_t threads[WORKER_COUNT];
    void *(*entries[WORKER_COUNT])(void *) = {
        iterative_sum_worker, formula_sum_worker, result_receiver_worker,
        result_receiver_worker, verifier_worker, observer_worker
    };
    pthread_mutexattr_t mutex_attributes;
    struct timespec ready_deadline;
    long priority_values[WORKER_COUNT];
    long stall_ms;
    int policy;
    int created = 0;
    int index;
    int status = 1;
    int result;
    int mutex_attributes_ready = 0;

    if (argc != 11 || !valid_identifier(argv[1], 31) || parse_policy(argv[8], &policy) != 0 ||
        (strcmp(argv[9], "inherit") != 0 && strcmp(argv[9], "none") != 0) ||
        parse_long(argv[10], 0, 15000, &stall_ms) != 0) {
        (void)fprintf(stderr,
                      "usage: construction_prototype RUN_ID P1 P2 P3 P4 P5 P6 FIFO|RR inherit|none STALL_MS\n");
        return 2;
    }
    for (index = 0; index < WORKER_COUNT; ++index) {
        if (parse_long(argv[index + 2], PRIORITY_MIN, PRIORITY_MAX,
                       &priority_values[index]) != 0 ||
            !validate_priority((int)priority_values[index], policy)) {
            (void)fprintf(stderr, "worker priorities must be in the safe native range\n");
            return 2;
        }
    }
    g_run_id = argv[1];
    g_test_stall_ms = stall_ms;
    g_pid_file = "workload.pid";
    if (atexit(remove_pid_file) != 0 || write_pid_file(g_pid_file) != 0) {
        (void)fprintf(stderr, "could not register run-scoped pid file\n");
        return 1;
    }
    if (record_event("engine", "WORKLOAD_START", "native_start", 0, 0, -1) != 0) {
        (void)fprintf(stderr, "could not record native startup event\n");
        return 1;
    }
    emit_event_record(&g_events[0]);
    (void)fflush(stdout);
    g_startup_event_emitted = 1;
    if (install_watchdog() != 0) {
        (void)fprintf(stderr, "could not install native watchdog\n");
        return 1;
    }
    (void)memset(&g_shared, 0, sizeof(g_shared));
    result = pthread_mutexattr_init(&mutex_attributes);
    if (result == 0) {
        mutex_attributes_ready = 1;
        result = pthread_mutexattr_setprotocol(&mutex_attributes,
                    strcmp(argv[9], "inherit") == 0 ? PTHREAD_PRIO_INHERIT : PTHREAD_PRIO_NONE);
    }
    if (result == 0) {
        result = pthread_mutex_init(&g_shared.resource, &mutex_attributes);
    }
    if (mutex_attributes_ready) {
        (void)pthread_mutexattr_destroy(&mutex_attributes);
    }
    if (result != 0) {
        (void)fprintf(stderr, "could not initialize shared-resource mutex protocol: %d\n", result);
        return 1;
    }
    (void)record_event("engine", "RESOURCE_CONFIGURED",
                       strcmp(argv[9], "inherit") == 0 ? "PTHREAD_PRIO_INHERIT" :
                                                            "PTHREAD_PRIO_NONE",
                       1, 0, -1);
    g_channel_ids[0] = ChannelCreate(0);
    g_channel_ids[1] = ChannelCreate(0);
    if (g_channel_ids[0] == -1 || g_channel_ids[1] == -1) {
        (void)fprintf(stderr, "ChannelCreate failed: %s\n", strerror(errno));
        goto cleanup;
    }
    (void)record_event("engine", "CHANNELS_CREATED", "loop_result+formula_result",
                       2, 0, -1);
    g_connections[0] = ConnectAttach(0, getpid(), g_channel_ids[0], _NTO_SIDE_CHANNEL, 0);
    g_connections[1] = ConnectAttach(0, getpid(), g_channel_ids[1], _NTO_SIDE_CHANNEL, 0);
    if (g_connections[0] == -1 || g_connections[1] == -1) {
        (void)fprintf(stderr, "ConnectAttach failed: %s\n", strerror(errno));
        goto cleanup;
    }

    for (index = 0; index < WORKER_COUNT; ++index) {
        workers[index].id = worker_ids[index];
        workers[index].priority = (int)priority_values[index];
        workers[index].policy = policy;
        workers[index].endpoint_index = index == 3 ? 1 : 0;
        result = create_worker(&threads[index], &workers[index], entries[index]);
        if (result != 0) {
            (void)fprintf(stderr, "could not create worker %s: %s\n",
                          worker_ids[index], strerror(result));
            signal_worker_failure();
            break;
        }
        ++created;
    }
    pthread_mutex_lock(&g_state_lock);
    ready_deadline = realtime_deadline(5);
    while (!g_shared.failed && g_shared.ready_count < WORKER_COUNT && result == 0) {
        result = pthread_cond_timedwait(&g_state_changed, &g_state_lock, &ready_deadline);
    }
    if (g_shared.failed || g_shared.ready_count != WORKER_COUNT || result != 0) {
        g_shared.failed = 1;
    } else {
        g_shared.release_workers = 1;
        pthread_cond_broadcast(&g_state_changed);
    }
    pthread_mutex_unlock(&g_state_lock);
    for (index = 0; index < created; ++index) {
        void *worker_result = NULL;
        int join_result = pthread_join(threads[index], &worker_result);
        if (join_result != 0 || worker_result != NULL) {
            signal_worker_failure();
        }
    }
    status = g_shared.failed || g_stop_requested || g_event_overflow ? 1 : 0;

cleanup:
    alarm(0);
    if (g_connections[0] != -1) {
        (void)ConnectDetach(g_connections[0]);
    }
    if (g_connections[1] != -1) {
        (void)ConnectDetach(g_connections[1]);
    }
    if (g_channel_ids[0] != -1) {
        (void)ChannelDestroy(g_channel_ids[0]);
    }
    if (g_channel_ids[1] != -1) {
        (void)ChannelDestroy(g_channel_ids[1]);
    }
    (void)record_event("engine", "WORKLOAD_COMPLETE", status == 0 ? "ok" : "error",
                       (uint64_t)created, 0, -1);
    emit_events();
    (void)pthread_mutex_destroy(&g_shared.resource);
    (void)pthread_cond_destroy(&g_state_changed);
    (void)pthread_mutex_destroy(&g_state_lock);
    (void)pthread_mutex_destroy(&g_event_lock);
    return status;
}
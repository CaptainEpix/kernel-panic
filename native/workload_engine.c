#include <errno.h>
#include <limits.h>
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

#include "ipc_protocol.h"

#define WORKER_LIMIT 3
#define EVENT_LIMIT 256
#define SAFE_PRIORITY_MIN 10
#define SAFE_PRIORITY_MAX 50
#define WORK_LIMIT 200000000L
#define WATCHDOG_SECONDS 30
#define WORKLOAD_REQUEST_MAGIC UINT32_C(0x4b505731)
#define WORKLOAD_REPLY_MAGIC UINT32_C(0x4b505732)

enum worker_role { ROLE_CPU, ROLE_HOLDER, ROLE_WAITER, ROLE_MEDIUM };

struct event_record {
    char worker_id[32];
    char event[32];
    char detail[48];
    char policy[16];
    uint64_t timestamp_ns;
    int requested_priority;
    int actual_priority;
};

struct shared_state {
    pthread_mutex_t lock;
    pthread_cond_t changed;
    pthread_mutex_t resource;
    int ready_count;
    int release_workers;
    int abort_workers;
    int holder_has_resource;
    int waiter_attempting;
    int protocol;
};

struct worker {
    pthread_t thread;
    char id[32];
    enum worker_role role;
    int priority;
    int policy;
    long work_units;
    int started;
    struct shared_state *shared;
};

static char g_run_id[32];
static struct event_record g_events[EVENT_LIMIT];
static size_t g_event_count;
static pthread_mutex_t g_event_lock = PTHREAD_MUTEX_INITIALIZER;
static volatile sig_atomic_t g_stop_requested;
static int g_event_overflow;
static const char *g_pid_file;

static int safe_file_name(const char *value);
static int write_pid_file(const char *path);
static void remove_pid_file(void);

static int register_pid_file(const char *path)
{
    if (!safe_file_name(path) || atexit(remove_pid_file) != 0) {
        return -1;
    }
    g_pid_file = path;
    return write_pid_file(path);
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
        perror("sigaction");
        return -1;
    }
    alarm(WATCHDOG_SECONDS);
    return 0;
}

static uint64_t monotonic_ns(void)
{
    struct timespec value;

    if (clock_gettime(CLOCK_MONOTONIC, &value) == -1) {
        return 0;
    }
    return (uint64_t)value.tv_sec * UINT64_C(1000000000) +
           (uint64_t)value.tv_nsec;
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

static int policy_from_text(const char *text, int *policy)
{
    if (strcmp(text, "FIFO") == 0 || strcmp(text, "SCHED_FIFO") == 0) {
        *policy = SCHED_FIFO;
        return 0;
    }
    if (strcmp(text, "RR") == 0 || strcmp(text, "SCHED_RR") == 0) {
        *policy = SCHED_RR;
        return 0;
    }
    return -1;
}

static int safe_identifier(const char *value)
{
    size_t index;
    size_t length = strlen(value);

    if (length == 0 || length >= sizeof(g_run_id)) {
        return 0;
    }
    for (index = 0; index < length; ++index) {
        if (!((value[index] >= 'a' && value[index] <= 'z') ||
              (value[index] >= 'A' && value[index] <= 'Z') ||
              (value[index] >= '0' && value[index] <= '9') ||
              value[index] == '_' || value[index] == '-')) {
            return 0;
        }
    }
    return 1;
}

static int safe_file_name(const char *value)
{
    size_t index;
    size_t length = strlen(value);

    if (length == 0 || length >= 64 || strcmp(value, ".") == 0 ||
        strcmp(value, "..") == 0) {
        return 0;
    }
    for (index = 0; index < length; ++index) {
        if (!((value[index] >= 'a' && value[index] <= 'z') ||
              (value[index] >= 'A' && value[index] <= 'Z') ||
              (value[index] >= '0' && value[index] <= '9') ||
              value[index] == '_' || value[index] == '-' || value[index] == '.')) {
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
    if (errno != 0 || end == text || *end != '\0' || parsed < minimum ||
        parsed > maximum) {
        return -1;
    }
    *value = parsed;
    return 0;
}

static int validate_priority_policy(int priority, int policy)
{
    int minimum = sched_get_priority_min(policy);
    int maximum = sched_get_priority_max(policy);

    return minimum != -1 && maximum != -1 && priority >= SAFE_PRIORITY_MIN &&
           priority <= SAFE_PRIORITY_MAX && priority >= minimum && priority <= maximum;
}

static int observe_priority(int *priority, int *policy)
{
    struct sched_param parameters;

    if (pthread_getschedparam(pthread_self(), policy, &parameters) != 0) {
        return -1;
    }
    *priority = parameters.sched_curpriority;
    return 0;
}

static int record_event(const char *worker_id, const char *event,
                        const char *detail, int requested_priority,
                        int observed_priority, int observed_policy)
{
    struct event_record *record;
    int lock_result;

    lock_result = pthread_mutex_lock(&g_event_lock);
    if (lock_result != 0) {
        g_event_overflow = 1;
        return -1;
    }
    if (g_event_count >= EVENT_LIMIT) {
        g_event_overflow = 1;
        pthread_mutex_unlock(&g_event_lock);
        return -1;
    }
    record = &g_events[g_event_count++];
    memset(record, 0, sizeof(*record));
    (void)snprintf(record->worker_id, sizeof(record->worker_id), "%s", worker_id);
    (void)snprintf(record->event, sizeof(record->event), "%s", event);
    (void)snprintf(record->detail, sizeof(record->detail), "%s", detail);
    (void)snprintf(record->policy, sizeof(record->policy), "%s",
                   policy_name(observed_policy));
    record->timestamp_ns = monotonic_ns();
    record->requested_priority = requested_priority;
    record->actual_priority = observed_priority;
    pthread_mutex_unlock(&g_event_lock);
    return 0;
}

static int record_current(const char *worker_id, const char *event,
                          const char *detail, int requested_priority)
{
    int actual_priority = -1;
    int actual_policy = -1;

    (void)observe_priority(&actual_priority, &actual_policy);
    return record_event(worker_id, event, detail, requested_priority,
                        actual_priority, actual_policy);
}

static void write_events(void)
{
    size_t index;

    for (index = 0; index < g_event_count; ++index) {
        const struct event_record *record = &g_events[index];

        printf("{\"schema_version\":1,\"run_id\":\"%s\","
               "\"worker_id\":\"%s\",\"event\":\"%s\","
               "\"t_ns\":%llu,\"requested_priority\":%d,"
               "\"actual_priority\":%d,\"policy\":\"%s\","
               "\"detail\":\"%s\"}\n",
               g_run_id, record->worker_id, record->event,
               (unsigned long long)record->timestamp_ns,
               record->requested_priority, record->actual_priority,
               record->policy, record->detail);
    }
    fflush(stdout);
}

static int set_current_schedule(int policy, int priority)
{
    struct sched_param parameters;
    int result;

    parameters.sched_priority = priority;
    result = pthread_setschedparam(pthread_self(), policy, &parameters);
    if (result != 0) {
        fprintf(stderr, "pthread_setschedparam: %s\n", strerror(result));
        return -1;
    }
    return 0;
}

static int configure_thread(pthread_attr_t *attributes, int policy, int priority)
{
    struct sched_param parameters;
    int result;

    result = pthread_attr_init(attributes);
    if (result == 0) {
        result = pthread_attr_setinheritsched(attributes, PTHREAD_EXPLICIT_SCHED);
    }
    if (result == 0) {
        result = pthread_attr_setschedpolicy(attributes, policy);
    }
    parameters.sched_priority = priority;
    if (result == 0) {
        result = pthread_attr_setschedparam(attributes, &parameters);
    }
    if (result != 0) {
        fprintf(stderr, "thread scheduling attributes: %s\n", strerror(result));
        return -1;
    }
    return 0;
}

static int cpu_work(long units)
{
    volatile uint64_t accumulator = UINT64_C(0x9e3779b97f4a7c15);
    long index;

    for (index = 0; index < units; ++index) {
        accumulator ^= ((uint64_t)index + (accumulator << 7)) *
                       UINT64_C(0xbf58476d1ce4e5b9);
        if ((index & 4095L) == 0 && g_stop_requested) {
            return -1;
        }
    }
    return 0;
}

static int wait_for_gate(struct worker *worker)
{
    struct shared_state *shared = worker->shared;
    int result;

    if (record_current(worker->id, "WORKER_READY", "barrier", worker->priority) != 0) {
        return -1;
    }
    (void)record_current(worker->id, "SCHED_OBSERVED", "thread_start",
                         worker->priority);
    result = pthread_mutex_lock(&shared->lock);
    if (result != 0) {
        return -1;
    }
    ++shared->ready_count;
    pthread_cond_broadcast(&shared->changed);
    while (!shared->release_workers && !shared->abort_workers) {
        result = pthread_cond_wait(&shared->changed, &shared->lock);
        if (result != 0) {
            pthread_mutex_unlock(&shared->lock);
            return -1;
        }
    }
    result = shared->abort_workers ? -1 : 0;
    pthread_mutex_unlock(&shared->lock);
    if (result == 0) {
        (void)record_current(worker->id, "WORKER_RELEASED", "barrier", worker->priority);
    }
    return result;
}

static int run_worker_operation(struct worker *worker)
{
    struct shared_state *shared = worker->shared;
    int result;

    if (worker->role == ROLE_CPU) {
        (void)record_current(worker->id, "CPU_START", "bounded", worker->priority);
        result = cpu_work(worker->work_units);
        (void)record_current(worker->id,
                             result == 0 ? "CPU_COMPLETE" : "WORKER_ERROR",
                             result == 0 ? "bounded" : "watchdog", worker->priority);
        return result;
    }

    if (worker->role == ROLE_HOLDER) {
        (void)record_current(worker->id, "MUTEX_ATTEMPT", "shared_resource",
                             worker->priority);
        result = pthread_mutex_lock(&shared->resource);
        if (result != 0) {
            (void)record_current(worker->id, "WORKER_ERROR", "mutex_lock",
                                 worker->priority);
            return -1;
        }
        (void)record_current(worker->id, "MUTEX_ACQUIRED", "shared_resource",
                             worker->priority);
        pthread_mutex_lock(&shared->lock);
        shared->holder_has_resource = 1;
        pthread_cond_broadcast(&shared->changed);
        pthread_mutex_unlock(&shared->lock);
        pthread_mutex_lock(&shared->lock);
        while (!shared->waiter_attempting && !g_stop_requested) {
            pthread_cond_wait(&shared->changed, &shared->lock);
        }
        pthread_mutex_unlock(&shared->lock);
        (void)record_current(worker->id, "SCHED_OBSERVED", "mutex_contention",
                             worker->priority);
        (void)record_current(worker->id, "CPU_START", "critical_section",
                             worker->priority);
        result = cpu_work(worker->work_units);
        (void)record_current(worker->id,
                             result == 0 ? "CPU_COMPLETE" : "WORKER_ERROR",
                             "critical_section", worker->priority);
        if (pthread_mutex_unlock(&shared->resource) != 0) {
            return -1;
        }
        (void)record_current(worker->id, "MUTEX_RELEASED", "shared_resource",
                             worker->priority);
        return result;
    }

    if (worker->role == ROLE_WAITER) {
        pthread_mutex_lock(&shared->lock);
        while (!shared->holder_has_resource && !g_stop_requested) {
            pthread_cond_wait(&shared->changed, &shared->lock);
        }
        pthread_mutex_unlock(&shared->lock);
        (void)record_current(worker->id, "MUTEX_ATTEMPT", "shared_resource",
                             worker->priority);
        pthread_mutex_lock(&shared->lock);
        shared->waiter_attempting = 1;
        pthread_cond_broadcast(&shared->changed);
        pthread_mutex_unlock(&shared->lock);
        result = pthread_mutex_lock(&shared->resource);
        if (result != 0) {
            (void)record_current(worker->id, "WORKER_ERROR", "mutex_lock",
                                 worker->priority);
            return -1;
        }
        (void)record_current(worker->id, "MUTEX_ACQUIRED", "shared_resource",
                             worker->priority);
        pthread_mutex_unlock(&shared->resource);
        (void)record_current(worker->id, "MUTEX_RELEASED", "shared_resource",
                             worker->priority);
        return 0;
    }

    pthread_mutex_lock(&shared->lock);
    while (!shared->waiter_attempting && !g_stop_requested) {
        pthread_cond_wait(&shared->changed, &shared->lock);
    }
    pthread_mutex_unlock(&shared->lock);
    (void)record_current(worker->id, "CPU_START", "competing", worker->priority);
    result = cpu_work(worker->work_units);
    (void)record_current(worker->id,
                         result == 0 ? "CPU_COMPLETE" : "WORKER_ERROR",
                         "competing", worker->priority);
    return result;
}

static void *thread_worker(void *argument)
{
    struct worker *worker = (struct worker *)argument;
    int result = wait_for_gate(worker);

    if (result == 0) {
        result = run_worker_operation(worker);
    }
    if (result != 0) {
        (void)record_current(worker->id, "WORKER_ERROR", "execution", worker->priority);
    } else {
        (void)record_current(worker->id, "WORKER_COMPLETE", "ok", worker->priority);
    }
    return (void *)(intptr_t)(result != 0);
}

static int create_thread(struct worker *worker)
{
    pthread_attr_t attributes;
    int result;

    if (!validate_priority_policy(worker->priority, worker->policy)) {
        fprintf(stderr, "worker %s priority/policy is outside the safe supported range\n",
                worker->id);
        return -1;
    }
    if (configure_thread(&attributes, worker->policy, worker->priority) != 0) {
        return -1;
    }
    (void)record_event(worker->id, "WORKER_CREATE", "thread", worker->priority,
                       -1, worker->policy);
    result = pthread_create(&worker->thread, &attributes, thread_worker, worker);
    pthread_attr_destroy(&attributes);
    if (result != 0) {
        fprintf(stderr, "pthread_create %s: %s\n", worker->id, strerror(result));
        return -1;
    }
    worker->started = 1;
    return 0;
}

static int initialize_shared(struct shared_state *shared, int protocol)
{
    pthread_mutexattr_t attributes;
    int result;

    memset(shared, 0, sizeof(*shared));
    result = pthread_mutex_init(&shared->lock, NULL);
    if (result == 0) {
        result = pthread_cond_init(&shared->changed, NULL);
    }
    if (result != 0) {
        fprintf(stderr, "initializing worker synchronization: %s\n", strerror(result));
        return -1;
    }
    if (pthread_mutexattr_init(&attributes) != 0) {
        return -1;
    }
    result = pthread_mutexattr_setprotocol(&attributes, protocol);
    if (result == 0) {
        result = pthread_mutex_init(&shared->resource, &attributes);
    }
    pthread_mutexattr_destroy(&attributes);
    if (result != 0) {
        fprintf(stderr, "initializing workload mutex protocol: %s\n", strerror(result));
        return -1;
    }
    shared->protocol = protocol;
    return 0;
}

static int run_thread_workload(struct worker workers[WORKER_LIMIT], int mode,
                               int protocol)
{
    struct shared_state shared;
    int index;
    int failed = 0;
    int result;

    if (initialize_shared(&shared, protocol) != 0) {
        return 1;
    }
    for (index = 0; index < WORKER_LIMIT; ++index) {
        workers[index].shared = &shared;
        if (mode == 0) {
            workers[index].role = ROLE_CPU;
        }
        if (create_thread(&workers[index]) != 0) {
            failed = 1;
            break;
        }
    }
    pthread_mutex_lock(&shared.lock);
    if (failed) {
        shared.abort_workers = 1;
    } else {
        while (shared.ready_count < WORKER_LIMIT && !g_stop_requested) {
            pthread_cond_wait(&shared.changed, &shared.lock);
        }
        if (g_stop_requested) {
            shared.abort_workers = 1;
            failed = 1;
        } else {
            shared.release_workers = 1;
        }
    }
    pthread_cond_broadcast(&shared.changed);
    pthread_mutex_unlock(&shared.lock);
    for (index = 0; index < WORKER_LIMIT; ++index) {
        if (workers[index].started) {
            void *thread_result = NULL;

            result = pthread_join(workers[index].thread, &thread_result);
            if (result != 0 || (intptr_t)thread_result != 0) {
                failed = 1;
            }
        }
    }
    (void)record_current("engine", "WORKLOAD_COMPLETE",
                         failed ? "error" : "ok", -1);
    write_events();
    pthread_mutex_destroy(&shared.resource);
    pthread_cond_destroy(&shared.changed);
    pthread_mutex_destroy(&shared.lock);
    return failed || g_event_overflow ? 1 : 0;
}

static int schedule_command(int argc, char **argv)
{
    struct worker workers[WORKER_LIMIT];
    long priority;
    int index;

    if ((argc != 15 && argc != 17) || !safe_identifier(argv[2]) ||
        (argc == 17 && (strcmp(argv[15], "--pid-file") != 0 ||
                        !safe_file_name(argv[16])))) {
        fprintf(stderr, "usage: %s schedule run-id id priority policy units id priority policy units id priority policy units\n",
                argv[0]);
        return 2;
    }
    memset(workers, 0, sizeof(workers));
    (void)snprintf(g_run_id, sizeof(g_run_id), "%s", argv[2]);
    for (index = 0; index < WORKER_LIMIT; ++index) {
        int base = 3 + index * 4;
        if (!safe_identifier(argv[base]) ||
            parse_long(argv[base + 1], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX,
                       &priority) != 0 ||
            policy_from_text(argv[base + 2], &workers[index].policy) != 0 ||
            parse_long(argv[base + 3], 1, WORK_LIMIT,
                       &workers[index].work_units) != 0) {
            fprintf(stderr, "invalid worker configuration\n");
            return 2;
        }
        workers[index].priority = (int)priority;
        (void)snprintf(workers[index].id, sizeof(workers[index].id), "%s", argv[base]);
        if (!validate_priority_policy(workers[index].priority, workers[index].policy)) {
            fprintf(stderr, "worker priority/policy is not supported or safe\n");
            return 2;
        }
    }
    if (install_watchdog() != 0) {
        return 1;
    }
    if (argc == 17 && register_pid_file(argv[16]) != 0) {
        perror("register_pid_file");
        return 1;
    }
    (void)record_current("engine", "WORKLOAD_START", "scheduling", -1);
    index = run_thread_workload(workers, 0, PTHREAD_PRIO_NONE);
    alarm(0);
    return index;
}

static int mutex_command(int argc, char **argv)
{
    struct worker workers[WORKER_LIMIT];
    long low_units;
    long medium_units;
    int protocol;
    int index;

    if ((argc != 15 && argc != 17) || !safe_identifier(argv[2]) ||
        (argc == 17 && (strcmp(argv[15], "--pid-file") != 0 ||
                        !safe_file_name(argv[16])))) {
        fprintf(stderr, "usage: %s mutex run-id inherit|none low-id low-priority policy high-id high-priority policy medium-id medium-priority policy low-units medium-units\n",
                argv[0]);
        return 2;
    }
    if (strcmp(argv[3], "inherit") == 0) {
        protocol = PTHREAD_PRIO_INHERIT;
    } else if (strcmp(argv[3], "none") == 0) {
        protocol = PTHREAD_PRIO_NONE;
    } else {
        fprintf(stderr, "mutex protocol must be inherit or none\n");
        return 2;
    }
    memset(workers, 0, sizeof(workers));
    (void)snprintf(g_run_id, sizeof(g_run_id), "%s", argv[2]);
    for (index = 0; index < WORKER_LIMIT; ++index) {
        int base = 4 + index * 3;
        if (!safe_identifier(argv[base]) ||
            parse_long(argv[base + 1], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX,
                       &low_units) != 0 ||
            policy_from_text(argv[base + 2], &workers[index].policy) != 0) {
            fprintf(stderr, "invalid mutex worker configuration\n");
            return 2;
        }
        workers[index].priority = (int)low_units;
        (void)snprintf(workers[index].id, sizeof(workers[index].id), "%s", argv[base]);
        workers[index].role = index == 0 ? ROLE_HOLDER :
                              index == 1 ? ROLE_WAITER : ROLE_MEDIUM;
        if (!validate_priority_policy(workers[index].priority, workers[index].policy)) {
            fprintf(stderr, "worker priority/policy is not supported or safe\n");
            return 2;
        }
    }
    if (!(workers[0].priority < workers[2].priority &&
          workers[2].priority < workers[1].priority) ||
        workers[0].policy != workers[1].policy ||
        workers[0].policy != workers[2].policy ||
        parse_long(argv[13], 1, WORK_LIMIT, &low_units) != 0 ||
        parse_long(argv[14], 1, WORK_LIMIT, &medium_units) != 0) {
        fprintf(stderr, "mutex priorities must be low < medium < high and policies must match\n");
        return 2;
    }
    workers[0].work_units = low_units;
    workers[1].work_units = 1;
    workers[2].work_units = medium_units;
    if (install_watchdog() != 0) {
        return 1;
    }
    if (argc == 17 && register_pid_file(argv[16]) != 0) {
        perror("register_pid_file");
        return 1;
    }
    (void)record_current("engine", "WORKLOAD_START", "priority_inversion", -1);
    index = run_thread_workload(workers, 1, protocol);
    alarm(0);
    return index;
}

static int write_pid_file(const char *path)
{
    FILE *stream = fopen(path, "w");
    int failed;

    if (stream == NULL) {
        perror("opening workload pid file");
        return -1;
    }
    failed = fprintf(stream, "%ld\n", (long)getpid()) < 0;
    if (fclose(stream) != 0) {
        failed = 1;
    }
    return failed ? -1 : 0;
}

static int write_ready_file(const char *path, int channel_id)
{
    FILE *stream = fopen(path, "w");
    int failed;

    if (stream == NULL) {
        perror("opening workload ready file");
        return -1;
    }
    failed = fprintf(stream, "%ld %d\n", (long)getpid(), channel_id) < 0;
    if (fclose(stream) != 0) {
        failed = 1;
    }
    return failed ? -1 : 0;
}

static void remove_pid_file(void)
{
    if (g_pid_file != NULL && unlink(g_pid_file) == -1 && errno != ENOENT) {
        perror("removing workload pid file");
    }
}

struct ipc_medium_context {
    pthread_mutex_t lock;
    pthread_cond_t changed;
    int released;
    long units;
    int priority;
    int policy;
    const char *id;
};

static void *ipc_medium_worker(void *argument)
{
    struct ipc_medium_context *context = (struct ipc_medium_context *)argument;
    int result;

    (void)record_current(context->id, "WORKER_READY", "ipc_competitor",
                         context->priority);
    pthread_mutex_lock(&context->lock);
    while (!context->released && !g_stop_requested) {
        pthread_cond_wait(&context->changed, &context->lock);
    }
    pthread_mutex_unlock(&context->lock);
    (void)record_current(context->id, "WORKER_RELEASED", "ipc_competitor",
                         context->priority);
    (void)record_current(context->id, "CPU_START", "competing", context->priority);
    result = cpu_work(context->units);
    (void)record_current(context->id,
                         result == 0 ? "CPU_COMPLETE" : "WORKER_ERROR",
                         "competing", context->priority);
    (void)record_current(context->id,
                         result == 0 ? "WORKER_COMPLETE" : "WORKER_ERROR",
                         result == 0 ? "ok" : "execution", context->priority);
    return (void *)(intptr_t)(result != 0);
}

static int ipc_server_command(int argc, char **argv)
{
    struct ipc_request request;
    struct ipc_reply reply;
    struct _msg_info message_info;
    struct ipc_medium_context medium;
    pthread_attr_t attributes;
    pthread_t medium_thread;
    long server_priority;
    long client_priority;
    long medium_priority;
    long service_units;
    long medium_units;
    int server_policy;
    int client_policy;
    int medium_policy;
    int fixed_channel;
    int channel_id = -1;
    int created_medium = 0;
    int result = 1;
    rcvid_t receive_id;

    if (argc != 17 || !safe_identifier(argv[2]) ||
        !safe_identifier(argv[3]) || !safe_identifier(argv[6]) ||
        !safe_identifier(argv[9]) ||
        policy_from_text(argv[5], &server_policy) != 0 ||
        policy_from_text(argv[8], &client_policy) != 0 ||
        policy_from_text(argv[11], &medium_policy) != 0 ||
        parse_long(argv[4], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX, &server_priority) != 0 ||
        parse_long(argv[7], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX, &client_priority) != 0 ||
        parse_long(argv[10], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX, &medium_priority) != 0 ||
        parse_long(argv[13], 1, WORK_LIMIT, &service_units) != 0 ||
        parse_long(argv[14], 1, WORK_LIMIT, &medium_units) != 0 ||
        !safe_file_name(argv[15]) || !safe_file_name(argv[16])) {
        fprintf(stderr, "invalid ipc-server arguments\n");
        return 2;
    }
    if (strcmp(argv[12], "fixed") == 0) {
        fixed_channel = 1;
    } else if (strcmp(argv[12], "inherit") == 0) {
        fixed_channel = 0;
    } else {
        fprintf(stderr, "channel mode must be fixed or inherit\n");
        return 2;
    }
    if (!(server_priority < medium_priority && medium_priority < client_priority) ||
        !validate_priority_policy((int)server_priority, server_policy) ||
        !validate_priority_policy((int)client_priority, client_policy) ||
        !validate_priority_policy((int)medium_priority, medium_policy) ||
        server_policy != client_policy || server_policy != medium_policy ||
        !safe_file_name(argv[16])) {
        fprintf(stderr, "IPC priorities/policies are not supported or safely ordered\n");
        return 2;
    }
    (void)snprintf(g_run_id, sizeof(g_run_id), "%s", argv[2]);
    if (register_pid_file(argv[16]) != 0 ||
        install_watchdog() != 0 ||
        set_current_schedule(server_policy, (int)server_priority) != 0) {
        return 1;
    }
    (void)record_current("engine", "WORKLOAD_START", "message_inheritance", -1);
    (void)record_current(argv[3], "WORKER_CREATE", "ipc_server",
                         (int)server_priority);
    (void)record_current(argv[3], "SCHED_OBSERVED", "server_start",
                         (int)server_priority);
    memset(&medium, 0, sizeof(medium));
    medium.id = argv[9];
    medium.priority = (int)medium_priority;
    medium.policy = medium_policy;
    medium.units = medium_units;
    if (pthread_mutex_init(&medium.lock, NULL) != 0 ||
        pthread_cond_init(&medium.changed, NULL) != 0 ||
        configure_thread(&attributes, medium_policy, (int)medium_priority) != 0) {
        return 1;
    }
    (void)record_event(medium.id, "WORKER_CREATE", "thread", medium.priority,
                       -1, medium.policy);
    if (pthread_create(&medium_thread, &attributes, ipc_medium_worker, &medium) != 0) {
        pthread_attr_destroy(&attributes);
        return 1;
    }
    pthread_attr_destroy(&attributes);
    created_medium = 1;
    channel_id = ChannelCreate(_NTO_CHF_DISCONNECT |
                               (fixed_channel ? _NTO_CHF_FIXED_PRIORITY : 0));
    if (channel_id == -1) {
        perror("ChannelCreate");
        goto cleanup;
    }
    if (write_pid_file(g_pid_file) != 0 || write_ready_file(argv[15], channel_id) != 0) {
        goto cleanup;
    }
    printf("READY pid=%ld chid=%d\n", (long)getpid(), channel_id);
    fflush(stdout);
    receive_id = MsgReceive(channel_id, &request, sizeof(request), &message_info);
    if (receive_id == -1 || receive_id == 0 ||
        message_info.msglen != sizeof(request) ||
        message_info.srcmsglen != sizeof(request) ||
        request.magic != WORKLOAD_REQUEST_MAGIC ||
        request.value > INT32_MAX - 7) {
        fprintf(stderr, "IPC server received an invalid request\n");
        goto cleanup;
    }
    (void)record_current(argv[3], "MESSAGE_RECEIVED", "sync_request",
                         (int)server_priority);
    (void)record_current(argv[3], "SCHED_OBSERVED", "after_MsgReceive",
                         (int)server_priority);
    pthread_mutex_lock(&medium.lock);
    medium.released = 1;
    pthread_cond_broadcast(&medium.changed);
    pthread_mutex_unlock(&medium.lock);
    (void)record_current(argv[3], "CPU_START", "request_service",
                         (int)server_priority);
    if (cpu_work(service_units) != 0) {
        (void)record_current(argv[3], "WORKER_ERROR", "request_service",
                             (int)server_priority);
        goto cleanup;
    }
    (void)record_current(argv[3], "CPU_COMPLETE", "request_service",
                         (int)server_priority);
    reply.magic = WORKLOAD_REPLY_MAGIC;
    reply.value = request.value + 7;
    if (MsgReply(receive_id, EOK, &reply, sizeof(reply)) == -1) {
        perror("MsgReply");
        goto cleanup;
    }
    (void)record_current(argv[3], "MESSAGE_REPLY", "sync_reply",
                         (int)server_priority);
    result = 0;

cleanup:
    if (channel_id != -1) {
        ChannelDestroy(channel_id);
    }
    if (created_medium) {
        pthread_mutex_lock(&medium.lock);
        medium.released = 1;
        pthread_cond_broadcast(&medium.changed);
        pthread_mutex_unlock(&medium.lock);
        if (pthread_join(medium_thread, NULL) != 0) {
            result = 1;
        }
    }
    (void)record_current(argv[3], "WORKER_COMPLETE", result == 0 ? "ok" : "error",
                         (int)server_priority);
    (void)record_current("engine", "WORKLOAD_COMPLETE",
                         result == 0 ? "ok" : "error", -1);
    write_events();
    pthread_cond_destroy(&medium.changed);
    pthread_mutex_destroy(&medium.lock);
    alarm(0);
    return result || g_event_overflow ? 1 : 0;
}

static int ipc_client_command(int argc, char **argv)
{
    struct ipc_request request;
    struct ipc_reply reply;
    long priority;
    long server_pid;
    long channel_id;
    long value;
    int policy;
    int connection;
    int result = 1;

    if ((argc != 9 && argc != 11) || !safe_identifier(argv[2]) ||
        !safe_identifier(argv[3]) ||
        (argc == 11 && (strcmp(argv[9], "--pid-file") != 0 ||
                        !safe_file_name(argv[10]))) ||
        parse_long(argv[4], SAFE_PRIORITY_MIN, SAFE_PRIORITY_MAX, &priority) != 0 ||
        policy_from_text(argv[5], &policy) != 0 ||
        parse_long(argv[6], 1, LONG_MAX, &server_pid) != 0 ||
        parse_long(argv[7], 0, INT_MAX, &channel_id) != 0 ||
        parse_long(argv[8], INT32_MIN, INT32_MAX - 7, &value) != 0 ||
        !validate_priority_policy((int)priority, policy)) {
        fprintf(stderr, "usage: %s ipc-client run-id worker-id priority policy server-pid chid integer\n",
                argv[0]);
        return 2;
    }
    (void)snprintf(g_run_id, sizeof(g_run_id), "%s", argv[2]);
    if (install_watchdog() != 0 ||
        (argc == 11 && register_pid_file(argv[10]) != 0) ||
        set_current_schedule(policy, (int)priority) != 0) {
        return 1;
    }
    (void)record_current("engine", "WORKLOAD_START", "message_client", -1);
    (void)record_current(argv[3], "WORKER_CREATE", "ipc_client", (int)priority);
    (void)record_current(argv[3], "SCHED_OBSERVED", "client_start", (int)priority);
    connection = ConnectAttach(0, (pid_t)server_pid, (int)channel_id,
                               _NTO_SIDE_CHANNEL, 0);
    if (connection == -1) {
        perror("ConnectAttach");
        goto done;
    }
    request.magic = WORKLOAD_REQUEST_MAGIC;
    request.value = (int32_t)value;
    (void)record_current(argv[3], "IPC_SEND_ATTEMPT", "MsgSend", (int)priority);
    if (MsgSend(connection, &request, sizeof(request), &reply, sizeof(reply)) == -1) {
        perror("MsgSend");
        ConnectDetach(connection);
        goto done;
    }
    (void)record_current(argv[3], "IPC_COMPLETE", "MsgSend_reply", (int)priority);
    if (reply.magic != WORKLOAD_REPLY_MAGIC || reply.value != value + 7) {
        fprintf(stderr, "invalid IPC reply\n");
        ConnectDetach(connection);
        goto done;
    }
    printf("IPC_RESULT worker=%s input=%ld result=%d\n", argv[3], value, reply.value);
    if (ConnectDetach(connection) == -1) {
        perror("ConnectDetach");
        goto done;
    }
    (void)record_current(argv[3], "WORKER_COMPLETE", "ok", (int)priority);
    result = 0;

done:
    (void)record_current("engine", "WORKLOAD_COMPLETE",
                         result == 0 ? "ok" : "error", -1);
    write_events();
    alarm(0);
    return result || g_event_overflow ? 1 : 0;
}

int main(int argc, char **argv)
{
    if (argc > 1 && strcmp(argv[1], "schedule") == 0) {
        return schedule_command(argc, argv);
    }
    if (argc > 1 && strcmp(argv[1], "mutex") == 0) {
        return mutex_command(argc, argv);
    }
    if (argc > 1 && strcmp(argv[1], "ipc-server") == 0) {
        return ipc_server_command(argc, argv);
    }
    if (argc > 1 && strcmp(argv[1], "ipc-client") == 0) {
        return ipc_client_command(argc, argv);
    }
    fprintf(stderr, "usage: %s {schedule|mutex|ipc-server|ipc-client} ...\n", argv[0]);
    return 2;
}
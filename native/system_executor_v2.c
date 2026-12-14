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

#define MAX_WORKERS 8
#define MAX_ENDPOINTS 8
#define MAX_RESOURCES 4
#define MAX_INPUTS 8
#define MAX_OPERATIONS 16
#define MAX_TOTAL_OPERATIONS 64
#define MAX_EVENTS 2048
#define MAX_VALUES_PER_WORKER 16
#define MAX_SHARED_SLOTS 32
#define MAX_LINE 512
#define MAX_PLAN_BYTES 32768
#define ID_SIZE 32
#define EVENT_TEXT_SIZE 32
#define PRIORITY_MIN 10
#define PRIORITY_MAX 50
#define MAX_INPUT_END INT64_C(1000000)
#define MAX_WORK_UNITS 200000
#define MESSAGE_MAGIC UINT32_C(0x4b505632)

enum operation_type {
    OP_LOAD_INPUT,
    OP_SUM_RANGE,
    OP_SERIES_SUM,
    OP_ADD_VALUES,
    OP_BOUNDED_WORK,
    OP_IPC_SEND,
    OP_IPC_RECEIVE,
    OP_IPC_REPLY,
    OP_MUTEX_LOCK,
    OP_MUTEX_UNLOCK,
    OP_SHARED_ADD,
    OP_SHARED_LOAD,
    OP_PUBLISH_OUTPUT
};

struct input_range {
    char id[ID_SIZE];
    int64_t start;
    int64_t end;
};

struct operation {
    enum operation_type type;
    char a[ID_SIZE];
    char b[ID_SIZE];
    char c[ID_SIZE];
    uint64_t number;
};

struct worker_definition {
    char id[ID_SIZE];
    int priority;
    int policy;
    int dependency_count;
    char dependencies[MAX_WORKERS][ID_SIZE];
    int operation_count;
    struct operation operations[MAX_OPERATIONS];
    pthread_t thread;
    int done;
    int locked_resource;
    int pending_endpoint;
    rcvid_t pending_rcvid;
    int64_t pending_value;
    int pending_reply;
    int connection[MAX_ENDPOINTS];
};

struct endpoint_definition {
    char id[ID_SIZE];
    char server[ID_SIZE];
    int fixed_priority;
    int client_count;
    char clients[MAX_WORKERS][ID_SIZE];
    int channel_id;
};

struct resource_definition {
    char id[ID_SIZE];
    int inherit_priority;
    pthread_mutex_t mutex;
    int initialized;
};

struct plan {
    int duration_limit_ms;
    int event_capacity;
    int input_count;
    int worker_count;
    int endpoint_count;
    int resource_count;
    int total_operations;
    struct input_range inputs[MAX_INPUTS];
    struct worker_definition workers[MAX_WORKERS];
    struct endpoint_definition endpoints[MAX_ENDPOINTS];
    struct resource_definition resources[MAX_RESOURCES];
};

struct local_value {
    char id[ID_SIZE];
    int64_t value;
    int defined;
};

struct shared_slot {
    char resource_id[ID_SIZE];
    char slot_id[ID_SIZE];
    int64_t value;
    int defined;
};

struct event_record {
    char worker_id[ID_SIZE];
    char event[EVENT_TEXT_SIZE];
    char detail[ID_SIZE];
    char endpoint_id[ID_SIZE];
    char resource_id[ID_SIZE];
    uint64_t t_ns;
    uint64_t duration_ns;
    uint64_t value;
    int operation_index;
    int requested_priority;
    int actual_priority;
    int policy;
};

struct message_request {
    uint32_t magic;
    int64_t value;
};

struct message_reply {
    uint32_t magic;
    int32_t status;
    int64_t value;
};

static struct plan g_plan;
static pthread_mutex_t g_state_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_state_changed = PTHREAD_COND_INITIALIZER;
static pthread_mutex_t g_event_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_shared_slot_lock = PTHREAD_MUTEX_INITIALIZER;
static struct event_record g_events[MAX_EVENTS];
static struct shared_slot g_shared_slots[MAX_SHARED_SLOTS];
static int g_shared_slot_count;
static int g_event_count;
static int g_event_overflow;
static int g_ready_count;
static int g_release_workers;
static volatile sig_atomic_t g_stop_requested;
static volatile sig_atomic_t g_failed;
static uint64_t g_time_origin;
static const char *g_run_id;

static uint64_t monotonic_ns(void)
{
    struct timespec now;

    if (clock_gettime(CLOCK_MONOTONIC, &now) == -1) {
        return 0;
    }
    return (uint64_t)now.tv_sec * UINT64_C(1000000000) + (uint64_t)now.tv_nsec;
}

static int valid_identifier(const char *text)
{
    size_t index;
    size_t length = strlen(text);

    if (length == 0 || length >= ID_SIZE) {
        return 0;
    }
    for (index = 0; index < length; ++index) {
        char ch = text[index];
        if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
              (ch >= '0' && ch <= '9') || ch == '_' || ch == '-')) {
            return 0;
        }
    }
    return 1;
}

static int parse_signed(const char *text, int64_t minimum, int64_t maximum, int64_t *value)
{
    char *end = NULL;
    long long parsed;

    errno = 0;
    parsed = strtoll(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || parsed < minimum || parsed > maximum) {
        return -1;
    }
    *value = (int64_t)parsed;
    return 0;
}

static int parse_policy(const char *text)
{
    if (strcmp(text, "FIFO") == 0) {
        return SCHED_FIFO;
    }
    if (strcmp(text, "RR") == 0) {
        return SCHED_RR;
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

static const char *operation_name(enum operation_type operation)
{
    static const char *names[] = {
        "load_input", "sum_range", "arithmetic_series_sum", "add_values", "bounded_work",
        "ipc_send", "ipc_receive", "ipc_reply", "mutex_lock", "mutex_unlock",
        "shared_add", "shared_load", "publish_output"
    };
    return names[operation];
}

static int operation_type(const char *name, enum operation_type *operation)
{
    int index;
    for (index = 0; index <= OP_PUBLISH_OUTPUT; ++index) {
        if (strcmp(name, operation_name((enum operation_type)index)) == 0) {
            *operation = (enum operation_type)index;
            return 0;
        }
    }
    return -1;
}

static struct timespec realtime_deadline(unsigned int seconds)
{
    struct timespec deadline;

    (void)clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += seconds;
    return deadline;
}

static int split_tokens(char *line, char **tokens, int maximum)
{
    int count = 0;
    char *context = NULL;
    char *token = strtok_r(line, " \t\r\n", &context);
    while (token != NULL) {
        if (count >= maximum) {
            return -1;
        }
        tokens[count++] = token;
        token = strtok_r(NULL, " \t\r\n", &context);
    }
    return count;
}

static int read_tokens(FILE *stream, char *line, size_t line_size, char **tokens,
                       int maximum, int *bytes_read)
{
    int count;
    size_t length;

    if (fgets(line, (int)line_size, stream) == NULL) {
        return feof(stream) ? -1 : -2;
    }
    length = strlen(line);
    *bytes_read += (int)length;
    if (*bytes_read > MAX_PLAN_BYTES ||
        (length == line_size - 1 && line[length - 1] != '\n')) {
        return -2;
    }
    count = split_tokens(line, tokens, maximum);
    return count > 0 ? count : -2;
}

static int copy_id(char destination[ID_SIZE], const char *source)
{
    if (!valid_identifier(source)) {
        return -1;
    }
    (void)snprintf(destination, ID_SIZE, "%s", source);
    return 0;
}

static int find_input(const char *id)
{
    int index;
    for (index = 0; index < g_plan.input_count; ++index) {
        if (strcmp(g_plan.inputs[index].id, id) == 0) {
            return index;
        }
    }
    return -1;
}

static int find_worker(const char *id)
{
    int index;
    for (index = 0; index < g_plan.worker_count; ++index) {
        if (strcmp(g_plan.workers[index].id, id) == 0) {
            return index;
        }
    }
    return -1;
}

static int find_endpoint(const char *id)
{
    int index;
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        if (strcmp(g_plan.endpoints[index].id, id) == 0) {
            return index;
        }
    }
    return -1;
}

static int find_resource(const char *id)
{
    int index;
    for (index = 0; index < g_plan.resource_count; ++index) {
        if (strcmp(g_plan.resources[index].id, id) == 0) {
            return index;
        }
    }
    return -1;
}

static int globally_unique_id(const char *id)
{
    int found = 0;
    int index;

    for (index = 0; index < g_plan.input_count; ++index) {
        found += strcmp(g_plan.inputs[index].id, id) == 0;
    }
    for (index = 0; index < g_plan.worker_count; ++index) {
        found += strcmp(g_plan.workers[index].id, id) == 0;
    }
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        found += strcmp(g_plan.endpoints[index].id, id) == 0;
    }
    for (index = 0; index < g_plan.resource_count; ++index) {
        found += strcmp(g_plan.resources[index].id, id) == 0;
    }
    return found == 1;
}

static int parse_operation_line(FILE *stream, int *bytes_read, int worker_index, int operation_index)
{
    char line[MAX_LINE];
    char *tokens[16];
    int count = read_tokens(stream, line, sizeof(line), tokens, 16, bytes_read);
    struct worker_definition *worker = &g_plan.workers[worker_index];
    struct operation *operation = &worker->operations[operation_index];
    int expected = 0;
    int64_t number;

    if (count < 4 || strcmp(tokens[0], "OP") != 0 || strcmp(tokens[1], worker->id) != 0 ||
        operation_type(tokens[2], &operation->type) != 0) {
        return -1;
    }
    switch (operation->type) {
    case OP_LOAD_INPUT:
        expected = 6;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            (strcmp(tokens[4], "start") != 0 && strcmp(tokens[4], "end") != 0) ||
            copy_id(operation->b, tokens[4]) != 0 || copy_id(operation->c, tokens[5]) != 0) {
            return -1;
        }
        break;
    case OP_SUM_RANGE:
    case OP_SERIES_SUM:
        expected = 5;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            copy_id(operation->b, tokens[4]) != 0) {
            return -1;
        }
        break;
    case OP_ADD_VALUES:
        expected = 6;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            copy_id(operation->b, tokens[4]) != 0 || copy_id(operation->c, tokens[5]) != 0) {
            return -1;
        }
        break;
    case OP_BOUNDED_WORK:
        expected = 4;
        if (count != expected || parse_signed(tokens[3], 1, MAX_WORK_UNITS, &number) != 0) {
            return -1;
        }
        operation->number = (uint64_t)number;
        break;
    case OP_IPC_SEND:
    case OP_IPC_RECEIVE:
        expected = 5;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            copy_id(operation->b, tokens[4]) != 0) {
            return -1;
        }
        break;
    case OP_IPC_REPLY:
    case OP_MUTEX_LOCK:
    case OP_MUTEX_UNLOCK:
        expected = 4;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0) {
            return -1;
        }
        break;
    case OP_SHARED_ADD:
    case OP_SHARED_LOAD:
        expected = 6;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            copy_id(operation->b, tokens[4]) != 0 || copy_id(operation->c, tokens[5]) != 0) {
            return -1;
        }
        break;
    case OP_PUBLISH_OUTPUT:
        expected = 5;
        if (count != expected || copy_id(operation->a, tokens[3]) != 0 ||
            copy_id(operation->b, tokens[4]) != 0) {
            return -1;
        }
        break;
    }
    return count == expected ? 0 : -1;
}

static int parse_plan(void)
{
    FILE *stream;
    char line[MAX_LINE];
    char *tokens[24];
    int bytes_read = 0;
    int count;
    int index;
    int64_t number;

    stream = fopen("plan.kp2", "r");
    if (stream == NULL) {
        return -1;
    }
    count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
    if (count != 6 || strcmp(tokens[0], "KP2") != 0 ||
        parse_signed(tokens[1], 100, 20000, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.duration_limit_ms = (int)number;
    if (parse_signed(tokens[2], 1, MAX_INPUTS, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.input_count = (int)number;
    if (parse_signed(tokens[3], 1, MAX_WORKERS, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.worker_count = (int)number;
    if (parse_signed(tokens[4], 0, MAX_ENDPOINTS, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.endpoint_count = (int)number;
    if (parse_signed(tokens[5], 0, MAX_RESOURCES, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.resource_count = (int)number;

    count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
    if (count != 2 || strcmp(tokens[0], "EVENTS") != 0 ||
        parse_signed(tokens[1], 32, MAX_EVENTS, &number) != 0) {
        fclose(stream);
        return -1;
    }
    g_plan.event_capacity = (int)number;

    for (index = 0; index < g_plan.input_count; ++index) {
        struct input_range *input = &g_plan.inputs[index];
        int64_t sum;
        uint64_t count_items;
        uint64_t first_plus_last;
        count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
        if (count != 4 || strcmp(tokens[0], "INPUT") != 0 ||
            copy_id(input->id, tokens[1]) != 0 ||
            parse_signed(tokens[2], 0, MAX_INPUT_END, &input->start) != 0 ||
            parse_signed(tokens[3], input->start, MAX_INPUT_END, &input->end) != 0) {
            fclose(stream);
            return -1;
        }
        count_items = (uint64_t)(input->end - input->start + 1);
        first_plus_last = (uint64_t)(input->start + input->end);
        if ((first_plus_last != 0 && count_items > (uint64_t)INT64_MAX / first_plus_last)) {
            fclose(stream);
            return -1;
        }
        sum = (int64_t)(first_plus_last * count_items / 2);
        if (sum < 0 || !globally_unique_id(input->id)) {
            fclose(stream);
            return -1;
        }
    }

    for (index = 0; index < g_plan.resource_count; ++index) {
        struct resource_definition *resource = &g_plan.resources[index];
        count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
        if (count != 3 || strcmp(tokens[0], "RESOURCE") != 0 ||
            copy_id(resource->id, tokens[1]) != 0 ||
            (strcmp(tokens[2], "inherit") != 0 && strcmp(tokens[2], "none") != 0)) {
            fclose(stream);
            return -1;
        }
        resource->inherit_priority = strcmp(tokens[2], "inherit") == 0;
        if (!globally_unique_id(resource->id)) {
            fclose(stream);
            return -1;
        }
    }

    for (index = 0; index < g_plan.endpoint_count; ++index) {
        struct endpoint_definition *endpoint = &g_plan.endpoints[index];
        int client_index;
        int expected;
        count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
        if (count < 6 || strcmp(tokens[0], "ENDPOINT") != 0 ||
            copy_id(endpoint->id, tokens[1]) != 0 || copy_id(endpoint->server, tokens[2]) != 0 ||
            (strcmp(tokens[3], "inherit") != 0 && strcmp(tokens[3], "fixed_priority") != 0) ||
            parse_signed(tokens[4], 1, MAX_WORKERS, &number) != 0) {
            fclose(stream);
            return -1;
        }
        endpoint->fixed_priority = strcmp(tokens[3], "fixed_priority") == 0;
        endpoint->client_count = (int)number;
        expected = 5 + endpoint->client_count;
        if (count != expected) {
            fclose(stream);
            return -1;
        }
        for (client_index = 0; client_index < endpoint->client_count; ++client_index) {
            if (copy_id(endpoint->clients[client_index], tokens[5 + client_index]) != 0) {
                fclose(stream);
                return -1;
            }
        }
        if (!globally_unique_id(endpoint->id)) {
            fclose(stream);
            return -1;
        }
    }

    for (index = 0; index < g_plan.worker_count; ++index) {
        struct worker_definition *worker = &g_plan.workers[index];
        int dependency_index;
        int expected;
        int operation_index;
        count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
        if (count < 6 || strcmp(tokens[0], "WORKER") != 0 ||
            copy_id(worker->id, tokens[1]) != 0 ||
            parse_signed(tokens[2], PRIORITY_MIN, PRIORITY_MAX, &number) != 0) {
            fclose(stream);
            return -1;
        }
        worker->priority = (int)number;
        worker->policy = parse_policy(tokens[3]);
        if (worker->policy == -1 || parse_signed(tokens[4], 0, MAX_WORKERS, &number) != 0) {
            fclose(stream);
            return -1;
        }
        worker->dependency_count = (int)number;
        expected = 6 + worker->dependency_count;
        if (count != expected || parse_signed(tokens[5 + worker->dependency_count], 1,
                                              MAX_OPERATIONS, &number) != 0) {
            fclose(stream);
            return -1;
        }
        worker->operation_count = (int)number;
        for (dependency_index = 0; dependency_index < worker->dependency_count; ++dependency_index) {
            if (copy_id(worker->dependencies[dependency_index], tokens[5 + dependency_index]) != 0) {
                fclose(stream);
                return -1;
            }
        }
        for (operation_index = 0; operation_index < worker->operation_count; ++operation_index) {
            if (parse_operation_line(stream, &bytes_read, index, operation_index) != 0) {
                fclose(stream);
                return -1;
            }
            ++g_plan.total_operations;
        }
        if (!globally_unique_id(worker->id)) {
            fclose(stream);
            return -1;
        }
    }
    count = read_tokens(stream, line, sizeof(line), tokens, 24, &bytes_read);
    if (count != -1) {
        fclose(stream);
        return -1;
    }
    count = ferror(stream);
    if (fclose(stream) != 0 || count || g_plan.total_operations > MAX_TOTAL_OPERATIONS) {
        return -1;
    }
    return 0;
}

static int dependency_visit(int worker_index, int *active, int *complete)
{
    struct worker_definition *worker = &g_plan.workers[worker_index];
    int index;

    if (active[worker_index]) {
        return -1;
    }
    if (complete[worker_index]) {
        return 0;
    }
    active[worker_index] = 1;
    for (index = 0; index < worker->dependency_count; ++index) {
        int dependency = find_worker(worker->dependencies[index]);
        if (dependency < 0 || dependency == worker_index ||
            dependency_visit(dependency, active, complete) != 0) {
            return -1;
        }
    }
    active[worker_index] = 0;
    complete[worker_index] = 1;
    return 0;
}

static int endpoint_has_client(const struct endpoint_definition *endpoint, const char *worker_id)
{
    int index;
    for (index = 0; index < endpoint->client_count; ++index) {
        if (strcmp(endpoint->clients[index], worker_id) == 0) {
            return 1;
        }
    }
    return 0;
}

static int validate_plan(void)
{
    int active[MAX_WORKERS] = {0};
    int complete[MAX_WORKERS] = {0};
    int sends[MAX_ENDPOINTS] = {0};
    int receives[MAX_ENDPOINTS] = {0};
    int index;

    for (index = 0; index < g_plan.worker_count; ++index) {
        if (dependency_visit(index, active, complete) != 0) {
            return -1;
        }
    }
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        struct endpoint_definition *endpoint = &g_plan.endpoints[index];
        int client_index;
        if (find_worker(endpoint->server) < 0) {
            return -1;
        }
        for (client_index = 0; client_index < endpoint->client_count; ++client_index) {
            int previous;
            if (find_worker(endpoint->clients[client_index]) < 0 ||
                strcmp(endpoint->server, endpoint->clients[client_index]) == 0) {
                return -1;
            }
            for (previous = 0; previous < client_index; ++previous) {
                if (strcmp(endpoint->clients[previous], endpoint->clients[client_index]) == 0) {
                    return -1;
                }
            }
        }
    }
    for (index = 0; index < g_plan.worker_count; ++index) {
        struct worker_definition *worker = &g_plan.workers[index];
        int locked_resource = -1;
        int op_index;
        int minimum = sched_get_priority_min(worker->policy);
        int maximum = sched_get_priority_max(worker->policy);
        if (minimum == -1 || maximum == -1 || worker->priority < minimum || worker->priority > maximum) {
            return -1;
        }
        for (op_index = 0; op_index < worker->operation_count; ++op_index) {
            struct operation *operation = &worker->operations[op_index];
            int endpoint_index;
            int resource_index;
            if (locked_resource != -1 && operation->type != OP_SHARED_ADD &&
                operation->type != OP_SHARED_LOAD && operation->type != OP_MUTEX_UNLOCK) {
                return -1;
            }
            if (operation->type == OP_LOAD_INPUT || operation->type == OP_SUM_RANGE ||
                operation->type == OP_SERIES_SUM) {
                if (find_input(operation->a) < 0) {
                    return -1;
                }
            }
            if (operation->type == OP_IPC_SEND || operation->type == OP_IPC_RECEIVE ||
                operation->type == OP_IPC_REPLY) {
                endpoint_index = find_endpoint(operation->a);
                if (endpoint_index < 0) {
                    return -1;
                }
                if (operation->type == OP_IPC_SEND) {
                    if (!endpoint_has_client(&g_plan.endpoints[endpoint_index], worker->id)) {
                        return -1;
                    }
                    ++sends[endpoint_index];
                } else {
                    if (strcmp(g_plan.endpoints[endpoint_index].server, worker->id) != 0) {
                        return -1;
                    }
                    if (operation->type == OP_IPC_RECEIVE) {
                        ++receives[endpoint_index];
                    }
                }
            }
            if (operation->type == OP_MUTEX_LOCK || operation->type == OP_MUTEX_UNLOCK ||
                operation->type == OP_SHARED_ADD || operation->type == OP_SHARED_LOAD) {
                resource_index = find_resource(operation->a);
                if (resource_index < 0) {
                    return -1;
                }
                if (operation->type == OP_MUTEX_LOCK) {
                    if (locked_resource != -1) {
                        return -1;
                    }
                    locked_resource = resource_index;
                } else if (operation->type == OP_MUTEX_UNLOCK) {
                    if (locked_resource != resource_index) {
                        return -1;
                    }
                    locked_resource = -1;
                } else if (locked_resource != resource_index) {
                    return -1;
                }
            }
        }
        if (locked_resource != -1) {
            return -1;
        }
    }
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        if (sends[index] == 0 || receives[index] < sends[index]) {
            return -1;
        }
    }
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
    unsigned int seconds = (unsigned int)((g_plan.duration_limit_ms + 999) / 1000);

    memset(&action, 0, sizeof(action));
    action.sa_handler = watchdog_handler;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) == -1) {
        return -1;
    }
    alarm(seconds);
    return 0;
}

static int write_pid_file(void)
{
    FILE *stream = fopen("workload.pid", "w");
    int failed;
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
    (void)unlink("workload.pid");
}

static int record_event(const char *worker_id, const char *event, const char *detail,
                        int operation_index, uint64_t value, uint64_t duration_ns,
                        const char *endpoint_id, const char *resource_id,
                        int requested_priority, int policy)
{
    struct event_record *record;
    struct sched_param parameters;
    int actual_priority = -1;
    int actual_policy = -1;
    uint64_t now;

    if (pthread_getschedparam(pthread_self(), &actual_policy, &parameters) == 0) {
        actual_priority = parameters.sched_curpriority;
    }
    pthread_mutex_lock(&g_event_lock);
    if (g_event_count >= g_plan.event_capacity || g_event_count >= MAX_EVENTS) {
        g_event_overflow = 1;
        pthread_mutex_unlock(&g_event_lock);
        return -1;
    }
    record = &g_events[g_event_count++];
    memset(record, 0, sizeof(*record));
    (void)snprintf(record->worker_id, sizeof(record->worker_id), "%s", worker_id);
    (void)snprintf(record->event, sizeof(record->event), "%s", event);
    (void)snprintf(record->detail, sizeof(record->detail), "%s", detail);
    (void)snprintf(record->endpoint_id, sizeof(record->endpoint_id), "%s",
                   endpoint_id == NULL ? "" : endpoint_id);
    (void)snprintf(record->resource_id, sizeof(record->resource_id), "%s",
                   resource_id == NULL ? "" : resource_id);
    now = monotonic_ns();
    record->t_ns = now >= g_time_origin ? now - g_time_origin : 0;
    record->value = value;
    record->duration_ns = duration_ns;
    record->operation_index = operation_index;
    record->requested_priority = requested_priority;
    record->actual_priority = actual_priority;
    record->policy = actual_policy < 0 ? policy : actual_policy;
    pthread_mutex_unlock(&g_event_lock);
    return 0;
}

static void emit_event(const struct event_record *event)
{
    (void)printf("{\"schema_version\":2,\"record_type\":\"event\","
                 "\"run_id\":\"%s\",\"worker_id\":\"%s\","
                 "\"operation_index\":%d,\"event\":\"%s\",\"detail\":\"%s\","
                 "\"value\":%llu,\"t_ns\":%llu,\"duration_ns\":%llu,"
                 "\"requested_priority\":%d,\"actual_priority\":%d,"
                 "\"policy\":\"%s\",\"endpoint_id\":\"%s\",\"resource_id\":\"%s\"}\n",
                 g_run_id, event->worker_id, event->operation_index, event->event, event->detail,
                 (unsigned long long)event->value, (unsigned long long)event->t_ns,
                 (unsigned long long)event->duration_ns, event->requested_priority,
                 event->actual_priority, policy_name(event->policy), event->endpoint_id,
                 event->resource_id);
}

static void emit_events(void)
{
    int index;
    int count;
    pthread_mutex_lock(&g_event_lock);
    count = g_event_count;
    for (index = 1; index < count; ++index) {
        emit_event(&g_events[index]);
    }
    (void)printf("{\"schema_version\":2,\"record_type\":\"summary\","
                 "\"run_id\":\"%s\",\"event_count\":%d,\"event_overflow\":%s,"
                 "\"worker_count\":%d,\"endpoint_count\":%d,\"resource_count\":%d,"
                 "\"exit_status\":%d}\n",
                 g_run_id, count, g_event_overflow ? "true" : "false", g_plan.worker_count,
                 g_plan.endpoint_count, g_plan.resource_count,
                 g_failed || g_stop_requested || g_event_overflow ? 1 : 0);
    (void)fflush(stdout);
    pthread_mutex_unlock(&g_event_lock);
}

static int record_worker_event(struct worker_definition *worker, const char *event,
                               const char *detail, int operation_index, uint64_t value,
                               uint64_t duration_ns, const char *endpoint_id,
                               const char *resource_id)
{
    return record_event(worker->id, event, detail, operation_index, value, duration_ns,
                        endpoint_id, resource_id, worker->priority, worker->policy);
}

static int local_find(struct local_value *values, int count, const char *id)
{
    int index;
    for (index = 0; index < count; ++index) {
        if (strcmp(values[index].id, id) == 0) {
            return index;
        }
    }
    return -1;
}

static int local_get(struct local_value *values, int count, const char *id, int64_t *value)
{
    int index = local_find(values, count, id);
    if (index < 0 || !values[index].defined) {
        return -1;
    }
    *value = values[index].value;
    return 0;
}

static int local_set(struct local_value *values, int *count, const char *id, int64_t value)
{
    if (*count >= MAX_VALUES_PER_WORKER || local_find(values, *count, id) >= 0) {
        return -1;
    }
    (void)snprintf(values[*count].id, sizeof(values[*count].id), "%s", id);
    values[*count].value = value;
    values[*count].defined = 1;
    ++*count;
    return 0;
}

static int shared_slot_find(const char *resource_id, const char *slot_id, int create)
{
    int index;
    for (index = 0; index < g_shared_slot_count; ++index) {
        if (strcmp(g_shared_slots[index].resource_id, resource_id) == 0 &&
            strcmp(g_shared_slots[index].slot_id, slot_id) == 0) {
            return index;
        }
    }
    if (!create || g_shared_slot_count >= MAX_SHARED_SLOTS) {
        return -1;
    }
    index = g_shared_slot_count++;
    memset(&g_shared_slots[index], 0, sizeof(g_shared_slots[index]));
    (void)snprintf(g_shared_slots[index].resource_id, ID_SIZE, "%s", resource_id);
    (void)snprintf(g_shared_slots[index].slot_id, ID_SIZE, "%s", slot_id);
    return index;
}

static int set_worker_failure(struct worker_definition *worker, const char *detail,
                              int operation_index)
{
    g_failed = 1;
    (void)record_worker_event(worker, "OPERATION_ERROR", detail, operation_index, 0, 0, NULL, NULL);
    pthread_mutex_lock(&g_state_lock);
    pthread_cond_broadcast(&g_state_changed);
    pthread_mutex_unlock(&g_state_lock);
    return -1;
}

static int execute_operation(struct worker_definition *worker, struct local_value *values,
                             int *value_count, struct operation *operation, int operation_index)
{
    int64_t left;
    int64_t right;
    uint64_t started;
    int input_index;
    int endpoint_index;
    int resource_index;
    int slot_index;
    int result;

    (void)record_worker_event(worker, "OP_START", operation_name(operation->type),
                              operation_index, 0, 0, NULL, NULL);
    switch (operation->type) {
    case OP_LOAD_INPUT:
        input_index = find_input(operation->a);
        if (input_index < 0) {
            return set_worker_failure(worker, "unknown_input", operation_index);
        }
        left = strcmp(operation->b, "start") == 0 ? g_plan.inputs[input_index].start :
                                                     g_plan.inputs[input_index].end;
        result = local_set(values, value_count, operation->c, left);
        if (result != 0) {
            return set_worker_failure(worker, "value_definition", operation_index);
        }
        break;
    case OP_SUM_RANGE:
    case OP_SERIES_SUM:
        input_index = find_input(operation->a);
        if (input_index < 0) {
            return set_worker_failure(worker, "unknown_input", operation_index);
        }
        started = monotonic_ns();
        (void)record_worker_event(worker, "CPU_START", operation_name(operation->type),
                                  operation_index, (uint64_t)g_plan.inputs[input_index].end -
                                  (uint64_t)g_plan.inputs[input_index].start + 1, 0, NULL, NULL);
        if (operation->type == OP_SUM_RANGE) {
            uint64_t total = 0;
            int64_t value;
            for (value = g_plan.inputs[input_index].start;
                 value <= g_plan.inputs[input_index].end; ++value) {
                total += (uint64_t)value;
                if ((value & INT64_C(4095)) == 0 && g_stop_requested) {
                    return set_worker_failure(worker, "watchdog", operation_index);
                }
            }
            left = (int64_t)total;
        } else {
            uint64_t count_items = (uint64_t)(g_plan.inputs[input_index].end -
                                               g_plan.inputs[input_index].start + 1);
            uint64_t pair = (uint64_t)(g_plan.inputs[input_index].start +
                                       g_plan.inputs[input_index].end);
            if ((count_items & 1U) == 0) {
                count_items /= 2;
            } else {
                pair /= 2;
            }
            left = (int64_t)(pair * count_items);
        }
        (void)record_worker_event(worker, "CPU_COMPLETE", operation_name(operation->type),
                                  operation_index, (uint64_t)left, monotonic_ns() - started,
                                  NULL, NULL);
        if (left < 0 || local_set(values, value_count, operation->b, left) != 0) {
            return set_worker_failure(worker, "range_result", operation_index);
        }
        break;
    case OP_ADD_VALUES:
        if (local_get(values, *value_count, operation->a, &left) != 0 ||
            local_get(values, *value_count, operation->b, &right) != 0 || left < 0 || right < 0 ||
            left > INT64_MAX - right ||
            local_set(values, value_count, operation->c, left + right) != 0) {
            return set_worker_failure(worker, "invalid_add", operation_index);
        }
        break;
    case OP_BOUNDED_WORK: {
        volatile uint64_t sink = 0;
        uint64_t index;
        started = monotonic_ns();
        (void)record_worker_event(worker, "CPU_START", operation_name(operation->type),
                                  operation_index, operation->number, 0, NULL, NULL);
        for (index = 0; index < operation->number; ++index) {
            sink += (index ^ UINT64_C(0x5a5a));
            if ((index & UINT64_C(4095)) == 0 && g_stop_requested) {
                return set_worker_failure(worker, "watchdog", operation_index);
            }
        }
        (void)sink;
        (void)record_worker_event(worker, "CPU_COMPLETE", operation_name(operation->type),
                                  operation_index, operation->number, monotonic_ns() - started,
                                  NULL, NULL);
        break;
    }
    case OP_IPC_SEND: {
        struct message_request request;
        struct message_reply response;
        endpoint_index = find_endpoint(operation->a);
        if (endpoint_index < 0 || local_get(values, *value_count, operation->b, &left) != 0 ||
            left < 0 || worker->connection[endpoint_index] == -1) {
            return set_worker_failure(worker, "invalid_ipc_send", operation_index);
        }
        request.magic = MESSAGE_MAGIC;
        request.value = left;
        (void)record_worker_event(worker, "IPC_SEND_ATTEMPT", "native_msgsend", operation_index,
                                  (uint64_t)left, 0, operation->a, NULL);
        result = MsgSend(worker->connection[endpoint_index], &request, sizeof(request),
                         &response, sizeof(response));
        if (result == -1 || response.magic != MESSAGE_MAGIC || response.status != 0 ||
            response.value != left) {
            return set_worker_failure(worker, "ipc_reply_mismatch", operation_index);
        }
        (void)record_worker_event(worker, "IPC_COMPLETE", "native_reply_verified", operation_index,
                                  (uint64_t)response.value, 0, operation->a, NULL);
        break;
    }
    case OP_IPC_RECEIVE: {
        struct message_request request;
        rcvid_t receive_id;
        endpoint_index = find_endpoint(operation->a);
        if (endpoint_index < 0 || worker->pending_reply) {
            return set_worker_failure(worker, "invalid_ipc_receive", operation_index);
        }
        memset(&request, 0, sizeof(request));
        receive_id = MsgReceive(g_plan.endpoints[endpoint_index].channel_id, &request,
                                sizeof(request), NULL);
        if (receive_id == -1 || request.magic != MESSAGE_MAGIC || request.value < 0 ||
            local_set(values, value_count, operation->b, request.value) != 0) {
            return set_worker_failure(worker, "invalid_native_message", operation_index);
        }
        worker->pending_reply = 1;
        worker->pending_endpoint = endpoint_index;
        worker->pending_rcvid = receive_id;
        worker->pending_value = request.value;
        (void)record_worker_event(worker, "MESSAGE_RECEIVED", "native_msgreceive", operation_index,
                                  (uint64_t)request.value, 0, operation->a, NULL);
        break;
    }
    case OP_IPC_REPLY: {
        struct message_reply response;
        endpoint_index = find_endpoint(operation->a);
        if (endpoint_index < 0 || !worker->pending_reply || worker->pending_endpoint != endpoint_index) {
            return set_worker_failure(worker, "no_matching_request", operation_index);
        }
        response.magic = MESSAGE_MAGIC;
        response.status = 0;
        response.value = worker->pending_value;
        if (MsgReply(worker->pending_rcvid, EOK, &response, sizeof(response)) == -1) {
            return set_worker_failure(worker, "native_msgreply_failed", operation_index);
        }
        worker->pending_reply = 0;
        (void)record_worker_event(worker, "MESSAGE_REPLY", "native_msgreply", operation_index,
                                  (uint64_t)response.value, 0, operation->a, NULL);
        break;
    }
    case OP_MUTEX_LOCK:
        resource_index = find_resource(operation->a);
        if (resource_index < 0 || worker->locked_resource != -1) {
            return set_worker_failure(worker, "invalid_mutex_lock", operation_index);
        }
        (void)record_worker_event(worker, "MUTEX_ATTEMPT", "pthread_mutex_lock", operation_index,
                                  0, 0, NULL, operation->a);
        result = pthread_mutex_lock(&g_plan.resources[resource_index].mutex);
        if (result != 0) {
            return set_worker_failure(worker, "pthread_mutex_lock_failed", operation_index);
        }
        worker->locked_resource = resource_index;
        (void)record_worker_event(worker, "MUTEX_ACQUIRED", "pthread_mutex_lock", operation_index,
                                  0, 0, NULL, operation->a);
        break;
    case OP_MUTEX_UNLOCK:
        resource_index = find_resource(operation->a);
        if (resource_index < 0 || worker->locked_resource != resource_index) {
            return set_worker_failure(worker, "invalid_mutex_unlock", operation_index);
        }
        result = pthread_mutex_unlock(&g_plan.resources[resource_index].mutex);
        if (result != 0) {
            return set_worker_failure(worker, "pthread_mutex_unlock_failed", operation_index);
        }
        worker->locked_resource = -1;
        (void)record_worker_event(worker, "MUTEX_RELEASED", "pthread_mutex_unlock", operation_index,
                                  0, 0, NULL, operation->a);
        break;
    case OP_SHARED_ADD:
        resource_index = find_resource(operation->a);
        if (resource_index < 0 || worker->locked_resource != resource_index ||
            local_get(values, *value_count, operation->c, &left) != 0 || left < 0) {
            return set_worker_failure(worker, "invalid_shared_add", operation_index);
        }
        pthread_mutex_lock(&g_shared_slot_lock);
        slot_index = shared_slot_find(operation->a, operation->b, 1);
        if (slot_index < 0 || (g_shared_slots[slot_index].defined &&
                              g_shared_slots[slot_index].value > INT64_MAX - left)) {
            pthread_mutex_unlock(&g_shared_slot_lock);
            return set_worker_failure(worker, "shared_add_overflow", operation_index);
        }
        g_shared_slots[slot_index].value += left;
        g_shared_slots[slot_index].defined = 1;
        (void)record_worker_event(worker, "RESOURCE_UPDATE", operation->b, operation_index,
                                  (uint64_t)left, 0, NULL, operation->a);
        pthread_mutex_unlock(&g_shared_slot_lock);
        break;
    case OP_SHARED_LOAD:
        resource_index = find_resource(operation->a);
        if (resource_index < 0 || worker->locked_resource != resource_index) {
            return set_worker_failure(worker, "invalid_shared_load", operation_index);
        }
        pthread_mutex_lock(&g_shared_slot_lock);
        slot_index = shared_slot_find(operation->a, operation->b, 0);
        if (slot_index < 0 || !g_shared_slots[slot_index].defined ||
            local_set(values, value_count, operation->c, g_shared_slots[slot_index].value) != 0) {
            pthread_mutex_unlock(&g_shared_slot_lock);
            return set_worker_failure(worker, "undefined_shared_slot", operation_index);
        }
        pthread_mutex_unlock(&g_shared_slot_lock);
        break;
    case OP_PUBLISH_OUTPUT:
        if (local_get(values, *value_count, operation->b, &left) != 0 || left < 0) {
            return set_worker_failure(worker, "undefined_output_value", operation_index);
        }
        (void)record_worker_event(worker, "FUNCTIONAL_OUTPUT", operation->a, operation_index,
                                  (uint64_t)left, 0, NULL, NULL);
        break;
    }
    (void)record_worker_event(worker, "OP_COMPLETE", operation_name(operation->type),
                              operation_index, 0, 0, NULL, NULL);
    return 0;
}

static int worker_start_gate(struct worker_definition *worker)
{
    int result = 0;
    struct timespec deadline = realtime_deadline(10);

    (void)record_worker_event(worker, "WORKER_READY", "common_barrier", -1, 0, 0, NULL, NULL);
    (void)record_worker_event(worker, "SCHED_OBSERVED", policy_name(worker->policy), -1,
                              0, 0, NULL, NULL);
    pthread_mutex_lock(&g_state_lock);
    ++g_ready_count;
    pthread_cond_broadcast(&g_state_changed);
    while (!g_release_workers && !g_failed && !g_stop_requested && result == 0) {
        result = pthread_cond_timedwait(&g_state_changed, &g_state_lock, &deadline);
    }
    pthread_mutex_unlock(&g_state_lock);
    if (result != 0 || g_failed || g_stop_requested) {
        return -1;
    }
    (void)record_worker_event(worker, "WORKER_RELEASED", "common_barrier", -1, 0, 0, NULL, NULL);
    return 0;
}

static int worker_wait_dependencies(struct worker_definition *worker)
{
    int index;
    int wait_result = 0;
    struct timespec deadline = realtime_deadline(20);

    if (worker->dependency_count == 0) {
        return 0;
    }
    (void)record_worker_event(worker, "DEPENDENCY_WAIT", "worker_completion", -1,
                              (uint64_t)worker->dependency_count, 0, NULL, NULL);
    pthread_mutex_lock(&g_state_lock);
    for (;;) {
        int all_done = 1;
        for (index = 0; index < worker->dependency_count; ++index) {
            int dependency = find_worker(worker->dependencies[index]);
            if (dependency < 0 || !g_plan.workers[dependency].done) {
                all_done = 0;
                break;
            }
        }
        if (all_done) {
            break;
        }
        if (g_failed || g_stop_requested) {
            pthread_mutex_unlock(&g_state_lock);
            return -1;
        }
        wait_result = pthread_cond_timedwait(&g_state_changed, &g_state_lock, &deadline);
        if (wait_result != 0) {
            pthread_mutex_unlock(&g_state_lock);
            return -1;
        }
    }
    pthread_mutex_unlock(&g_state_lock);
    return 0;
}

static void *worker_main(void *argument)
{
    struct worker_definition *worker = (struct worker_definition *)argument;
    struct local_value values[MAX_VALUES_PER_WORKER];
    int value_count = 0;
    int index;
    int status = 0;

    memset(values, 0, sizeof(values));
    worker->locked_resource = -1;
    worker->pending_reply = 0;
    if (worker_start_gate(worker) != 0 || worker_wait_dependencies(worker) != 0) {
        status = -1;
    }
    for (index = 0; status == 0 && index < worker->operation_count; ++index) {
        if (g_stop_requested || execute_operation(worker, values, &value_count,
                &worker->operations[index], index) != 0) {
            status = -1;
        }
    }
    if (worker->locked_resource != -1) {
        (void)pthread_mutex_unlock(&g_plan.resources[worker->locked_resource].mutex);
        worker->locked_resource = -1;
        status = -1;
    }
    if (status == 0) {
        (void)record_worker_event(worker, "WORKER_COMPLETE", "ok", -1, 0, 0, NULL, NULL);
    } else if (!g_failed && !g_stop_requested) {
        (void)record_worker_event(worker, "WORKER_ERROR", "worker_interrupted", -1, 0, 0, NULL, NULL);
        g_failed = 1;
    }
    pthread_mutex_lock(&g_state_lock);
    worker->done = 1;
    pthread_cond_broadcast(&g_state_changed);
    pthread_mutex_unlock(&g_state_lock);
    return (void *)(intptr_t)(status != 0);
}

static int create_worker(struct worker_definition *worker)
{
    pthread_attr_t attributes;
    struct sched_param parameters;
    int result;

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
        (void)record_event(worker->id, "WORKER_CREATE", policy_name(worker->policy), -1,
                           (uint64_t)worker->priority, 0, NULL, NULL,
                           worker->priority, worker->policy);
        result = pthread_create(&worker->thread, &attributes, worker_main, worker);
    }
    (void)pthread_attr_destroy(&attributes);
    return result;
}

static int initialize_resources(void)
{
    int index;
    for (index = 0; index < g_plan.resource_count; ++index) {
        pthread_mutexattr_t attributes;
        int attributes_ready = 0;
        int result = pthread_mutexattr_init(&attributes);
        if (result == 0) {
            attributes_ready = 1;
        }
        if (result == 0 && g_plan.resources[index].inherit_priority) {
            result = pthread_mutexattr_setprotocol(&attributes, PTHREAD_PRIO_INHERIT);
        } else if (result == 0) {
            result = pthread_mutexattr_setprotocol(&attributes, PTHREAD_PRIO_NONE);
        }
        if (result == 0) {
            result = pthread_mutex_init(&g_plan.resources[index].mutex, &attributes);
        }
        if (attributes_ready) {
            (void)pthread_mutexattr_destroy(&attributes);
        }
        if (result != 0) {
            return -1;
        }
        g_plan.resources[index].initialized = 1;
        (void)record_event("engine", "RESOURCE_CONFIGURED",
                           g_plan.resources[index].inherit_priority ? "PTHREAD_PRIO_INHERIT" :
                                                                      "PTHREAD_PRIO_NONE",
                           -1, 1, 0, NULL, g_plan.resources[index].id, -1, -1);
    }
    return 0;
}

static int initialize_endpoints(void)
{
    int index;
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        struct endpoint_definition *endpoint = &g_plan.endpoints[index];
        int flags = endpoint->fixed_priority ? _NTO_CHF_FIXED_PRIORITY : 0;
        endpoint->channel_id = ChannelCreate(flags);
        if (endpoint->channel_id == -1) {
            return -1;
        }
        (void)record_event("engine", "CHANNEL_CREATED",
                           endpoint->fixed_priority ? "fixed_priority" : "message_inheritance",
                           -1, (uint64_t)endpoint->channel_id, 0, endpoint->id, NULL, -1, -1);
        for (int client_index = 0; client_index < endpoint->client_count; ++client_index) {
            int worker_index = find_worker(endpoint->clients[client_index]);
            int connection;
            if (worker_index < 0) {
                return -1;
            }
            connection = ConnectAttach(0, getpid(), endpoint->channel_id, _NTO_SIDE_CHANNEL, 0);
            if (connection == -1) {
                return -1;
            }
            g_plan.workers[worker_index].connection[index] = connection;
        }
    }
    return 0;
}

static void cleanup_native_resources(void)
{
    int index;
    for (index = 0; index < g_plan.worker_count; ++index) {
        int endpoint_index;
        for (endpoint_index = 0; endpoint_index < g_plan.endpoint_count; ++endpoint_index) {
            if (g_plan.workers[index].connection[endpoint_index] != -1) {
                (void)ConnectDetach(g_plan.workers[index].connection[endpoint_index]);
                g_plan.workers[index].connection[endpoint_index] = -1;
            }
        }
    }
    for (index = 0; index < g_plan.endpoint_count; ++index) {
        if (g_plan.endpoints[index].channel_id != -1) {
            (void)ChannelDestroy(g_plan.endpoints[index].channel_id);
            g_plan.endpoints[index].channel_id = -1;
        }
    }
    for (index = 0; index < g_plan.resource_count; ++index) {
        if (g_plan.resources[index].initialized) {
            (void)pthread_mutex_destroy(&g_plan.resources[index].mutex);
            g_plan.resources[index].initialized = 0;
        }
    }
}

static int valid_run_id(const char *run_id)
{
    return valid_identifier(run_id) && strncmp(run_id, "kp4b-", 5) == 0;
}

int main(int argc, char **argv)
{
    int created = 0;
    int index;
    int status = 1;
    int result;
    struct timespec ready_deadline;

    if (argc != 2 || !valid_run_id(argv[1])) {
        (void)fprintf(stderr, "usage: system_executor_v2 kp4b-RUNID\n");
        return 2;
    }
    g_run_id = argv[1];
    for (index = 0; index < MAX_WORKERS; ++index) {
        int endpoint_index;
        g_plan.workers[index].locked_resource = -1;
        for (endpoint_index = 0; endpoint_index < MAX_ENDPOINTS; ++endpoint_index) {
            g_plan.workers[index].connection[endpoint_index] = -1;
        }
    }
    for (index = 0; index < MAX_ENDPOINTS; ++index) {
        g_plan.endpoints[index].channel_id = -1;
    }
    if (parse_plan() != 0 || validate_plan() != 0) {
        (void)fprintf(stderr, "system plan failed native validation\n");
        return 2;
    }
    if (atexit(remove_pid_file) != 0 || write_pid_file() != 0) {
        (void)fprintf(stderr, "could not register run-scoped PID file\n");
        return 1;
    }
    g_time_origin = monotonic_ns();
    if (record_event("engine", "WORKLOAD_START", "native_qnx_thread_executor", -1,
                     0, 0, NULL, NULL, -1, -1) != 0) {
        return 1;
    }
    emit_event(&g_events[0]);
    (void)fflush(stdout);
    if (install_watchdog() != 0 || initialize_resources() != 0 || initialize_endpoints() != 0) {
        g_failed = 1;
        goto cleanup;
    }
    for (index = 0; index < g_plan.worker_count; ++index) {
        result = create_worker(&g_plan.workers[index]);
        if (result != 0) {
            (void)fprintf(stderr, "could not create worker %s: %s\n",
                          g_plan.workers[index].id, strerror(result));
            g_failed = 1;
            break;
        }
        ++created;
    }
    pthread_mutex_lock(&g_state_lock);
    ready_deadline = realtime_deadline(10);
    result = 0;
    while (!g_failed && !g_stop_requested && g_ready_count < created && result == 0) {
        result = pthread_cond_timedwait(&g_state_changed, &g_state_lock, &ready_deadline);
    }
    if (g_failed || g_stop_requested || result != 0 || created != g_plan.worker_count) {
        g_failed = 1;
    } else {
        g_release_workers = 1;
        pthread_cond_broadcast(&g_state_changed);
    }
    pthread_mutex_unlock(&g_state_lock);
    for (index = 0; index < created; ++index) {
        void *worker_result = NULL;
        result = pthread_join(g_plan.workers[index].thread, &worker_result);
        if (result != 0 || worker_result != NULL) {
            g_failed = 1;
        }
    }
    status = g_failed || g_stop_requested || g_event_overflow ? 1 : 0;

cleanup:
    alarm(0);
    cleanup_native_resources();
    (void)record_event("engine", "WORKLOAD_COMPLETE", status == 0 ? "ok" : "error", -1,
                       (uint64_t)created, 0, NULL, NULL, -1, -1);
    emit_events();
    (void)pthread_cond_destroy(&g_state_changed);
    (void)pthread_mutex_destroy(&g_state_lock);
    (void)pthread_mutex_destroy(&g_event_lock);
    (void)pthread_mutex_destroy(&g_shared_slot_lock);
    return status;
}

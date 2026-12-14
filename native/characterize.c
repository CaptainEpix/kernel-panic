#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

#define TIMER_SAMPLE_COUNT 250
#define TIMER_PERIOD_NS 1000000L

static long long timespec_difference_ns(const struct timespec *start,
                                       const struct timespec *end)
{
    return ((long long)end->tv_sec - (long long)start->tv_sec) * 1000000000LL +
           ((long long)end->tv_nsec - (long long)start->tv_nsec);
}

static int compare_int64(const void *left, const void *right)
{
    const int64_t left_value = *(const int64_t *)left;
    const int64_t right_value = *(const int64_t *)right;

    if (left_value < right_value) {
        return -1;
    }
    if (left_value > right_value) {
        return 1;
    }
    return 0;
}

static size_t percentile_index(size_t count, unsigned int percentile)
{
    return ((count * percentile + 99) / 100) - 1;
}

int main(void)
{
    struct timespec clock_resolution;
    int64_t wake_overrun[TIMER_SAMPLE_COUNT];
    long online_cpus = -1;
    uint64_t resolution_ns;
    size_t index;

#ifdef _SC_NPROCESSORS_ONLN
    online_cpus = sysconf(_SC_NPROCESSORS_ONLN);
#endif
    if (clock_getres(CLOCK_MONOTONIC, &clock_resolution) == -1) {
        perror("clock_getres(CLOCK_MONOTONIC)");
        return 1;
    }
    resolution_ns = (uint64_t)clock_resolution.tv_sec * 1000000000ULL +
                    (uint64_t)clock_resolution.tv_nsec;

    for (index = 0; index < TIMER_SAMPLE_COUNT; ++index) {
        struct timespec started;
        struct timespec finished;
        struct timespec remaining = {0, TIMER_PERIOD_NS};
        long long elapsed_ns;

        if (clock_gettime(CLOCK_MONOTONIC, &started) == -1) {
            perror("clock_gettime(CLOCK_MONOTONIC)");
            return 1;
        }
        while (nanosleep(&remaining, &remaining) == -1) {
            if (errno != EINTR) {
                perror("nanosleep");
                return 1;
            }
        }
        if (clock_gettime(CLOCK_MONOTONIC, &finished) == -1) {
            perror("clock_gettime(CLOCK_MONOTONIC)");
            return 1;
        }

        elapsed_ns = timespec_difference_ns(&started, &finished);
        wake_overrun[index] = elapsed_ns > TIMER_PERIOD_NS
                                  ? (int64_t)(elapsed_ns - TIMER_PERIOD_NS)
                                  : 0;
    }

    qsort(wake_overrun, TIMER_SAMPLE_COUNT, sizeof(wake_overrun[0]), compare_int64);
    printf("KERNEL_PANIC_CHARACTERIZATION cpu_count=%ld "
           "monotonic_resolution_ns=%llu "
           "timer_sample_count=%d timer_period_ns=%ld "
           "wake_min_ns=%llu wake_median_ns=%llu wake_p95_ns=%llu "
           "wake_p99_ns=%llu wake_max_ns=%llu\n",
           online_cpus,
           (unsigned long long)resolution_ns,
           TIMER_SAMPLE_COUNT,
           TIMER_PERIOD_NS,
           (unsigned long long)wake_overrun[0],
           (unsigned long long)wake_overrun[percentile_index(TIMER_SAMPLE_COUNT, 50)],
           (unsigned long long)wake_overrun[percentile_index(TIMER_SAMPLE_COUNT, 95)],
           (unsigned long long)wake_overrun[percentile_index(TIMER_SAMPLE_COUNT, 99)],
           (unsigned long long)wake_overrun[TIMER_SAMPLE_COUNT - 1]);
    return 0;
}
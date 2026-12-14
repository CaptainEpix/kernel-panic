#include <stdio.h>
#include <sys/utsname.h>

int main(void)
{
    struct utsname environment;

    if (uname(&environment) == -1) {
        perror("uname");
        return 1;
    }

    printf("KERNEL_PANIC_HELLO sysname=%s release=%s machine=%s\n",
           environment.sysname,
           environment.release,
           environment.machine);
    fflush(stdout);
    return 0;
}

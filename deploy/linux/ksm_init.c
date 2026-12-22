/*
 * KILORAY KSM init wrapper for Android containers (Linux 6.4+).
 *
 * Calls prctl(PR_SET_MEMORY_MERGE, 1) before execv("/init", argv) so every
 * child process inside the Android container inherits Kernel Samepage Merging
 * without modifying the Android system image.
 */
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <unistd.h>

#ifndef PR_SET_MEMORY_MERGE
#define PR_SET_MEMORY_MERGE 67
#endif

int main(int argc, char *argv[]) {
    /* Best-effort: kernels older than 6.4 return EINVAL and continue normally. */
    (void)prctl(PR_SET_MEMORY_MERGE, 1, 0, 0, 0);

    char **new_argv = (char **)malloc(((size_t)argc + 1) * sizeof(char *));
    if (!new_argv) {
        perror("kiloray-ksm-init: malloc");
        return 127;
    }
    new_argv[0] = "/init";
    for (int i = 1; i < argc; i++) {
        new_argv[i] = argv[i];
    }
    new_argv[argc] = NULL;

    execv("/init", new_argv);
    perror("kiloray-ksm-init: execv /init");
    free(new_argv);
    return 127;
}

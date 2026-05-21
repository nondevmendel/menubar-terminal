/*
 * disclaim_launcher — spawn a child process while disclaiming
 * TCC responsibility for it. The spawned program becomes its own
 * TCC responsible process; macOS will attribute its permission
 * prompts to the child's signed identity (e.g. com.anthropic.claude-code)
 * instead of walking up to our ad-hoc-signed dtach ancestor.
 *
 * This lets Apple-signed apps run from inside dtach without re-prompting
 * for TCC permissions every session — the user's Allow click persists
 * against the child's stable Developer ID, not against ad-hoc dtach
 * (whose grants Apple refuses to persist).
 *
 * Build: clang -O2 -o disclaim_launcher disclaim_launcher.c
 * Use:   disclaim_launcher /path/to/real-binary [args...]
 */
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
extern int responsibility_spawnattrs_setdisclaim(posix_spawnattr_t *, int);

static pid_t child_pid = 0;

static void forward_signal(int sig) {
    if (child_pid > 0) kill(child_pid, sig);
}

int main(int argc, char *argv[]) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <program> [args...]\n", argv[0]);
        return 64;
    }

    posix_spawnattr_t attr;
    if (posix_spawnattr_init(&attr) != 0) {
        perror("posix_spawnattr_init");
        return 1;
    }
    if (responsibility_spawnattrs_setdisclaim(&attr, 1) != 0) {
        perror("responsibility_spawnattrs_setdisclaim");
        /* keep going; even if disclaim fails we still want to run the program */
    }

    int rc = posix_spawnp(&child_pid, argv[1], NULL, &attr,
                          &argv[1], environ);
    posix_spawnattr_destroy(&attr);
    if (rc != 0) {
        fprintf(stderr, "%s: posix_spawnp(%s) failed: %s\n",
                argv[0], argv[1], strerror(rc));
        return 127;
    }

    /* Forward common signals so Ctrl+C / SIGTERM reach the child. */
    int forwarded[] = {SIGINT, SIGTERM, SIGHUP, SIGQUIT, SIGUSR1, SIGUSR2,
                       SIGWINCH, SIGTSTP, SIGCONT};
    for (size_t i = 0; i < sizeof(forwarded)/sizeof(forwarded[0]); i++) {
        signal(forwarded[i], forward_signal);
    }

    int status;
    while (waitpid(child_pid, &status, 0) < 0) {
        if (errno != EINTR) {
            perror("waitpid");
            return 1;
        }
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 1;
}

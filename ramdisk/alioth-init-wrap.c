/*
 * alioth-init-wrap.c — Zero-module standalone boot.img payload stager for
 * Redmi K40 (alioth / SM8250-AC) ACK 6.18 + HyperOS 4 (SELinux Enforcing).
 *
 * Flow:
 *   1. Runs as PID 1 from boot v3 ramdisk (stock /init is renamed to /init.stock).
 *   2. Forks a short-lived background child that caches /alioth_payload into RAM
 *      and signals PID 1 over a pipe (~10-30 ms).
 *   3. PID 1 immediately execv("/init.stock", argv) untouched (zero hang risk).
 *   4. The child detaches into a private mount namespace with its own procfs,
 *      waits until Android SwitchRoot() + /data mount completes, switches into
 *      PID 1's live Android mount namespace & root, stages the cached payload
 *      into /data/adb/modules/alioth_ack618/, and applies SELinux Enforcing
 *      rules + post-fs-data.sh if BakaSU has not already run them on this boot.
 *
 * Strictly SELinux Enforcing (never disables SELinux). 100% Magisk-free.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sched.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define PAYLOAD_ROOT "/alioth_payload"
#define TARGET_ROOT  "/data/adb/modules/alioth_ack618"
#define MAX_FILES    256

struct cached_file {
	char *rel_path;
	uint8_t *data;
	size_t size;
	mode_t mode;
};

static struct cached_file g_files[MAX_FILES];
static size_t g_file_count;

static void kmsg_log(const char *fmt, ...)
{
	int fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
	if (fd < 0)
		return;
	char buf[512];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	if (n > 0) {
		char line[600];
		int m = snprintf(line, sizeof(line), "<6>alioth-init-wrap: %s\n", buf);
		if (m > 0) {
			ssize_t ignored = write(fd, line, (size_t)m);
			(void)ignored;
		}
	}
	close(fd);
}

static int cache_dir_recursive(const char *base, const char *rel)
{
	char full[1024];
	int n;
	if (rel[0])
		n = snprintf(full, sizeof(full), "%s/%s", base, rel);
	else
		n = snprintf(full, sizeof(full), "%s", base);
	if (n < 0 || (size_t)n >= sizeof(full))
		return -1;

	DIR *d = opendir(full);
	if (!d)
		return -1;

	struct dirent *de;
	while ((de = readdir(d)) != NULL) {
		if (!strcmp(de->d_name, ".") || !strcmp(de->d_name, ".."))
			continue;

		char child_rel[512];
		if (rel[0])
			n = snprintf(child_rel, sizeof(child_rel), "%s/%s", rel, de->d_name);
		else
			n = snprintf(child_rel, sizeof(child_rel), "%s", de->d_name);
		if (n < 0 || (size_t)n >= sizeof(child_rel))
			continue;

		char child_full[1024];
		n = snprintf(child_full, sizeof(child_full), "%s/%s", base, child_rel);
		if (n < 0 || (size_t)n >= sizeof(child_full))
			continue;

		struct stat st;
		if (lstat(child_full, &st) != 0)
			continue;

		if (S_ISDIR(st.st_mode)) {
			cache_dir_recursive(base, child_rel);
		} else if (S_ISREG(st.st_mode)) {
			if (g_file_count >= MAX_FILES)
				continue;
			int fd = open(child_full, O_RDONLY | O_CLOEXEC);
			if (fd < 0)
				continue;
			size_t sz = (size_t)st.st_size;
			uint8_t *buf = sz ? malloc(sz) : malloc(1);
			if (!buf) {
				close(fd);
				continue;
			}
			size_t off = 0;
			while (off < sz) {
				ssize_t r = read(fd, buf + off, sz - off);
				if (r <= 0)
					break;
				off += (size_t)r;
			}
			close(fd);
			if (off != sz) {
				free(buf);
				continue;
			}
			g_files[g_file_count].rel_path = strdup(child_rel);
			g_files[g_file_count].data = buf;
			g_files[g_file_count].size = sz;
			g_files[g_file_count].mode = st.st_mode & 0777;
			g_file_count++;
		}
	}
	closedir(d);
	return 0;
}

static void mkdir_p(const char *path, mode_t mode)
{
	char tmp[1024];
	int n = snprintf(tmp, sizeof(tmp), "%s", path);
	if (n < 0 || (size_t)n >= sizeof(tmp))
		return;
	for (char *p = tmp + 1; *p; p++) {
		if (*p == '/') {
			*p = '\0';
			mkdir(tmp, mode);
			*p = '/';
		}
	}
	mkdir(tmp, mode);
}

static int write_all_file(const char *dst, const uint8_t *data, size_t size, mode_t mode)
{
	char parent[1024];
	int n = snprintf(parent, sizeof(parent), "%s", dst);
	if (n < 0 || (size_t)n >= sizeof(parent))
		return -1;
	char *slash = strrchr(parent, '/');
	if (slash && slash != parent) {
		*slash = '\0';
		mkdir_p(parent, 0755);
	}

	int fd = open(dst, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, mode);
	if (fd < 0)
		return -1;

	size_t off = 0;
	while (off < size) {
		ssize_t w = write(fd, data + off, size - off);
		if (w <= 0) {
			close(fd);
			return -1;
		}
		off += (size_t)w;
	}
	fchmod(fd, mode);
	close(fd);
	return 0;
}

static void run_cmd(char *const argv[])
{
	pid_t p = fork();
	if (p == 0) {
		execv(argv[0], argv);
		_exit(127);
	} else if (p > 0) {
		int status = 0;
		waitpid(p, &status, 0);
	}
}

static void stage_worker(int notify_fd)
{
	prctl(PR_SET_NAME, "alioth_stage", 0, 0, 0);
	cache_dir_recursive(PAYLOAD_ROOT, "");

	/* Immediately release PID 1 to exec /init.stock */
	char ready = 'R';
	ssize_t ignored = write(notify_fd, &ready, 1);
	(void)ignored;
	close(notify_fd);

	if (g_file_count == 0)
		_exit(0);

	setsid();

	/*
	 * Detach into a private mount namespace and mount our own procfs so we
	 * can reliably inspect PID 1's root and mount namespace even after
	 * Android first-stage init runs SwitchRoot() and moves /proc.
	 */
	const char *proc_base = "/proc";
	if (unshare(CLONE_NEWNS) == 0) {
		mkdir("/.alioth_proc", 0755);
		if (mount("proc", "/.alioth_proc", "proc", 0, NULL) == 0)
			proc_base = "/.alioth_proc";
	}

	char p_adb[128], p_tmp[128], p_mnt[128], p_root[128];
	snprintf(p_adb, sizeof(p_adb), "%s/1/root/data/adb", proc_base);
	snprintf(p_tmp, sizeof(p_tmp), "%s/1/root/data/local/tmp", proc_base);
	snprintf(p_mnt, sizeof(p_mnt), "%s/1/ns/mnt", proc_base);
	snprintf(p_root, sizeof(p_root), "%s/1/root", proc_base);

	/* Wait up to 45s for Android to switch_root and mount /data */
	int data_ready = 0;
	for (int i = 0; i < 450; i++) {
		if (access(p_adb, F_OK) == 0 || access(p_tmp, F_OK) == 0) {
			data_ready = 1;
			break;
		}
		usleep(100000);
	}
	if (!data_ready)
		_exit(0);

	/* Enter PID 1's live Android mount namespace & root */
	int root_fd = open(p_root, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	int mnt_fd = open(p_mnt, O_RDONLY | O_CLOEXEC);
	if (mnt_fd >= 0) {
		setns(mnt_fd, CLONE_NEWNS);
		close(mnt_fd);
	}
	if (root_fd >= 0) {
		if (fchdir(root_fd) != 0 || chroot(".") != 0 || chdir("/") != 0) {
			close(root_fd);
			_exit(0);
		}
		close(root_fd);
	} else {
		if (chdir("/proc/1/root") != 0 || chroot(".") != 0 || chdir("/") != 0)
			_exit(0);
	}

	/* Stock KGSL kernel safety guard */
	struct stat st;
	if (stat("/dev/kgsl-3d0", &st) == 0 && S_ISCHR(st.st_mode))
		_exit(0);

	mkdir_p(TARGET_ROOT, 0755);

	size_t written = 0;
	for (size_t i = 0; i < g_file_count; i++) {
		char dst[1024];
		int n = snprintf(dst, sizeof(dst), "%s/%s", TARGET_ROOT, g_files[i].rel_path);
		if (n > 0 && (size_t)n < sizeof(dst) &&
		    write_all_file(dst, g_files[i].data, g_files[i].size, g_files[i].mode) == 0)
			written++;
	}

	kmsg_log("staged %zu/%zu standalone payload files into %s", written, g_file_count, TARGET_ROOT);

	/* Apply SELinux Enforcing rules & post-fs-data.sh if BakaSU hasn't run them yet */
	if (access("/data/local/tmp/alioth_bakasu_module.log", F_OK) != 0) {
		if (access("/data/adb/ksu/bin/ksud", X_OK) == 0 &&
		    access(TARGET_ROOT "/sepolicy.rule", R_OK) == 0) {
			char *se_argv[] = {
				"/data/adb/ksu/bin/ksud", "sepolicy", "--live",
				TARGET_ROOT "/sepolicy.rule", NULL
			};
			run_cmd(se_argv);
		}
		if (access(TARGET_ROOT "/post-fs-data.sh", R_OK) == 0) {
			char *sh_argv[] = {
				"/system/bin/sh", TARGET_ROOT "/post-fs-data.sh", NULL
			};
			run_cmd(sh_argv);
		}
	}

	_exit(0);
}

int main(int argc, char *argv[])
{
	(void)argc;

	if (access(PAYLOAD_ROOT, R_OK | X_OK) == 0 && access("/init.stock", X_OK) == 0) {
		int pfd[2];
		if (pipe2(pfd, O_CLOEXEC) == 0) {
			pid_t child = fork();
			if (child == 0) {
				close(pfd[0]);
				stage_worker(pfd[1]);
			} else if (child > 0) {
				close(pfd[1]);
				struct pollfd pf = { .fd = pfd[0], .events = POLLIN };
				if (poll(&pf, 1, 3000) > 0) {
					char c;
					ssize_t ignored = read(pfd[0], &c, 1);
					(void)ignored;
				}
				close(pfd[0]);
			} else {
				close(pfd[0]);
				close(pfd[1]);
			}
		}
	}

	if (access("/init.stock", X_OK) == 0) {
		execv("/init.stock", argv);
	}
	argv[0] = "/system/bin/init";
	execv("/system/bin/init", argv);
	return 1;
}

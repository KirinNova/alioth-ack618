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
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#define PAYLOAD_ROOT "/alioth_payload"
#define TARGET_ROOT  "/data/adb/modules/alioth_ack618"
#define STAGE_FLAG   "/dev/.alioth_618_staged"
#define EARLY_LOG    "/dev/.alioth_wrap_early.log"
#define WRAP_LOG     "/data/local/tmp/alioth_wrap.log"
#define MAX_FILES    256

#define KSU_INSTALL_MAGIC1 0xDEADBEEFu
#define KSU_INSTALL_MAGIC2 0xCAFEBABEu
#define KSU_IOCTL_GRANT_ROOT _IO('K', 1)

struct cached_file {
	char *rel_path;
	uint8_t *data;
	size_t size;
	mode_t mode;
};

static struct cached_file g_files[MAX_FILES];
static size_t g_file_count;
static int g_kmsg_fd = -1;

static void kmsg_log(const char *fmt, ...)
{
	int fd = g_kmsg_fd;
	int opened = 0;
	if (fd < 0) {
		fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
		if (fd < 0)
			return;
		opened = 1;
	}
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
	if (opened)
		close(fd);
}

static void read_file_line(const char *path, char *out, size_t out_sz)
{
	if (!out || out_sz == 0)
		return;
	snprintf(out, out_sz, "unreadable");
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return;
	ssize_t n = read(fd, out, out_sz - 1);
	close(fd);
	if (n <= 0) {
		snprintf(out, out_sz, "empty");
		return;
	}
	out[n] = '\0';
	for (ssize_t i = 0; i < n; i++) {
		if (out[i] == '\n' || out[i] == '\r') {
			out[i] = '\0';
			break;
		}
	}
}

/*
 * Escalate from u:r:kernel:s0 to BakaSU u:r:ksu:s0 (strictly SELinux Enforcing).
 * Verified live in QEMU on v27 ACK 6.18 + BakaSU:
 *   - Calling KSU_IOCTL_GRANT_ROOT from uid=0 returns EPERM.
 *   - Temporarily switching ruid/euid to 2000 (AID_SHELL, keeping suid=0 as
 *     safety fallback) with kernelsu.allow_shell=1 causes BakaSU to grant
 *     uid=0 + u:r:ksu:s0 cleanly (ioctl=0).
 */
static int ksu_escalate(const char *proc_base, char *before, size_t bsz, char *after, size_t asz,
			long *r1_out, int *e1_out, int *fd_out, int *r2_out, int *e2_out)
{
	char attr_path[128];
	snprintf(attr_path, sizeof(attr_path), "%s/self/attr/current", proc_base);
	read_file_line(attr_path, before, bsz);

	int ksu_fd = -1;
	errno = 0;
	long r1 = syscall(SYS_reboot, KSU_INSTALL_MAGIC1, KSU_INSTALL_MAGIC2, 0, &ksu_fd);
	int e1 = errno;
	int r2 = -1, e2 = 0;

	if (ksu_fd >= 0) {
		errno = 0;
		r2 = ioctl(ksu_fd, KSU_IOCTL_GRANT_ROOT, 0);
		e2 = errno;
		close(ksu_fd);
	}

	read_file_line(attr_path, after, asz);
	if (r1_out) *r1_out = r1;
	if (e1_out) *e1_out = e1;
	if (fd_out) *fd_out = ksu_fd;
	if (r2_out) *r2_out = r2;
	if (e2_out) *e2_out = e2;

	return (r2 == 0 && getuid() == 0) ? 1 : 0;
}

static int cache_dir_recursive(const char *base, const char *rel)
{
	char full[1024];
	int n = rel[0] ? snprintf(full, sizeof(full), "%s/%s", base, rel)
	               : snprintf(full, sizeof(full), "%s", base);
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
		n = rel[0] ? snprintf(child_rel, sizeof(child_rel), "%s/%s", rel, de->d_name)
		           : snprintf(child_rel, sizeof(child_rel), "%s", de->d_name);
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

static int path_is_real_dir(const char *path)
{
	struct stat st;

	return lstat(path, &st) == 0 && S_ISDIR(st.st_mode);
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
	int fd = open(dst, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, mode);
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

static int run_cmd(char *const argv[], int *exec_errno_out)
{
	if (exec_errno_out)
		*exec_errno_out = 0;
	int epipe[2] = { -1, -1 };
	int has_pipe = (pipe(epipe) == 0);
	if (has_pipe) {
		fcntl(epipe[0], F_SETFD, FD_CLOEXEC);
		fcntl(epipe[1], F_SETFD, FD_CLOEXEC);
	}
	pid_t p = fork();
	if (p == 0) {
		if (has_pipe)
			close(epipe[0]);
		setenv("PATH", "/system/bin:/vendor/bin:/data/adb/ksu/bin:/data/adb/ap/bin", 1);
		execv(argv[0], argv);
		int err = errno;
		if (has_pipe) {
			ssize_t ign = write(epipe[1], &err, sizeof(err));
			(void)ign;
			close(epipe[1]);
		}
		kmsg_log("execv(%s) failed errno=%d", argv[0], err);
		_exit(127);
	} else if (p > 0) {
		if (has_pipe)
			close(epipe[1]);
		int child_err = 0;
		if (has_pipe) {
			if (read(epipe[0], &child_err, sizeof(child_err)) == (ssize_t)sizeof(child_err)) {
				if (exec_errno_out)
					*exec_errno_out = child_err;
			}
			close(epipe[0]);
		}
		int status = 0;
		if (waitpid(p, &status, 0) < 0)
			return -1;
		if (WIFEXITED(status))
			return WEXITSTATUS(status);
		return -2;
	}
	if (has_pipe) {
		close(epipe[0]);
		close(epipe[1]);
	}
	return -1;
}

static int run_cmd_retry(char *const argv[], int *exec_errno_out)
{
	int rc = -1;
	int err = 0;
	for (int attempt = 0; attempt < 4; attempt++) {
		rc = run_cmd(argv, &err);
		if (rc != 127 || (err != ENOENT && err != EAGAIN))
			break;
		usleep(500000);
	}
	if (exec_errno_out)
		*exec_errno_out = err;
	return rc;
}

static void stage_worker(int notify_fd)
{
	prctl(PR_SET_NAME, "alioth_stage", 0, 0, 0);
	cache_dir_recursive(PAYLOAD_ROOT, "");

	/*
	 * Detach into private mount namespace & chroot into private tmpfs BEFORE
	 * releasing PID 1 so Android first_stage_init's FreeRamdisk("/") cannot
	 * unlink /tmp and break our /p (procfs) path.
	 */
	const char *proc_base = "/proc";
	if (unshare(CLONE_NEWNS) == 0) {
		mkdir("/tmp", 0755);
		if (mount("tmpfs", "/tmp", "tmpfs", 0, "size=4m") == 0) {
			mkdir("/tmp/p", 0755);
			mknod("/tmp/kmsg", S_IFCHR | 0600, makedev(1, 11));
			g_kmsg_fd = open("/tmp/kmsg", O_WRONLY | O_CLOEXEC);
			if (mount("proc", "/tmp/p", "proc", 0, NULL) == 0) {
				if (chroot("/tmp") == 0 && chdir("/") == 0) {
					proc_base = "/p";
				} else {
					proc_base = "/tmp/p";
					if (chdir("/tmp") != 0)
						kmsg_log("chdir(/tmp) failed errno=%d", errno);
				}
			}
		}
	}
	if (g_kmsg_fd < 0)
		g_kmsg_fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);

	/*
	 * Switch ruid/euid to 2000 (AID_SHELL, keeping suid=0) BEFORE releasing PID 1
	 * so SELinux Enforcing never denies capability:setuid later.
	 */
	int pre_drop = setresuid(2000, 2000, 0);

	char ready = 'R';
	ssize_t ignored = write(notify_fd, &ready, 1);
	(void)ignored;
	close(notify_fd);

	if (g_file_count == 0)
		_exit(0);

	setsid();

	char p_adb[128], p_self_attr[128], p_mnt[128], p_root[128];
	snprintf(p_adb, sizeof(p_adb), "%s/1/root/data/adb", proc_base);
	snprintf(p_self_attr, sizeof(p_self_attr), "%s/self/attr/current", proc_base);
	snprintf(p_mnt, sizeof(p_mnt), "%s/1/ns/mnt", proc_base);
	snprintf(p_root, sizeof(p_root), "%s/1/root", proc_base);

	kmsg_log("v13 started: files=%zu pre_drop=%d uid=%u", g_file_count, pre_drop, (unsigned)getuid());

	/*
	 * Detect SELinux policy load via /p/self/attr/current ("u:r:kernel:s0").
	 * CRITICAL: When second_stage_init first loads SELinux policy (~3.3s),
	 * BakaSU's apply_kernelsu_rules() has NOT yet injected the u:r:ksu:s0
	 * domain into the policy. Calling GRANT_ROOT directly in the parent at
	 * that moment grants uid=0 while leaving the parent stuck in u:r:kernel:s0
	 * (denied /p/1/root/data/adb).
	 *
	 * Fix: Keep the parent at uid=2000 and fork a lightweight probe child
	 * every tick once SELinux is loaded. Only when the probe child confirms
	 * GRANT_ROOT actually transitioned into u:r:ksu:s0 (or u:r:su:s0) does
	 * the parent call GRANT_ROOT once and land directly in u:r:ksu:s0.
	 * Fall back at tick=50 (10s) for non-SELinux QEMU.
	 */
	char before[128] = "init", after[128] = "init";
	long r1 = 0;
	int e1 = 0, ksu_fd = -1, r2 = -1, e2 = 0;
	int escalated = 0;
	int data_ready = 0;

	for (int i = 0; i < 300; i++) {
		char cur_attr[128] = "unreadable";
		read_file_line(p_self_attr, cur_attr, sizeof(cur_attr));
		int se_policy_loaded = (strstr(cur_attr, "u:r:") != NULL);

		if (!escalated && se_policy_loaded) {
			pid_t cp = fork();
			if (cp == 0) {
				char cb[128] = "", ca[128] = "";
				long cr1 = 0;
				int ce1 = 0, cfd = -1, cr2 = -1, ce2 = 0;
				int ok = ksu_escalate(proc_base, cb, sizeof(cb), ca, sizeof(ca),
						      &cr1, &ce1, &cfd, &cr2, &ce2);
				if (ok && (strstr(ca, ":ksu:") != NULL || strstr(ca, ":su:") != NULL))
					_exit(0);
				_exit(1);
			} else if (cp > 0) {
				int wst = 0;
				waitpid(cp, &wst, 0);
				if (WIFEXITED(wst) && WEXITSTATUS(wst) == 0) {
					if (ksu_escalate(proc_base, before, sizeof(before), after, sizeof(after),
							 &r1, &e1, &ksu_fd, &r2, &e2)) {
						escalated = 1;
						kmsg_log("ksu_escalate ok at tick=%d se=1: before=%s after=%s fd=%d ioctl=%d",
							 i, before, after, ksu_fd, r2);
					}
				} else if (i % 15 == 0) {
					kmsg_log("waiting for u:r:ksu:s0 domain at tick=%d (cur=%s)", i, cur_attr);
				}
			}
		} else if (!escalated && i >= 50) {
			if (ksu_escalate(proc_base, before, sizeof(before), after, sizeof(after),
					 &r1, &e1, &ksu_fd, &r2, &e2)) {
				escalated = 1;
				kmsg_log("ksu_escalate ok at tick=%d se=0: before=%s after=%s fd=%d ioctl=%d",
					 i, before, after, ksu_fd, r2);
			} else if (i == 50) {
				kmsg_log("ksu_escalate retry at tick=%d se=0: cur=%s r1=%ld(e1=%d) fd=%d r2=%d(e2=%d)",
					 i, cur_attr, r1, e1, ksu_fd, r2, e2);
			}
		}

		if (escalated && access(p_adb, F_OK) == 0) {
			data_ready = 1;
			break;
		}
		usleep(200000);
	}

	if (!data_ready) {
		kmsg_log("timed out waiting for /data/adb (escalated=%d after=%s fd=%d ioctl=%d err2=%d)",
			 escalated, after, ksu_fd, r2, e2);
		_exit(0);
	}

	/* Enter PID 1's live Android mount namespace & root */
	int root_fd = open(p_root, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	int mnt_fd = open(p_mnt, O_RDONLY | O_CLOEXEC);
	int setns_rc = -1;
	if (mnt_fd >= 0) {
		setns_rc = setns(mnt_fd, CLONE_NEWNS);
		close(mnt_fd);
	}
	/*
	 * setns(CLONE_NEWNS) changes the mount namespace but not the process
	 * root or cwd.  Always switch to PID 1's root explicitly.
	 */
	if (root_fd >= 0) {
		if (fchdir(root_fd) != 0 || chroot(".") != 0 || chdir("/") != 0) {
			kmsg_log("chroot via root_fd failed errno=%d (setns_rc=%d)", errno, setns_rc);
			close(root_fd);
			_exit(0);
		}
		close(root_fd);
	} else {
		if (chdir("/proc/1/root") != 0 || chroot(".") != 0 || chdir("/") != 0) {
			kmsg_log("chroot fallback failed errno=%d (setns_rc=%d)", errno, setns_rc);
			_exit(0);
		}
	}

	/* Kernel version safety guard: activate only on ACK 6.18 */
	struct utsname uts;
	if (uname(&uts) != 0 || strncmp(uts.release, "6.18", 4) != 0)
		_exit(0);

	/* Write early diagnostic trace to /dev (always tmpfs, readable by root/shell) */
	FILE *ef = fopen(EARLY_LOG, "w");
	if (ef) {
		chmod(EARLY_LOG, 0644);
		fprintf(ef, "v13 escalated=%d setns_rc=%d uid=%u before=%s after=%s fd=%d ioctl=%d(err=%d)\n",
			escalated, setns_rc, (unsigned)getuid(), before, after, ksu_fd, r2, e2);
		fclose(ef);
	}

	/* Ephemeral per-boot guard */
	if (access(STAGE_FLAG, F_OK) == 0)
		_exit(0);
	int ffd = open(STAGE_FLAG, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	if (ffd >= 0)
		close(ffd);

	FILE *logf = fopen(WRAP_LOG, "w");
	if (logf) {
		chmod(WRAP_LOG, 0644);
		fprintf(logf, "=== alioth-init-wrap v13 (BakaSU Enforcing, chroot-isolated) ===\n");
		fprintf(logf, "escalated=%d setns_rc=%d uid=%u before=%s after=%s fd=%d ioctl=%d(err=%d)\n",
			escalated, setns_rc, (unsigned)getuid(), before, after, ksu_fd, r2, e2);
		fflush(logf);
	}

	mkdir_p(TARGET_ROOT, 0755);
	if (!path_is_real_dir(TARGET_ROOT)) {
		kmsg_log("refusing staging root %s: not a real directory", TARGET_ROOT);
		if (logf) {
			fprintf(logf, "refusing staging root %s: not a real directory\n", TARGET_ROOT);
			fclose(logf);
		}
		_exit(0);
	}

	size_t written = 0;
	int first_err = 0;
	for (size_t i = 0; i < g_file_count; i++) {
		char dst[1024];
		int n = snprintf(dst, sizeof(dst), "%s/%s", TARGET_ROOT, g_files[i].rel_path);
		if (n > 0 && (size_t)n < sizeof(dst)) {
			if (write_all_file(dst, g_files[i].data, g_files[i].size, g_files[i].mode) == 0) {
				written++;
			} else if (first_err == 0) {
				first_err = errno;
			}
		}
	}
	kmsg_log("staged %zu/%zu files into %s (first_err=%d)", written, g_file_count, TARGET_ROOT, first_err);
	if (logf) {
		fprintf(logf, "staged %zu/%zu files into %s (first_err=%d)\n",
			written, g_file_count, TARGET_ROOT, first_err);
		fflush(logf);
	}

	/*
	 * A failed/rejected write may have left a stale file at the destination.
	 * Running payload from a partially staged tree would execute stale code,
	 * so skip every payload action for this boot.
	 */
	if (first_err) {
		kmsg_log("staging incomplete (first_err=%d); payload execution skipped", first_err);
		if (logf) {
			fprintf(logf, "staging incomplete (first_err=%d); payload execution skipped\n",
				first_err);
			fprintf(logf, "=== alioth-init-wrap v13 aborted before payload ===\n");
			fclose(logf);
		}
		_exit(0);
	}

	/*
	 * Wait for apexd-bootstrap (/apex/com.android.runtime/bin/linker64 via
	 * /system/bin/linker64 symlink) and /vendor/bin/hw before execv():
	 * /data/adb is mounted during 'on fs', before runtime APEX is active,
	 * causing dynamic ELF execv() of /system/bin/sh (and bionic ksud) to
	 * fail with ENOENT (rc=127).
	 */
	int runtime_ready = 0;
	int waited_ticks = 0;
	struct stat lkst;
	for (int t = 0; t < 75; t++) {
		waited_ticks = t;
		if (stat("/system/bin/linker64", &lkst) == 0 &&
		    access("/system/bin/sh", X_OK) == 0 &&
		    access("/vendor/bin/hw", F_OK) == 0) {
			runtime_ready = 1;
			break;
		}
		usleep(200000);
	}
	kmsg_log("runtime_ready=%d waited_ms=%d linker64=%d sh=%d",
		 runtime_ready, waited_ticks * 200,
		 stat("/system/bin/linker64", &lkst) == 0,
		 access("/system/bin/sh", X_OK) == 0);
	if (logf) {
		fprintf(logf, "runtime_ready=%d waited_ms=%d linker64=%d sh=%d\n",
			runtime_ready, waited_ticks * 200,
			stat("/system/bin/linker64", &lkst) == 0,
			access("/system/bin/sh", X_OK) == 0);
		fflush(logf);
	}

	/* Apply SELinux Enforcing rules via ksud sepolicy apply */
	const char *ksud_path = NULL;
	if (access("/data/adb/ksud", X_OK) == 0)
		ksud_path = "/data/adb/ksud";
	else if (access("/data/adb/ksu/bin/ksud", X_OK) == 0)
		ksud_path = "/data/adb/ksu/bin/ksud";

	if (ksud_path && access(TARGET_ROOT "/sepolicy.rule", R_OK) == 0) {
		char *se_argv[] = {
			(char *)ksud_path, "sepolicy", "apply",
			TARGET_ROOT "/sepolicy.rule", NULL
		};
		int exec_err = 0;
		int rc = run_cmd_retry(se_argv, &exec_err);
		kmsg_log("ksud sepolicy apply (%s) rc=%d exec_err=%d", ksud_path, rc, exec_err);
		if (logf) {
			fprintf(logf, "ksud sepolicy apply (%s) rc=%d exec_err=%d\n", ksud_path, rc, exec_err);
			fflush(logf);
		}
	} else {
		kmsg_log("ksud not found or sepolicy.rule missing");
		if (logf) {
			fprintf(logf, "ksud not found or sepolicy.rule missing\n");
			fflush(logf);
		}
	}

	/* Run post-fs-data.sh for ext-kgsl + stock SDM Composer props, node labels & USB PM */
	if (access(TARGET_ROOT "/post-fs-data.sh", R_OK) == 0) {
		char *sh_argv[] = {
			"/system/bin/sh", TARGET_ROOT "/post-fs-data.sh", NULL
		};
		int exec_err = 0;
		int rc = run_cmd_retry(sh_argv, &exec_err);
		kmsg_log("post-fs-data.sh rc=%d exec_err=%d", rc, exec_err);
		if (logf) {
			fprintf(logf, "post-fs-data.sh rc=%d exec_err=%d\n", rc, exec_err);
			fflush(logf);
		}
	}

	/*
	 * Launch service.sh asynchronously in zero-module mode so late_start setup
	 * (FastRPC symlinks, CS35L41 tinymix, MGLRU/uclamp, DWC3 USB PM re-assert)
	 * runs even when ksud is not installed on /data/adb. service.sh uses an
	 * atomic /dev/.alioth_svc_lock directory to prevent double execution.
	 */
	if (access(TARGET_ROOT "/service.sh", R_OK) == 0) {
		pid_t sp = fork();
		if (sp == 0) {
			setsid();
			setenv("PATH", "/system/bin:/vendor/bin:/data/adb/ksu/bin:/data/adb/ap/bin", 1);
			char *svc_argv[] = { "/system/bin/sh", TARGET_ROOT "/service.sh", NULL };
			execv(svc_argv[0], svc_argv);
			_exit(127);
		} else if (sp > 0) {
			kmsg_log("spawned service.sh pid=%d", (int)sp);
			if (logf) {
				fprintf(logf, "spawned service.sh pid=%d\n", (int)sp);
				fflush(logf);
			}
		}
	}

	if (logf) {
		fprintf(logf, "=== alioth-init-wrap v13 done ===\n");
		fclose(logf);
		chmod(WRAP_LOG, 0644);
	}
	_exit(0);
}

static void load_alioth_kgsl(void)
{
	struct utsname uts;
	if (uname(&uts) != 0 || strncmp(uts.release, "6.18", 4) != 0)
		return;
	int fd = open("/msm_kgsl.ko", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		if (errno != ENOENT)
			kmsg_log("open(/msm_kgsl.ko) failed errno=%d", errno);
		return;
	}
	errno = 0;
	long rc = syscall(SYS_finit_module, fd, "", 0);
	int err = errno;
	close(fd);
	if (rc == 0)
		kmsg_log("loaded /msm_kgsl.ko at PID 1 (ext-kgsl ready)");
	else
		kmsg_log("finit_module(/msm_kgsl.ko) failed rc=%ld errno=%d", rc, err);
}

int main(int argc, char **argv)
{
	load_alioth_kgsl();
	int pipefd[2];
	if (pipe(pipefd) != 0) {
		kmsg_log("pipe failed errno=%d", errno);
	} else {
		pid_t pid = fork();
		if (pid == 0) {
			close(pipefd[0]);
			stage_worker(pipefd[1]);
			_exit(0);
		} else if (pid > 0) {
			close(pipefd[1]);
			struct pollfd pfd = { .fd = pipefd[0], .events = POLLIN };
			if (poll(&pfd, 1, 5000) > 0) {
				char b = 0;
				ssize_t ignored = read(pipefd[0], &b, 1);
				(void)ignored;
			}
			close(pipefd[0]);
		} else {
			kmsg_log("fork failed errno=%d", errno);
			close(pipefd[0]);
			close(pipefd[1]);
		}
	}

	char **new_argv = calloc((size_t)argc + 1, sizeof(char *));
	if (new_argv) {
		new_argv[0] = "/init";
		for (int i = 1; i < argc; i++)
			new_argv[i] = argv[i];
		execv("/init.stock", new_argv);
	}
	execv("/init.stock", argv);
	_exit(127);
}

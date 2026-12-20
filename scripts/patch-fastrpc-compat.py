#!/usr/bin/env python3
"""Add Qualcomm 4.19 downstream FastRPC ioctl compatibility to mainline fastrpc.c.

The alioth vendor userspace (libadsprpc / libsdsprpc / sscrpcd / adsprpcd) was
built against the 4.19 ABI in the stock Xiaomi tree:
  include/uapi/misc/adsprpc_shared.h

This patch:
  - keeps the native /dev/fastrpc-* devices on the mainline ABI and marks the
    /dev/{adsp,sdsp,cdsp}prpc-smd{,-secure} compatibility aliases so the 4.19
    dispatch is used only for legacy devices;
  - aligns the 4.19 ioctl numbers with the stock ABI (including MMAP_64,
    MUNMAP_64, MUNMAP_FD and GET_DSP_INFO);
  - forwards the per-scalar fds/attrs arrays into the mainline invoke args;
  - implements the 4.19 INIT flags (attach, create, create-static, attach-sensors)
    by sharing the mainline create path instead of silently attaching ROOT_PD.
"""
import sys
from pathlib import Path

p = Path(sys.argv[1])
s = p.read_text()

MARKER = "FASTRPC_419_COMPAT_V2"
if MARKER in s:
    print("fastrpc.c already patched with 4.19 compat ioctls (v2)")
    sys.exit(0)
if "FASTRPC_419_IOCTL_INIT" in s:
    sys.exit(f"ERROR: {p} contains an older 4.19 compat patch; reset the source tree first")


def repl(src, old, new, what, count=1):
    if old not in src:
        sys.exit(f"ERROR: could not find {what}")
    return src.replace(old, new, count)


COMPAT_CODE = r"""
/* --- Qualcomm 4.19 downstream FastRPC ioctl compatibility (v2, FASTRPC_419_COMPAT_V2) --- */
struct fastrpc_419_remote_arg {
	__u64 pv;
	__u64 len;
};

struct fastrpc_419_invoke {
	__u32 handle;
	__u32 sc;
	__u64 pra;
};

struct fastrpc_419_invoke_fd {
	struct fastrpc_419_invoke inv;
	__u64 fds;
};

struct fastrpc_419_invoke_attrs {
	struct fastrpc_419_invoke inv;
	__u64 fds;
	__u64 attrs;
};

struct fastrpc_419_invoke_crc {
	struct fastrpc_419_invoke inv;
	__u64 fds;
	__u64 attrs;
	__u64 crc;
};

struct fastrpc_419_init {
	__u32 flags;
	__u32 pad;
	__u64 file;
	__u32 filelen;
	__s32 filefd;
	__u64 mem;
	__u32 memlen;
	__s32 memfd;
};

struct fastrpc_419_init_attrs {
	struct fastrpc_419_init init;
	__u32 attrs;
	__u32 siglen;
};

struct fastrpc_419_control {
	__u32 req;
	__u32 data[2];
};

struct fastrpc_419_perf {
	__u64 data;
	__u32 numkeys;
	__u32 pad;
	__u64 keys;
};

struct fastrpc_419_munmap_fd {
	__s32 fd;
	__u32 flags;
	__u64 va;
	__s64 len;
};

#define FASTRPC_419_MAX_DSP_ATTRIBUTES	7

struct fastrpc_419_dsp_capabilities {
	__u32 domain;
	__u32 dsp_attributes[FASTRPC_419_MAX_DSP_ATTRIBUTES];
};

#define FASTRPC_419_IOCTL_INVOKE	_IOWR('R', 1, struct fastrpc_419_invoke)
#define FASTRPC_419_IOCTL_MMAP		_IOWR('R', 2, struct fastrpc_req_mmap)
#define FASTRPC_419_IOCTL_MUNMAP	_IOWR('R', 3, struct fastrpc_req_munmap)
#define FASTRPC_419_IOCTL_INVOKE_FD	_IOWR('R', 4, struct fastrpc_419_invoke_fd)
#define FASTRPC_419_IOCTL_SETMODE	_IOWR('R', 5, __u32)
#define FASTRPC_419_IOCTL_INIT		_IOWR('R', 6, struct fastrpc_419_init)
#define FASTRPC_419_IOCTL_INVOKE_ATTRS	_IOWR('R', 7, struct fastrpc_419_invoke_attrs)
#define FASTRPC_419_IOCTL_GETINFO	_IOWR('R', 8, __u32)
#define FASTRPC_419_IOCTL_GETPERF	_IOWR('R', 9, struct fastrpc_419_perf)
#define FASTRPC_419_IOCTL_INIT_ATTRS	_IOWR('R', 10, struct fastrpc_419_init_attrs)
#define FASTRPC_419_IOCTL_INVOKE_CRC	_IOWR('R', 11, struct fastrpc_419_invoke_crc)
#define FASTRPC_419_IOCTL_CONTROL	_IOWR('R', 12, struct fastrpc_419_control)
#define FASTRPC_419_IOCTL_MUNMAP_FD	_IOWR('R', 13, struct fastrpc_419_munmap_fd)
#define FASTRPC_419_IOCTL_MMAP_64	_IOWR('R', 14, struct fastrpc_req_mmap)
#define FASTRPC_419_IOCTL_MUNMAP_64	_IOWR('R', 15, struct fastrpc_req_munmap)
#define FASTRPC_419_IOCTL_GET_DSP_INFO	_IOWR('R', 16, struct fastrpc_419_dsp_capabilities)

static int fastrpc_419_do_invoke(struct fastrpc_user *fl, u32 handle, u32 sc,
				 u64 pra_ptr, u64 fds_ptr, u64 attrs_ptr)
{
	struct fastrpc_invoke_args *args = NULL;
	struct fastrpc_419_remote_arg *ra = NULL;
	s32 *fds = NULL;
	u32 *attrs = NULL;
	u32 nscalars, i;
	int err;

	nscalars = REMOTE_SCALARS_LENGTH(sc);
	if (nscalars) {
		args = kcalloc(nscalars, sizeof(*args), GFP_KERNEL);
		ra = kcalloc(nscalars, sizeof(*ra), GFP_KERNEL);
		if (!args || !ra) {
			err = -ENOMEM;
			goto out;
		}
		if (copy_from_user(ra, (void __user *)(uintptr_t)pra_ptr,
				   nscalars * sizeof(*ra))) {
			err = -EFAULT;
			goto out;
		}
		if (fds_ptr) {
			fds = kcalloc(nscalars, sizeof(*fds), GFP_KERNEL);
			if (!fds) {
				err = -ENOMEM;
				goto out;
			}
			if (copy_from_user(fds, (void __user *)(uintptr_t)fds_ptr,
					   nscalars * sizeof(*fds))) {
				err = -EFAULT;
				goto out;
			}
		}
		if (attrs_ptr) {
			attrs = kcalloc(nscalars, sizeof(*attrs), GFP_KERNEL);
			if (!attrs) {
				err = -ENOMEM;
				goto out;
			}
			if (copy_from_user(attrs, (void __user *)(uintptr_t)attrs_ptr,
					   nscalars * sizeof(*attrs))) {
				err = -EFAULT;
				goto out;
			}
		}
		for (i = 0; i < nscalars; i++) {
			args[i].ptr = ra[i].pv;
			args[i].length = ra[i].len;
			args[i].fd = fds ? fds[i] : -1;
			args[i].attr = attrs ? attrs[i] : 0;
		}
	}

	err = fastrpc_internal_invoke(fl, false, handle, sc, args);
out:
	kfree(attrs);
	kfree(fds);
	kfree(ra);
	kfree(args);
	return err;
}

static int fastrpc_419_init_create_static(struct fastrpc_user *fl,
					  const struct fastrpc_419_init *init)
{
	struct fastrpc_invoke_args *args;
	struct fastrpc_phy_page pages[1] = { };
	char *name;
	int err;
	struct {
		int client_id;
		u32 namelen;
		u32 pageslen;
	} inbuf;
	u32 sc;

	if (!init->file || !init->filelen || init->filelen > INIT_FILE_NAMELEN_MAX)
		return -EINVAL;

	args = kcalloc(FASTRPC_CREATE_STATIC_PROCESS_NARGS, sizeof(*args), GFP_KERNEL);
	if (!args)
		return -ENOMEM;

	name = memdup_user((void __user *)(uintptr_t)init->file, init->filelen);
	if (IS_ERR(name)) {
		kfree(args);
		return PTR_ERR(name);
	}

	inbuf.client_id = fl->client_id;
	inbuf.namelen = init->filelen;
	inbuf.pageslen = 0;

	fl->pd = USER_PD;
	args[0].ptr = (u64)(uintptr_t)&inbuf;
	args[0].length = sizeof(inbuf);
	args[0].fd = -1;

	args[1].ptr = (u64)(uintptr_t)name;
	args[1].length = inbuf.namelen;
	args[1].fd = -1;

	if (!fl->cctx->remote_heap && init->memlen) {
		err = fastrpc_remote_heap_alloc(fl, fl->sctx->dev, init->memlen,
						&fl->cctx->remote_heap);
		if (err) {
			kfree(name);
			kfree(args);
			return err;
		}
		if (fl->cctx->vmcount) {
			u64 src_perms = BIT(QCOM_SCM_VMID_HLOS);

			err = qcom_scm_assign_mem(fl->cctx->remote_heap->phys,
						  (u64)fl->cctx->remote_heap->size,
						  &src_perms, fl->cctx->vmperms,
						  fl->cctx->vmcount);
			if (err) {
				fastrpc_buf_free(fl->cctx->remote_heap);
				fl->cctx->remote_heap = NULL;
				kfree(name);
				kfree(args);
				return err;
			}
		}
	}
	if (fl->cctx->remote_heap) {
		pages[0].addr = fl->cctx->remote_heap->phys;
		pages[0].size = fl->cctx->remote_heap->size;
		inbuf.pageslen = 1;
	}
	args[2].ptr = (u64)(uintptr_t)pages;
	args[2].length = sizeof(*pages);
	args[2].fd = -1;

	sc = FASTRPC_SCALARS(FASTRPC_RMID_INIT_CREATE_STATIC, 3, 0);
	err = fastrpc_internal_invoke(fl, true, FASTRPC_INIT_HANDLE, sc, args);
	kfree(name);
	kfree(args);
	return err;
}

static int fastrpc_419_init_create(struct fastrpc_user *fl,
				   const struct fastrpc_419_init *init,
				   bool have_attrs, u32 attrs, u32 siglen)
{
	struct fastrpc_init_create create = {
		.filelen = init->filelen,
		.filefd = init->filefd,
		.attrs = have_attrs ? attrs : 0,
		.siglen = have_attrs ? siglen : 0,
		.file = init->file,
	};

	return fastrpc_init_create_process_kernel(fl, &create);
}

static int fastrpc_419_getinfo(struct fastrpc_user *fl, char __user *argp)
{
	u32 cid;

	if (copy_from_user(&cid, argp, sizeof(cid)))
		return -EFAULT;
	if (cid != fl->cctx->domain_id)
		return -EINVAL;

	/* 4.19 returns whether the APPS SMMU maps the FastRPC buffers. */
	cid = 1;
	if (copy_to_user(argp, &cid, sizeof(cid)))
		return -EFAULT;
	return 0;
}

static int fastrpc_419_get_dsp_info(struct fastrpc_user *fl, char __user *argp)
{
	struct fastrpc_419_dsp_capabilities caps;
	int i, err;

	if (copy_from_user(&caps, argp, sizeof(caps)))
		return -EFAULT;
	if (caps.domain != fl->cctx->domain_id)
		return -EINVAL;

	memset(caps.dsp_attributes, 0, sizeof(caps.dsp_attributes));
	for (i = 0; i < FASTRPC_419_MAX_DSP_ATTRIBUTES; i++) {
		struct fastrpc_ioctl_capability cap = {
			.attribute_id = i,
		};

		err = fastrpc_get_info_from_kernel(&cap, fl);
		if (err)
			return err;
		caps.dsp_attributes[i] = cap.capability;
	}

	if (copy_to_user(argp, &caps, sizeof(caps)))
		return -EFAULT;
	return 0;
}

static int fastrpc_419_munmap_fd(char __user *argp)
{
	struct fastrpc_419_munmap_fd req;

	if (copy_from_user(&req, argp, sizeof(req)))
		return -EFAULT;

	/*
	 * Mainline maps are released when the invoke context is freed.  The
	 * 4.19 call only releases KEEP_MAP persistent mappings, which mainline
	 * never creates; accepting it keeps legacy daemons from failing their
	 * cleanup path.
	 */
	return 0;
}

static bool fastrpc_419_compat_ioctl(struct fastrpc_user *fl, unsigned int cmd,
				     unsigned long arg, long *out_err)
{
	char __user *argp = (char __user *)arg;

	switch (cmd) {
	case FASTRPC_419_IOCTL_SETMODE:
		/* 4.19 values: parallel 0, serial 1, profile 2, session 4. */
		*out_err = (arg == 0 || arg == 1 || arg == 2 || arg == 4) ? 0 : -ENOTTY;
		return true;
	case FASTRPC_419_IOCTL_GETINFO:
		*out_err = fastrpc_419_getinfo(fl, argp);
		return true;
	case FASTRPC_419_IOCTL_GETPERF:
		*out_err = -EOPNOTSUPP;
		return true;
	case FASTRPC_419_IOCTL_CONTROL: {
		struct fastrpc_419_control ctrl;

		if (copy_from_user(&ctrl, argp, sizeof(ctrl))) {
			*out_err = -EFAULT;
			return true;
		}
		if (ctrl.req == 2) {
			ctrl.data[0] = 0;
			if (copy_to_user(argp, &ctrl, sizeof(ctrl))) {
				*out_err = -EFAULT;
				return true;
			}
		}
		*out_err = 0;
		return true;
	}
	case FASTRPC_419_IOCTL_INIT:
	case FASTRPC_419_IOCTL_INIT_ATTRS: {
		struct fastrpc_419_init_attrs init_attrs = { };
		struct fastrpc_419_init *init = &init_attrs.init;
		bool have_attrs = (cmd == FASTRPC_419_IOCTL_INIT_ATTRS);
		size_t init_len = have_attrs ? sizeof(init_attrs) : sizeof(*init);

		if (copy_from_user(&init_attrs, argp, init_len)) {
			*out_err = -EFAULT;
			return true;
		}

		if (init->flags == 2) {
			*out_err = fastrpc_419_init_create_static(fl, init);
		} else if (init->flags == 1) {
			*out_err = fastrpc_419_init_create(fl, init, have_attrs,
							   init_attrs.attrs,
							   init_attrs.siglen);
		} else if (init->flags == 3) {
			*out_err = fastrpc_init_attach(fl, SENSORS_PD);
		} else if (init->flags == 0) {
			*out_err = fastrpc_init_attach(fl, ROOT_PD);
		} else {
			*out_err = -EINVAL;
		}
		return true;
	}
	case FASTRPC_419_IOCTL_INVOKE: {
		struct fastrpc_419_invoke inv;

		if (copy_from_user(&inv, argp, sizeof(inv))) {
			*out_err = -EFAULT;
			return true;
		}
		*out_err = fastrpc_419_do_invoke(fl, inv.handle, inv.sc, inv.pra,
						 0, 0);
		return true;
	}
	case FASTRPC_419_IOCTL_INVOKE_FD: {
		struct fastrpc_419_invoke_fd inv;

		if (copy_from_user(&inv, argp, sizeof(inv))) {
			*out_err = -EFAULT;
			return true;
		}
		*out_err = fastrpc_419_do_invoke(fl, inv.inv.handle, inv.inv.sc,
						 inv.inv.pra, inv.fds, 0);
		return true;
	}
	case FASTRPC_419_IOCTL_INVOKE_ATTRS: {
		struct fastrpc_419_invoke_attrs inv;

		if (copy_from_user(&inv, argp, sizeof(inv))) {
			*out_err = -EFAULT;
			return true;
		}
		*out_err = fastrpc_419_do_invoke(fl, inv.inv.handle, inv.inv.sc,
						 inv.inv.pra, inv.fds, inv.attrs);
		return true;
	}
	case FASTRPC_419_IOCTL_INVOKE_CRC: {
		struct fastrpc_419_invoke_crc inv;

		if (copy_from_user(&inv, argp, sizeof(inv))) {
			*out_err = -EFAULT;
			return true;
		}
		*out_err = fastrpc_419_do_invoke(fl, inv.inv.handle, inv.inv.sc,
						 inv.inv.pra, inv.fds, inv.attrs);
		return true;
	}
	case FASTRPC_419_IOCTL_MMAP:
	case FASTRPC_419_IOCTL_MMAP_64: {
		struct fastrpc_req_mmap req;

		if (copy_from_user(&req, argp, sizeof(req))) {
			*out_err = -EFAULT;
			return true;
		}
		if (!req.size || req.size > (64UL * 1024 * 1024)) {
			*out_err = -EINVAL;
			return true;
		}
		*out_err = fastrpc_req_mmap(fl, argp);
		return true;
	}
	case FASTRPC_419_IOCTL_MUNMAP:
	case FASTRPC_419_IOCTL_MUNMAP_64:
		*out_err = fastrpc_req_munmap(fl, argp);
		return true;
	case FASTRPC_419_IOCTL_MUNMAP_FD:
		*out_err = fastrpc_419_munmap_fd(argp);
		return true;
	case FASTRPC_419_IOCTL_GET_DSP_INFO:
		*out_err = fastrpc_419_get_dsp_info(fl, argp);
		return true;
	default:
		return false;
	}
}
"""

# 1. Refactor the mainline INIT_CREATE implementation into a kernel-struct
#    entry point shared by the native and 4.19 ABI paths.
s = repl(
    s,
    "static int fastrpc_init_create_process(struct fastrpc_user *fl,\n"
    "\t\t\t\t\tchar __user *argp)\n"
    "{\n"
    "\tstruct fastrpc_init_create init;\n",
    "static int fastrpc_init_create_process_kernel(struct fastrpc_user *fl,\n"
    "\t\t\t\t\t      const struct fastrpc_init_create *init_in)\n"
    "{\n"
    "\tstruct fastrpc_init_create init = *init_in;\n",
    "fastrpc_init_create_process signature",
)
create_idx = s.index("static int fastrpc_init_create_process_kernel(")
create_before, create_after = s[:create_idx], s[create_idx:]
create_after = repl(
    create_after,
    "\tif (copy_from_user(&init, argp, sizeof(init))) {\n"
    "\t\terr = -EFAULT;\n"
    "\t\tgoto err;\n"
    "\t}\n\n",
    "",
    "fastrpc_init_create_process copy_from_user",
)
s = create_before + create_after
s = repl(
    s,
    "err:\n"
    "\tkfree(args);\n\n"
    "\treturn err;\n"
    "}\n\n"
    "static struct fastrpc_session_ctx *fastrpc_session_alloc(",
    "err:\n"
    "\tkfree(args);\n\n"
    "\treturn err;\n"
    "}\n\n"
    "static int fastrpc_init_create_process(struct fastrpc_user *fl,\n"
    "\t\t\t\t\tchar __user *argp)\n"
    "{\n"
    "\tstruct fastrpc_init_create init;\n\n"
    "\tif (copy_from_user(&init, argp, sizeof(init)))\n"
    "\t\treturn -EFAULT;\n\n"
    "\treturn fastrpc_init_create_process_kernel(fl, &init);\n"
    "}\n\n"
    "static struct fastrpc_session_ctx *fastrpc_session_alloc(",
    "fastrpc_init_create_process wrapper",
)

# 2. Mark the compat devices and route only those through the 4.19 dispatcher.
s = repl(
    s,
    "struct fastrpc_device {\n"
    "\tstruct fastrpc_channel_ctx *cctx;\n"
    "\tstruct miscdevice miscdev;\n"
    "\tbool secure;\n"
    "};\n",
    "struct fastrpc_device {\n"
    "\tstruct fastrpc_channel_ctx *cctx;\n"
    "\tstruct miscdevice miscdev;\n"
    "\tbool secure;\n"
    "\tbool compat;\n"
    "};\n",
    "fastrpc_device compat field",
)
s = repl(
    s,
    "\tbool is_secure_dev;\n",
    "\tbool is_secure_dev;\n"
    "\tbool legacy_abi;\n",
    "fastrpc_user legacy field",
)
s = repl(
    s,
    "\tfl->cctx = cctx;\n"
    "\tfl->is_secure_dev = fdevice->secure;\n",
    "\tfl->cctx = cctx;\n"
    "\tfl->is_secure_dev = fdevice->secure;\n"
    "\tfl->legacy_abi = fdevice->compat;\n",
    "fastrpc open legacy flag",
)
s = repl(
    s,
    "\tfdev->miscdev.name = name;\n",
    "\tfdev->miscdev.name = name;\n"
    "\tfdev->compat = true;\n",
    "compat device marker",
)
s = repl(
    s,
    "\terr = misc_register(&fdev->miscdev);\n",
    "\tfdev->miscdev.mode = 0666;\n"
    "\terr = misc_register(&fdev->miscdev);\n",
    "misc device mode",
    count=2,
)

# 3. Add the compat aliases for all supported legacy domains.  The ADSP alias
#    already exists upstream; keep it and extend the same mechanism.
s = repl(
    s,
    "static int fastrpc_get_domain_id(const char *domain)\n",
    "static void fastrpc_compat_device_register_legacy(struct device *dev,\n"
    "\t\t\t\t\t\t  struct fastrpc_channel_ctx *cctx,\n"
    "\t\t\t\t\t\t  int domain_id)\n"
    "{\n"
    "\tconst char *name;\n"
    "\tconst char *secure_name;\n\n"
    "\tswitch (domain_id) {\n"
    "\tcase ADSP_DOMAIN_ID:\n"
    "\t\tname = \"adsprpc-smd\";\n"
    "\t\tsecure_name = \"adsprpc-smd-secure\";\n"
    "\t\tbreak;\n"
    "\tcase MDSP_DOMAIN_ID:\n"
    "\t\tname = \"mdsprpc-smd\";\n"
    "\t\tsecure_name = \"mdsprpc-smd-secure\";\n"
    "\t\tbreak;\n"
    "\tcase SDSP_DOMAIN_ID:\n"
    "\t\tname = \"sdsprpc-smd\";\n"
    "\t\tsecure_name = \"sdsprpc-smd-secure\";\n"
    "\t\tbreak;\n"
    "\tcase CDSP_DOMAIN_ID:\n"
    "\t\tname = \"cdsprpc-smd\";\n"
    "\t\tsecure_name = \"cdsprpc-smd-secure\";\n"
    "\t\tbreak;\n"
    "\tcase GDSP_DOMAIN_ID:\n"
    "\t\tname = \"gdsprpc-smd\";\n"
    "\t\tsecure_name = \"gdsprpc-smd-secure\";\n"
    "\t\tbreak;\n"
    "\tdefault:\n"
    "\t\treturn;\n"
    "\t}\n\n"
    "\tfastrpc_compat_device_register(dev, cctx, false, name);\n"
    "\tfastrpc_compat_device_register(dev, cctx, true, secure_name);\n"
    "}\n\n"
    "static int fastrpc_get_domain_id(const char *domain)\n",
    "compat alias helper",
)
s = repl(
    s,
    "\t\t/*\n"
    "\t\t * Keep native /dev/fastrpc-* nodes and also expose Qualcomm\n"
    "\t\t * userspace compat /dev/adsprpc-smd{,-secure} aliases on ADSP.\n"
    "\t\t */\n"
    "\t\tif (domain_id == ADSP_DOMAIN_ID) {\n"
    "\t\t\tfastrpc_compat_device_register(rdev, data, false,\n"
    "\t\t\t\t\t\t       \"adsprpc-smd\");\n"
    "\t\t\tfastrpc_compat_device_register(rdev, data, true,\n"
    "\t\t\t\t\t\t       \"adsprpc-smd-secure\");\n"
    "\t\t}\n",
    "\t\tfastrpc_compat_device_register_legacy(rdev, data, domain_id);\n",
    "ADSP-only alias block",
)
s = repl(
    s,
    "\t\terr = fastrpc_device_register(rdev, data, false, domain);\n"
    "\t\tif (err)\n"
    "\t\t\tgoto err_deregister_fdev;\n"
    "\t\tbreak;\n",
    "\t\terr = fastrpc_device_register(rdev, data, false, domain);\n"
    "\t\tif (err)\n"
    "\t\t\tgoto err_deregister_fdev;\n"
    "\t\tfastrpc_compat_device_register_legacy(rdev, data, domain_id);\n"
    "\t\tbreak;\n",
    "CDSP compat aliases",
)

# 4. Insert the 4.19 implementation before the ioctl dispatcher.
anchor = "static long fastrpc_device_ioctl(struct file *file, unsigned int cmd,"
s = repl(s, anchor, COMPAT_CODE + "\n" + anchor, "fastrpc_device_ioctl anchor")

old_switch = "\tswitch (cmd) {\n\tcase FASTRPC_IOCTL_INVOKE:"
new_switch = (
    "\tif (fl->legacy_abi) {\n"
    "\t\tlong compat_err = 0;\n\n"
    "\t\tif (fastrpc_419_compat_ioctl(fl, cmd, arg, &compat_err))\n"
    "\t\t\treturn compat_err;\n"
    "\t}\n\n"
    "\tswitch (cmd) {\n"
    "\tcase FASTRPC_IOCTL_INVOKE:"
)
s = repl(s, old_switch, new_switch, "fastrpc_device_ioctl switch")

# 5. Keep the existing reliability fixes (service retry, sysfs mode, wait state,
#    loud unhandled ioctl).
s = repl(
    s,
    "\tdefault:\n\t\terr = -ENOTTY;",
    "\tdefault:\n"
    "\t\tpr_warn_ratelimited(\"fastrpc: unhandled ioctl 0x%x (nr=%u size=%u)\\n\", cmd, _IOC_NR(cmd), _IOC_SIZE(cmd));\n"
    "\t\terr = -ENOTTY;",
    "ENOTTY log",
)
s = repl(
    s,
    "\tfl->sctx = fastrpc_session_alloc(fl);\n\tif (!fl->sctx) {",
    "\tfl->sctx = fastrpc_session_alloc(fl);\n"
    "\tif (!fl->sctx) {\n"
    "\t\tint __tries;\n"
    "\t\tfor (__tries = 0; __tries < 50 && !fl->sctx; __tries++) {\n"
    "\t\t\tschedule_timeout_interruptible(msecs_to_jiffies(20));\n"
    "\t\t\tfl->sctx = fastrpc_session_alloc(fl);\n"
    "\t\t}\n"
    "\t}\n"
    "\tif (!fl->sctx) {",
    "session allocation retry",
)
p.write_text(s)
print(f"Patched {p} with 4.19 compat v2 (per-domain aliases, fd/attr forwarding, INIT create)")

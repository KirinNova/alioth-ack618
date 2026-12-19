#!/usr/bin/env python3
"""Rate-limit DPU CMD-mode wait_for_idle timeout logs in dpu_encoder_phys_cmd.c.

Prevents repeated CMD-mode kickoff timeouts (every ~200 ms) from flooding the
2 MiB kernel log ring buffer, pushing out early 0..20s probe diagnostics, and
starving console/USB/ADB during display bring-up.
"""
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <dpu_encoder_phys_cmd.c>", file=sys.stderr)
        return 1

    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")
    marker = "/* alioth: ratelimit wait_for_idle error */"
    if marker in src:
        print(f"Already patched: {p}")
        return 0

    # Mainline 6.19-style DPU_ERROR_CMDENC() form
    old = (
        '\t\tDPU_ERROR_CMDENC(cmd_enc, "failed wait_for_idle: id:%u ret:%d pp:%d\\n",\n'
        '\t\t\t\t cmd_enc->base.parent->base.id, ret,\n'
        '\t\t\t\t phys_enc->hw_pp->idx - PINGPONG_0);'
    )
    new = (
        f"\t\t{marker}\n"
        '\t\tDRM_ERROR_RATELIMITED("[dpu error]enc%u failed wait_for_idle: ret:%d pp:%d\\n",\n'
        '\t\t\t\t      cmd_enc->base.parent->base.id, ret,\n'
        '\t\t\t\t      phys_enc->hw_pp->idx - PINGPONG_0);'
    )
    # ACK 6.18 (android17-6.18 / -lts) uses plain DRM_ERROR() here
    old_ack = (
        '\t\tDRM_ERROR("failed wait_for_idle: id:%u ret:%d pp:%d\\n",\n'
        '\t\t\t  DRMID(phys_enc->parent), ret,\n'
        '\t\t\t  phys_enc->hw_pp->idx - PINGPONG_0);'
    )
    new_ack = (
        f"\t\t{marker}\n"
        '\t\tDRM_ERROR_RATELIMITED("failed wait_for_idle: id:%u ret:%d pp:%d\\n",\n'
        '\t\t\t\t     DRMID(phys_enc->parent), ret,\n'
        '\t\t\t\t     phys_enc->hw_pp->idx - PINGPONG_0);'
    )

    for old_src, new_src in ((old, new), (old_ack, new_ack)):
        if old_src in src:
            p.write_text(src.replace(old_src, new_src, 1), encoding="utf-8")
            print(f"Patched {p}: rate-limited dpu_encoder_phys_cmd wait_for_idle error")
            return 0

    print(f"WARNING: wait_for_idle anchor not found in {p}; skipping ratelimit", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

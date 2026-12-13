"""Probe the board read-only, including the installed devfreq accounting path."""

import platform
import re
import subprocess

from base import Path, digest, save


def run(*cmd):
    try:
        return subprocess.check_output(
            cmd, stderr=subprocess.STDOUT, text=True, timeout=6
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "不可读取"


def vendor(field):
    p = Path("/sys/kernel/debug/rknpu") / field
    try:
        return p.read_text().strip()
    except OSError:
        return run("sudo", "-n", "cat", str(p))


def board():
    k = platform.release()
    r = {
        "kernel": k,
        "board": Path("/proc/device-tree/model").read_bytes().decode().strip("\0"),
        "devfreq": {},
        "thermal": {},
        "hwmon": {},
    }
    for p in Path("/sys/class/devfreq").glob("*"):
        if not re.search(r"npu|gpu", p.name):
            continue
        r["devfreq"][p.name] = {
            f: run("cat", str(p / f))
            for f in "name load cur_freq available_frequencies min_freq max_freq governor".split()
        }
    for p in Path("/sys/class/thermal").glob("thermal_zone*"):
        r["thermal"][run("cat", str(p / "type"))] = run("cat", str(p / "temp"))
    for p in Path("/sys/class/hwmon").glob("*"):
        r["hwmon"][run("cat", str(p / "name"))] = [x.name for x in p.glob("*_input")]
    r["version"] = vendor("version")
    r["load"] = vendor("load")
    r["runtime"] = next(
        (
            line
            for line in run("strings", "/usr/lib/librknnrt.so").splitlines()
            if line.startswith("librknnrt version:")
        ),
        None,
    )
    system = Path("/boot/System.map-" + k)
    img = Path("/boot/Image-" + k)
    if system.exists() and img.exists():
        sym = {
            v[2]: int(v[0], 16)
            for v in (s.split() for s in system.read_text().splitlines())
            if len(v) > 2
        }
        r["boot_sha256"] = digest(img)
        for func in ("npu_devfreq_get_dev_status", "rknpu_devfreq_init", "load_show"):
            if func not in sym:
                continue
            off = sym[func] - sym["_text"]
            size = min(3000, min(x for x in sym.values() if x > sym[func]) - sym[func])
            out = run(
                "objdump",
                "-D",
                "-b",
                "binary",
                "-m",
                "aarch64",
                "--start-address=" + str(off),
                "--stop-address=" + str(off + size),
                str(img),
            )
            # Keep only accounting expressions, without addresses.
            r[func] = [
                " ".join(l.split()[2:]).split(" //")[0]
                for l in out.splitlines()
                if re.search(r"^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+", l)
                and (
                    func.startswith("npu_")
                    or re.search(
                        r"#(968|976|984)\]|mov\s+x1, #0x1\s|udiv|lsl\s+x2|add\s+x2, x23",
                        l,
                    )
                )
            ]
    return r


if __name__ == "__main__":
    save("driver.json", board())

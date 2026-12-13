"""Bounded GPU-only OpenCL kernel with actual device event times and sysfs samples."""

import ctypes as C
import json
import threading
import time
from pathlib import Path

from health import OUT, capture, log, safe

ptr = C.c_void_p
u = C.c_uint
n = C.c_size_t
ref = C.byref
lib = C.CDLL("libOpenCL.so.1")


def invoke(name, *args, handle=False):
    fn = getattr(lib, name)
    if handle:
        fn.restype = ptr
        rc = C.c_int()
        obj = fn(*args, ref(rc))
        if obj and rc.value == 0:
            return ptr(obj)
        raise RuntimeError((name, rc.value))
    error = fn(*args)
    if error:
        raise RuntimeError((name, error))


def run():
    log("gpu-start")
    platform, device = ptr(), ptr()
    invoke("clGetPlatformIDs", 1, ref(platform), None)
    invoke("clGetDeviceIDs", platform, C.c_ulong(4), 1, ref(device), None)
    buf = C.create_string_buffer(256)
    invoke("clGetDeviceInfo", device, 0x102B, n(256), buf, None)
    chip = buf.value.decode()
    ctx = invoke("clCreateContext", None, 1, ref(device), None, None, handle=True)
    queue = invoke("clCreateCommandQueue", ctx, device, C.c_ulong(2), handle=True)
    code = C.c_char_p(b"""__kernel void work(__global float *out){
        int i=get_global_id(0); float x=(float)i * 0.00001f;
        for(int j=0;j<512;j++) x=fma(x,0.9999f,0.001f);
        out[i]=x;
    }""")
    program = invoke("clCreateProgramWithSource", ctx, 1, ref(code), None, handle=True)
    invoke("clBuildProgram", program, 1, ref(device), None, None, None)
    kernel = invoke("clCreateKernel", program, b"work", handle=True)
    size = n(32768)
    mem = invoke("clCreateBuffer", ctx, C.c_ulong(1), n(size.value * 4), None, handle=True)
    invoke("clSetKernelArg", kernel, 0, n(C.sizeof(ptr)), ref(mem))
    (dev,) = Path("/sys/class/devfreq").glob("*gpu*")
    rows = []
    stop = threading.Event()
    phase = "idle"

    def poll():
        try:
            while not stop.is_set():
                s = capture()
                if not safe(s):
                    break

                def read(k):
                    return (dev / k).read_text().strip()

                rows.append(
                    [
                        phase,
                        s["mono_ms"],
                        read("load"),
                        read("device/utilisation"),
                        read("cur_freq"),
                        max(s["zones_c"].values()),
                    ]
                )
                stop.wait(0.12)
        finally:
            stop.set()

    t = threading.Thread(target=poll)
    t.start()
    results = {}
    try:
        time.sleep(2)
        for name, duration, pause in [("short", 1, 0.007), ("load", 4, 0.0005)]:
            phase = name
            start = time.monotonic()
            calls = ns = 0
            while time.monotonic() - start < duration:
                if stop.is_set():
                    raise RuntimeError("监测中止")
                ev = ptr()
                invoke(
                    "clEnqueueNDRangeKernel",
                    queue,
                    kernel,
                    1,
                    None,
                    ref(size),
                    None,
                    0,
                    None,
                    ref(ev),
                )
                invoke("clFinish", queue)

                def timestamp(key, ev=ev):
                    v = C.c_ulonglong()
                    invoke("clGetEventProfilingInfo", ev, key, n(8), ref(v), None)
                    return v.value

                ns += timestamp(0x1283) - timestamp(0x1282)
                invoke("clReleaseEvent", ev)
                calls += 1
                time.sleep(pause)
            results[name] = {
                "seconds": time.monotonic() - start,
                "calls": calls,
                "kernel_ms": ns / 1e6,
            }
        phase = "stop"
        time.sleep(3)
    finally:
        stop.set()
        t.join()
        with (OUT / "gpu.tsv").open("w") as f:
            f.write("phase\tmono_ms\tdevfreq_raw\tmali_utilisation\tcur_freq_hz\tmax_temp_c\n")
            for row in rows:
                f.write("\t".join(map(str, row)) + "\n")
    summary = {
        "device": chip,
        "period_raw": (dev / "device/utilisation_period").read_text().strip(),
        "work": results,
    }
    for k in ["idle", "short", "load", "stop"]:
        pairs = [(int(x[2].partition("@")[0]), int(x[3]), int(x[4])) for x in rows if x[0] == k]
        summary[k] = {
            "n": len(pairs),
            "devfreq": [min(a for a, b, c in pairs), max(a for a, b, c in pairs)],
            "driver": [min(b for a, b, c in pairs), max(b for a, b, c in pairs)],
            "freqs": sorted({c for a, b, c in pairs}),
        }
    (OUT / "gpu.json").write_text(json.dumps(summary, indent=2))
    print(summary)
    log("gpu-end")


if __name__ == "__main__":
    run()

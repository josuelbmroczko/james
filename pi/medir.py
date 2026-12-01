#!/usr/bin/env python3
"""Mede se o James está fluido no Pi. Uso:  python3 medir.py [segundos]
Lê só /proc e vcgencmd (não pesa nada)."""
import os
import subprocess
import sys
import time

DUR = int(sys.argv[1]) if len(sys.argv) > 1 else 60


def pid_james():
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                cmd = open(f"/proc/{p}/cmdline", "rb").read().replace(b"\0", b" ").decode()
            except OSError:
                continue
            if "james.py" in cmd and "medir" not in cmd:
                return int(p)
    return None


def cpu_total():
    v = list(map(int, open("/proc/stat").readline().split()[1:]))
    return sum(v), v[3] + v[4]


def cpu_proc(pid):
    c = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(c[11]) + int(c[12])


def rss_mb(pid):
    for ln in open(f"/proc/{pid}/status"):
        if ln.startswith("VmRSS:"):
            return int(ln.split()[1]) / 1024
    return 0


def threads(pid):
    out = {}
    for t in os.listdir(f"/proc/{pid}/task"):
        try:
            nome = open(f"/proc/{pid}/task/{t}/comm").read().strip()
            c = open(f"/proc/{pid}/task/{t}/stat").read().rsplit(")", 1)[1].split()
            out[nome] = out.get(nome, 0) + int(c[11]) + int(c[12])
        except OSError:
            pass
    return out


def mem():
    m = {}
    for ln in open("/proc/meminfo"):
        k, v = ln.split(":")
        m[k] = int(v.split()[0]) / 1024
    return m


def vc(*a):
    try:
        return subprocess.run(["vcgencmd", *a], capture_output=True, text=True, timeout=3).stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "?"


pid = pid_james()
if not pid:
    sys.exit("James não está rodando (sudo systemctl start james)")
hz = os.sysconf("SC_CLK_TCK")
ncpu = os.cpu_count()
print(f"Medindo James (pid {pid}) por {DUR}s... use o James normalmente (fale, abra o painel).")

t0, i0 = cpu_total()
p0 = cpu_proc(pid)
th0 = threads(pid)
picos_cpu, rss_max, disp_min, swap_max, temp_max = 0.0, 0.0, 1e9, 0.0, 0.0
ultimo_t, ultimo_i, ultimo_p = t0, i0, p0
for _ in range(DUR):
    time.sleep(1)
    t, i = cpu_total()
    p = cpu_proc(pid)
    dt = t - ultimo_t
    if dt:
        picos_cpu = max(picos_cpu, 100 * (1 - (i - ultimo_i) / dt))
    ultimo_t, ultimo_i, ultimo_p = t, i, p
    rss_max = max(rss_max, rss_mb(pid))
    m = mem()
    disp_min = min(disp_min, m["MemAvailable"])
    swap_max = max(swap_max, m["SwapTotal"] - m["SwapFree"])
    try:
        temp_max = max(temp_max, int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000)
    except OSError:
        pass

t1, i1 = cpu_total()
p1 = cpu_proc(pid)
th1 = threads(pid)
cpu_sis = 100 * (1 - (i1 - i0) / (t1 - t0))
cpu_james = 100 * (p1 - p0) / hz / DUR / ncpu
m = mem()

print("\n========== RESULTADO ==========")
print(f"RAM total do Pi ........ {m['MemTotal']:.0f} MB")
print(f"RAM do James (máx) ..... {rss_max:.0f} MB")
print(f"RAM livre (mínimo) ..... {disp_min:.0f} MB")
print(f"Swap usada (máx) ....... {swap_max:.0f} MB")
print(f"CPU James (média) ...... {cpu_james:.0f}% dos {ncpu} núcleos")
print(f"CPU sistema média/pico . {cpu_sis:.0f}% / {picos_cpu:.0f}%")
print(f"Temperatura máx ........ {temp_max:.0f} °C")
thr = vc("get_throttled")
print(f"Throttling ............. {thr}  (0x0 = perfeito)")
print("\nCPU por parte do James (% de 1 núcleo):")
for nome, v in sorted(((n, 100 * (th1.get(n, 0) - th0.get(n, 0)) / hz / DUR) for n in th1),
                      key=lambda x: -x[1])[:8]:
    if v >= 0.5:
        print(f"  {nome:<16} {v:5.1f}%")

problemas = []
if disp_min < 200:
    problemas.append("pouca RAM livre")
if swap_max > 150:
    problemas.append("usando muita swap")
if picos_cpu > 95:
    problemas.append("CPU chegou no limite")
if temp_max > 78:
    problemas.append("esquentando (coloque dissipador)")
aviso = ""
try:
    bits = int(thr.split("=")[1], 16)
    if bits & 0x5:        # acontecendo AGORA
        problemas.append("fonte fraca ou calor reduzindo a velocidade AGORA")
    elif bits & 0x50000:  # aconteceu em algum momento desde que ligou
        aviso = "a fonte já teve queda de tensão desde que ligou (troque por uma de 2,5 A)"
except (IndexError, ValueError):
    pass
print("\nVEREDITO:", "FLUIDO ✔" if not problemas else "ATENÇÃO: " + ", ".join(problemas))
if aviso:
    print("AVISO:", aviso)

"""Pre-flight check for Poacher Detecting System. Run it before the demo:   python check_setup.py [--ble] [--node] [--mic [name]] [--file x.wav]

  * Python packages and model files
  * cameras (index, size) and a saved test picture per camera in data/camera_N.jpg
  * microphones
  * Bluetooth: with --ble it scans for 8 s and lists nearby devices with their address, name and signal, so you can copy the
    address of your ranger beacon into config.yaml (ble.tags[].address)
  * Microphone: with --mic it lists every input device, then listens for 15 s on the one the app would use (or the one
    named after --mic) and prints the sound level, the gunshot score and what the model thinks it hears. Play a
    gunshot recording near the microphone while it runs.
"""
import os
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")   # hide OpenCV probe warnings
import asyncio
import importlib
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OK, BAD, WARN = "[ OK ]", "[FAIL]", "[WARN]"
problems = 0


def say(tag, msg):
    global problems
    problems += tag == BAD
    print(f"{tag} {msg}")


print(f"Poacher Detecting System setup check  ({platform.system()}, Python {sys.version.split()[0]})\n")
for mod, why in (("cv2", "camera"), ("numpy", "maths"), ("ultralytics", "person detector"), ("ai_edge_litert", "gunshot detector"), ("sounddevice", "microphone"),
                 ("bleak", "bluetooth"), ("fastapi", "dashboard server"), ("yaml", "config")):
    try: importlib.import_module(mod); say(OK, f"{mod} ({why})")
    except Exception as e: say(BAD, f"{mod} ({why}) is not usable: {str(e)[:80]}")
for f in ("models/yolo11n.pt", "models/yamnet.tflite", "config.yaml"):
    say(OK if (ROOT / f).exists() else BAD, f"file {f}")

try:
    import cv2
    backend = cv2.CAP_DSHOW if platform.system() == "Windows" else cv2.CAP_ANY
    (ROOT / "data").mkdir(exist_ok=True); found = []
    for i in range(5):
        c = cv2.VideoCapture(i, backend); ok, fr = c.read() if c.isOpened() else (False, None); c.release()
        if ok:
            found.append(i); cv2.imwrite(str(ROOT / "data" / f"camera_{i}.jpg"), fr); say(OK, f"camera {i}: {fr.shape[1]}x{fr.shape[0]} (picture saved to data/camera_{i}.jpg)")
    if not found: say(BAD, "no camera found. Plug in the webcam and close other apps that use it (Zoom, Teams, Camera)")
    elif len(found) > 1: print(f"       {len(found)} cameras: with source: auto the system uses camera {found[-1]}. To force one, set source in config.yaml or run: set PG_CAMERA=0")
except Exception as e: say(BAD, f"camera check failed: {e}")

try:
    import sounddevice as sd
    mics = [d for d in sd.query_devices() if d["max_input_channels"] > 0]
    say(OK if mics else BAD, f"microphones: {', '.join(m['name'][:30] for m in mics[:3]) or 'none found'}")
except Exception as e: say(WARN, f"microphone check skipped: {str(e)[:80]}")


async def scan():
    from bleak import BleakScanner
    seen = {}
    def cb(d, adv): seen[d.address] = (adv.local_name or d.name or "", adv.rssi)
    async with BleakScanner(cb): await asyncio.sleep(8)
    return seen

def mic_test():
    import time
    import numpy as np
    import sounddevice as sd
    sys.path.insert(0, str(ROOT))
    from app.audio import SR, WIN, BangDetector, GunshotScorer, pick_microphone
    from app.config import load_config
    cfg = load_config()
    apis = sd.query_hostapis()
    print("\nInput devices (index, driver, name):")
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            print(f"   {i:>3}  {apis[d['hostapi']]['name'][:12]:<12} {d['name']}{'   <- Windows default' if i == sd.default.device[0] else ''}")
    k = sys.argv.index("--mic")
    want = sys.argv[k + 1] if len(sys.argv) > k + 1 else cfg["audio"].get("device")
    want = int(want) if isinstance(want, str) and want.isdigit() else want
    dev, name = pick_microphone(want)
    print(f"\nListening on: [{dev}] {name}")
    a = dict(cfg["audio"]); a["use_custom_head"] = False
    zero = GunshotScorer({**cfg, "audio": a})
    a2 = dict(cfg["audio"]); a2["use_custom_head"] = True
    try: head = GunshotScorer({**cfg, "audio": a2}); head = head if head.head else None
    except Exception: head = None
    rate = SR
    try: sd.check_input_settings(device=dev, samplerate=SR, channels=1)
    except Exception: rate = int(sd.query_devices(dev, "input")["default_samplerate"])
    print(f"Recording at {rate} Hz. PLAY A GUNSHOT SOUND NEAR THE MICROPHONE NOW (15 s)...\n")
    b = cfg["audio"].get("bang", {}); bd = BangDetector(b.get("min_db", -15), b.get("rise_db", 20), b.get("jump_db", 12)); fed = 0; bang_max = -120.0
    print("  time  level              gunshot  trained  loudest  rise  jump   what the model hears")
    buf = sd.rec(int(15 * rate), samplerate=rate, channels=1, dtype="float32", device=dev); best = (0, 0, None); clips = 0
    t0 = time.time()
    for step in range(1, 30):
        while time.time() - t0 < step * 0.5 + 0.05: time.sleep(0.02)
        end = int(step * 0.5 * rate); seg = buf[max(0, end - int(rate * WIN / SR)):end, 0]
        if rate != SR:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(SR, rate); seg = resample_poly(seg, SR // g, rate // g).astype(np.float32)
        lvl = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
        raw = buf[max(0, end - int(rate * 0.5)):end, 0]; clip = len(raw) and float(np.max(np.abs(raw))) >= 0.98
        clips += bool(clip)
        z, _, voice = zero.score_all(seg); h = head.score(seg)[0] if head else None
        new = buf[fed:end, 0]; fed = end
        if rate != SR:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(SR, rate); new = resample_poly(new, SR // g, rate // g).astype(np.float32)
        got = bd.feed(new); L = bd.last; bang_max = max(bang_max, L["db"])
        veto = cfg["audio"].get("bang", {}).get("voice_veto", 0.3)
        bflag = ("  (loud, but a voice: ignored)" if voice >= veto else "  <== LOUD BANG") if got else ""
        top = ", ".join(f"{l} {p:.2f}" for l, p in zero.explain(seg))
        flag = "  <== GUNSHOT" if z >= cfg["audio"].get("threshold", 0.35) else ""
        print(f"  {step * 0.5:4.1f}s {'#' * min(16, int(lvl * 160)):<16}  {z:6.2f}  {'' if h is None else f'{h:6.2f}':>7}  {L['db']:6.0f}  {L['rise']:4.0f}  {L['jump']:4.0f}   {top}{flag}{bflag}{'  CLIPPED' if clip else ''}")
        if z > best[0]: best = (z, step * 0.5, top)
    sd.wait()
    thr = cfg["audio"].get("threshold", 0.35)
    print(f"\n  Loudness detector: a bang needs loudest >= {bd.min_db} dB, rise >= {bd.rise_db} and jump >= {bd.jump_db}. Loudest sound heard: {bang_max:.0f} dB.")
    print("  Set audio.bang.min_db in config.yaml a few dB ABOVE the 'loudest' value of talking near the node and BELOW that of a shot.")
    if clips:
        say(WARN, f"the microphone was overloaded (CLIPPED) in {clips} of 29 steps. A clipped gunshot sounds like an engine to the")
        print("       model. Lower the input volume: Settings > System > Sound > Microphone (C-Media) > Input volume about 30-40,")
        print("       and turn Audio enhancements off. Then run the test again.")
    if best[0] >= thr: say(OK, f"gunshot heard (score {best[0]:.2f} at {best[1]} s, threshold {thr})")
    else:
        say(WARN, f"no gunshot above the threshold {thr} (best {best[0]:.2f}).")
        print("       If the level bars stayed empty, this is the wrong microphone: run  python check_setup.py --mic <index>  with")
        print("       another index from the list, then put that name in config.yaml -> audio.device.")
        print("       If the level moved but the score stayed low, play the sound louder and closer, from a speaker rather than a phone.")


def file_test(path):
    """Score a recording with the same 1 s windows as the live detector (no microphone involved)."""
    import numpy as np
    import soundfile as sf
    from math import gcd
    from scipy.signal import resample_poly
    sys.path.insert(0, str(ROOT))
    from app.audio import SR, WIN, GunshotScorer
    from app.config import load_config
    cfg = load_config(); zero = GunshotScorer(cfg); thr = cfg["audio"].get("threshold", 0.35)
    w, r = sf.read(path, dtype="float32", always_2d=True); w = w.mean(1)
    if r != SR: g = gcd(SR, r); w = resample_poly(w, SR // g, r // g).astype(np.float32)
    print(f"\nScoring {path} ({len(w) / SR:.1f} s) without the microphone:\n")
    best = 0.0
    for i in range(0, max(1, len(w) - WIN + 1), SR // 2):
        seg = w[i:i + WIN]; z, _ = zero.score(seg); best = max(best, z)
        top = ", ".join(f"{l} {p:.2f}" for l, p in zero.explain(seg))
        print(f"  {i / SR:5.1f}s  {z:5.2f}   {top}{'  <== GUNSHOT' if z >= thr else ''}")
    say(OK if best >= thr else WARN, f"best gunshot score {best:.2f} (threshold {thr})")


if "--file" in sys.argv:
    try: file_test(sys.argv[sys.argv.index("--file") + 1])
    except Exception as e: say(BAD, f"file test failed: {e}")

if "--mic" in sys.argv:
    try: mic_test()
    except Exception as e: say(BAD, f"microphone test failed: {e}")

if "--node" in sys.argv:
    sys.path.insert(0, str(ROOT))
    from app.config import load_config
    nl = load_config().get("node_link", {}); want = (nl.get("ble") or {}).get("name") or nl.get("node_id", "SIM8008")
    print(f"\nLooking for the sensor node '{want}' over Bluetooth for 8 seconds (power it on, and disconnect it from any phone)...")
    try:
        seen = asyncio.run(scan())
        hit = [(a, r) for a, (n, r) in seen.items() if n == want]
        if hit: say(OK, f"node '{want}' found at {hit[0][0]} with signal {hit[0][1]} dBm (-30 very close, -60 good, -85 weak)")
        else: say(WARN, f"node '{want}' not heard. Powered? Within about 10 m? Not connected to a phone? Programmed with the Bluetooth sketch? (tools\\upload_node.ps1)")
    except Exception as e: say(BAD, f"bluetooth scan failed: {e}. Turn Bluetooth on in Windows settings")

if "--ble" in sys.argv:
    print("\nScanning for Bluetooth devices for 8 seconds (hold your beacon close to the PC)...")
    try:
        seen = asyncio.run(scan())
        for addr, (name, rssi) in sorted(seen.items(), key=lambda kv: -kv[1][1])[:15]: print(f"   {addr}   {rssi:>4} dBm   {name or '(no name)'}")
        print("\nCopy the address of your beacon (strongest while held close) into config.yaml -> ble.tags[].address")
        if platform.system() == "Darwin": say(WARN, "macOS hides real Bluetooth addresses (you see long IDs, not MACs). Match by name instead, or ask for iBeacon matching")
    except Exception as e: say(BAD, f"bluetooth scan failed: {e}. Turn Bluetooth on in Windows settings")
else:
    print("\n(Run  python check_setup.py --ble  to scan for your ranger beacon's address,")
    print(" or  python check_setup.py --mic  to test gunshot detection on the microphone)")
print("\n" + ("All checks passed." if not problems else f"{problems} problem(s) found. Fix the [FAIL] lines above, then run again."))

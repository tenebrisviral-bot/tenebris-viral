import asyncio, json, os, re, sys, edge_tts
# usage: bn_voice2.py <ep> <voice-tag> <voice> <max_lines>
ep, tag, voice, maxl = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
RATES = [-2, -5, -3, -1]; PITCH = [0, 2, -1, 1]
async def one(text, out, rate, pitch):
    for k in range(6):
        try:
            await edge_tts.Communicate(text, voice, rate=f"{rate:+d}%", pitch=f"{pitch:+d}Hz").save(out); return
        except Exception as e:
            print("retry", k, e); await asyncio.sleep(2 + 2 * k)
    raise SystemExit("failed " + out)
async def main():
    lines = json.load(open(f"voice/{ep}/script_bn.json"))[:maxl]
    d = f"voice2/{ep}/{tag}"; os.makedirs(d, exist_ok=True)
    for i, t in enumerate(lines):
        parts = [p.strip() for p in re.split(r"(?<=[।?!])\s+", t) if p.strip()]
        for j, p in enumerate(parts):
            last = j == len(parts) - 1 and len(parts) > 1
            r = -7 if last else RATES[j % 4]; pt = -3 if last else PITCH[j % 4]
            out = f"{d}/{i:02d}_{j:02d}.mp3"
            if not os.path.exists(out): await one(p, out, r, pt)
        print("line", i, len(parts))
asyncio.run(main())

"""Bangla narration via Sarvam bulbul. Usage: bn_sarvam.py <ep> [speaker] [pace]
Reads voice/<ep>/script_bn.json, writes voice4/<ep>/NN.wav. Key from env only."""
import base64, json, os, sys, time, urllib.request, urllib.error

ep = sys.argv[1]
speaker = sys.argv[2] if len(sys.argv) > 2 else "bimal_bn_suspense"
pace = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
key = os.environ.get("SARVAM_API_KEY")
if not key:
    sys.exit("SARVAM_API_KEY is not set")
lines = json.load(open(f"voice/{ep}/script_bn.json", encoding="utf-8"))
os.makedirs(f"voice4/{ep}", exist_ok=True)
for i, text in enumerate(lines):
    out = f"voice4/{ep}/{i:02d}.wav"
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        print("have", out); continue
    body = json.dumps({"text": text, "language_code": "bn-IN", "speaker": speaker,
                       "model": "bulbul:v4-flash", "pace": pace,
                       "speech_sample_rate": 24000, "output_audio_codec": "wav"}).encode()
    for k in range(4):
        try:
            req = urllib.request.Request("https://api.sarvam.ai/text-to-speech", data=body,
                headers={"api-subscription-key": key, "Content-Type": "application/json"})
            r = json.load(urllib.request.urlopen(req, timeout=120))
            open(out, "wb").write(base64.b64decode(r["audios"][0]))
            print("ok", out, flush=True); break
        except urllib.error.HTTPError as e:
            print("retry", k, e.code, e.read()[:400], flush=True); time.sleep(3 + 3 * k)
        except Exception as e:
            print("retry", k, e, flush=True); time.sleep(3 + 3 * k)
    else:
        sys.exit(f"failed {out}")

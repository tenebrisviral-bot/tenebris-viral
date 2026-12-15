import json, os, sys, time, urllib.request, urllib.error
# usage: bn_eleven.py <ep> <voice_id>  -> voice3/<ep>/NN.mp3 (ElevenLabs eleven_v3, Bangla, emotion tags)
ep, vid = sys.argv[1], sys.argv[2]
key = os.environ["ELEVENLABS_API_KEY"]
lines = json.load(open(f"voice/{ep}/script_bn.json"))
tagf = f"voice/{ep}/tags.json"
tags = json.load(open(tagf)) if os.path.exists(tagf) else ["[calm, mysterious]"] * len(lines)
os.makedirs(f"voice3/{ep}", exist_ok=True)
for i, t in enumerate(lines):
    out = f"voice3/{ep}/{i:02d}.mp3"
    if os.path.exists(out): continue
    body = json.dumps({"text": f"{tags[i]} {t}", "model_id": "eleven_v3", "language_code": "bn",
                       "voice_settings": {"stability": 0.4, "similarity_boost": 0.8, "style": 0.6, "use_speaker_boost": True}}).encode()
    for k in range(5):
        try:
            r = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}?output_format=mp3_44100_128", body,
                                       {"xi-api-key": key, "Content-Type": "application/json"})
            open(out, "wb").write(urllib.request.urlopen(r, timeout=120).read()); print("ok", out); break
        except urllib.error.HTTPError as e:
            print("retry", k, e, e.read()[:300]); time.sleep(3 + 3 * k)
        except Exception as e:
            print("retry", k, e); time.sleep(3 + 3 * k)
    else: raise SystemExit("failed " + out)

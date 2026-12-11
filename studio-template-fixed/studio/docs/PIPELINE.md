# Tenebris video pipeline

Claude -> `submit_job` (Worker) -> GitHub Actions `produce.yml` -> `cloud/produce.py` -> release `tn-<job_id>`
-> `render_status` gives public media URLs -> Buffer schedules them.

## Job format
```json
{
  "dept": "drama|conspiracy|viral|skincare|cyber|luxury",
  "title": "...", "hook": "on-screen text, first 3 seconds",
  "caption": "...", "description": "...", "hashtags": ["#..."],
  "narrator_voice": "en-US-GuyNeural",
  "cast": {"Mira": {"gender": "female"}, "Dan": {"gender": "male", "rate": "-5%"}},
  "music": "assets/music/<licensed-file>.mp3", "music_credit": "source + licence",
  "scenes": [
    {"speaker": "Mira", "text": "spoken line (also the subtitle)",
     "image_prompt": "vertical cinematic still ...", "motion": "zoom_in|zoom_out|pan_left|pan_right",
     "stock_query": "optional stock-video search (Pexels or Pixabay key needed); replaces the AI picture", "voice": "optional explicit voice"}
  ]
}
```
Rules enforced by the code: every scene needs text (no silent scenes), each speaker gets a different voice,
output must be 1080x1920 with audible audio or the run fails. Length outside the department target is a warning.

Voices: edge-tts. Bengali: `bn-BD-NabanitaNeural`, `bn-BD-PradeepNeural`. List: `edge-tts --list-voices`.

## One-time setup
1. Cloudflare Worker: paste `cloudflare-worker/index.js` (v1.4.0) and Deploy.
2. GitHub repo -> Settings -> Secrets and variables -> Actions: `STUDIO_API_TOKEN`, `WORKER_URL`, optional `PIXABAY_API_KEY` (or `PEXELS_API_KEY`).
3. Licensed music only: put files in `assets/music/` and set `music` in the job.

## Local test (no network)
`TENEBRIS_TEST=1 python cloud/produce.py --job cloud/examples/test-job.json --out /tmp/out`

## Wikimedia photos (free licence) per scene
Add "wiki_query" to a scene: {"wiki_query": "Mount Everest from Kala Patthar", "image_prompt": "<AI fallback>", "text": "..."}.
- Only public domain / CC0 / CC BY / CC BY-SA files. Pictures of people are skipped.
- After rendering, meta.json has "credit_line": put it in the caption.
- If nothing is found: with image_prompt it falls back to an AI picture (uses the daily allowance); without it the render stops with a clear error.
- The match can be close but wrong (for example "Little Hagia Sophia" instead of "Hagia Sophia"). Use specific queries, and say so when you could not look at the picture.

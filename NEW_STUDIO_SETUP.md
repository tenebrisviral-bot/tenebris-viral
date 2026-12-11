# New studio in 15 minutes (own Cloudflare + own GitHub + own Claude)

You need 3 free accounts, all in the SAME person's name: GitHub, Cloudflare, Claude.
Keep a note file open. You will copy 3 things between pages:
  A) GITHUB_NAME   = your GitHub username
  B) PAT           = a GitHub token (made in Part A, step 4). Shown only once.
  C) SECRET        = a long made-up password, 30+ letters and numbers (you invent it). Never share it.

## PART A: GitHub (5 min)
1. github.com -> sign in -> New repository. Name: studio. Choose Private (or Public, see note below). Create.
2. Click "uploading an existing file". Drag the 4 things inside the zip's "studio" folder
   (.github, cloud, cloudflare-worker, docs) and README.md into the page. Click Commit changes.
   Check: the repo must show the file .github/workflows/produce.yml. If it does not, the .github folder did not upload: upload it again.
3. Repo -> Settings -> Actions -> General -> Workflow permissions -> choose "Read and write permissions" -> Save.
4. Make the token (PAT): top-right picture -> Settings -> Developer settings -> Personal access tokens ->
   Fine-grained tokens -> Generate new token.
   - Name: studio. Expiration: 1 year.
   - Repository access: "Only select repositories" -> studio.
   - Permissions -> Repository permissions: Actions = Read and write. Contents = Read and write (this lets Claude push files). Metadata = Read-only.
   - Generate. COPY the token now and save it in your note as PAT.
5. Repo -> Settings -> Secrets and variables -> Actions -> New repository secret. Make 2 secrets (do this after Part B step 5):
   - WORKER_URL = https://<your-worker>.workers.dev   (no slash at the end)
   - STUDIO_API_TOKEN = your SECRET
   Optional later: PIXABAY_API_KEY (free key, pixabay.com -> sign up -> pixabay.com/api/docs/ shows your key) for stock video. Pexels is not giving new keys right now.
Note: a Public repo has unlimited free GitHub minutes, but the videos in it are public. Private has a monthly limit.

## PART B: Cloudflare (5 min)
1. dash.cloudflare.com -> create a free account.
2. Workers & Pages -> Create -> Create Worker -> name it (for example studio-yourname) -> Deploy.
3. Click Edit code -> delete the sample code -> paste ALL of cloudflare-worker/index.js -> Deploy.
4. Worker -> Settings -> Bindings -> Add -> Workers AI -> Variable name: AI -> Save.
5. Settings -> Variables and Secrets -> Add:
   - Type Text:   GITHUB_OWNER = your GITHUB_NAME
   - Type Text:   GITHUB_REPO  = studio
   - Type Text:   GITHUB_BRANCH = main
   - Type Secret: GITHUB_TOKEN = your PAT
   - Type Secret: STUDIO_API_TOKEN = your SECRET
   Deploy. (Now go back to Part A step 5.)
6. Test: open https://<your-worker>.workers.dev/health in the browser. It must show "online" and githubConfigured true.

## PART C: Claude (5 min)
1. Claude -> Settings -> Connectors -> Add custom connector.
   URL: https://<your-worker>.workers.dev/mcp/<SECRET>      Sign-in method: No sign-in. Name: Studio.
2. Also add the Buffer connector for THIS person's own Buffer account.
3. New chat -> paste everything from CLAUDE_PROMPT.txt (fill in the top box) -> write: "Run studio_health."
4. First video: ask for ONE video on topic 1. Wait for the links.

## If something fails
- "4006 ... daily free allocation" or "Bad Gateway" on pictures = today's free picture allowance is used up. It resets at 00:00 UTC (06:00 Dhaka). Wait. Do not retry all day.
- "Bad job id" = the id must be lowercase letters, digits and dashes only.
- Run fails in under a minute = open the run on GitHub -> Actions -> click the red run -> read the last red lines. Send them to Claude.
- studio_health says githubConfigured false = GITHUB_OWNER, GITHUB_REPO or GITHUB_TOKEN is missing in the Worker.
- Render ok but Claude cannot get the video link = the PAT is missing "Contents". Pushing a file says "403 Resource not accessible" = Contents is only Read-only: edit the token, set Contents = Read and write.

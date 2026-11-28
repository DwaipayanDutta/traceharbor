# ADR 0002: Frontend bundled in the wheel
Status: accepted. Vite builds into `src/tracenest/web/dist`, which is committed and listed as hatch `artifacts`. FastAPI serves it from `importlib.resources` (CWD-independent). End users never need Node.js. CI fails if the committed bundle is stale. Trade-off: built assets live in git.

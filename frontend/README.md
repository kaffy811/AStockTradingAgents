# Production frontend snapshot

runtime/ contains the exact files copied from the running production frontend container.
Dockerfile serves these saved files with the captured nginx.conf.

source-reference/ contains archived Vue source from 2026-11-13, commit
6841fe2a6f31b111e44a1a4babc9029e835c42d3. It is not a verified reconstruction
of the current production source. Rebuilding it may change the website.
Do not replace runtime/ with a build from that directory without a separate review.

No production credentials or private runtime configuration are included.

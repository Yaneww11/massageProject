# Production runs as CGI on SiteGround shared hosting

Supersedes ADR 0001.

Production runs on SiteGround shared hosting through `public_html/app.cgi` (not in this repo), not the Docker container of ADR 0001. Under CGI every HTTP request starts a fresh Python process that boots Django, and the hosting account caps how many processes and threads may run at once. There is no long-running process to own background work.

Consequences a future reader should know about:
- **No background jobs.** Work that must happen to a file happens inside the request that receives it (see ADR 0007). A job queue, worker process, or in-process thread is not an option here.
- **One request per image is expensive.** Pages must not make the browser call Django once per image. Image `src` attributes must point straight at signed storage URLs, so a 60-image grid costs one CGI process, not 60. The proofing pages (client page, Client Preview, Marked Photos) do this: each photo links to a signed URL that stays the same for a 6-hour block, so the browser cache can serve it again.
- **Thread limits.** `google-auth` starts a background thread on credential refresh; enough concurrent CGI processes hit the account's limit and fail with `RuntimeError: can't start new thread` (Sentry, Nov 2026). Keep concurrent server-side storage calls low, including parallel upload requests.

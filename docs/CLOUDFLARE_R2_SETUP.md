# Cloudflare Cron and R2 for the existing Render service (Singapore)

The web service `EstateHub`, its Key Value store (`REDIS_URL`) and Aiven (DigitalOcean `blr`) stay as they are.

1. **R2:** create a bucket (location hint Asia-Pacific) and an API token (Object Read & Write) limited to it.
2. **Keep existing uploads first.** Saving variables or deploying replaces the disk. In the Render Shell, with the
   object store code already deployed, run (nothing is redeployed):
   `R2_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com R2_BUCKET=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... python -m app.services.object_store push`
3. **Job login** (skip if `estatehub_login` exists): see "The login" in SCHEDULER.md.
4. **Render > EstateHub > Settings > Start Command:**
   `python -m app.services.object_store restore && gunicorn wsgi:server --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:$PORT`
5. **Environment:** add the four `R2_*` values, `CRON_SECRET` (long random string) and `JOB_DATABASE_URL`.
6. Apply this patch, commit and push.
7. **Cloudflare:** in `cloudflare/cron-worker`, set `APP_URL` in `wrangler.jsonc` to the service's URL, then
   `npx wrangler deploy` and `npx wrangler secret put CRON_SECRET`.
8. After the next :30, check `SELECT job_name, status, started_at, error FROM job_runs ORDER BY started_at DESC LIMIT 10;`

// Triggers EstateHub's hourly jobs. A thrown error marks the run as failed in the Cloudflare dashboard.
export default {
  async scheduled(controller, env) {
    let last = "";
    let started = null;
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        const res = await fetch(`${env.APP_URL}/internal/cron/tick`, {
          method: "POST",
          headers: { Authorization: `Bearer ${env.CRON_SECRET}` },
        });
        const body = await res.text();
        last = `${res.status} ${body}`;
        if (res.status === 202 || res.status === 409) {
          started = { status: res.status, body };
          break;
        }
      } catch (err) {
        last = String(err);
      }
      if (attempt < 3) await new Promise((r) => setTimeout(r, 30000));
    }
    if (!started) throw new Error(`tick not started: ${last}`);
    console.log(last);
    // Optional dead-man's switch: an outside monitor alerts when these pings stop (the app cannot notice that itself).
    if (env.HEARTBEAT_URL) await fetch(env.HEARTBEAT_URL).catch((err) => console.log(`heartbeat failed: ${err}`));
    if (started.status === 202 && JSON.parse(started.body).previous_exit) {
      throw new Error(`tick started, but the previous run failed (see job_runs): ${started.body}`);
    }
  },
};

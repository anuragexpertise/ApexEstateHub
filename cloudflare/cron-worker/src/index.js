// Triggers EstateHub's hourly jobs. A thrown error marks the run as failed in the Cloudflare dashboard.
export default {
  async scheduled(controller, env) {
    let last = "";
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        const res = await fetch(`${env.APP_URL}/internal/cron/tick`, {
          method: "POST",
          headers: { Authorization: `Bearer ${env.CRON_SECRET}` },
        });
        last = `${res.status} ${await res.text()}`;
        if (res.status === 202 || res.status === 409) return console.log(last);
      } catch (err) {
        last = String(err);
      }
      if (attempt < 3) await new Promise((r) => setTimeout(r, 30000));
    }
    throw new Error(`tick not started: ${last}`);
  },
};

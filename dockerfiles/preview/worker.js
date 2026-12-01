// Cloudflare Worker that serves one pull request's dashboard preview from a container.
import { Container } from "@cloudflare/containers";

export class Preview extends Container {
  defaultPort = 8000;
  sleepAfter = "30m";
}

export default {
  async fetch(request, env) {
    const preview = env.PREVIEW.getByName("preview");
    // Django needs to know the hostname it's served from.
    await preview.startAndWaitForPorts({
      startOptions: { envVars: { RTD_PRODUCTION_DOMAIN: new URL(request.url).host } },
    });
    return preview.fetch(request);
  },
};

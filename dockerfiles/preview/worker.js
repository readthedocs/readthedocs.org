// Cloudflare Worker that serves one pull request's dashboard preview from a container.
import { Container } from "@cloudflare/containers";

export class Preview extends Container {
  defaultPort = 8000;
  sleepAfter = "30m";
}

export default {
  async fetch(request, env) {
    const preview = env.PREVIEW.getByName("preview");
    try {
      // Django needs to know the hostname it's served from.
      await preview.startAndWaitForPorts({
        startOptions: { envVars: { RTD_PRODUCTION_DOMAIN: new URL(request.url).host } },
        cancellationOptions: { instanceGetTimeoutMS: 120_000, portReadyTimeoutMS: 120_000 },
      });
      return await preview.fetch(request);
    } catch (error) {
      return new Response(`The preview is starting, reload in a minute.\n\n${error}`, {
        status: 503,
        headers: { "Retry-After": "30" },
      });
    }
  },
};

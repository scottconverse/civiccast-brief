// SPDX-License-Identifier: Apache-2.0
import { handleFetch, runSender } from "./app";
import { runNewsletterSender } from "./newsletter";
import { withMailer } from "./brevo";
import type { AppEnv } from "./env";

export default {
  async fetch(request: Request, env: AppEnv): Promise<Response> {
    return handleFetch(request, withMailer(env));
  },
  async scheduled(_event: ScheduledController, env: AppEnv, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(
      Promise.all([
        runSender(withMailer(env)).then((report) => console.log("sender", JSON.stringify(report))),
        runNewsletterSender(withMailer(env)).then((report) => console.log("newsletter sender", JSON.stringify(report))),
      ]).then(() => undefined),
    );
  },
} satisfies ExportedHandler<AppEnv>;

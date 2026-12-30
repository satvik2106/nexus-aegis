import { expect, type APIRequestContext } from "@playwright/test";

const MAILPIT = process.env.MAILPIT_URL ?? "http://localhost:58025";

/** Returns the newest link of the given kind that was mailed to `to`. */
export async function mailedLink(request: APIRequestContext, to: string, path: string): Promise<string> {
  let link = "";
  await expect.poll(async () => {
    const found = await (await request.get(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:${to}`)}`)).json();
    for (const summary of found.messages ?? []) {
      const message = await (await request.get(`${MAILPIT}/api/v1/message/${summary.ID}`)).json();
      const match = new RegExp(`https?://[^\\s]+/${path}#token=[\\w-]+`).exec(message.Text);
      if (match) { link = match[0]; return true; }
    }
    return false;
  }).toBe(true);
  return link;
}

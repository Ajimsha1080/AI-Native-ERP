import { test, expect } from "@playwright/test";

const VIEWPORTS = [
  { name: "desktop-1440", width: 1440, height: 900 },
  { name: "mobile-390", width: 390, height: 844 },
];

const PAGES = [
  "/",
  "/finance",
  "/analytics",
  "/approvals",
  "/knowledge",
  "/connectors",
];

for (const vp of VIEWPORTS) {
  test.describe(`Regression checks (${vp.name})`, () => {
    test.use({ viewport: { width: vp.width, height: vp.height } });

    for (const path of PAGES) {
      test(`${path} has no NaN, undefined, overflow, or unexpected 4xx/5xx`, async ({ page }) => {
        const badResponses: string[] = [];
        page.on("response", (res) => {
          const status = res.status();
          const url = res.url();
          // Allow expected 401 before login
          if (status === 401) return;
          if (status >= 400 && url.includes("/api/")) {
            badResponses.push(`${status} ${url}`);
          }
        });

        await page.goto(path, { waitUntil: "domcontentloaded" });
        await page.waitForTimeout(300);
        // Use innerText so Next.js <script> payloads containing "undefined" are ignored
        const bodyText = await page.evaluate(() => document.body.innerText || "");
        expect(bodyText).not.toContain("NaN");
        expect(bodyText).not.toContain("undefined");

        const hasHorizontalOverflow = await page.evaluate(
          () => document.documentElement.scrollWidth > window.innerWidth + 1
        );
        expect(hasHorizontalOverflow, `Horizontal overflow on ${path} at ${vp.name}`).toBe(false);
        expect(badResponses, `Unexpected API errors on ${path}: ${badResponses.join(", ")}`).toEqual([]);
      });
    }
  });
}

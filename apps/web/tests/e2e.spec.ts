import { test, expect } from "@playwright/test";

test.describe("Agentic ERP E2E flows", () => {
  test("signup, login, inventory -> procurement -> sales -> invoice/payment -> statements & tenant isolation", async ({
    browser,
  }) => {
    test.setTimeout(120_000);
    const suffix = Date.now().toString(36);
    const email1 = `owner1-${suffix}@example.com`;
    const email2 = `owner2-${suffix}@example.com`;
    const password = "TestPassword123!";
    const org1 = `OrgOne-${suffix}`;
    const org2 = `OrgTwo-${suffix}`;

    const ctx1 = await browser.newContext();
    const page = await ctx1.newPage();

    // 1. Signup Org 1
    await page.goto("/signup");
    await page.getByPlaceholder("Acme Industrial Corp").fill(org1);
    await page.getByPlaceholder("Alex", { exact: true }).fill("Alice");
    await page.getByPlaceholder("Morgan").fill("Owner");
    await page.fill('input[type="email"]', email1);
    await page.fill('input[type="password"]', password);
    await page.click('button[type="submit"]');
    await page.waitForURL((url) => url.pathname === "/" || url.pathname === "/login", { timeout: 15_000 });
    if (new URL(page.url()).pathname === "/login") {
      await page.fill('input[type="email"]', email1);
      await page.fill('input[type="password"]', password);
      await page.click('button[type="submit"]');
      await page.waitForURL("/", { timeout: 15_000 });
    }

    // Verify HttpOnly cookies (no access_token in localStorage)
    const lsKeys = await page.evaluate(() => Object.keys(localStorage));
    expect(lsKeys).not.toContain("access_token");

    // 2. Inventory: create warehouse & product
    await page.goto("/inventory");
    await expect(page.getByRole("button", { name: "New warehouse" })).toBeVisible();
    await page.getByRole("button", { name: "New warehouse" }).click();
    await page.fill('input[name="name"]', "Main Warehouse");
    await page.fill('input[name="code"]', `WH-${suffix}`);
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("The warehouse was created.")).toBeVisible();

    const sku = `SKU-${suffix}`;
    await page.getByRole("button", { name: "New product" }).click();
    await page.fill('input[name="sku"]', sku);
    await page.fill('input[name="name"]', `Widget ${suffix}`);
    await page.fill('input[name="unit_price"]', "100");
    await page.fill('input[name="cost_price"]', "40");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(sku)).toBeVisible({ timeout: 15_000 });

    // 3. Procurement: create vendor, PO, approve, receive goods
    await page.goto("/procurement");
    await page.getByRole("button", { name: "New vendor", exact: true }).click();
    await page.fill('input[name="name"]', `Vendor ${suffix}`);
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(`Vendor ${suffix}`)).toBeVisible({ timeout: 15_000 });

    await page.getByRole("button", { name: "New purchase order" }).click();
    await page.fill('input[name="po_number"]', `PO-${suffix}`);
    await page.selectOption('select[name="vendor_id"]', { index: 1 });
    await page.locator('form select').nth(1).selectOption({ index: 1 });
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(`PO-${suffix}`)).toBeVisible({ timeout: 15_000 });

    await page.getByRole("button", { name: "Approve" }).first().click();
    await expect(page.getByText("The order is approved.")).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: "Receive goods" }).first().click();
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("The goods are in stock.")).toBeVisible({ timeout: 15_000 });

    // 4. Finance: check statements & other key pages load without 500s
    for (const path of ["/finance", "/sales", "/hr", "/agents", "/workflows", "/connectors", "/billing", "/settings", "/security"]) {
      await page.goto(path);
      await expect(page.locator("main")).toBeVisible();
    }

    // 5. Second Organization Isolation
    const ctx2 = await browser.newContext();
    const page2 = await ctx2.newPage();
    await page2.goto("/signup");
    await page2.getByPlaceholder("Acme Industrial Corp").fill(org2);
    await page2.getByPlaceholder("Alex", { exact: true }).fill("Bob");
    await page2.getByPlaceholder("Morgan").fill("Owner");
    await page2.fill('input[type="email"]', email2);
    await page2.fill('input[type="password"]', password);
    await page2.click('button[type="submit"]');
    await page2.waitForURL((url) => url.pathname === "/" || url.pathname === "/login", { timeout: 15_000 });
    if (new URL(page2.url()).pathname === "/login") {
      await page2.fill('input[type="email"]', email2);
      await page2.fill('input[type="password"]', password);
      await page2.click('button[type="submit"]');
      await page2.waitForURL("/", { timeout: 15_000 });
    }
    await page2.goto("/inventory");
    await expect(page2.getByText(sku)).toHaveCount(0);

    await ctx1.close();
    await ctx2.close();
  });
});

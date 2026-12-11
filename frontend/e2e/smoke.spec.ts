import { expect, test } from "@playwright/test";

test("asks a question and highlights the sourced figure in its PDF", async ({
  page,
}, testInfo) => {
  await page.goto("/");

  await page
    .getByTestId("question-input")
    .fill("What was Infosys revenue from operations?");
  await page.getByTestId("submit-button").click();

  await expect(page.getByTestId("answer-badge")).toHaveText("Verified");
  await expect(page.getByTestId("notice")).toBeHidden();

  await page.getByTestId("claim-chip").click();
  await expect(page.getByTestId("claim-details")).toBeVisible();
  await expect(page.getByTestId("claim-details")).toContainText("INFY");

  const panel = page.getByTestId("pdf-panel");
  await expect(panel).toBeVisible();
  await expect(panel.locator("canvas")).toBeVisible();

  const highlight = page.getByTestId("pdf-highlight");
  await expect(highlight).toBeVisible();

  const pageBox = await panel.locator("canvas").boundingBox();
  const highlightBox = await highlight.boundingBox();
  expect(pageBox).not.toBeNull();
  expect(highlightBox).not.toBeNull();
  if (!pageBox || !highlightBox) return;

  // The highlight has to sit on the rendered page, not just exist somewhere.
  expect(highlightBox.x).toBeGreaterThanOrEqual(pageBox.x - 2);
  expect(highlightBox.y).toBeGreaterThanOrEqual(pageBox.y - 2);
  expect(highlightBox.x + highlightBox.width).toBeLessThanOrEqual(
    pageBox.x + pageBox.width + 2,
  );
  expect(highlightBox.y + highlightBox.height).toBeLessThanOrEqual(
    pageBox.y + pageBox.height + 2,
  );
  expect(highlightBox.width).toBeGreaterThan(0);
  expect(highlightBox.height).toBeGreaterThan(0);

  await page.screenshot({ path: testInfo.outputPath("smoke.png") });
});

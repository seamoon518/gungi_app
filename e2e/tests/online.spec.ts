import { Browser, BrowserContext, Page, TestInfo } from "@playwright/test";
import { cell, panel, press, test, topPiece } from "./helpers";
import { expect } from "@playwright/test";

/**
 * オンライン対戦: 2 つのブラウザ（別々の端末のつもり。localStorage が別なので別の対局者になる）で対局する
 */

/** 同じ画面サイズ・タッチ設定の、もう 1 人分のブラウザ */
async function secondPlayer(browser: Browser, ti: TestInfo): Promise<{ ctx: BrowserContext; page: Page }> {
  const u = ti.project.use;
  const ctx = await browser.newContext({
    baseURL: u.baseURL, viewport: u.viewport, userAgent: u.userAgent,
    deviceScaleFactor: u.deviceScaleFactor, isMobile: u.isMobile, hasTouch: u.hasTouch,
  });
  return { ctx, page: await ctx.newPage() };
}

async function openLobby(page: Page, ti: TestInfo) {
  await page.goto("/?online=1");
  await press(page.getByRole("button", { name: "ゲームを始める" }), ti);
  await press(page.getByTestId("mode-online"), ti);
  await expect(page.getByTestId("online-lobby")).toBeVisible();
}

async function colorOf(page: Page): Promise<"black" | "white"> {
  await expect(page.getByTestId("online-match")).toBeVisible();
  await expect(page.getByText(/あなたは(黒|白)/)).toBeVisible();
  return (await page.getByText("あなたは黒（先手）").count()) > 0 ? "black" : "white";
}

async function move(page: Page, ti: TestInfo, fr: number, fc: number, tr: number, tc: number) {
  await press(cell(page, fr, fc), ti);
  await expect(cell(page, tr, tc)).toHaveClass(/bg-green-200/);
  await press(cell(page, tr, tc), ti);
  await expect.poll(() => topPiece(page, fr, fc)).toBe("");
}

test.describe("O: オンライン対戦", () => {
  test("O0 隠している間は ?online=1 の端末にだけ出る", async ({ page }, ti) => {
    await page.goto("/");
    await press(page.getByRole("button", { name: "ゲームを始める" }), ti);
    await expect(page.getByText("対戦モードを選択してください")).toBeVisible();
    await expect(page.getByTestId("mode-online")).toHaveCount(0);
    await page.goto("/?online=1");
    await press(page.getByRole("button", { name: "ゲームを始める" }), ti);
    await expect(page.getByTestId("mode-online")).toBeVisible();
  });

  test("O1 部屋: 作る → 招待リンクで入る → 指し手が相手に届く → 投了", async ({ page, browser }, ti) => {
    const b = await secondPlayer(browser, ti);
    try {
      await openLobby(page, ti);
      await press(page.getByText("5分・切れたら1手20秒"), ti);
      await press(page.getByTestId("online-room-create"), ti);
      const code = (await page.getByTestId("online-room-code").textContent())!.trim();
      expect(code).toMatch(/^[A-Z0-9]{6}$/);

      // 相手は招待リンクで開く（オンライン対戦を出していない端末でも入れる）
      await b.page.goto(`/?room=${code}`);
      await expect(b.page.getByTestId("online-join")).toContainText("入門編");
      await expect(b.page.getByTestId("online-join")).toContainText("5分");
      await press(b.page.getByTestId("online-join-confirm"), ti);

      const ca = await colorOf(page);
      const cb = await colorOf(b.page);
      expect(new Set([ca, cb])).toEqual(new Set(["black", "white"]));
      const black = ca === "black" ? page : b.page;
      const white = ca === "black" ? b.page : page;
      await expect(black.getByTestId("online-clock-black")).toHaveText(/^\d+:\d\d$/);
      await expect(panel(black, "black")).toContainText("▶ あなたの手番");
      await expect(panel(white, "black")).toContainText("相手が考え中");

      // 白は黒の手番に指せない（自分の駒を選んでも動かせるマスが出ない）
      await press(cell(white, 2, 0), ti);
      await expect(cell(white, 3, 0)).not.toHaveClass(/bg-green-200/);

      await move(black, ti, 6, 0, 5, 0);
      await expect.poll(() => topPiece(white, 5, 0)).toBe("兵");      // 相手の画面に届く
      await expect(panel(white, "white")).toContainText("▶ あなたの手番");
      await move(white, ti, 2, 0, 3, 0);
      await expect.poll(() => topPiece(black, 3, 0)).toBe("兵");

      // 黒が投了 → 両方に結果
      await press(panel(black, "black").getByRole("button", { name: "投了" }), ti);
      await press(black.getByRole("button", { name: "投了する" }), ti);
      await expect(black.getByTestId("online-result")).toContainText("あなたの負け");
      await expect(white.getByTestId("online-result")).toContainText("あなたの勝ち！");
      await expect(white.getByTestId("online-result")).toContainText("相手が投了しました");

      // 棋譜で振り返れる
      await press(white.getByRole("button", { name: /棋譜で振り返る/ }), ti);
      await expect(white.getByText(/白の勝ち（投了）/).first()).toBeVisible();
    } finally {
      await b.ctx.close();
    }
  });

  test("O2 ランダム対局: 同じルールで待っている 2 人が組まれる", async ({ page, browser }, ti) => {
    // 別のプロジェクト（画面サイズ）のテストと同時に走っても組み合わさらないよう、ルールを分ける
    const level = ti.project.name === "sp-390" ? "上級編" : "初級編";
    const b = await secondPlayer(browser, ti);
    try {
      for (const p of [page, b.page]) {
        await openLobby(p, ti);
        await press(p.getByRole("button", { name: level }), ti);
      }
      await press(page.getByTestId("online-random-start"), ti);
      await expect(page.getByTestId("online-queue")).toBeVisible();
      await press(b.page.getByTestId("online-random-start"), ti);
      const ca = await colorOf(page);
      const cb = await colorOf(b.page);
      expect(ca).not.toBe(cb);
      await expect(page.getByText(new RegExp(`ランダム対局・${level}`))).toBeVisible();

      // 読み込み直しても同じ対局に戻る
      await b.page.reload();
      await press(b.page.getByRole("button", { name: "ゲームを始める" }), ti);
      await press(b.page.getByTestId("mode-online"), ti);
      expect(await colorOf(b.page)).toBe(cb);

      // 相手の手番でも投了できる
      await press(panel(page, ca).getByRole("button", { name: "投了" }), ti);
      await press(page.getByRole("button", { name: "投了する" }), ti);
      await expect(b.page.getByTestId("online-result")).toContainText("あなたの勝ち！");
    } finally {
      await b.ctx.close();
    }
  });

  test("O3 探すのをやめる・部屋を閉じる・ない部屋", async ({ page }, ti) => {
    await openLobby(page, ti);
    await press(page.getByRole("button", { name: "入門編" }), ti);
    // 他のテストの待ちと組まれないよう、先に部屋の操作を確かめる
    await press(page.getByTestId("online-room-create"), ti);
    await expect(page.getByTestId("online-room-code")).toBeVisible();
    await press(page.getByRole("button", { name: "部屋を閉じる" }), ti);
    await expect(page.getByTestId("online-lobby")).toBeVisible();

    await page.getByTestId("online-room-input").fill("zzzz99");
    await press(page.getByTestId("online-room-join"), ti);
    await expect(page.getByTestId("online-lobby")).toBeVisible();
    await expect(page.getByText("部屋が見つかりません")).toBeVisible();

    await page.getByTestId("online-room-input").fill("abc");
    await press(page.getByTestId("online-room-join"), ti);
    await expect(page.getByTestId("online-error")).toContainText("6 文字");

    // ランダム対局を探すのをやめる（O2 と同時に走っても組まれないよう、O2 と違うルールにする）
    const level = ti.project.name === "sp-390" ? "入門編" : "中級編";
    await press(page.getByRole("button", { name: level }), ti);
    await press(page.getByTestId("online-random-start"), ti);
    await expect(page.getByTestId("online-queue")).toBeVisible();
    await press(page.getByRole("button", { name: "探すのをやめる" }), ti);
    await expect(page.getByTestId("online-lobby")).toBeVisible();
  });
});

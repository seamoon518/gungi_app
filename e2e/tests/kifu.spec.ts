import { test, expect, Page, TestInfo } from "@playwright/test";
import { cell, panel, press, startPvp, topPiece, trackApi, waitFor } from "./helpers";

async function mv(page: Page, ti: TestInfo, fr: number, fc: number, tr: number, tc: number) {
  await press(cell(page, fr, fc), ti);
  await expect(cell(page, tr, tc)).toHaveClass(/bg-green-200/);
  await press(cell(page, tr, tc), ti);
  await expect.poll(() => topPiece(page, fr, fc)).toBe("");
}

/** 入門編のプレイヤー同士で 2 手指してから黒が投了する（白の勝ち） */
async function playShortGame(page: Page, ti: TestInfo) {
  await startPvp(page, "入門編", ti);
  await mv(page, ti, 6, 0, 5, 0);
  await mv(page, ti, 2, 0, 3, 0);
  await press(panel(page, "black").getByRole("button", { name: "投了" }), ti);
  await press(page.getByRole("dialog").getByRole("button", { name: "投了する" }), ti);
  await expect(page.getByText("ゲーム終了")).toBeVisible();
}

const label = (page: Page) => page.getByTestId("kifu-label");

test.describe("K: 棋譜（保存・再生・共有）", () => {
  test("K1 終局した対局を振り返る・一覧から開く", async ({ page }, ti) => {
    const log = trackApi(page);
    await playShortGame(page, ti);

    // 終局パネルから再生画面へ（最初の局面から始まる）
    await press(page.getByRole("button", { name: "棋譜で振り返る・共有する" }), ti);
    await expect(page.getByTestId("kifu-viewer")).toBeVisible();
    await expect(page.getByText("黒 プレイヤー vs 白 プレイヤー")).toBeVisible();
    await expect(page.getByText("白の勝ち（投了） · 全 2 手")).toBeVisible();
    await expect(label(page)).toHaveText("開始局面");
    expect(await topPiece(page, 6, 0)).toBe("兵");

    // 1 手ずつ進める・戻す（盤面と直前の手のハイライトが変わる）
    await press(page.getByRole("button", { name: "1手進む" }), ti);
    await expect(label(page)).toHaveText("1手目　黒 兵 1-7→1-6");
    expect(await topPiece(page, 6, 0)).toBe("");
    expect(await topPiece(page, 5, 0)).toBe("兵");
    await expect(cell(page, 5, 0)).toHaveClass(/bg-sky-200/);
    await press(page.getByRole("button", { name: "最後へ" }), ti);
    await expect(label(page)).toHaveText("2手目　白 兵 1-3→1-4");
    await expect(page.getByTestId("kifu-current")).toContainText("終局：白の勝ち（投了）");
    await press(page.getByRole("button", { name: "1手戻る" }), ti);
    await expect(label(page)).toHaveText("1手目　黒 兵 1-7→1-6");

    // 手順の一覧から局面を選べる
    await press(page.getByTestId("kifu-moves").getByRole("button", { name: "開始局面" }), ti);
    await expect(label(page)).toHaveText("開始局面");

    // 自動再生は最後まで進んで止まる
    await press(page.getByRole("button", { name: "はやい" }), ti);
    await press(page.getByRole("button", { name: "再生" }), ti);
    await expect(label(page)).toHaveText("2手目　白 兵 1-3→1-4", { timeout: 5_000 });
    await expect(page.getByRole("button", { name: "再生" })).toBeVisible();

    // 対局画面に戻れる
    await press(page.getByRole("button", { name: "← 対局画面に戻る" }), ti);
    await expect(page.getByText("ゲーム終了")).toBeVisible();

    // タイトル → 棋譜の一覧に保存されている → 開ける
    await press(page.getByRole("button", { name: "← ホーム" }), ti);
    await press(page.getByRole("button", { name: "戻る", exact: true }), ti);
    await press(page.getByRole("button", { name: /棋譜を見る/ }), ti);
    const list = page.getByTestId("kifu-list");
    await expect(list.getByRole("listitem")).toHaveCount(1);
    await expect(list).toContainText("プレイヤー同士 · 入門編");
    await expect(list).toContainText("白の勝ち（投了） · 2 手");
    await press(list.getByRole("button", { name: /黒 プレイヤー vs 白 プレイヤー/ }), ti);
    await expect(label(page)).toHaveText("開始局面");
    await press(page.getByRole("button", { name: "← 棋譜の一覧へ" }), ti);

    // 削除は確認してから
    await press(list.getByRole("button", { name: "削除" }), ti);
    await press(list.getByRole("button", { name: "削除する" }), ti);
    await expect(page.getByText("保存された棋譜はまだありません。")).toBeVisible();
    expect(log.errors).toEqual([]);
  });

  test("K2 共有リンクで別の端末（保存のないブラウザ）から再生・保存できる", async ({ page, browser }, ti) => {
    await playShortGame(page, ti);
    await press(page.getByRole("button", { name: "棋譜で振り返る・共有する" }), ti);
    await press(page.getByRole("button", { name: "共有する" }), ti);
    const url = await page.getByRole("dialog", { name: "棋譜を共有" }).locator("input").inputValue();
    // 短く、英数字と - _ だけ（# や . を含まない）なので、LINE などに貼っても切れたり書き換えられたりしない
    expect(url).toMatch(/\/\?k=1nppwr1Nlokb$/);

    // 別のブラウザ（localStorage が空）で開く
    const ctx = await browser.newContext({ ...ti.project.use });
    const other = await ctx.newPage();
    await other.goto(url);
    await expect(other.getByTestId("kifu-viewer")).toBeVisible();
    await expect(other.getByText("白の勝ち（投了） · 全 2 手")).toBeVisible();
    await press(other.getByRole("button", { name: "最後へ" }), ti);
    await expect(other.getByTestId("kifu-label")).toHaveText("2手目　白 兵 1-3→1-4");
    await press(other.getByRole("button", { name: "この棋譜を保存" }), ti);
    await expect(other.getByRole("button", { name: "この棋譜を保存" })).toHaveCount(0);

    // 閉じると URL から棋譜の部分が消えてタイトルへ。一覧に保存されている
    await press(other.getByRole("button", { name: "← 閉じる" }), ti);
    await expect(other.getByRole("button", { name: "ゲームを始める" })).toBeVisible();
    expect(new URL(other.url()).search).toBe("");
    expect(new URL(other.url()).hash).toBe("");
    await press(other.getByRole("button", { name: /棋譜を見る/ }), ti);
    await expect(other.getByTestId("kifu-list").getByRole("listitem")).toHaveCount(1);
    await ctx.close();
  });

  test("K4 途中でやめた対局も、一定の手数を超えていれば途中まで残る", async ({ page }, ti) => {
    const log = trackApi(page);
    const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("gungi:kifu") || "[]").length);
    await startPvp(page, "入門編", ti);
    // 駒を取らない 12 手（黒白交互）
    const moves: [number, number, number, number][] = [
      [6, 4, 5, 4], [2, 4, 3, 4], [5, 4, 4, 4], [2, 0, 3, 0], [6, 0, 5, 0], [3, 0, 4, 0],
      [6, 8, 5, 8], [2, 8, 3, 8], [5, 8, 4, 8], [2, 2, 3, 2], [6, 2, 5, 2], [3, 2, 4, 2],
    ];
    for (const [i, m] of moves.entries()) {
      await mv(page, ti, ...m);
      await waitFor(() => log.latest?.kifu?.moves, (n) => n === i + 1, 10_000);
      // 数手で投げ出した対局は残さない。10 手からは 1 手ごとに上書きして残す
      if (i + 1 === 9) expect(await saved()).toBe(0);
      if (i + 1 === 10) await expect.poll(saved).toBe(1);
    }

    // 対局の途中でタイトルに戻る（確認に「途中まで振り返れる」と出る）
    await press(page.getByRole("button", { name: "← ホーム" }), ti);
    await expect(page.getByText("「棋譜を見る」で途中まで振り返れます")).toBeVisible();
    await press(page.getByRole("button", { name: "戻る", exact: true }), ti);
    await press(page.getByRole("button", { name: /棋譜を見る/ }), ti);
    const list = page.getByTestId("kifu-list");
    await expect(list.getByRole("listitem")).toHaveCount(1);
    await expect(list).toContainText("プレイヤー同士 · 入門編");
    await expect(list).toContainText("途中まで · 12 手");
    await press(list.getByRole("button", { name: /黒 プレイヤー vs 白 プレイヤー/ }), ti);
    await press(page.getByRole("button", { name: "最後へ" }), ti);
    await expect(label(page)).toHaveText("12手目　白 砦 3-4→3-5");
    await expect(page.getByText("局面 12 / 12")).toBeVisible();
    expect(log.errors).toEqual([]);
  });

  test("K5 以前の形の共有リンク（#kifu=）も開ける", async ({ page }) => {
    await page.goto("/#kifu=G1.n.pp.wr.m6050m2030");
    await expect(page.getByTestId("kifu-viewer")).toBeVisible();
    await expect(page.getByText("白の勝ち（投了） · 全 2 手")).toBeVisible();
    // 共有し直すと新しい形のリンクになる
    await page.getByRole("button", { name: "共有する" }).click();
    await expect(page.getByRole("dialog", { name: "棋譜を共有" }).locator("input")).toHaveValue(/\/\?k=1nppwr1Nlokb$/);
  });

  test("K3 壊れた共有リンクは案内を出す", async ({ page }) => {
    await page.goto("/#kifu=G1.n.pp.u.m6040");
    await expect(page.getByTestId("kifu-error")).toContainText("1 手目を再生できません");
    await page.getByRole("button", { name: "← 閉じる" }).click();
    await expect(page.getByRole("button", { name: "ゲームを始める" })).toBeVisible();
  });
});

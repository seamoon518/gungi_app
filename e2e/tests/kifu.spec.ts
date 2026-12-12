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
    await expect(label(page)).toHaveText("1手目　黒 1-6-1兵");
    expect(await topPiece(page, 6, 0)).toBe("");
    expect(await topPiece(page, 5, 0)).toBe("兵");
    await expect(cell(page, 5, 0)).toHaveClass(/bg-sky-200/);
    await press(page.getByRole("button", { name: "最後へ" }), ti);
    await expect(label(page)).toHaveText("2手目　白 1-4-1兵");
    await expect(page.getByTestId("kifu-current")).toContainText("終局：白の勝ち（投了）");
    await press(page.getByRole("button", { name: "1手戻る" }), ti);
    await expect(label(page)).toHaveText("1手目　黒 1-6-1兵");

    // 手順の一覧から局面を選べる
    await press(page.getByTestId("kifu-moves").getByRole("button", { name: "開始局面" }), ti);
    await expect(label(page)).toHaveText("開始局面");

    // 自動再生は最後まで進んで止まる
    await press(page.getByRole("button", { name: "はやい" }), ti);
    await press(page.getByRole("button", { name: "再生" }), ti);
    await expect(label(page)).toHaveText("2手目　白 1-4-1兵", { timeout: 5_000 });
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
    await expect(other.getByTestId("kifu-label")).toHaveText("2手目　白 1-4-1兵");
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
    await expect(label(page)).toHaveText("12手目　白 3-5-1砦");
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

  test("K6 お気に入りにする・外す（終局パネル・一覧・再生画面）", async ({ page }, ti) => {
    await playShortGame(page, ti);
    // 終局パネルからお気に入りに
    await press(page.getByRole("button", { name: "☆ お気に入りに追加" }), ti);
    await expect(page.getByRole("button", { name: "★ お気に入り" })).toBeVisible();

    await press(page.getByRole("button", { name: "← ホーム" }), ti);
    await press(page.getByRole("button", { name: "戻る", exact: true }), ti);
    await press(page.getByRole("button", { name: /棋譜を見る/ }), ti);
    const list = page.getByTestId("kifu-list");
    await expect(page.getByRole("tab", { name: "すべて（1）" })).toBeVisible();
    await press(page.getByRole("tab", { name: "★ お気に入り（1）" }), ti);
    await expect(list.getByRole("listitem")).toHaveCount(1);

    // 一覧で外すと、お気に入りの絞り込みから消える（棋譜自体は残る）
    await press(list.getByRole("button", { name: "★ お気に入り" }), ti);
    await expect(page.getByText("お気に入りの棋譜はまだありません。")).toBeVisible();
    await press(page.getByRole("tab", { name: /すべて/ }), ti);
    await expect(list.getByRole("listitem")).toHaveCount(1);

    // 再生画面からもお気に入りにできる
    await press(list.getByRole("button", { name: /黒 プレイヤー vs 白 プレイヤー/ }), ti);
    await press(page.getByRole("button", { name: "☆ お気に入りに追加" }), ti);
    await expect(page.getByRole("button", { name: "★ お気に入り" })).toBeVisible();
    await press(page.getByRole("button", { name: "← 棋譜の一覧へ" }), ti);
    await expect(page.getByRole("tab", { name: "★ お気に入り（1）" })).toBeVisible();

    // お気に入りを削除するときは、お気に入りだと確認に出る
    await press(list.getByRole("button", { name: "削除" }), ti);
    await expect(list.getByText("お気に入りの棋譜です。削除しますか？")).toBeVisible();
  });

  test("K7 お気に入りは保存数の上限（50 局）を超えても消えない", async ({ page }, ti) => {
    // お気に入り以外が上限の 50 局、それより古いお気に入りが 1 局保存済みのブラウザ
    await page.goto("/");
    await page.evaluate(() => {
      const meta = { level: "nyumon", mode: "pvp", black: "human", white: "human", finished: true,
        winner: "black", end_reason: "resign", plies: 1, moves: 1, think_factor: 1 };
      const list = Array.from({ length: 51 }, (_, i) => ({
        id: `old-${i}`, kifu: `G1.n.pp.br.m6050-${i}`, meta,
        savedAt: new Date(Date.UTC(2026, 0, 1) - i * 60_000).toISOString(),
        ...(i === 50 ? { favorite: true } : {}),
      }));
      localStorage.setItem("gungi:kifu", JSON.stringify(list));
    });
    const ids = (): Promise<string[]> => page.evaluate(() =>
      JSON.parse(localStorage.getItem("gungi:kifu")!).map((e: { id: string; favorite?: boolean }) => e.id + (e.favorite ? "*" : "")));

    // 1 局終えると、お気に入り以外のいちばん古い 1 局が消える。それより古いお気に入りは残る
    await playShortGame(page, ti);
    await expect.poll(async () => (await ids()).includes("old-49")).toBe(false);
    const after = await ids();
    expect(after).toHaveLength(51);
    expect(after).toContain("old-50*");
    expect(after).toContain("old-48");
    expect(after.filter((id) => !id.endsWith("*"))).toHaveLength(50);

    await press(page.getByRole("button", { name: "← ホーム" }), ti);
    await press(page.getByRole("button", { name: "戻る", exact: true }), ti);
    await press(page.getByRole("button", { name: /棋譜を見る/ }), ti);
    await expect(page.getByRole("tab", { name: "すべて（51）" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "★ お気に入り（1）" })).toBeVisible();
  });

  test("K8 共有リンクで開いた棋譜をお気に入りにすると保存される", async ({ page }, ti) => {
    await page.goto("/?k=1nppwr1Nlokb");
    await expect(page.getByText("白の勝ち（投了） · 全 2 手")).toBeVisible();
    await press(page.getByRole("button", { name: "☆ お気に入りに追加" }), ti);
    await expect(page.getByRole("button", { name: "★ お気に入り" })).toBeVisible();
    await expect(page.getByRole("button", { name: "この棋譜を保存" })).toHaveCount(0);
    await press(page.getByRole("button", { name: "← 閉じる" }), ti);
    await press(page.getByRole("button", { name: /棋譜を見る/ }), ti);
    await expect(page.getByRole("tab", { name: "★ お気に入り（1）" })).toBeVisible();
  });

  test("K9 AIで形勢を解析する（勝率・おすすめの手・保存した結果の再表示）", async ({ page }, ti) => {
    test.setTimeout(90_000);
    await page.goto("/?k=1nppwr1Nlokb");
    await expect(page.getByText("白の勝ち（投了） · 全 2 手")).toBeVisible();
    const analysis = page.getByTestId("kifu-analysis");
    await press(analysis.getByRole("button", { name: "AIで形勢を解析する" }), ti);
    await expect(page.getByTestId("winrate-graph")).toBeVisible();
    await expect(page.getByTestId("kifu-analysis-progress")).toHaveCount(0, { timeout: 60_000 });

    // 開始局面: 勝率の帯と AI のおすすめの手（「盤に表示」を押すと盤に緑で示す）
    await expect(page.getByTestId("kifu-winrate")).toContainText(/黒 \d+%.*白 \d+%/);
    await expect(page.getByTestId("kifu-best")).toContainText(/AIのおすすめ：黒 \d-\d-\d\S/);
    // 盤の緑の印は「盤に表示」を押したときだけ出す（盤のすぐ下に緑のマスの意味も出す）
    const green = page.locator("[data-row].bg-green-200");
    await expect(green).toHaveCount(0);
    await expect(page.getByTestId("kifu-best-legend")).toHaveCount(0);
    await press(page.getByRole("button", { name: "盤に表示" }), ti);
    await expect.poll(() => green.count()).toBeGreaterThan(0);
    await expect(page.getByTestId("kifu-best-legend")).toContainText(/緑のマス＝AIのおすすめ：黒 \d-\d-\d\S/);
    await press(page.getByRole("button", { name: "盤に表示" }), ti);
    await expect(green).toHaveCount(0);
    await expect(page.getByTestId("kifu-best-legend")).toHaveCount(0);

    // 手順の一覧に各局面の黒の勝率が出る
    await expect(page.getByTestId("kifu-moves").locator("li")).toHaveCount(3);
    await expect(page.getByTestId("kifu-moves").getByTitle("黒の勝率")).toHaveCount(3);

    // グラフの右端をタップすると最後の局面へ（投了で終わったので白の勝率 100%、おすすめの手はない）
    const slider = page.getByTestId("winrate-graph").getByRole("slider");
    const box = (await slider.boundingBox())!;
    await page.mouse.click(box.x + box.width - 31, box.y + box.height / 2);
    await expect(label(page)).toHaveText(/^2手目/);
    await expect(page.getByTestId("kifu-winrate")).toContainText("黒 0%");
    await expect(page.getByTestId("kifu-winrate")).toContainText("白 100%");
    await expect(page.getByTestId("kifu-best")).toHaveCount(0);

    // 保存すると解析の結果も残り、次に開いたときは解析し直さずに出る
    await press(page.getByRole("button", { name: "この棋譜を保存" }), ti);
    await expect.poll(() => page.evaluate(() =>
      JSON.parse(localStorage.getItem("gungi:kifu") ?? "[]")[0]?.analysis?.v ?? null)).toBe(2);
    await page.reload();
    await expect(page.getByTestId("winrate-graph")).toBeVisible();
    await expect(analysis.getByRole("button", { name: "AIで形勢を解析する" })).toHaveCount(0);
    await expect(page.getByTestId("kifu-winrate")).toContainText(/黒 \d+%/);
    // ふつうの解析の後は、じっくり解析に進められる
    await expect(analysis.getByRole("button", { name: "じっくり解析する" })).toBeVisible();
  });

  test("K10 じっくり解析（コムギの手はふつうの解析では印を付けず、じっくり解析で判定する）", async ({ page }, ti) => {
    test.setTimeout(120_000);
    // 黒 = コムギ（5 秒考える）、白 = プレイヤー
    await page.goto("/#kifu=G1.n.hp.u.m6050m2030");
    await expect(page.getByText("全 2 手")).toBeVisible();
    const analysis = page.getByTestId("kifu-analysis");
    await press(analysis.getByRole("button", { name: "AIで形勢を解析する" }), ti);
    await expect(page.getByTestId("kifu-analysis-progress")).toHaveCount(0, { timeout: 60_000 });
    await expect(page.getByTestId("kifu-unjudged")).toContainText("黒のコムギは解析より長く考えて指しているので");
    await expect(page.getByTestId("kifu-unjudged")).toContainText("じっくり解析なら判定します");

    await press(analysis.getByRole("button", { name: "じっくり解析する" }), ti);
    await expect(page.getByTestId("kifu-analysis-mode")).toHaveText("じっくり解析済み", { timeout: 90_000 });
    await expect(page.getByTestId("kifu-unjudged")).toHaveCount(0);
    await expect(analysis.getByRole("button", { name: "じっくり解析する" })).toHaveCount(0);
    await expect(page.getByTestId("kifu-moves").getByTitle("黒の勝率")).toHaveCount(3);

    // 保存すると、じっくり解析の結果として残る
    await press(page.getByRole("button", { name: "この棋譜を保存" }), ti);
    await expect.poll(() => page.evaluate(() =>
      JSON.parse(localStorage.getItem("gungi:kifu") ?? "[]")[0]?.analysis?.mode ?? null)).toBe("deep");
    await page.reload();
    await expect(page.getByTestId("kifu-analysis-mode")).toHaveText("じっくり解析済み");
  });

  test("K3 壊れた共有リンクは案内を出す", async ({ page }) => {
    await page.goto("/#kifu=G1.n.pp.u.m6040");
    await expect(page.getByTestId("kifu-error")).toContainText("1 手目を再生できません");
    await page.getByRole("button", { name: "← 閉じる" }).click();
    await expect(page.getByRole("button", { name: "ゲームを始める" })).toBeVisible();
  });
});

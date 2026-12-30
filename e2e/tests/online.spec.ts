import { Browser, BrowserContext, Page, TestInfo } from "@playwright/test";
import { cell, panel, press, startPvp, test, topPiece } from "./helpers";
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
  await page.goto("/");
  await press(page.getByTestId("title-online"), ti);
  await expect(page.getByTestId("online-lobby")).toBeVisible();
}

async function colorOf(page: Page): Promise<"black" | "white"> {
  await expect(page.getByTestId("online-match")).toBeVisible();
  await expect(page.getByText(/あなたは(黒|白)/)).toBeVisible();
  return (await page.getByText("あなたは黒（先手）").count()) > 0 ? "black" : "white";
}

/** 対局開始の画面（2 人がそろうと出る）を確かめて、タップで閉じる */
async function skipIntro(page: Page, ti: TestInfo, kind: RegExp) {
  const intro = page.getByTestId("vs-intro");
  await expect(intro).toBeVisible();
  await expect(intro.getByTestId("vs-kind")).toHaveText(kind);
  await press(intro, ti);
  await expect(intro).toBeHidden();
}

async function move(page: Page, ti: TestInfo, fr: number, fc: number, tr: number, tc: number) {
  // 対局が始まった（相手がそろった）知らせが届く前に触ると、相手番の表示になり、届いた時点で選択が外れる
  await expect(page.getByText("▶ あなたの手番")).toBeVisible();
  await press(cell(page, fr, fc), ti);
  await expect(cell(page, tr, tc)).toHaveClass(/bg-green-200/);
  await press(cell(page, tr, tc), ti);
  await expect.poll(() => topPiece(page, fr, fc)).toBe("");
}

test.describe("O: オンライン対戦", () => {
  test("O0 入口: タイトル画面の一番上とモード選択の一番上", async ({ page }, ti) => {
    await page.goto("/");
    const online = await page.getByTestId("title-online").boundingBox();
    const start = await page.getByRole("button", { name: "ゲームを始める" }).boundingBox();
    expect(online!.y).toBeLessThan(start!.y);
    await press(page.getByRole("button", { name: "ゲームを始める" }), ti);
    await expect(page.getByText("対戦モードを選択してください")).toBeVisible();
    await expect(page.locator("main button").first()).toHaveAttribute("data-testid", "mode-online");
    await press(page.getByTestId("mode-online"), ti);
    await expect(page.getByTestId("online-lobby")).toBeVisible();
  });

  test("O1 部屋: 作る → 招待リンクで入る → 指し手が相手に届く → 投了", async ({ page, browser }, ti) => {
    const b = await secondPlayer(browser, ti);
    try {
      await openLobby(page, ti);
      // ロビーから名前を付ける → ロビーに戻る
      await press(page.getByTestId("online-name-change"), ti);
      await page.getByTestId("profile-name-input").fill("たろう");
      await press(page.getByTestId("profile-save"), ti);
      await press(page.getByTestId("profile-back"), ti);
      await expect(page.getByTestId("online-my-name-value")).toHaveText("たろう");
      await press(page.getByText("5分・切れたら1手20秒"), ti);
      await press(page.getByTestId("online-room-create"), ti);
      const code = (await page.getByTestId("online-room-code").textContent())!.trim();
      expect(code).toMatch(/^[A-Z0-9]{6}$/);

      // 相手は招待リンクで開く（オンライン対戦を出していない端末でも入れる）
      await b.page.goto(`/?room=${code}`);
      await expect(b.page.getByTestId("online-join")).toContainText("入門編");
      await expect(b.page.getByTestId("online-join")).toContainText("5分");
      // 名前を付けていない人は「ゲスト1234」（画面の計算とサーバーの計算が同じ）
      await expect(b.page.getByTestId("online-my-name-value")).toHaveText(/^ゲスト\d{4}$/);
      const guestB = (await b.page.getByTestId("online-my-name-value").textContent())!;
      await press(b.page.getByTestId("online-join-confirm"), ti);

      const ca = await colorOf(page);
      const cb = await colorOf(b.page);
      expect(new Set([ca, cb])).toEqual(new Set(["black", "white"]));
      const black = ca === "black" ? page : b.page;
      const white = ca === "black" ? b.page : page;
      // 対局開始の画面: 相手の名前と自分の名前。部屋の対局はフリー対局
      await expect(b.page.getByTestId("vs-opponent")).toContainText("たろう");
      await expect(page.getByTestId("vs-opponent")).toContainText(guestB);
      await expect(page.getByTestId("vs-me")).toContainText("たろう");
      await skipIntro(page, ti, /フリー対局/);
      await skipIntro(b.page, ti, /フリー対局/);
      await expect(black.getByTestId("online-clock-black")).toHaveText(/^\d+:\d\d$/);
      await expect(panel(black, "black")).toContainText("▶ あなたの手番");
      await expect(panel(white, "black")).toContainText("相手が考え中");
      // 相手の名前が見える
      await expect(panel(b.page, ca)).toContainText("たろう");
      await expect(panel(page, cb)).toContainText(guestB);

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
      await expect(white.getByTestId("online-unrated")).toBeVisible();          // 部屋の対局はレーティングが動かない
      await expect(white.getByTestId("online-rating-change")).toHaveCount(0);

      // 棋譜で振り返れる
      await press(white.getByRole("button", { name: /棋譜で振り返る/ }), ti);
      await expect(white.getByText(/白の勝ち（投了）/).first()).toBeVisible();

      // 成績がプロフィールに出る（負けた黒・勝った白。相手の名前・ルール・終わり方）
      const nameOf = (p: Page) => (p === page ? "たろう" : guestB);
      for (const [p, result, opponent] of [[black, "loss", nameOf(white)], [white, "win", nameOf(black)]] as const) {
        await p.goto("/");
        await press(p.getByTestId("title-profile"), ti);
        await expect(p.getByTestId("profile-record-games")).toHaveText("1");
        await expect(p.getByTestId(`profile-record-${result}`)).toHaveText("1");
        await expect(p.getByTestId("profile-record-item")).toHaveCount(1);
        await expect(p.getByTestId("profile-record-item")).toContainText(`vs ${opponent}`);
      }
      await expect(black.getByTestId("profile-record-rate")).toHaveText("0%");
      await expect(black.getByTestId("profile-record-item")).toContainText("負け");
      await expect(black.getByTestId("profile-record-item")).toContainText("入門編・部屋・投了");
      await expect(white.getByTestId("profile-record-rate")).toHaveText("100%");
      await expect(white.getByTestId("profile-record-item")).toContainText("勝ち");
      await expect(white.getByTestId("profile-record-item")).toContainText("入門編・部屋・相手の投了");

      // 成績を消せる
      white.once("dialog", d => void d.accept());
      await press(white.getByTestId("profile-record-clear"), ti);
      await expect(white.getByTestId("profile-record-empty")).toBeVisible();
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
      // 対局開始の画面: 相手の段級・レーティング・成績（初めての人どうしは 15級 R1500）。ランダム対局はレーティング対局
      const opp = page.getByTestId("vs-opponent");
      await expect(opp.getByTestId("vs-rank")).toHaveText("15級");
      await expect(opp.getByTestId("vs-rating")).toHaveText("R1500");
      await expect(opp.getByTestId("vs-record")).toHaveText("初対局");
      await skipIntro(page, ti, /レーティング対局/);
      await skipIntro(b.page, ti, /レーティング対局/);
      await expect(panel(page, cb).getByTestId(`online-rating-${cb}`)).toHaveText("15級 R1500");

      // 読み込み直しても同じ対局に戻る
      await b.page.reload();
      await press(b.page.getByRole("button", { name: "ゲームを始める" }), ti);
      await press(b.page.getByTestId("mode-online"), ti);
      expect(await colorOf(b.page)).toBe(cb);

      // 黒が 1 手指す（棋譜に残る）。上級編は配置から始まるので帥を置く
      const [blackP, whiteP] = ca === "black" ? [page, b.page] : [b.page, page];
      if (level === "上級編") {
        await press(panel(blackP, "black").getByRole("button", { name: /^帥/ }), ti);
        await press(cell(blackP, 8, 4), ti);
        await expect.poll(() => topPiece(whiteP, 8, 4)).toBe("帥");
      } else {
        await move(blackP, ti, 6, 0, 5, 0);
        await expect.poll(() => topPiece(whiteP, 5, 0)).toBe("兵");
      }

      // 相手の手番でも投了できる。相手が画面を閉じている間に終わっても、次に開いたときに成績・棋譜に入る
      await b.page.close();
      await press(panel(page, ca).getByRole("button", { name: "投了" }), ti);
      await press(page.getByRole("button", { name: "投了する" }), ti);
      await expect(page.getByTestId("online-result")).toContainText("あなたの負け");
      // レーティングが動く（初めての人どうし: 負けた方 −20）。級は負けても下がらない
      await expect(page.getByTestId("online-rating-change")).toContainText("R1500 → R1480（−20）");
      await expect(page.getByTestId("online-rank-change")).toHaveCount(0);
      await press(page.getByRole("button", { name: /もう一局/ }), ti);
      await expect(page.getByTestId("online-my-rating")).toContainText("R1480");
      await expect(page.getByTestId("online-my-rating")).toContainText("15級");
      await expect(page.getByTestId("online-my-rating")).toContainText("0勝1敗");
      const bp = await b.ctx.newPage();
      await bp.goto("/");
      await press(bp.getByTestId("title-profile"), ti);
      await expect(bp.getByTestId("profile-rating-value")).toHaveText("R1520");
      await expect(bp.getByTestId("profile-rank")).toHaveText("14級");   // 1 勝で 14級に上がる
      await expect(bp.getByTestId("profile-next-rank")).toHaveText("次の級まであと 1 勝");
      await expect(bp.getByTestId("profile-rating-record")).toHaveText("1勝0敗");
      await expect(bp.getByTestId("profile-record-win")).toHaveText("1");
      await expect(bp.getByTestId("profile-record-item")).toContainText(`${level}・ランダム・相手の投了`);
      await press(bp.getByTestId("profile-back"), ti);
      await press(bp.getByRole("button", { name: /棋譜を見る/ }), ti);
      await expect(bp.getByText(/の勝ち（投了）/).first()).toBeVisible();
    } finally {
      await b.ctx.close();
    }
  });

  test("O5 中級編の部屋: 配置（帥・済）→ 対局 → 新（手駒を打つ）が相手に届く", async ({ page, browser }, ti) => {
    const b = await secondPlayer(browser, ti);
    try {
      await openLobby(page, ti);
      await press(page.getByRole("button", { name: "中級編" }), ti);
      await press(page.getByTestId("online-room-create"), ti);
      const code = (await page.getByTestId("online-room-code").textContent())!.trim();
      await b.page.goto(`/?room=${code}`);
      await press(b.page.getByTestId("online-join-confirm"), ti);
      const ca = await colorOf(page);
      await colorOf(b.page);
      const black = ca === "black" ? page : b.page;
      const white = ca === "black" ? b.page : page;   // 白の盤は 180° 回っている

      // 配置: 黒の番。白は待つ
      await expect(black.getByText("初期配置フェーズ")).toBeVisible();
      await expect(white.getByText("相手が配置しています")).toBeVisible();
      await press(panel(black, "black").getByRole("button", { name: /^大/ }), ti);
      await expect(panel(black, "black")).toContainText("帥を先に配置してください。");
      await press(panel(black, "black").getByRole("button", { name: /^帥/ }), ti);
      await expect(cell(black, 6, 0)).toHaveClass(/bg-purple-200/);
      await expect(cell(black, 5, 0)).not.toHaveClass(/bg-purple-200/);
      await press(cell(black, 8, 4), ti);
      await expect.poll(() => topPiece(white, 8, 4)).toBe("帥");

      // 白が帥を置く（回った盤のまま押せる）→ 黒が済 → 白は続けて置き、済で対局開始
      await press(panel(white, "white").getByRole("button", { name: /^帥/ }), ti);
      await expect(cell(white, 2, 0)).toHaveClass(/bg-purple-200/);
      await expect(cell(white, 3, 0)).not.toHaveClass(/bg-purple-200/);
      await press(cell(white, 0, 4), ti);
      await expect.poll(() => topPiece(black, 0, 4)).toBe("帥");
      await press(panel(black, "black").getByRole("button", { name: "済を宣言" }), ti);
      await expect(panel(white, "white")).toContainText("あなたの配置");
      await press(panel(white, "white").getByRole("button", { name: /^大/ }), ti);
      await press(cell(white, 0, 3), ti);
      await expect.poll(() => topPiece(black, 0, 3)).toBe("大");
      await press(panel(white, "white").getByRole("button", { name: "済を宣言" }), ti);
      await expect(black.getByText("初期配置フェーズ")).toBeHidden();
      await expect(panel(black, "black")).toContainText("▶ あなたの手番");

      // 新: 黒が手駒の大を打つ（打てるのは自分の一番前の駒の段まで）→ 白の画面に届き、白の手番になる
      await press(panel(black, "black").getByRole("button", { name: /^大/ }), ti);
      await expect(cell(black, 8, 3)).toHaveClass(/bg-purple-200/);
      await expect(cell(black, 7, 3)).not.toHaveClass(/bg-purple-200/);
      await press(cell(black, 8, 3), ti);
      await expect.poll(() => topPiece(white, 8, 3)).toBe("大");
      await expect(panel(white, "white")).toContainText("▶ あなたの手番");

      // 白も新で応じる
      await press(panel(white, "white").getByRole("button", { name: /^中/ }), ti);
      await expect(cell(white, 0, 5)).toHaveClass(/bg-purple-200/);
      await press(cell(white, 0, 5), ti);
      await expect.poll(() => topPiece(black, 0, 5)).toBe("中");
      await expect(panel(black, "black")).toContainText("▶ あなたの手番");

      await press(panel(white, "white").getByRole("button", { name: "投了" }), ti);
      await press(white.getByRole("button", { name: "投了する" }), ti);
      await expect(black.getByTestId("online-result")).toContainText("あなたの勝ち！");
    } finally {
      await b.ctx.close();
    }
  });

  test("O6 通信が途切れても続きが届く・ツケる/取るを選ぶ・対局を続けたまま退出して戻る", async ({ page, browser }, ti) => {
    const b = await secondPlayer(browser, ti);
    try {
      await openLobby(page, ti);
      await press(page.getByTestId("online-room-create"), ti);
      const code = (await page.getByTestId("online-room-code").textContent())!.trim();
      await b.page.goto(`/?room=${code}`);
      await press(b.page.getByTestId("online-join-confirm"), ti);
      const ca = await colorOf(page);
      await colorOf(b.page);
      const [black, blackCtx] = ca === "black" ? [page, page.context()] : [b.page, b.ctx];
      const white = ca === "black" ? b.page : page;

      await move(black, ti, 6, 0, 5, 0);
      await expect.poll(() => topPiece(white, 5, 0)).toBe("兵");

      // 黒の通信が途切れている間に白が指す → つながり直すと届く
      await blackCtx.setOffline(true);
      await move(white, ti, 2, 0, 3, 0);
      await black.waitForTimeout(1500);
      await blackCtx.setOffline(false);
      await expect.poll(() => topPiece(black, 3, 0), { timeout: 35_000 }).toBe("兵");
      await expect(panel(black, "black")).toContainText("▶ あなたの手番");

      await move(black, ti, 5, 0, 4, 0);
      await expect.poll(() => topPiece(white, 4, 0)).toBe("兵");
      await move(white, ti, 2, 8, 3, 8);

      // 相手の駒の上へ: 取る / ツケる を選ぶ（キャンセルもできる）
      await expect.poll(() => topPiece(black, 3, 8)).toBe("兵");
      await press(cell(black, 4, 0), ti);
      await press(cell(black, 3, 0), ti);
      await expect(black.getByText("どうしますか？")).toBeVisible();
      await press(black.getByRole("button", { name: "キャンセル" }), ti);
      await expect(black.getByText("どうしますか？")).toBeHidden();
      await press(cell(black, 3, 0), ti);    // 駒は選んだまま
      await press(black.getByRole("button", { name: /ツケる/ }), ti);
      await expect.poll(() => topPiece(white, 3, 0)).toBe("兵");
      await expect(cell(white, 3, 0)).toContainText("2");   // 白の兵の上に黒の兵（2段）
      await expect(panel(white, "white")).toContainText("▶ あなたの手番");

      // 黒は対局を続けたまま退出し、オンライン対戦を開き直すと続きに戻る
      await press(black.getByRole("button", { name: "← 退出" }), ti);
      await press(black.getByRole("button", { name: "対局を続けたまま退出する" }), ti);
      await expect(black.getByTestId("title-online")).toBeVisible();
      await press(black.getByTestId("title-online"), ti);
      expect(await colorOf(black)).toBe("black");
      await expect(cell(black, 3, 0)).toContainText("2");

      await press(panel(white, "white").getByRole("button", { name: "投了" }), ti);
      await press(white.getByRole("button", { name: "投了する" }), ti);
      await expect(black.getByTestId("online-result")).toContainText("あなたの勝ち！");
    } finally {
      await b.ctx.close();
    }
  });

  test("O7 相手が来る前に取りやめる（勝ち負けなし・成績に入らない）", async ({ page, browser }, ti) => {
    const b = await secondPlayer(browser, ti);
    try {
      await openLobby(page, ti);
      await press(page.getByTestId("online-room-create"), ti);
      const code = (await page.getByTestId("online-room-code").textContent())!.trim();
      await page.goto("about:blank");   // 部屋を作った人は、招待リンクを送りに別のアプリへ行っている

      await b.page.goto(`/?room=${code}`);
      await press(b.page.getByTestId("online-join-confirm"), ti);
      await expect(b.page.getByTestId("online-waiting-start")).toBeVisible();
      await press(b.page.getByRole("button", { name: "← 退出" }), ti);
      await expect(b.page.getByText("対局を取りやめますか？")).toBeVisible();
      await press(b.page.getByRole("button", { name: "取りやめる" }), ti);
      await expect(b.page.getByTestId("online-lobby")).toBeVisible();

      // 部屋を作った人が戻ってきても、対局は始まらない（ロビー）
      await openLobby(page, ti);
      await expect(page.getByTestId("online-lobby")).toBeVisible();
      // 成績に入らない
      await b.page.goto("/");
      await press(b.page.getByTestId("title-profile"), ti);
      await expect(b.page.getByTestId("profile-record-empty")).toBeVisible();
    } finally {
      await b.ctx.close();
    }
  });

  test("O4 プロフィール: 名前を付ける・長すぎる名前・消す", async ({ page }, ti) => {
    await page.goto("/");
    await expect(page.getByTestId("title-profile")).toContainText("名前を決める");
    await press(page.getByTestId("title-profile"), ti);
    await expect(page.getByTestId("profile-shown-name")).toHaveText(/^ゲスト\d{4}$/);
    await expect(page.getByTestId("profile-record-empty")).toBeVisible();
    const input = page.getByTestId("profile-name-input");

    await input.fill("あいうえおかきくけこさ");   // 11 文字
    await expect(page.getByText("10 文字までです")).toBeVisible();
    await expect(page.getByTestId("profile-save")).toBeDisabled();

    await input.fill("  はなこ  ");
    await press(page.getByTestId("profile-save"), ti);
    await expect(page.getByTestId("profile-message")).toContainText("保存しました");
    await expect(page.getByTestId("profile-shown-name")).toHaveText("はなこ");
    await expect(input).toHaveValue("はなこ");

    // 戻るとタイトルに名前が出る・読み込み直しても残る
    await press(page.getByTestId("profile-back"), ti);
    await expect(page.getByTestId("title-profile")).toContainText("はなこ");
    await page.reload();
    await expect(page.getByTestId("title-profile")).toContainText("はなこ");

    // 保存を押さずに戻っても、書いた名前は残る
    await press(page.getByTestId("title-profile"), ti);
    await input.fill("じろう");
    await press(page.getByTestId("profile-back"), ti);
    await expect(page.getByTestId("title-profile")).toContainText("じろう");

    // 消すとゲスト名に戻る
    await press(page.getByTestId("title-profile"), ti);
    await press(page.getByRole("button", { name: /名前を消して/ }), ti);
    await expect(page.getByTestId("profile-shown-name")).toHaveText(/^ゲスト\d{4}$/);
    await press(page.getByTestId("profile-back"), ti);
    await expect(page.getByTestId("title-profile")).toContainText("名前を決める");
  });

  test("O8 起動時の対局の復帰が遅れても、先に開いたプロフィールを上書きしない", async ({ page }, ti) => {
    await startPvp(page, "入門編", ti);          // この端末の対局（読み込み直すと復帰する）
    await page.route(/\/game\/[0-9a-f-]+\/state$/, async (route) => {
      await new Promise((r) => setTimeout(r, 2000));   // サーバーの応答が遅い
      await route.continue();
    });
    await page.reload();
    await press(page.getByTestId("title-profile"), ti);
    await expect(page.getByTestId("profile-screen")).toBeVisible();
    await page.waitForTimeout(3000);
    await expect(page.getByTestId("profile-screen")).toBeVisible();
    // タイトルに戻って読み込み直せば、対局に戻る
    await page.unroute(/\/game\/[0-9a-f-]+\/state$/);
    await press(page.getByTestId("profile-back"), ti);
    await page.reload();
    await expect(page.getByTestId("panel-black")).toBeVisible();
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

import { test, expect } from "@playwright/test";
import { press, cell, panel, trackApi } from "./helpers";

/** チュートリアル（入門編・6 ステップ）を最後まで進め、そのまま AI 対局を始められる */
test.describe("チュートリアル", () => {
  test("T1 6ステップを通しでクリアし、早速一局でゴンとの対局が始まる", async ({ page }, ti) => {
    const api = trackApi(page);
    const tutorial = page.getByTestId("tutorial-panel");
    const tap = (r: number, c: number) => press(cell(page, r, c), ti);
    /** 駒を選び、移動先が光ってから動かす（通信の遅い本番でもタップが取りこぼされないように） */
    const move = async (fr: number, fc: number, tr: number, tc: number) => {
      await tap(fr, fc);
      await expect(cell(page, tr, tc)).toHaveClass(/bg-green-200/);
      await tap(tr, tc);
    };
    const next = async () => {
      await press(page.getByRole("button", { name: /次へ/ }), ti);
      await expect(tutorial.getByRole("button", { name: /次へ/ })).toHaveCount(0);
    };

    await page.goto("/");
    await press(page.getByRole("button", { name: /チュートリアル/ }), ti);
    await expect(tutorial).toContainText("1. 駒を動かそう");

    // 1. 違う駒（帥）を動かすと「おしい！」→ 同じ局面からやり直し
    await move(8, 4, 7, 4);
    await expect(tutorial).toContainText("おしい！");
    await expect(cell(page, 8, 4)).toContainText("帥");
    await expect(cell(page, 6, 4)).toContainText("侍");
    await expect(cell(page, 7, 4)).not.toContainText("帥");
    await move(6, 4, 5, 4);
    await next();

    // 2. 侍で兵を「取る」
    await expect(tutorial).toContainText("2. 相手の駒を取ろう");
    await move(5, 4, 4, 5);
    await press(page.getByRole("button", { name: /取る/ }), ti);
    await next();

    // 3. 兵を砦にツケる
    await expect(tutorial).toContainText("3. ツケ");
    await move(6, 4, 5, 4);
    await next();

    // 4. 2段の兵を2マス前へ
    await expect(tutorial).toContainText("4. 重ねると強くなる");
    await move(5, 4, 3, 4);
    await next();

    // 5. 手駒の槍を打つ
    await expect(tutorial).toContainText("5. 新");
    await press(panel(page, "black").getByRole("button", { name: "槍", exact: true }), ti);
    await expect(cell(page, 7, 4)).toHaveClass(/bg-purple-200/);
    await tap(7, 4);
    await next();

    // 6. 大で帥を取る → 完了
    await expect(tutorial).toContainText("6. 帥を取って勝とう");
    await move(6, 4, 2, 4);
    await expect(tutorial).toContainText("早速一局打ちましょう");

    await press(page.getByRole("button", { name: /早速一局/ }), ti);
    await expect(tutorial).toHaveCount(0);
    await expect(panel(page, "white")).toContainText("AI");
    expect(api.latest?.mode).toBe("ai");
    expect(api.errors).toEqual([]);
  });
});

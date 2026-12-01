import type { MetadataRoute } from "next";

// ホーム画面に追加したときの名前とアイコン（Android 向け。iPhone は app/apple-icon.png を使う）
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "軍儀",
    short_name: "軍儀",
    description: "HUNTER×HUNTERの思考型ボードゲーム「軍儀」のWebアプリ",
    start_url: "/",
    display: "browser",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}

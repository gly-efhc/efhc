import { Html, Head, Main, NextScript } from "next/document";
import { appBasePath } from "../lib/appBasePath";
import { OFFICIAL_WALLET_ROOT_ID } from "../lib/wallet-provider/officialOverlay";

export default function Document() {
  return (
    <Html lang="en" data-theme="dark">
      <Head>
        {/* Telegram requires its SDK before the application scripts so signed initData
            is available during the first authentication bootstrap. */}
        <script src="https://telegram.org/js/telegram-web-app.js" />
        <script src={`${appBasePath()}/public-runtime-config.js`} />
        <meta name="theme-color" content="#0a0a0f" />
        <meta
          name="viewport"
          content="width=device-width, initial-scale=1, viewport-fit=cover"
        />
        <meta name="color-scheme" content="dark light" />
        <meta name="format-detection" content="telephone=no" />
        <link
          rel="preload"
          as="image"
          href={`${appBasePath()}/assets/efhc/responsive/efhc_coin_128.avif`}
          type="image/avif"
          fetchPriority="high"
        />
        <style id="efhc-first-paint-css">
          {`
            html,body,#_next{
              min-height:100%;
              background:#0a0a0f;
              color:#fff;
            }
            body{
              margin:0;
              overflow-x:hidden;
            }
          `}
        </style>
      </Head>
      <body className="efhc-first-paint-body">
        <noscript>
          <div
            style={{
              background: "#0a0a0f",
              color: "#ffffff",
              minHeight: "100vh",
              padding: "24px",
              fontFamily: "Arial, Helvetica Neue, Helvetica, sans-serif",
            }}
          >
            EFHC needs JavaScript to run the WebApp.
          </div>
        </noscript>
        <Main />
        <div id={OFFICIAL_WALLET_ROOT_ID} />
        <NextScript />
      </body>
    </Html>
  );
}

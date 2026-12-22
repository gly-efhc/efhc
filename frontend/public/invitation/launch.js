(() => {
  "use strict";
  const start = document.getElementById("start");
  const invalid = document.getElementById("invalid");
  const params = new URL(window.location.href).searchParams;
  const code = params.get("code");
  if (!start || !code || !/^[A-Za-z0-9_-]{4,64}$/.test(code)) {
    if (invalid) invalid.hidden = false;
    return;
  }
  // Bot identity comes from deployment configuration, never a query parameter.
  const bot = start.dataset.bot || "";
  const sameBot = /^[A-Za-z0-9_]{5,32}$/.test(bot) && params.get("bot")?.toLowerCase() === bot.toLowerCase();
  const target = sameBot ? new URL("https://t.me/" + bot) : new URL("../../", window.location.href);
  target.searchParams.set(sameBot ? "start" : "ref", "ref_" + code);
  start.href = target.href;
  start.removeAttribute("aria-disabled");
})();

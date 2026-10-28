
(() => {
  "use strict";

  const tg = window.Telegram?.WebApp;

  // IMPORTANT:
  // Backend ka real public HTTPS URL milne ke baad hi is value ko badalna.
  // Abhi placeholder hai; live profile/settings connection isse nahi chalega.
  const API_BASE = "https://REPLACE-WITH-YOUR-HTTPS-BACKEND";

  const $ = (id) => document.getElementById(id);
  const toastEl = $("toast");
  let toastTimer;

  const toast = (message) => {
    toastEl.textContent = message;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2600);
  };

  const safeText = (id, value) => {
    $(id).textContent = value ?? "—";
  };

  const api = async (path, options = {}) => {
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {})
    };

    if (tg?.initData) {
      headers["X-Telegram-Init-Data"] = tg.initData;
    }

    const response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers
    });

    if (!response.ok) {
      throw new Error(`Request failed (${response.status})`);
    }

    return response.json();
  };

  const setConnection = (message, ok = false) => {
    $("connectionState").innerHTML =
      `<span class="live-dot" style="background:${ok ? "var(--mint)" : "var(--amber)"}"></span>${message}`;
  };

  const loadProfile = async () => {
    try {
      const data = await api("/api/miniapp/me");
      const user = data.user || data;

      const fullName =
        [user.first_name, user.last_name].filter(Boolean).join(" ") ||
        user.name ||
        "Telegram user";

      safeText("userName", fullName);
      safeText(
        "userId",
        user.user_id ? `TELEGRAM ID · ${user.user_id}` : "Account connected"
      );

      const initials =
        (fullName.match(/[A-Za-z0-9\u0900-\u097F]/g) || ["T"])
          .slice(0, 2)
          .join("")
          .toUpperCase();

      safeText("avatar", initials);

      safeText(
        "tokenBalance",
        `${user.tokens ?? "—"}${user.token_capacity != null ? ` / ${user.token_capacity}` : ""}`
      );

      safeText("searchCount", user.searches_count ?? "—");
      safeText("referralCount", user.referrals_count ?? "—");
      safeText("subscription", user.subscription || "Free");

      if (user.language) {
        $("language").value = user.language;
      }

      if (
        user.timezone &&
        [...$("timezone").options].some(o => o.value === user.timezone)
      ) {
        $("timezone").value = user.timezone;
      }

      if (
        user.currency &&
        [...$("currency").options].some(o => o.value === user.currency)
      ) {
        $("currency").value = user.currency;
      }

      if (user.notifications_enabled != null) {
        $("notifications").checked = Boolean(user.notifications_enabled);
      }

      setConnection("Connected to TelexInform", true);
      $("lastUpdated").textContent = "SYNCED JUST NOW";
    } catch (err) {
      setConnection("Backend HTTPS URL not configured or unavailable");

      // Telegram se naam/ID dikh sakta hai, agar app Telegram ke andar khuli ho.
      // Account statistics ko fake nahi kiya jayega.
      const u = tg?.initDataUnsafe?.user;

      if (u) {
        safeText(
          "userName",
          [u.first_name, u.last_name].filter(Boolean).join(" ") || "Telegram user"
        );
        safeText("userId", `TELEGRAM ID · ${u.id}`);
        safeText(
          "avatar",
          `${u.first_name?.[0] || "T"}${u.last_name?.[0] || ""}`.toUpperCase()
        );
      }
    }
  };

  const saveSettings = async () => {
    const settings = {
      language: $("language").value,
      timezone: $("timezone").value,
      currency: $("currency").value,
      notifications_enabled: $("notifications").checked
    };

    try {
      await api("/api/miniapp/settings", {
        method: "POST",
        body: JSON.stringify(settings)
      });

      toast("Preferences saved.");
    } catch (err) {
      toast("Could not save settings. Check backend HTTPS URL and Telegram launch.");
    }
  };

  const actions = {
    home: () => {
      window.scrollTo({ top: 0, behavior: "smooth" });
      toast("Dashboard");
    },

    search: () => {
      if (tg?.sendData) {
        tg.sendData(JSON.stringify({ action: "open_search" }));
      } else {
        toast("Open this Mini App inside Telegram to connect Search Tools.");
      }
    },

    account: () => {
      document.querySelector(".profile").scrollIntoView({
        behavior: "smooth",
        block: "center"
      });
      toast("Account overview");
    },

    referrals: () => {
      if (tg?.sendData) {
        tg.sendData(JSON.stringify({ action: "open_referrals" }));
      } else {
        toast("Open this Mini App inside Telegram to connect Referrals.");
      }
    },

    shop: () => {
      if (tg?.sendData) {
        tg.sendData(JSON.stringify({ action: "open_shop" }));
      } else {
        toast("Open this Mini App inside Telegram to connect Shop.");
      }
    }
  };

  document.querySelectorAll("[data-action]").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-item").forEach(nav => {
        nav.classList.toggle(
          "active",
          nav.dataset.action === btn.dataset.action
        );
      });

      (actions[btn.dataset.action] || actions.home)();
    });
  });

  $("refreshBtn").addEventListener("click", () => {
    loadProfile();
    toast("Refreshing dashboard…");
  });

  $("saveSettings").addEventListener("click", saveSettings);

  if (tg) {
    tg.ready();
    tg.expand();

    try {
      tg.setHeaderColor("#0a0b18");
      tg.setBackgroundColor("#090a16");
    } catch (_) {}
  }

  loadProfile();
})();

(() => {
  // Kinetic SVG logo intro (once per session, skippable, reduced-motion safe)
  const splash = document.getElementById("intro-splash");
  const reducedMotionEarly = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (splash) {
    let seen = false;
    try {
      seen = sessionStorage.getItem("onupilot_intro_seen") === "1";
    } catch (_) {}
    if (seen || reducedMotionEarly) {
      splash.remove();
    } else {
      let dismissed = false;
      const dismissSplash = () => {
        if (dismissed) return;
        dismissed = true;
        try {
          sessionStorage.setItem("onupilot_intro_seen", "1");
        } catch (_) {}
        splash.classList.add("is-leaving");
        setTimeout(() => {
          splash.remove();
          document.getElementById("u")?.focus();
        }, 260);
      };
      const timer = setTimeout(dismissSplash, 960);
      splash.addEventListener("click", () => {
        clearTimeout(timer);
        dismissSplash();
      }, { once: true });
      const onSkipKey = (ev) => {
        if (ev.key === "Escape" || ev.key === "Enter" || ev.key === " ") {
          clearTimeout(timer);
          document.removeEventListener("keydown", onSkipKey);
          dismissSplash();
        }
      };
      document.addEventListener("keydown", onSkipKey);
      setTimeout(() => document.removeEventListener("keydown", onSkipKey), 1300);
    }
  }

  const form = document.getElementById("login-form");
  const card = document.getElementById("login-card");
  const err = document.getElementById("err");
  const info = document.getElementById("info");
  const btn = document.getElementById("btn-entrar");
  const btnLbl = btn ? btn.querySelector(".btn-login-lbl") : null;
  const inputUser = document.getElementById("u");
  const inputPass = document.getElementById("p");
  const inputRem = document.getElementById("lembrar");
  const btnEye = document.getElementById("btn-toggle-pass");

  const setBtnState = (loading, text) => {
    if (!btn) return;
    btn.disabled = loading;
    btn.classList.toggle("loading", loading);
    if (btnLbl) {
      btnLbl.textContent = text;
    } else {
      btn.textContent = text;
    }
  };

  const triggerShake = () => {
    if (!card) return;
    card.classList.remove("shake");
    void card.offsetWidth;
    card.classList.add("shake");
  };

  // Feedback contextual de logout ou expiração de sessão (mutuamente exclusivo)
  const params = new URLSearchParams(window.location.search);
  if (info) {
    if (err) err.style.display = "none";
    info.classList.remove("is-expired", "is-logout");
    if (params.get("logout") === "1") {
      info.classList.add("is-logout");
      info.textContent = "✔ Sessão encerrada com segurança.";
      info.style.display = "block";
    } else if (params.get("expired") === "1") {
      info.classList.add("is-expired");
      info.textContent = "⏱ Sua sessão expirou. Autentique-se novamente para continuar.";
      info.style.display = "block";
    }
    if (params.has("logout") || params.has("expired")) {
      window.history.replaceState({}, document.title, "/");
    }
  }

  // Mostrar / ocultar senha
  if (btnEye && inputPass) {
    btnEye.addEventListener("click", () => {
      const showing = inputPass.type === "text";
      inputPass.type = showing ? "password" : "text";
      btnEye.textContent = showing ? "👁" : "🙈";
      btnEye.setAttribute("aria-pressed", String(!showing));
    });
  }

  if (!form) return;

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (err) err.style.display = "none";
    if (info) info.style.display = "none";
    setBtnState(true, "Verificando credenciais…");
    try {
      const r = await fetch("/api/auth/login", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Requested-With": "fetch",
        },
        body: JSON.stringify({
          usuario: inputUser.value.trim(),
          senha: inputPass.value,
          lembrar: Boolean(inputRem && inputRem.checked),
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) {
        setBtnState(true, "Abrindo painel…");
        try {
          sessionStorage.setItem("onupilot_just_logged_in", inputUser.value.trim());
        } catch (_) {}
        window.location.href = "/";
        return;
      }
      if (err) {
        const extra = typeof d.tentativas_restantes === "number" && d.tentativas_restantes > 0
          ? ` (${d.tentativas_restantes} tentativa(s) restante(s))`
          : "";
        err.textContent = (d.erro || "Usuário ou senha inválidos.") + extra;
        err.style.display = "block";
      }
      triggerShake();
      inputPass.value = "";
      inputPass.focus();
    } catch (_) {
      if (err) {
        err.textContent = "Não foi possível conectar ao servidor local.";
        err.style.display = "block";
      }
      triggerShake();
    } finally {
      if (btn && btnLbl && btnLbl.textContent !== "Abrindo painel…") {
        setBtnState(false, "Entrar");
      }
    }
  });

  // Fundo interativo suave (halo no cursor + parallax leve nos orbs)
  const bgScene = document.querySelector(".bg-scene");
  const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (bgScene && !reducedMotion) {
    let rafId = 0;
    let lastX = window.innerWidth * 0.5;
    let lastY = window.innerHeight * 0.45;
    const applyGlow = () => {
      rafId = 0;
      const vw = Math.max(1, window.innerWidth);
      const vh = Math.max(1, window.innerHeight);
      bgScene.style.setProperty("--mx", `${lastX.toFixed(1)}px`);
      bgScene.style.setProperty("--my", `${lastY.toFixed(1)}px`);
      bgScene.style.setProperty("--px", `${((lastX / vw - 0.5) * 28).toFixed(1)}px`);
      bgScene.style.setProperty("--py", `${((lastY / vh - 0.5) * 22).toFixed(1)}px`);
    };
    window.addEventListener("pointermove", (ev) => {
      lastX = ev.clientX;
      lastY = ev.clientY;
      if (!rafId) rafId = requestAnimationFrame(applyGlow);
    }, { passive: true });
  }
})();

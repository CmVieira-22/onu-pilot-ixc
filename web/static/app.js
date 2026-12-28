const $ = (s) => document.querySelector(s);
const VALID_TABS = ["inicio", "visao_adm", "pendentes", "grupo", "historico", "auditoria", "colaboradores", "templates", "config", "acessos", "kpis"];
const ALT_SHORTCUT_MAP = {
  "0": "inicio",
  "1": "visao_adm",
  "2": "pendentes",
  "3": "grupo",
  "4": "historico",
  "5": "auditoria",
  "6": "colaboradores",
  "7": "templates",
  "8": "config",
  "9": "kpis",
};
let isAdminUser = false;
let papelUsuario = "operador";
let permissoesUsuario = [];
const can = (perm) => !perm || permissoesUsuario.includes(perm);
const TAB_PERMS = {
  inicio: null,
  pendentes: "fila.ver",
  grupo: "fila.ver",
  visao_adm: "fila.destrutivo",
  historico: "auditoria.ver",
  auditoria: "auditoria.ver",
  colaboradores: "equipe.ver",
  templates: "modelos.editar",
  config: "sistema.servidor",
  acessos: "usuarios.gerir",
  kpis: "kpis.ver",
};
const canTab = (t) => can(TAB_PERMS[t] ?? null);

let acessosSig = "";

function abrirModalRedefinirSenha(usuario) {
  const container = $("#modal-container");
  if (!container) return;
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-senha-bg">
      <div class="modal-dialog" style="max-width:440px">
        <div class="modal-header">
          <h2>🔑 Redefinir Senha — ${esc(usuario)}</h2>
          <button type="button" class="modal-close" id="btn-ms-close">&times;</button>
        </div>
        <div class="modal-body">
          <p class="cfg-desc" style="margin-bottom:10px">Ao salvar, todas as sessões ativas deste usuário serão encerradas imediatamente.</p>
          <label class="pol-field" style="display:flex;flex-direction:column;gap:5px">
            <span class="lbl">Nova senha</span>
            <input type="password" id="ms-nova-senha" placeholder="Mínimo 10 caracteres (Aa1)" autocomplete="new-password">
          </label>
          <div class="pwd-rules-grid" id="ms-rules" style="margin-top:10px">
            <span class="pwd-rule" data-rule="len">○ 10+ caracteres</span>
            <span class="pwd-rule" data-rule="up">○ 1 maiúscula</span>
            <span class="pwd-rule" data-rule="low">○ 1 minúscula</span>
            <span class="pwd-rule" data-rule="num">○ 1 número</span>
          </div>
          <div id="ms-erro" class="alert bad-alert" hidden style="margin-top:10px"></div>
        </div>
        <div class="modal-footer">
          <button type="button" class="act neutral" id="btn-ms-cancel">Cancelar</button>
          <button type="button" class="act ok" id="btn-ms-salvar" disabled>💾 Salvar Nova Senha</button>
        </div>
      </div>
    </div>`;

  const fechar = () => fecharModalSuave(container);
  const inp = $("#ms-nova-senha");
  const btnSalvar = $("#btn-ms-salvar");
  const errEl = $("#ms-erro");

  const validar = () => {
    const v = inp?.value || "";
    const checks = {
      len: v.length >= 10,
      up: /[A-Z]/.test(v),
      low: /[a-z]/.test(v),
      num: /\d/.test(v),
    };
    Object.entries(checks).forEach(([k, ok]) => {
      const el = container.querySelector(`.pwd-rule[data-rule="${k}"]`);
      if (el) {
        el.classList.toggle("is-ok", ok);
        el.textContent = (ok ? "✔ " : "○ ") + el.textContent.slice(2);
      }
    });
    if (btnSalvar) btnSalvar.disabled = !(checks.len && checks.up && checks.low && checks.num);
  };

  inp?.addEventListener("input", validar);
  $("#btn-ms-close")?.addEventListener("click", fechar);
  $("#btn-ms-cancel")?.addEventListener("click", fechar);
  $("#modal-senha-bg")?.addEventListener("click", (ev) => { if (ev.target.id === "modal-senha-bg") fechar(); });
  $("#btn-ms-salvar")?.addEventListener("click", async () => {
    const senha = inp?.value || "";
    if (btnSalvar) { btnSalvar.disabled = true; btnSalvar.textContent = "Salvando…"; }
    const r = await post(`/api/admin/usuarios/${encodeURIComponent(usuario)}/senha`, { senha });
    if (r && r.ok) {
      fechar();
      toast(`🔑 Senha de ${usuario} atualizada e sessões encerradas.`);
      refreshAcessos(true);
    } else {
      if (errEl) { errEl.textContent = `❌ ${(r && r.erro) || "Falha ao atualizar senha."}`; errEl.hidden = false; }
      if (btnSalvar) { btnSalvar.disabled = false; btnSalvar.textContent = "💾 Salvar Nova Senha"; }
    }
  });
  setTimeout(() => inp?.focus(), 40);
}

async function refreshAcessos(force = false) {
  const sec = $("#tab-acessos");
  if (!sec) return;
  const r = await api("/api/admin/usuarios");
  if (!r || !r.ok) {
    if (!sec.querySelector("#acessos-tbody")) {
      sec.innerHTML = `<div class="card"><p>${esc((r && r.erro) || "Falha ao carregar usuários.")}</p></div>`;
    }
    return;
  }
  const opts = r.papeis.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
  if (!sec.querySelector("#acessos-tbody")) {
    const headHtml = window.COP_TUTORIAL
      ? window.COP_TUTORIAL.renderModuleHead({
          title: "🔐 Acessos do Painel",
          subtitle: "Crie contas com privilégio mínimo, gerencie papéis e encerre sessões em 1 clique.",
          tab: "acessos",
        })
      : "";
    sec.innerHTML = `
      ${headHtml}
      <div class="acessos-roles-strip">
        <div class="acesso-role-pill is-op"><strong>👤 Operador</strong><span>Início, Fila e Grupo</span></div>
        <div class="acesso-role-pill is-sup"><strong>🧭 Supervisor</strong><span>+ Visão ADM, Histórico, Auditoria e Equipe</span></div>
        <div class="acesso-role-pill is-adm"><strong>🛡️ Admin</strong><span>Acesso completo (Modelos, Acessos, KPIs e Config)</span></div>
      </div>
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:14.5px">➕ Criar novo usuário</h3>
        <div class="filter-bar" style="margin-bottom:0;background:transparent;border:0;padding:0">
          <input id="acesso-novo-usuario" class="filter-search" placeholder="Nome de usuário (ex.: maria.noc)" autocomplete="off">
          <input id="acesso-novo-senha" class="filter-search" type="password" placeholder="Senha (mín. 10 chars, Aa1)" autocomplete="new-password">
          <select id="acesso-novo-papel" class="sel-tg" aria-label="Perfil do novo usuário">${opts}</select>
          <button type="button" id="acesso-criar" class="act ok">➕ Criar usuário</button>
        </div>
      </div>
      <div class="card">
        <div class="table-wrap">
          <table>
            <thead><tr><th>Usuário</th><th>Papel</th><th>Status</th><th>Último login</th><th>Sessões</th><th>Ações</th></tr></thead>
            <tbody id="acessos-tbody"></tbody>
          </table>
        </div>
      </div>`;
    acessosSig = "";
  }
  const activeEl = document.activeElement;
  if (!force && activeEl && activeEl.matches && activeEl.matches("#acessos-tbody select")) {
    return;
  }
  const nextSig = JSON.stringify(r.usuarios || []);
  if (!force && nextSig === acessosSig) return;
  acessosSig = nextSig;
  const tbody = sec.querySelector("#acessos-tbody");
  if (!tbody) return;
  tbody.innerHTML = r.usuarios.map((u) => `
    <tr>
      <td><b>${esc(u.usuario)}</b></td>
      <td><select class="sel-tg" aria-label="Perfil de ${esc(u.usuario)}" data-acesso-papel="${esc(u.usuario)}">${r.papeis.map((p) => `<option value="${esc(p)}" ${p === u.papel ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></td>
      <td><span class="st ${u.ativo ? "SUCESSO" : "REJEITADA"}">${u.ativo ? "✅ Ativo" : "⛔ Desativado"}</span></td>
      <td>${esc(u.ultimo_login || "—")}</td>
      <td class="val">${u.sessoes || 0}</td>
      <td>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button type="button" class="btn-mini pri" data-acesso-acao="senha" data-usuario="${esc(u.usuario)}">🔑 Senha</button>
          <button type="button" class="btn-mini ${u.ativo ? "warn-btn" : "ok"}" data-acesso-acao="ativo" data-ativo="${u.ativo ? 0 : 1}" data-usuario="${esc(u.usuario)}">${u.ativo ? "Desativar" : "Ativar"}</button>
          <button type="button" class="btn-mini neutral" data-acesso-acao="encerrar-sessoes" data-usuario="${esc(u.usuario)}">🚪 Sessões</button>
        </div>
      </td>
    </tr>`).join("") || `<tr><td colspan="6" class="empty">Nenhum usuário cadastrado no painel ainda (somente contas do .env).</td></tr>`;
}

document.addEventListener("click", async (e) => {
  const sec = e.target.closest && e.target.closest("#tab-acessos");
  if (!sec) return;
  if (e.target.id === "acesso-criar") {
    const uEl = $("#acesso-novo-usuario");
    const sEl = $("#acesso-novo-senha");
    const pEl = $("#acesso-novo-papel");
    const body = { usuario: uEl.value, senha: sEl.value, papel: pEl.value };
    const r = await post("/api/admin/usuarios", body);
    if (r && r.ok) {
      uEl.value = "";
      sEl.value = "";
      toast("Usuário criado.");
      return refreshAcessos(true);
    }
    toast(`❌ ${(r && r.erro) || "Falha"}`);
    return;
  }
  const btn = e.target.closest("[data-acesso-acao]");
  if (!btn) return;
  const usuario = btn.dataset.usuario, acao = btn.dataset.acesso_acao || btn.dataset.acessoAcao;
  if (acao === "senha") {
    abrirModalRedefinirSenha(usuario);
    return;
  }
  let body = {};
  if (acao === "ativo") {
    body = { ativo: btn.dataset.ativo === "1" };
  }
  const r = await post(`/api/admin/usuarios/${encodeURIComponent(usuario)}/${acao}`, body);
  toast(r && r.ok ? "Atualizado." : `❌ ${(r && r.erro) || "Falha"}`);
  refreshAcessos(true);
});

document.addEventListener("change", async (e) => {
  const sel = e.target.closest && e.target.closest("[data-acesso-papel]");
  if (!sel) return;
  const r = await post(`/api/admin/usuarios/${encodeURIComponent(sel.dataset.acessoPapel)}/papel`, { papel: sel.value });
  toast(r && r.ok ? "Papel atualizado." : `❌ ${(r && r.erro) || "Falha"}`);
  refreshAcessos(true);
});
let operadorNome = "";
let inicioSig = "";
let tab = (() => {
  const fromHash = (window.location.hash || "").replace(/^#/, "");
  if (VALID_TABS.includes(fromHash)) return fromHash;
  try {
    const saved = sessionStorage.getItem("onupilot_active_tab");
    if (VALID_TABS.includes(saved)) return saved;
  } catch (_) {}
  return "inicio";
})();
let csrfToken = "";
let pollingTimer = null;
let refreshInFlight = false;
let toastTimer = null;
let pendSig = "";
let colabSig = "";
let grupoMsgsSig = "";
let historicoSig = "";
let auditoriaSig = "";
let statsSig = "";
let kpisSig = "";
let kpisLastFetchTs = 0;
let kpisCache = null;
let kpisInFlight = false;
let kpisFamiliaErroSel = "todas";
let kpisFiltro = { periodo: "30d", data_inicio: "", data_fim: "", tipo: "", tecnico: "" };
let pendingHistHighlightId = "";
let colabCache = { colaboradores: [], usuarios_telegram: [] };

// Escapa tudo que vem do Telegram/IXC (previne XSS)
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (d) => (d ? new Date(d.replace(" ", "T") + "Z").toLocaleString("pt-BR") : "—");

function toast(t) {
  const el = $("#toast");
  if (!el) return;
  el.textContent = t;
  el.classList.add("toast-visible");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.classList.remove("toast-visible");
  }, 4200);
}

function setCardLoading(el, active, btn = null) {
  if (el) el.classList.toggle("is-loading", Boolean(active));
  if (btn) btn.classList.toggle("btn-busy", Boolean(active));
}

function prefersReducedMotion() {
  return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function fecharModalSuave(container) {
  if (!container) return;
  const backdrop = container.classList?.contains("modal-backdrop")
    ? container
    : container.querySelector(".modal-backdrop");
  const limpar = () => {
    if (container.classList?.contains("modal-backdrop")) {
      container.remove();
    } else {
      container.innerHTML = "";
    }
  };
  if (!backdrop || prefersReducedMotion() || backdrop.classList.contains("is-closing")) {
    limpar();
    return;
  }
  let finalizado = false;
  const concluir = () => {
    if (finalizado) return;
    finalizado = true;
    limpar();
  };
  backdrop.classList.add("is-closing");
  backdrop.addEventListener("animationend", (ev) => {
    if (ev.target === backdrop) concluir();
  }, { once: true });
  setTimeout(concluir, 310);
}
window.COP_FECHAR_MODAL_SUAVE = fecharModalSuave;

function animarNumero(el, alvo, { duracaoMs = 360, sufixo = "" } = {}) {
  if (!el) return;
  const numFinal = Number(alvo);
  if (!Number.isFinite(numFinal) || prefersReducedMotion() || duracaoMs <= 0) {
    el.textContent = `${alvo}${sufixo}`;
    return;
  }
  const inicio = performance.now();
  const passo = (agora) => {
    const t = Math.min(1, (agora - inicio) / duracaoMs);
    const eased = 1 - Math.pow(1 - t, 3);
    el.textContent = `${Math.round(numFinal * eased)}${sufixo}`;
    if (t < 1) requestAnimationFrame(passo);
    else el.textContent = `${numFinal}${sufixo}`;
  };
  el.textContent = `0${sufixo}`;
  requestAnimationFrame(passo);
}

let isLoggingOut = false;

async function api(url, opts = {}) {
  const headers = Object.assign(
    { "X-Requested-With": "fetch", "Accept": "application/json" },
    opts.headers || {}
  );
  if (csrfToken && opts.method && opts.method.toUpperCase() !== "GET") {
    headers["X-CSRF-Token"] = csrfToken;
  }
  const r = await fetch(url, Object.assign({}, opts, { headers }));
  if (r.status === 401) {
    if (isLoggingOut) return null;
    if (pollingTimer) clearInterval(pollingTimer);
    window.location.href = "/?expired=1";
    return null;
  }
  if (r.status === 403 && opts.method && opts.method.toUpperCase() !== "GET") {
    // Tenta renovar token CSRF uma vez caso a sessão tenha sido atualizada em mutações
    const me = await fetch("/api/auth/me", { headers: { "X-Requested-With": "fetch", "Accept": "application/json" } });
    if (me.ok) {
      const meData = await me.json().catch(() => ({}));
      if (meData.csrf_token) {
        csrfToken = meData.csrf_token;
        headers["X-CSRF-Token"] = csrfToken;
        const retry = await fetch(url, Object.assign({}, opts, { headers }));
        if (retry.status === 401) { window.location.href = "/?expired=1"; return null; }
        return retry.json().catch(() => ({ ok: false, erro: `HTTP ${retry.status}` }));
      }
    }
  }
  const data = await r.json().catch(() => null);
  if (data !== null) return data;
  return { ok: false, erro: `Resposta inesperada do servidor (HTTP ${r.status})` };
}
const post = (url, body) => api(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}),
});

// ==========================================================
// Indicador Global de Processos (Canto Inferior Direito)
// ==========================================================
const _activityJobs = new Map();

function renderActivityDock() {
  const dock = $("#activity-dock");
  if (!dock) return;
  const list = Array.from(_activityJobs.values()).slice(-4);
  if (!list.length) {
    dock.hidden = true;
    dock.innerHTML = "";
    return;
  }
  dock.hidden = false;
  dock.innerHTML = list.map((j) => {
    const cls = j.status === "ok" ? "is-ok" : (j.status === "error" ? "is-error" : "is-running");
    const ico = j.status === "running"
      ? `<span class="act-spinner" aria-hidden="true"></span>`
      : (j.status === "ok" ? `<span>✅</span>` : `<span>❌</span>`);
    const gotoHtml = j.gotoMod || j.gotoTab
      ? `<button type="button" class="btn-mini pri" data-act-goto="${esc(j.id)}">Abrir →</button>`
      : "";
    return `
      <div class="act-job ${cls}" data-job-id="${esc(j.id)}">
        <div class="act-job-top">
          <div class="act-job-title">${ico}<span>${esc(j.title)}</span></div>
          <button type="button" class="act-job-close" data-act-dismiss="${esc(j.id)}" title="Fechar">&times;</button>
        </div>
        ${j.detail ? `<div class="act-job-detail">${esc(j.detail)}</div>` : ""}
        ${j.status === "running" ? `<div class="inc-progress-indet" style="width:100%;height:3px;margin:2px 0 0"><div class="inc-progress-bar"></div></div>` : ""}
        ${gotoHtml ? `<div class="act-job-foot">${gotoHtml}</div>` : ""}
      </div>`;
  }).join("");
}

function activityStart(id, title, detail = "", nav = {}) {
  const prev = _activityJobs.get(id);
  if (prev && prev._timer) clearTimeout(prev._timer);
  _activityJobs.set(id, {
    id,
    title,
    detail,
    status: "running",
    gotoMod: nav.module || "",
    gotoTab: nav.tab || "",
    _timer: null,
  });
  renderActivityDock();
}

function activityFinish(id, ok, title, detail = "", nav = {}) {
  const prev = _activityJobs.get(id) || {};
  if (prev._timer) clearTimeout(prev._timer);
  const job = {
    id,
    title: title || prev.title || "Operação",
    detail,
    status: ok ? "ok" : "error",
    gotoMod: nav.module ?? prev.gotoMod ?? "",
    gotoTab: nav.tab ?? prev.gotoTab ?? "",
    _timer: null,
  };
  if (ok) {
    job._timer = setTimeout(() => {
      _activityJobs.delete(id);
      renderActivityDock();
    }, 8500);
  }
  _activityJobs.set(id, job);
  renderActivityDock();
}

function activityDismiss(id) {
  const prev = _activityJobs.get(id);
  if (prev && prev._timer) clearTimeout(prev._timer);
  _activityJobs.delete(id);
  renderActivityDock();
}

$("#activity-dock")?.addEventListener("click", (e) => {
  const dis = e.target.closest("[data-act-dismiss]");
  if (dis) {
    activityDismiss(dis.dataset.actDismiss);
    return;
  }
  const go = e.target.closest("[data-act-goto]");
  if (go) {
    const job = _activityJobs.get(go.dataset.actGoto);
    if (job) {
      if (job.gotoMod) selectModule(job.gotoMod);
      if (job.gotoTab) selectTab(job.gotoTab, true);
      if (job.status === "ok") activityDismiss(job.id);
    }
  }
});

window.COP_ACTIVITY = {
  start: activityStart,
  finish: activityFinish,
  dismiss: activityDismiss,
};

window.COP_BRIDGE = {
  api,
  post,
  toast,
  esc,
  activity: window.COP_ACTIVITY,
};

let activeModule = "onu";
const ONU_OP_TABS = ["pendentes", "visao_adm", "grupo", "historico"];
let lastOnuOpTab = "pendentes";

function syncSidebarPermissions() {
  const sb = $("#admin-module-sidebar");
  if (!sb) return;
  sb.hidden = false;

  const setVis = (sel, ok) => {
    const el = $(sel);
    if (el) el.hidden = !ok;
  };
  setVis("#nav-tab-kpis", canTab("kpis"));
  setVis("#nav-mod-inconformidades", can("qualidade.inconformidades"));
  setVis("#nav-tab-auditoria", canTab("auditoria"));
  setVis("#nav-tab-colaboradores", canTab("colaboradores"));
  setVis("#nav-tab-templates", canTab("templates"));
  setVis("#nav-tab-acessos", canTab("acessos"));
  setVis("#nav-tab-config", canTab("config"));

  const hasQual = canTab("kpis") || can("qualidade.inconformidades") || canTab("auditoria");
  const hasGest = canTab("colaboradores") || canTab("templates") || canTab("acessos") || canTab("config");
  setVis("#sb-grp-qualidade", hasQual);
  setVis("#sb-grp-gestao", hasGest);

  const seal = $("#sb-role-seal");
  if (seal) {
    const roleMap = {
      admin: "🛡️ Perfil Administrador",
      supervisor: "🧭 Perfil Supervisor",
      operador: "👤 Perfil Operador",
    };
    seal.textContent = roleMap[papelUsuario] || "👤 Operador";
  }
}

function syncActiveNavigationUi() {
  const sb = $("#admin-module-sidebar");
  const subnav = $("#onu-subnav");
  const onuMain = $("#module-onu-main");
  const hubSec = $("#module-hub");
  const incSec = $("#module-inconformidades");

  const isInc = activeModule === "inconformidades";
  const isOnuOp = !isInc && ONU_OP_TABS.includes(tab);
  const activeViewKey = isInc ? "inconformidades" : (isOnuOp ? "onu" : tab);

  if (sb) {
    sb.querySelectorAll("button[data-nav-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.navView === activeViewKey);
    });
  }

  if (hubSec) hubSec.hidden = true;
  if (incSec) incSec.hidden = !isInc;
  if (onuMain) onuMain.hidden = isInc;
  if (subnav) subnav.hidden = !isOnuOp;
}

function triggerEnterAnimation(el, cls = "tab-entering", timeoutMs = 550) {
  if (!el) return;
  if (el._enterAnimTimer) {
    clearTimeout(el._enterAnimTimer);
    el._enterAnimTimer = null;
  }
  el.classList.remove(cls);
  void el.offsetWidth;
  el.classList.add(cls);
  const limpar = () => {
    if (el._enterAnimTimer) {
      clearTimeout(el._enterAnimTimer);
      el._enterAnimTimer = null;
    }
    el.classList.remove(cls);
  };
  el.addEventListener("animationend", (ev) => {
    if (ev.target === el) limpar();
  }, { once: true });
  el._enterAnimTimer = setTimeout(limpar, timeoutMs);
}

const dirtyFlags = { config: false, templates: false };

function setDirtyState(area, isDirty) {
  if (!(area in dirtyFlags)) return;
  dirtyFlags[area] = Boolean(isDirty);
  const bar = area === "config" ? $("#cfg-dirty-bar") : $("#tpl-dirty-bar");
  if (bar) bar.hidden = !dirtyFlags[area];
}

function getActiveDirtyArea() {
  if (activeModule === "onu" && tab === "config" && dirtyFlags.config) return "config";
  if (activeModule === "onu" && tab === "templates" && dirtyFlags.templates) return "templates";
  return null;
}

function abrirModalConfirmacaoAcao({ titulo, mensagem, confirmLabel = "Confirmar", confirmCls = "bad", onConfirm }) {
  const container = $("#modal-container");
  if (!container) return;
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-confirm-acao-bg">
      <div class="modal-dialog" style="max-width:440px">
        <div class="modal-header">
          <h2>${esc(titulo || "Confirmar ação")}</h2>
          <button type="button" class="modal-close" id="btn-ca-close">&times;</button>
        </div>
        <div class="modal-body">
          <p style="margin:0;font-size:13.5px;line-height:1.5">${esc(mensagem || "")}</p>
        </div>
        <div class="modal-footer">
          <button type="button" class="act neutral" id="btn-ca-cancel">Cancelar</button>
          <button type="button" class="act ${esc(confirmCls)}" id="btn-ca-ok">${esc(confirmLabel)}</button>
        </div>
      </div>
    </div>`;
  const fechar = () => fecharModalSuave(container);
  $("#btn-ca-close")?.addEventListener("click", fechar);
  $("#btn-ca-cancel")?.addEventListener("click", fechar);
  $("#modal-confirm-acao-bg")?.addEventListener("click", (ev) => {
    if (ev.target && ev.target.id === "modal-confirm-acao-bg") fechar();
  });
  $("#btn-ca-ok")?.addEventListener("click", async () => {
    fechar();
    if (typeof onConfirm === "function") await onConfirm();
  });
}

function confirmarSaidaSeDirty(onProceed) {
  const area = getActiveDirtyArea();
  if (!area) {
    onProceed();
    return;
  }
  const nome = area === "config" ? "Configurações" : "Modelos & Conhecimento";
  abrirModalConfirmacaoAcao({
    titulo: "Alterações não salvas",
    mensagem: `Você possui alterações não salvas em ${nome}. Deseja descartá-las e sair desta tela?`,
    confirmLabel: "Descartar e sair",
    confirmCls: "bad",
    onConfirm: () => {
      setDirtyState(area, false);
      onProceed();
    },
  });
}

function formatarSyncTsLabel(tsMs) {
  const diffS = Math.max(0, Math.floor((Date.now() - Number(tsMs || 0)) / 1000));
  if (diffS < 10) return "Atualizado agora";
  if (diffS < 60) return `Atualizado há ${diffS}s`;
  const diffM = Math.floor(diffS / 60);
  if (diffM < 15) return `Atualizado há ${diffM}min`;
  return `Atualizado às ${new Date(Number(tsMs)).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`;
}

function marcarSyncTimestamp(elOrSel, tsMs = Date.now()) {
  const el = typeof elOrSel === "string" ? $(elOrSel) : elOrSel;
  if (!el) return;
  el.dataset.syncTs = String(tsMs);
  el.textContent = formatarSyncTsLabel(tsMs);
}

setInterval(() => {
  document.querySelectorAll(".sync-ts-pill[data-sync-ts]").forEach((el) => {
    const ts = Number(el.dataset.syncTs || 0);
    if (ts) el.textContent = formatarSyncTsLabel(ts);
  });
}, 10000);

window.COP_SYNC_INC_BADGE = (total) => {
  const el = $("#sb-cnt-inc");
  if (!el) return;
  const n = Number(total || 0);
  el.textContent = String(n);
  el.classList.toggle("zero", n <= 0);
  el.hidden = n <= 0;
};

function selectModule(nextMod, bypassDirty = false) {
  closeMobileSidebar();
  if (!bypassDirty && activeModule !== nextMod && getActiveDirtyArea()) {
    confirmarSaidaSeDirty(() => selectModule(nextMod, true));
    return;
  }
  if (nextMod === "inconformidades" && can("qualidade.inconformidades")) {
    const changedMod = activeModule !== "inconformidades";
    activeModule = "inconformidades";
    syncActiveNavigationUi();
    if (changedMod) {
      triggerEnterAnimation($("#module-inconformidades"), "tab-entering");
    }
    if (window.COP_INCONFORMIDADES) {
      window.COP_INCONFORMIDADES.init();
    }
    try {
      sessionStorage.setItem("onupilot_active_module", "inconformidades");
      window.history.replaceState(null, "", "#inconformidades");
    } catch (_) {}
    return;
  }

  activeModule = "onu";
  try { sessionStorage.setItem("onupilot_active_module", "onu"); } catch (_) {}

  if (nextMod === "hub" || nextMod === "inicio") {
    selectTab("inicio", true);
    return;
  }
  const destOp = canTab(lastOnuOpTab) ? lastOnuOpTab : "pendentes";
  selectTab(destOp, true);
}

function setMobileSidebarOpen(open) {
  const sb = $("#admin-module-sidebar");
  const bg = $("#mobile-sb-backdrop");
  const btn = $("#btn-mobile-menu");
  const next = Boolean(open);
  if (sb) sb.classList.toggle("is-mobile-open", next);
  if (bg) bg.hidden = !next;
  if (btn) btn.setAttribute("aria-expanded", next ? "true" : "false");
  document.body.classList.toggle("sb-drawer-open", next);
}

function syncHeaderHeightVar() {
  const hdr = document.querySelector("header.app-header");
  if (!hdr) return;
  const h = Math.max(48, Math.round(hdr.getBoundingClientRect().height));
  document.documentElement.style.setProperty("--hdr-h", `${h}px`);
}
syncHeaderHeightVar();
window.addEventListener("resize", syncHeaderHeightVar);
if (typeof ResizeObserver !== "undefined") {
  const hdrEl = document.querySelector("header.app-header");
  if (hdrEl) new ResizeObserver(syncHeaderHeightVar).observe(hdrEl);
}

function closeMobileSidebar() {
  setMobileSidebarOpen(false);
}

$("#btn-mobile-menu")?.addEventListener("click", () => {
  const sb = $("#admin-module-sidebar");
  const isOpen = Boolean(sb?.classList.contains("is-mobile-open"));
  setMobileSidebarOpen(!isOpen);
});
$("#mobile-sb-backdrop")?.addEventListener("click", closeMobileSidebar);

$("#admin-module-sidebar")?.addEventListener("click", (e) => {
  if (e.target.closest("#btn-sb-mobile-close")) {
    closeMobileSidebar();
    return;
  }
  const navBtn = e.target.closest("button[data-nav-view]");
  if (navBtn) {
    closeMobileSidebar();
    const view = navBtn.dataset.navView || "inicio";
    if (view === "inconformidades") {
      selectModule("inconformidades");
    } else if (view === "onu") {
      selectModule("onu");
    } else {
      selectTab(view, true);
    }
    return;
  }

  if (e.target.closest("#btn-sb-collapse")) {
    const sb = $("#admin-module-sidebar");
    if (sb) {
      const collapsed = sb.classList.toggle("is-collapsed");
      const tgl = $("#btn-sb-collapse");
      if (tgl) tgl.textContent = collapsed ? "▶" : "◀";
      try { localStorage.setItem("onupilot_sb_collapsed", collapsed ? "1" : "0"); } catch (_) {}
    }
  }
});

function selectTab(nextTab, shouldRefresh = true, bypassDirty = false) {
  closeMobileSidebar();
  if (!VALID_TABS.includes(nextTab)) return;
  if (!canTab(nextTab)) {
    nextTab = "inicio";
  }
  const wasInc = activeModule === "inconformidades";
  const changed = tab !== nextTab || wasInc;
  if (!bypassDirty && changed && getActiveDirtyArea()) {
    confirmarSaidaSeDirty(() => selectTab(nextTab, shouldRefresh, true));
    return;
  }
  activeModule = "onu";
  if (ONU_OP_TABS.includes(nextTab)) {
    lastOnuOpTab = nextTab;
  }
  tab = nextTab;
  document.querySelectorAll("nav button[data-tab]").forEach((x) => x.classList.toggle("active", x.dataset.tab === tab));
  document.querySelectorAll("main section").forEach((s) => {
    const isTarget = s.id === "tab-" + tab;
    s.hidden = !isTarget;
    if (isTarget && changed) {
      triggerEnterAnimation(s, "tab-entering");
    }
  });
  syncActiveNavigationUi();

  try {
    sessionStorage.setItem("onupilot_active_module", "onu");
    sessionStorage.setItem("onupilot_active_tab", tab);
    window.history.replaceState(null, "", "#" + tab);
  } catch (_) {}
  if (tab === "kpis" && isAdminUser && changed && window.COP_TUTORIAL) {
    window.COP_TUTORIAL.openKpiQualityModal(getTutorialCtx(), false);
  }
  if (shouldRefresh) refresh();
}

document.querySelectorAll("nav button[data-tab]").forEach((b) => {
  b.addEventListener("click", () => selectTab(b.dataset.tab, true));
});

// Atalhos de teclado Alt+0..Alt+9, Escape (gaveta mobile) e F1 (Ajuda contextual)
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#admin-module-sidebar")?.classList.contains("is-mobile-open")) {
    closeMobileSidebar();
    return;
  }
  if (e.key === "F1") {
    e.preventDefault();
    if (activeModule === "inconformidades" && window.COP_INCONFORMIDADES?.abrirModalAjuda) {
      window.COP_INCONFORMIDADES.abrirModalAjuda();
      return;
    }
    if (window.COP_TUTORIAL) window.COP_TUTORIAL.openHelpDrawer(tab, getTutorialCtx());
    return;
  }
  if (e.altKey && !e.ctrlKey && !e.metaKey && Object.prototype.hasOwnProperty.call(ALT_SHORTCUT_MAP, e.key)) {
    const targetTab = ALT_SHORTCUT_MAP[e.key];
    if (!canTab(targetTab)) return;
    e.preventDefault();
    selectTab(targetTab, true);
  }
});

function getTutorialCtx() {
  return {
    operadorNome,
    papelUsuario,
    canTab,
    can,
    selectTab: (t) => selectTab(t, true),
    openWelcome: () => reabrirBoasVindasNaHome(),
  };
}

function syncNavSeparators() {
  const container = document.querySelector("nav.app-nav .app-nav-inner") || document.querySelector("nav.app-nav");
  if (!container) return;
  const children = Array.from(container.children);
  let sawVisible = false;
  let lastSep = null;
  children.forEach((el) => {
    if (el.classList.contains("nav-sep")) {
      if (!sawVisible) {
        el.hidden = true;
      } else {
        el.hidden = false;
        if (lastSep) lastSep.hidden = true;
        lastSep = el;
      }
    } else if (!el.hidden) {
      sawVisible = true;
      lastSep = null;
    }
  });
  if (lastSep) lastSep.hidden = true;
}

document.getElementById("btn-global-help")?.addEventListener("click", () => {
  if (activeModule === "inconformidades" && window.COP_INCONFORMIDADES?.abrirModalAjuda) {
    window.COP_INCONFORMIDADES.abrirModalAjuda();
    return;
  }
  if (window.COP_TUTORIAL) window.COP_TUTORIAL.openHelpDrawer(tab, getTutorialCtx());
});

// Alternância de tema Escuro / Claro (persistida em localStorage)
function applyTheme(nextTheme, { animate = false } = {}) {
  const t = nextTheme === "light" ? "light" : "dark";
  if (animate && !prefersReducedMotion()) {
    document.documentElement.classList.add("theme-switching");
    setTimeout(() => document.documentElement.classList.remove("theme-switching"), 200);
  }
  document.documentElement.dataset.theme = t;
  const btn = $("#btn-theme-toggle");
  if (btn) {
    btn.textContent = t === "light" ? "🌙" : "☀️";
    btn.title = t === "light" ? "Mudar para tema Escuro" : "Mudar para tema Claro";
  }
  try { localStorage.setItem("onupilot_theme", t); } catch (_) {}
}
(() => {
  let saved = "dark";
  try { saved = localStorage.getItem("onupilot_theme") || "dark"; } catch (_) {}
  applyTheme(saved);
  $("#btn-theme-toggle")?.addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    applyTheme(cur === "light" ? "dark" : "light", { animate: true });
  });

  // Pointer-tracked border spotlight on .hub-card / .kpi-stat-card (hover + motion safe)
  const canHover = window.matchMedia && window.matchMedia("(hover: hover)").matches;
  if (canHover && !prefersReducedMotion()) {
    let spotRaf = 0;
    let spotCard = null;
    let spotX = 0;
    let spotY = 0;
    document.addEventListener("pointermove", (ev) => {
      const target = ev.target && ev.target.closest ? ev.target.closest(".hub-card, .kpi-stat-card") : null;
      if (!target) return;
      spotCard = target;
      spotX = ev.clientX;
      spotY = ev.clientY;
      if (!spotRaf) {
        spotRaf = requestAnimationFrame(() => {
          spotRaf = 0;
          if (!spotCard) return;
          const rect = spotCard.getBoundingClientRect();
          spotCard.style.setProperty("--card-mx", `${(spotX - rect.left).toFixed(1)}px`);
          spotCard.style.setProperty("--card-my", `${(spotY - rect.top).toFixed(1)}px`);
        });
      }
    }, { passive: true });
  }
})();

document.addEventListener("click", (e) => {
  const helpBtn = e.target.closest && e.target.closest("[data-open-help]");
  if (helpBtn && window.COP_TUTORIAL) {
    window.COP_TUTORIAL.openHelpDrawer(helpBtn.dataset.openHelp || tab, getTutorialCtx());
  }
});

// Fallback seguro de avatar sem inline onerror (compatível com CSP estrita)
document.addEventListener("error", (e) => {
  const el = e.target;
  if (el && el.tagName === "IMG" && el.dataset && el.dataset.initials) {
    const d = document.createElement("div");
    d.className = el.dataset.fallbackCls || "avatar";
    d.textContent = el.dataset.initials;
    el.replaceWith(d);
  }
}, true);

const TIPOS = {
  instalacao: "Instalação",
  troca_equipamento: "Troca de Equipamento",
  mudanca_endereco: "Mudança de Endereço",
};
const TIPO_UI = {
  instalacao: { ico: "⚡", lbl: "Instalação", cls: "tipo-instalacao" },
  troca_equipamento: { ico: "🔧", lbl: "Troca de Equipamento", cls: "tipo-troca" },
  mudanca_endereco: { ico: "🚚", lbl: "Mudança de Endereço", cls: "tipo-mudanca" },
};
let recentDiagnosticos = [];
let recentPropostasKB = [];
let pendentesById = {};
let historicoById = {};

function tipoBadgeHtml(s) {
  const plano = s.resolucao?.plano || {};
  const ex = s.extras || {};
  const info = TIPO_UI[s.tipo] || { ico: "📡", lbl: TIPOS[s.tipo] || s.tipo || "Serviço", cls: "tipo-instalacao" };
  const mantemContrato = Boolean(
    plano.mantem_mesmo_contrato || s.tipo === "troca_equipamento" || s.tipo === "mudanca_endereco"
  );
  const ctoAlterada = Boolean(
    plano.cto_alterada || ex.id_caixa_operador || ex.cto_operador || ex.porta_operador
  );
  return `
    <span class="st tipo-badge ${info.cls}">${info.ico} ${esc(info.lbl)}</span>
    ${mantemContrato ? `<span class="st badge-mesmo-ctr" title="Mantém o mesmo contrato existente do cliente">📄 Mesmo Contrato</span>` : ""}
    ${ctoAlterada ? `<span class="st badge-cto-alt" title="Caixa de Atendimento (CTO) ou Porta alterada/definida">📍 CTO/Porta alterada</span>` : ""}
  `;
}

function fmtDiffVal(v) {
  if (v === null || v === undefined || v === "") return "";
  if (typeof v === "string") {
    const t = v.trim();
    if ((t.startsWith("{") && t.endsWith("}")) || (t.startsWith("[") && t.endsWith("]"))) {
      try {
        v = JSON.parse(t);
      } catch (_) {
        return t;
      }
    } else {
      return t;
    }
  }
  if (typeof v === "object") {
    const entries = Object.entries(v).filter(([, val]) => val !== null && val !== undefined && val !== "");
    if (!entries.length) return "";
    return entries.map(([k, val]) => `${k}: ${typeof val === "object" ? JSON.stringify(val) : val}`).join(" · ");
  }
  return String(v);
}

function fmtAntesDepois(antesRaw, depoisRaw) {
  const a = fmtDiffVal(antesRaw);
  const d = fmtDiffVal(depoisRaw);
  if (!a && !d) return "";
  return `<div class="passo-diff"><span class="diff-antes">${esc(a || "—")}</span> <span class="diff-arrow">→</span> <span class="diff-depois">${esc(d || "—")}</span></div>`;
}

function semaforoBadgeHtml(s) {
  const r = s.resolucao;
  if (!r) return `<span class="st PENDENTE">⏳ Consultando IXC…</span>`;
  const classif = r.plano?.classificacao || s.classificacao || (r.nivel === "pronto" ? "AUTOMATICO_COM_CONFIRMACAO" : "REQUER_ESCOLHA");
  if (classif === "AUTOMATICO_COM_CONFIRMACAO" || (!r.plano?.classificacao && r.nivel === "pronto")) {
    return `<span class="st sem-auto">✔ AUTOMÁTICO (IPoE)</span>`;
  }
  if (classif === "MANUAL") {
    return `<span class="st sem-manual">✋ MANUAL (PPPoE / Operador)</span>`;
  }
  if (classif === "BLOQUEADO") {
    return `<span class="st sem-bloqueado">⛔ BLOQUEADO</span>`;
  }
  return `<span class="st sem-escolha">⚠ REQUER ESCOLHA</span>`;
}

function colaManualHtml(s) {
  const plano = s.resolucao?.plano || {};
  const classif = plano.classificacao || s.classificacao;
  if (classif !== "MANUAL" && !plano.cola_manual) return "";
  const cm = plano.cola_manual || {};
  const ex = s.extras || {};
  const coords = cm.coordenadas || ((cm.latitude || cm.longitude)
    ? `${cm.latitude || ""}, ${cm.longitude || ""}`.replace(/^,\s*|,\s*$/g, "")
    : ((ex.latitude || ex.longitude) ? `${ex.latitude || ""}, ${ex.longitude || ""}`.replace(/^,\s*|,\s*$/g, "") : "—"));

  const campos = [
    ["Login formatado", cm.login_formatado || cm.login_sugerido || cm.login || "—"],
    ["VLAN Uplink", cm.vlan_uplink || cm.vlan || "—"],
    ["Perfil", cm.perfil || cm.id_perfil || "—"],
    ["CTO", cm.cto || s.cto || "—"],
    ["Porta", cm.porta || s.porta || "—"],
    ["MAC/Serial", cm.mac_serial || cm.mac || s.mac4 || "—"],
    ["Coordenadas", coords || "—"],
  ];
  if (cm.autenticacao) campos.unshift(["Autenticação", cm.autenticacao]);
  if (cm.contrato) campos.unshift(["Contrato", cm.contrato]);

  const itemsHtml = campos.map(([rotulo, valor]) => {
    const valStr = String(valor ?? "—");
    const copiavel = valStr && valStr !== "—";
    return `
      <div class="cola-item">
        <div class="lbl">${esc(rotulo)}</div>
        <div class="cola-val-row">
          <span class="val">${esc(valStr)}</span>
          ${copiavel ? `<button type="button" class="btn-mini neutral btn-copy" data-copy="${esc(valStr)}">📋 Copiar</button>` : ""}
        </div>
      </div>`;
  }).join("");

  const authModo = ex.autenticacao_operador || cm.autenticacao || plano.autenticacao || s.resolucao?.autenticacao || "PPPoE";
  return `
    <div class="cola-manual-box">
      <div class="cola-manual-header">
        <strong>📋 Cola Rápida — Processo Manual (${esc(authModo)})</strong>
        <span class="cola-sub">${classif === "MANUAL"
          ? "Nenhuma gravação automática será enviada ao IXC (PPPOE-ASSISTIDO). Copie os dados abaixo e conclua manualmente."
          : `Dados de referência (${esc(authModo)}) para conferência ou preenchimento manual no IXC.`}</span>
      </div>
      <div class="cola-grid">${itemsHtml}</div>
      <div class="cola-actions">
        <button type="button" class="act ok" data-a="manual" data-id="${s.id}">✔ Marcar como concluído manualmente</button>
      </div>
    </div>`;
}

const STATUS_PASSO_UI = {
  CONCLUIDO:    { ico: "✅", lbl: "Concluído" },
  JA_APLICADA:  { ico: "✅", lbl: "Já aplicado" },
  EM_EXECUCAO:  { ico: "⏳", lbl: "Executando…" },
  PROCESSANDO:  { ico: "⏳", lbl: "Executando…" },
  FALHOU:       { ico: "❌", lbl: "Falhou" },
  BLOQUEADO:    { ico: "⛔", lbl: "Bloqueado" },
  MANUAL:       { ico: "✋", lbl: "Manual" },
  PENDENTE:     { ico: "⬜", lbl: "Aguardando" },
};

function classificarSinalRx(rxRaw, nivelRaw) {
  const nivel = String(nivelRaw || "").trim();
  const nLow = nivel.toLowerCase();
  if (nLow.includes("crit") || nLow.includes("ruim") || nLow.includes("baixo") || nLow.includes("sem sinal")) {
    return { cls: "bad", lbl: nivel || "Crítico" };
  }
  if (nLow.includes("alert") || nLow.includes("aten")) {
    return { cls: "warn", lbl: nivel || "Atenção" };
  }
  if (nLow.includes("reg") || nLow.includes("adeq") || nLow.includes("norm") || nLow.includes("bom") || nLow.includes("otim") || nLow.includes("ótim")) {
    return { cls: "ok", lbl: nivel || "Bom" };
  }
  const num = parseFloat(String(rxRaw ?? "").replace(",", "."));
  if (!Number.isNaN(num)) {
    if (num >= -23 && num <= -10) return { cls: "ok", lbl: "Bom" };
    if ((num < -23 && num >= -27) || num > -10) return { cls: "warn", lbl: "Atenção" };
    return { cls: "bad", lbl: "Crítico" };
  }
  return { cls: "info", lbl: nivel || "Sem leitura" };
}

function resolverCaixaPortaAtual(s) {
  const r = s?.resolucao || {};
  const plano = r.plano || {};
  const cm = plano.cola_manual || {};
  const ctx = r.contexto_plano || {};
  const ex = s?.extras || {};
  const idCaixa = String(
    ex.id_caixa_operador || plano.id_caixa_ftth || cm.id_caixa_ftth || ctx.cto?.id || ""
  ).trim();
  const ctoDesc = String(
    ex.cto_operador || plano.cto_descricao || cm.cto || ctx.cto?.descricao || ctx.cto?.nome || s?.cto || ""
  ).trim();
  const porta = String(
    ex.porta_operador || plano.porta || cm.porta || ctx.porta_operador || s?.porta || ""
  ).trim();
  return { idCaixa, ctoDesc, porta };
}

function extrairDiagnostico(s, diagOverride = null) {
  if (diagOverride && typeof diagOverride === "object") return diagOverride;
  if (s?.resolucao?.diagnostico && typeof s.resolucao.diagnostico === "object") {
    return s.resolucao.diagnostico;
  }
  const passos = s?.resolucao?.plano?.passos || s?.passos || [];
  const pPot = passos.find((p) => p.codigo === "VALIDAR_POTENCIA");
  if (!pPot) return null;
  let dep = pPot.depois;
  if ((!dep || typeof dep !== "object") && typeof pPot.depois_json === "string" && pPot.depois_json.trim().startsWith("{")) {
    try { dep = JSON.parse(pPot.depois_json); } catch (_) { dep = null; }
  }
  if (!dep || (!dep.sinal_rx && !dep.ip && !dep.run_state)) return null;
  const ver = dep.ip_bloqueio ? "ATENCAO" : "OK";
  const cp = resolverCaixaPortaAtual(s);
  return {
    veredito: ver,
    titulo_veredito: dep.ip_bloqueio ? "ONT online com IP de bloqueio/aviso" : "ONT online e validada",
    sinal_rx: dep.sinal_rx || "",
    sinal_tx: dep.sinal_tx || "",
    tx_olt: dep.tx_olt || "",
    nivel_sinal: dep.nivel_sinal || "",
    run_state: dep.run_state || "",
    onu_id: dep.onu_id || "",
    fsp: dep.fsp || "",
    distancia_m: dep.distancia_m || "",
    mac_router: dep.mac_router || "",
    ip_recebido: dep.ip || "",
    ip: dep.ip || "",
    ip_bloqueio: Boolean(dep.ip_bloqueio),
    online: dep.online || "",
    contrato_id: s?.resolucao?.plano?.id_contrato_selecionado || s?.resolucao?.plano?.cola_manual?.contrato || "",
    contrato_status: "",
    cto_label: cp.ctoDesc,
    id_caixa_ftth: cp.idCaixa,
    porta: cp.porta,
    tipo_servico: s?.tipo || "",
    tipo_servico_rotulo: TIPOS[s?.tipo] || s?.tipo || "",
    itens_checagem_final: [],
    texto_copiar_tecnico: "",
  };
}

function montarTextoResumoDiag(s, diag, veredito, rxQual) {
  if (diag.texto_copiar_tecnico && String(diag.texto_copiar_tecnico).trim()) {
    return String(diag.texto_copiar_tecnico).trim();
  }
  const serv = diag.tipo_servico_rotulo || TIPOS[diag.tipo_servico || s?.tipo] || "Provisionamento";
  const cliente = s?.nome_cliente || diag.cliente || "Cliente";
  const cto = diag.cto_label || diag.id_caixa_ftth || s?.cto || "—";
  const porta = diag.porta || s?.porta || "—";
  const ipVal = diag.ip_recebido || diag.ip || (String(diag.online || "").toUpperCase() === "S" ? "Online" : "—");
  const txVal = diag.tx_olt || diag.sinal_tx || "";
  const verTxt = veredito === "OK"
    ? "APROVADO — ONT ONLINE"
    : (veredito === "ATENCAO" ? "ONLINE COM ATENÇÃO" : "REQUER VERIFICAÇÃO");
  const linhas = [
    `DIAGNÓSTICO FINAL — ${serv} (${verTxt})`,
    `Solicitação: #${s?.id || diag.solicitacao_id || "—"} | Cliente: ${cliente}`,
    `Contrato: ${diag.contrato_id ? `#${diag.contrato_id}` : "—"}${diag.contrato_status ? ` (${diag.contrato_status})` : ""}`,
    `CTO / Porta: ${cto} / Porta ${porta}`,
    `OLT: ${diag.run_state || "—"}${diag.onu_id ? ` (ONT #${diag.onu_id})` : ""}${diag.fsp ? ` · ${diag.fsp}` : ""}${diag.distancia_m ? ` · ${diag.distancia_m}m` : ""}`,
    `Sinal: RX ${diag.sinal_rx ? `${diag.sinal_rx} dBm (${rxQual.lbl})` : "—"}${txVal ? ` · TX ${txVal} dBm` : ""}`,
    `IP Recebido: ${ipVal}${diag.ip_bloqueio ? " [ALERTA: IP DE BLOQUEIO/AVISO]" : ""}`,
  ];
  if (diag.mac_router) linhas.push(`MAC Roteador: ${diag.mac_router}`);
  if (diag.titulo_veredito) linhas.push(`Resumo: ${diag.titulo_veredito}`);
  return linhas.join("\n");
}

function diagnosticoFinalHtml(s, diagOverride = null, opts = {}) {
  const diag = extrairDiagnostico(s, diagOverride);
  if (!diag) return "";

  const rawVer = String(diag.veredito || "").toUpperCase();
  const veredito = ["OK", "ATENCAO", "ERRO"].includes(rawVer)
    ? rawVer
    : (diag.erro ? "ERRO" : (diag.ip_bloqueio ? "ATENCAO" : "OK"));

  const verBadgeTxt = veredito === "OK"
    ? "✅ APROVADO — ONT ONLINE"
    : (veredito === "ATENCAO" ? "⚠️ ONLINE COM ATENÇÃO" : "❌ REQUER VERIFICAÇÃO");

  const rxQual = classificarSinalRx(diag.sinal_rx, diag.nivel_sinal);
  const txVal = diag.tx_olt || diag.sinal_tx || "";
  const ipVal = diag.ip_recebido || diag.ip || "";
  const ipOnline = String(diag.online || "").toUpperCase() === "S";
  const ipDisplay = ipVal || (ipOnline ? "Online (sem IP informado)" : "Aguardando IP");
  const cpDiag = resolverCaixaPortaAtual(s);
  const ctoDisplay = diag.cto_label || (diag.id_caixa_ftth ? `Caixa #${diag.id_caixa_ftth}` : (cpDiag.ctoDesc || "—"));
  const portaDisplay = diag.porta || cpDiag.porta || "—";
  const contratoId = diag.contrato_id || s?.resolucao?.plano?.id_contrato_selecionado || s?.resolucao?.plano?.cola_manual?.contrato || "";
  const tipoServ = diag.tipo_servico || s?.tipo || "";
  const tipoRotulo = diag.tipo_servico_rotulo || TIPOS[tipoServ] || tipoServ || "Serviço";

  const oltSubParts = [];
  if (diag.onu_id) oltSubParts.push(`ONT #${diag.onu_id}`);
  if (diag.fsp) oltSubParts.push(`FSP ${diag.fsp}`);
  if (diag.distancia_m) oltSubParts.push(`${diag.distancia_m}m`);
  const runLow = String(diag.run_state || "").toLowerCase();
  const oltKpiCls = runLow.includes("online") || runLow === "up"
    ? "kpi-ok"
    : (runLow.includes("off") || runLow.includes("down") || runLow.includes("los") ? "kpi-bad" : "");
  const rxKpiCls = rxQual.cls === "ok" ? "kpi-ok" : (rxQual.cls === "warn" ? "kpi-warn" : (rxQual.cls === "bad" ? "kpi-bad" : ""));
  const ipKpiCls = diag.ip_bloqueio ? "kpi-warn" : (ipVal ? "kpi-ok" : "");

  // Monta checklist pós-autorização garantindo lembretes essenciais (Comodato + OS-NAO-FECHA)
  let itensFinal = Array.isArray(diag.itens_checagem_final) ? diag.itens_checagem_final.slice() : [];
  if (!itensFinal.length) {
    if (tipoServ === "troca_equipamento" || tipoServ === "mudanca_endereco") {
      itensFinal.push({
        label: "Confirmar movimentação de Comodato (equipamento antigo/novo no contrato)",
        status: "atencao",
        detalhe: "Verifique a aba Comodato no IXC para evitar divergência de estoque.",
      });
    }
    if (diag.ip_bloqueio) {
      itensFinal.push({
        label: "Cliente recebeu IP de bloqueio/aviso — conferir status financeiro do contrato",
        status: "atencao",
        detalhe: `IP atribuído (${ipVal}) corresponde ao pool de bloqueio/aviso.`,
      });
    }
    itensFinal.push({
      label: "Confirmar que a O.S. permanece aberta para o técnico realizar a baixa em campo (OS-NAO-FECHA)",
      status: "ok",
      detalhe: "A ferramenta nunca fecha a O.S. automaticamente.",
    });
  }

  const checksHtml = itensFinal.map((it) => {
    const obj = typeof it === "string" ? { label: it } : (it || {});
    const lbl = obj.label || obj.texto || obj.titulo || "";
    const det = obj.detalhe || obj.descricao || "";
    const st = String(obj.status || "").toLowerCase();
    const checked = st === "ok" || obj.ok === true;
    return `
      <label class="diag-check-item">
        <input type="checkbox" class="diag-final-chk" ${checked ? "checked" : ""}>
        <span><b>${esc(lbl)}</b>${det ? `<span class="diag-check-det">${esc(det)}</span>` : ""}</span>
      </label>`;
  }).join("");

  const textoResumo = montarTextoResumoDiag(s, diag, veredito, rxQual);
  const dismissHtml = opts.dismissSid
    ? `<button type="button" class="btn-mini neutral" data-dismiss-diag="${esc(opts.dismissSid)}" title="Fechar diagnóstico">✕ Fechar</button>`
    : "";
  const headerExtra = opts.tituloPrefixo ? `${opts.tituloPrefixo} · ` : "";

  return `
    <div class="diag-final-box diag-veredito-${esc(veredito)}">
      <div class="diag-hero">
        <div class="diag-hero-left">
          <div class="diag-eyebrow">🩺 ${esc(headerExtra)}Diagnóstico Final &amp; Checagem Pós-Execução</div>
          <div class="diag-veredito-badge ${esc(veredito)}">${verBadgeTxt}</div>
          ${diag.titulo_veredito ? `<div class="diag-veredito-sub">${esc(diag.titulo_veredito)}</div>` : ""}
          ${diag.erro ? `<div class="passo-erro-msg">✖ ${esc(diag.erro)}</div>` : ""}
        </div>
        <div class="diag-hero-right">
          <button type="button" class="btn-mini pri btn-copy" data-copy="${esc(textoResumo)}">📋 Copiar resumo final</button>
          ${dismissHtml}
        </div>
      </div>

      <div class="diag-kpi-grid">
        <div class="diag-kpi ${oltKpiCls}">
          <div class="diag-kpi-lbl">Status OLT (Run State)</div>
          <div class="diag-kpi-val">${esc(diag.run_state || "—")}</div>
          <div class="diag-kpi-sub">${esc(oltSubParts.join(" · ") || "Sem telemetria adicional da OLT")}</div>
        </div>

        <div class="diag-kpi ${rxKpiCls}">
          <div class="diag-kpi-lbl">Sinal Óptico RX / TX</div>
          <div class="diag-kpi-val">
            <span>${diag.sinal_rx ? `${esc(diag.sinal_rx)} dBm` : "—"}</span>
            <span class="sig-pill ${esc(rxQual.cls)}">${esc(rxQual.lbl)}</span>
          </div>
          <div class="diag-kpi-sub">${txVal ? `TX OLT: ${esc(txVal)} dBm` : "TX não retornado"}${diag.rx_olt ? ` · RX OLT: ${esc(diag.rx_olt)} dBm` : ""}</div>
        </div>

        <div class="diag-kpi ${ipKpiCls}">
          <div class="diag-kpi-lbl">IP Recebido / Login</div>
          <div class="diag-kpi-val">
            <span>${esc(ipDisplay)}</span>
            ${diag.ip_bloqueio ? `<span class="sig-pill warn">⚠ IP BLOQUEIO/AVISO</span>` : (ipVal ? `<span class="sig-pill ok">✔ IP OK</span>` : "")}
          </div>
          <div class="diag-kpi-sub">${diag.mac_router ? `MAC Roteador: ${esc(diag.mac_router)}` : (ipOnline ? "Login autenticado no concentrador" : "Verifique autenticação se necessário")}</div>
        </div>

        <div class="diag-kpi">
          <div class="diag-kpi-lbl">CTO / Porta &amp; Contrato</div>
          <div class="diag-kpi-val">${esc(ctoDisplay)} · P${esc(portaDisplay)}</div>
          <div class="diag-kpi-sub">Contrato ${contratoId ? `#${esc(contratoId)}` : "—"}${diag.contrato_status ? ` (${esc(diag.contrato_status)})` : ""} · ${esc(tipoRotulo)}</div>
        </div>
      </div>

      <div class="diag-checks-wrap">
        <div class="diag-checks-title">👁️ Checagens Finais Pós-Autorização (Operador)</div>
        <div class="diag-checks-list">${checksHtml}</div>
      </div>

      <div class="diag-footer">
        <span class="meta">A ferramenta concluiu a etapa técnica; confirme apenas os itens finais acima.</span>
        <button type="button" class="btn-mini pri btn-copy" data-copy="${esc(textoResumo)}">📋 Copiar resumo final</button>
      </div>
    </div>`;
}

function validacaoFinalHtml(s) {
  const r = s.resolucao;
  if (!r) return "";
  const plano = r.plano || {};
  const ex = s.extras || {};
  let itens = Array.isArray(plano.checagens_finais) && plano.checagens_finais.length
    ? plano.checagens_finais
    : null;

  if (!itens) {
    // Fallback para solicitações antigas sem checagens_finais persistidas
    const vOs = r.validacao_os;
    const osOk = vOs ? Boolean(vOs.aprovada) : true;
    const ctrId = plano.id_contrato_selecionado || plano.cola_manual?.contrato || "";
    const cp = resolverCaixaPortaAtual(s);
    const ctoId = cp.idCaixa;
    const ctoDesc = cp.ctoDesc;
    const porta = cp.porta;
    const auth = ex.autenticacao_operador || plano.autenticacao || r.autenticacao || "—";
    itens = [
      {
        codigo: "OS_AGENDA",
        label: "O.S. / Agenda",
        status: vOs ? (osOk ? "ok" : "erro") : "pendente",
        valor: vOs?.os_encontrada ? `O.S. #${vOs.os_encontrada.id}` : (osOk ? "Validada" : "Pendente"),
        automatico: true,
        detalhe: vOs?.aprovada ? "O.S. aberta e técnico conferido." : (vOs?.motivos?.[0] || "Verificar O.S. no IXC."),
      },
      {
        codigo: "CONTRATO",
        label: (s.tipo === "troca_equipamento" || s.tipo === "mudanca_endereco") ? "Mesmo Contrato" : "Contrato",
        status: plano.contrato_validado === false ? "pendente" : (ctrId ? "ok" : "atencao"),
        valor: ctrId ? `#${ctrId}` : "Não definido",
        automatico: Boolean(plano.contrato_validado !== false && ctrId),
        detalhe: (s.tipo === "troca_equipamento" || s.tipo === "mudanca_endereco") ? "Preserva o contrato existente." : "Contrato vinculado ao cliente.",
      },
      {
        codigo: "ONU_OLT",
        label: "ONU / OLT",
        status: (r.onus_final?.length || r.contexto_plano?.onu) ? "ok" : "atencao",
        valor: s.mac4 ? `GPON ${s.mac4}` : "—",
        automatico: Boolean(r.onus_final?.length || r.contexto_plano?.onu),
        detalhe: (r.pop || plano.pop) ? `${r.pop || plano.pop} / ${r.olt || plano.olt || "—"}` : "Conferir ONU na OLT.",
      },
      {
        codigo: "CAIXA_PORTA",
        label: "Caixa / Porta",
        status: (ctoId && porta) ? "ok" : "pendente",
        valor: `${ctoDesc || "—"} / P${porta || "—"}`,
        automatico: Boolean(ctoId && porta && !ex.id_caixa_operador),
        detalhe: ctoId ? `Caixa IXC #${ctoId}` : "Informe ou selecione a Caixa (CTO) e Porta.",
      },
      {
        codigo: "AUTH_VLAN_PERFIL",
        label: "Auth / VLAN",
        status: (plano.vlan && plano.perfil) ? "ok" : "atencao",
        valor: `${auth} · VLAN ${plano.vlan || "—"} · Perfil ${plano.perfil || "—"}`,
        automatico: Boolean(plano.vlan && plano.perfil),
        detalhe: String(auth).toUpperCase() === "PPPOE" ? "Fluxo manual (PPPOE-ASSISTIDO)." : "Regra POP/OLT aplicada.",
      },
    ];
    if (s.tipo === "troca_equipamento") {
      itens.push({
        codigo: "COMODATO",
        label: "Comodato",
        status: "atencao",
        valor: "Conferência final",
        automatico: false,
        detalhe: "Conferir devolução/vínculo de comodato após troca.",
      });
    }
  }

  const autoOk = itens.filter((i) => i.automatico && i.status === "ok").length;
  const totalErros = itens.filter((i) => i.status === "erro").length;
  const totalPend = itens.filter((i) => i.status === "pendente" || i.status === "atencao").length;
  const isBloq = plano.classificacao === "BLOQUEADO";
  const prontoFinal = typeof plano.pronto_aprovacao_final === "boolean"
    ? (plano.pronto_aprovacao_final && totalErros === 0 && !isBloq)
    : (totalErros === 0 && totalPend === 0 && !isBloq);

  const boxCls = totalErros > 0 || isBloq
    ? "val-final-err"
    : (prontoFinal ? "val-final-ready" : "val-final-warn");
  const pillHtml = totalErros > 0 || isBloq
    ? `<span class="val-ready-pill err">⛔ Pendência crítica bloqueando</span>`
    : (prontoFinal
      ? `<span class="val-ready-pill ok">✅ Pronto para aprovação final</span>`
      : `<span class="val-ready-pill warn">👁️ ${totalPend} ponto(s) p/ conferência final</span>`);

  const gridHtml = itens.map((it) => {
    const st = String(it.status || "pendente").toLowerCase();
    const isInfoOnly = (it.codigo === "COMODATO" || it.codigo === "RN_A13_OS_ABERTA") && st !== "erro";
    const ico = st === "erro"
      ? "✖"
      : (isInfoOnly && st !== "ok" ? "ℹ️" : (st === "ok" ? "✔" : (st === "atencao" ? "⚠️" : "⏳")));
    const stCls = isInfoOnly && st !== "ok" ? "info" : st;
    const srcBadge = it.automatico
      ? `<span class="val-item-src auto" title="Validado automaticamente pela ferramenta">🤖 Auto</span>`
      : `<span class="val-item-src humano" title="Requer validação final do operador">👁️ Final</span>`;
    return `
      <div class="val-item val-st-${esc(stCls)}">
        <div class="val-item-top">
          <span class="val-item-lbl"><span>${ico}</span>${esc(it.label || it.codigo)}</span>
          ${srcBadge}
        </div>
        <div class="val-item-val">${esc(it.valor || "—")}</div>
        ${it.detalhe ? `<div class="val-item-det">${esc(it.detalhe)}</div>` : ""}
      </div>`;
  }).join("");

  return `
    <div class="val-final-box ${boxCls}">
      <div class="val-final-head">
        <div class="val-final-head-left">
          <strong>🛡️ Validação Final do Operador</strong>
          <span class="val-final-sub">A ferramenta validou ${autoOk}/${itens.length} itens automaticamente · foco apenas nas checagens finais.</span>
        </div>
        ${pillHtml}
      </div>
      <div class="val-final-grid">${gridHtml}</div>
    </div>`;
}

function caixaPortaBoxHtml(s) {
  const r = s.resolucao || {};
  const plano = r.plano || {};
  const ex = s.extras || {};
  const isExecutando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO";
  const isTroca = s.tipo === "troca_equipamento";
  const isMudanca = s.tipo === "mudanca_endereco";

  const chkCto = (plano.checagens_finais || []).find((c) => c.codigo === "CAIXA_PORTA");
  const cp = resolverCaixaPortaAtual(s);
  const ctoId = cp.idCaixa;
  const ctoDesc = cp.ctoDesc;
  const porta = cp.porta;
  const ctoPendente = !ctoId || !porta || (chkCto && chkCto.status !== "ok");
  const destacar = isMudanca || isTroca || ctoPendente;

  const ocupante = plano.ocupante || r.contexto_plano?.ocupante || null;
  let ocupBadge = "";
  if (ocupante && ocupante.ocupada) {
    ocupBadge = ocupante.contrato_ativo
      ? `<span class="st ERRO">⛔ Porta ocupada (contrato ativo #${esc(ocupante.id_contrato || "?")})</span>`
      : `<span class="st PENDENTE">⚠️ Porta ocupada (${esc(ocupante.status_contrato || "inativo/pré-contrato")})</span>`;
  } else if (ctoId && porta) {
    ocupBadge = `<span class="st SUCESSO">✔ Porta livre</span>`;
  } else {
    ocupBadge = `<span class="st PENDENTE">⚠ Caixa/Porta pendente</span>`;
  }

  const dica = isMudanca
    ? "Mudança de endereço mantém o mesmo contrato — selecione ou busque no IXC a nova Caixa de Atendimento (CTO) e Porta."
    : (isTroca
      ? "Troca de equipamento mantém o mesmo contrato — ajuste Caixa/Porta se houve remanejamento ou se a CTO estiver pendente."
      : "Busque a Caixa de Atendimento (CTO) no IXC ou informe ID/descrição e Porta para recalcular o plano e verificar ocupação.");

  const formInner = `
    <div class="cto-box-sub">${esc(dica)}</div>
    <div class="cto-search-row">
      <input type="text" class="f-cto-busca" data-sid="${s.id}" placeholder="Buscar Caixa (CTO) no IXC por nº, descrição ou ID..." value="${esc(ctoDesc || s.cto || "")}" ${isExecutando ? "disabled" : ""}>
      <button type="button" class="btn-mini pri" data-a="buscar-cto" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>🔍 Buscar CTO no IXC</button>
    </div>
    <div class="cto-results-wrap" data-cto-results="${s.id}" hidden>
      <select class="f-cto-select" data-sid="${s.id}" ${isExecutando ? "disabled" : ""}>
        <option value="">— Selecione uma Caixa de Atendimento encontrada —</option>
      </select>
      <div class="cto-search-status"></div>
    </div>
    <div class="cto-fields-row">
      <label>ID Caixa (IXC)
        <input type="text" class="f-cto-id" inputmode="numeric" placeholder="ex.: 118" value="${esc(ctoId)}" ${isExecutando ? "disabled" : ""}>
      </label>
      <label>Descrição / CTO
        <input type="text" class="f-cto-desc" placeholder="ex.: CTO-01-2/13-54 ou 54" value="${esc(ctoDesc)}" ${isExecutando ? "disabled" : ""}>
      </label>
      <label>Porta FTTH
        <input type="text" class="f-cto-porta" inputmode="numeric" placeholder="ex.: 14" value="${esc(porta)}" ${isExecutando ? "disabled" : ""}>
      </label>
      <button type="button" class="act ok cto-apply-btn" data-a="aplicar-caixa-porta" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>💾 Aplicar Caixa/Porta</button>
    </div>`;

  if (!destacar) {
    return `
      <details class="cto-box cto-box-compact">
        <summary>📍 <b>Caixa de Atendimento (CTO) &amp; Porta:</b> ${esc(ctoDesc || "—")} ${ctoId ? `(#${esc(ctoId)})` : ""} · Porta <b>${esc(porta || "—")}</b> ${ocupBadge} <span class="meta">· clique para alterar</span></summary>
        <div style="margin-top:8px">${formInner}</div>
      </details>`;
  }

  return `
    <div class="cto-box ${ctoPendente || ocupante?.ocupada ? "cto-box-warn" : "cto-box-ok"}">
      <div class="cto-box-head">
        <strong>📍 Caixa de Atendimento (CTO) &amp; Porta</strong>
        <div>${ocupBadge}</div>
      </div>
      ${formInner}
    </div>`;
}

function passosPlanoHtml(s) {
  const plano = s.resolucao?.plano;
  const passos = plano?.passos || s.passos || [];
  if (!passos.length) return "";

  const total = passos.length;
  const concluidos = passos.filter((p) => p.status === "CONCLUIDO" || p.status === "JA_APLICADA").length;
  const falhasList = [];
  const humanosList = [];
  const autoConclList = [];
  const autoPlanList = [];

  passos.forEach((passo, idx) => {
    const status = passo.status || "PENDENTE";
    const jaConcluido = status === "CONCLUIDO" || status === "JA_APLICADA";
    const isFalha = status === "FALHOU" || status === "BLOQUEADO";
    const isManualStep = status === "MANUAL" || passo.modo === "MANUAL";
    const precisaHumano = (passo.destrutivo && !jaConcluido) || isManualStep || passo.codigo === "WORKAROUND_CAIXA_TEMPORARIA";
    const entry = { passo, idx, status, jaConcluido, isManualStep };
    if (isFalha) falhasList.push(entry);
    else if (precisaHumano) humanosList.push(entry);
    else if (jaConcluido) autoConclList.push(entry);
    else autoPlanList.push(entry);
  });

  const falhou = falhasList.length > 0;
  const executando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO" ||
    passos.some((p) => p.status === "EM_EXECUCAO" || p.status === "PROCESSANDO");
  const pct = total ? Math.round((concluidos / total) * 100) : 0;
  const barCls = falhou ? "bar-bad" : (pct === 100 ? "bar-ok" : (executando ? "bar-run" : "bar-pri"));

  const resumoStatus = falhou
    ? `${concluidos}/${total} etapas • Interrompido em falha (${falhasList.length})`
    : (executando
      ? `${concluidos}/${total} etapas • A ferramenta está executando no IXC…`
      : (concluidos > 0
        ? `${concluidos}/${total} etapas • A ferramenta executou automaticamente`
        : `${concluidos}/${total} etapas • Pronto — a ferramenta executará automaticamente`));

  const renderPassoRow = ({ passo, idx, status, jaConcluido, isManualStep }, tipoGrupo) => {
    const ui = STATUS_PASSO_UI[status] || { ico: "⬜", lbl: status };
    const diffHtml = fmtAntesDepois(passo.antes ?? passo.antes_json, passo.depois ?? passo.depois_json);

    const chkHtml = passo.destrutivo ? `
      <label class="chk-destrutivo-lbl">
        <input type="checkbox" class="chk-destrutivo" data-sid="${s.id}" value="${esc(passo.codigo)}" ${jaConcluido ? "checked" : ""}>
        Confirmar ação humana obrigatória: ${esc(passo.titulo || passo.codigo)}
      </label>` : "";

    const workaroundHtml = passo.codigo === "WORKAROUND_CAIXA_TEMPORARIA" ? `
      <div class="workaround-inline">
        <label>Caixa Temporária (ID)
          <input type="text" class="f-caixa-temp" inputmode="numeric" placeholder="ex.: 99" value="${esc(passo.id_caixa_temporaria || "")}">
        </label>
        <label>Porta Temporária
          <input type="text" class="f-porta-temp" inputmode="numeric" placeholder="ex.: 16" value="${esc(passo.porta_temporaria || "")}">
        </label>
      </div>` : "";

    const erroHtml = (status === "FALHOU" || status === "BLOQUEADO") && passo.detalhe
      ? `<div class="passo-erro-msg">✖ ${esc(passo.detalhe)}</div>` : "";

    const failActionsHtml = status === "FALHOU" ? `
      <div class="passo-fail-actions">
        <button type="button" class="btn-mini warn-btn" data-a="retomar" data-id="${s.id}">↻ Retomar deste ponto</button>
        <button type="button" class="btn-mini neutral" data-a="reconsultar" data-id="${s.id}">↻ Reconsultar IXC</button>
      </div>` : "";

    const detExtra = (diffHtml || (passo.detalhe && status !== "FALHOU" && status !== "BLOQUEADO")) ? `
      <details class="passo-more">
        <summary>${diffHtml ? "Ver antes → depois" : "Detalhes"}</summary>
        ${passo.detalhe ? `<div class="passo-detalhe">${esc(passo.detalhe)}</div>` : ""}
        ${diffHtml}
      </details>` : "";

    const lead = isManualStep
      ? `<input type="checkbox" class="chk-manual-step" title="Marcar etapa feita manualmente">`
      : `<span class="passo-ico">${ui.ico}</span>`;

    const extraCls = tipoGrupo === "humano"
      ? "passo-humano"
      : (tipoGrupo === "auto-ok" ? "passo-compact" : "");

    return `
      <div class="passo-row status-${esc(status)} ${extraCls}">
        <div class="passo-head">
          ${lead}
          <span class="passo-titulo">${esc(idx + 1)}. ${esc(passo.titulo || passo.codigo)}</span>
          <span class="st st-passo ${esc(status)}">${esc(ui.lbl)}</span>
        </div>
        ${erroHtml}
        ${failActionsHtml}
        ${chkHtml}
        ${workaroundHtml}
        ${detExtra}
      </div>`;
  };

  const gruposHtml = [];
  if (falhasList.length) {
    gruposHtml.push(`
      <div class="passos-group">
        <div class="passos-group-title grp-bad">❌ Falhas / Bloqueios (${falhasList.length})</div>
        <div class="passos-list">${falhasList.map((e) => renderPassoRow(e, "falha")).join("")}</div>
      </div>`);
  }
  if (humanosList.length) {
    gruposHtml.push(`
      <div class="passos-group">
        <div class="passos-group-title grp-warn">👁️ Exige Confirmação / Ação Humana (${humanosList.length})</div>
        <div class="passos-list">${humanosList.map((e) => renderPassoRow(e, "humano")).join("")}</div>
      </div>`);
  }
  if (autoConclList.length) {
    gruposHtml.push(`
      <div class="passos-group">
        <div class="passos-group-title grp-ok">🤖 Etapas Automáticas Concluídas (${autoConclList.length})</div>
        <div class="passos-list">${autoConclList.map((e) => renderPassoRow(e, "auto-ok")).join("")}</div>
      </div>`);
  }
  if (autoPlanList.length) {
    gruposHtml.push(`
      <div class="passos-group">
        <div class="passos-group-title grp-plan">🤖 Etapas Automáticas ${executando ? "em Execução" : "Prontas p/ Execução"} (${autoPlanList.length})</div>
        <div class="passos-list">${autoPlanList.map((e) => renderPassoRow(e, "auto-plan")).join("")}</div>
      </div>`);
  }

  return `
    <div class="plano-box">
      <div class="plano-head-row">
        <span class="plano-title">📋 Checklist de Execução</span>
        <span class="plano-counter">${esc(resumoStatus)} (${pct}%)</span>
      </div>
      <div class="prog-track"><div class="prog-fill ${barCls}" style="width:${pct}%"></div></div>
      <div class="plano-meta-pills">
        <span class="plano-pill ok">🤖 Automáticas concluídas: ${autoConclList.length}</span>
        ${humanosList.length ? `<span class="plano-pill warn">👁️ Confirmação humana: ${humanosList.length}</span>` : ""}
        ${falhasList.length ? `<span class="plano-pill bad">❌ Falhas: ${falhasList.length}</span>` : ""}
      </div>
      ${gruposHtml.join("")}
    </div>`;
}

function miniDiagnosticoHtml(s) {
  return diagnosticoFinalHtml(s);
}

function seletorContratoHtml(s) {
  const plano = s.resolucao?.plano;
  const contratos = plano?.contratos_disponiveis || (s.resolucao?.candidatos?.[0]?.contratos) || [];
  if (!contratos || contratos.length <= 1) return "";
  const validado = Boolean(plano?.contrato_validado);
  const selId = String(plano?.id_contrato_selecionado || s.extras?.id_contrato_operador || "");
  const isExecutando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO";

  const botoes = contratos.map((c) => {
    const cid = String(c.id || "");
    const ativo = cid === selId && validado;
    const stLbl = c.status_label || c.status || "—";
    const netLbl = c.status_internet ? ` · net: ${c.status_internet}` : "";
    return `<button type="button" class="ctr-opt ${ativo ? "active" : ""}" data-a="set-contrato" data-id="${s.id}" data-contrato="${esc(cid)}" ${isExecutando ? "disabled" : ""}>
      ${ativo ? "✔ " : ""}Contrato #${esc(cid)} <small>(${esc(stLbl)}${esc(netLbl)})</small>
    </button>`;
  }).join("");

  return `
    <div class="ctr-selector-box ${validado ? "ctr-ok" : "ctr-warn"}">
      <div class="ctr-selector-head">
        <strong>${validado ? "✔ Contrato validado" : `⚠️ Cliente possui ${contratos.length} contratos — selecione qual configurar:`}</strong>
      </div>
      <div class="ctr-opts-row">${botoes}</div>
    </div>`;
}

function validacaoOsHtml(s) {
  const v = s.resolucao?.validacao_os;
  if (!v || v.status === "INDISPONIVEL") return "";
  const osInfo = v.os_encontrada;
  if (v.aprovada) {
    const osTag = osInfo ? `O.S. #${osInfo.id} (${osInfo.status_label || osInfo.status})` : "O.S. validada";
    const agTag = v.os_na_agenda_hoje ? "Agenda de hoje" : "O.S. aberta";
    const macTag = v.mac_na_olt ? "MAC na OLT" : "MAC pendente";
    return `<div class="alert info" style="padding:6px 10px;font-size:12px">🛡️ <b>Trava O.S. OK:</b> ${esc(osTag)} · ${esc(agTag)} · Técnico confere · ${esc(macTag)}</div>`;
  }
  const motivos = (v.motivos || []).map((m) => esc(m)).join(" · ");
  return `<div class="alert bad-alert" style="padding:8px 10px;font-size:12px">🛡️ <b>TRAVA DE SEGURANÇA (${esc(v.status)}):</b> ${motivos || "Validação manual obrigatória no dashboard."}</div>`;
}

function candidatosHtml(s) {
  const r = s.resolucao;
  if (!r) return `<div class="alert info">⏳ Consultando o IXC…</div>`;
  const cands = (r.candidatos || []).map((c) => `
    <div class="cand">
      <div><b>${esc(c.razao)}</b> <span class="lbl">cliente #${esc(c.id_cliente)}</span></div>
      <div class="lbl" style="margin-top:4px">Contratos</div>
      ${(c.contratos || []).map((k) => `<span class="st ${k.status === "A" || k.status === "P" ? "SUCESSO" : "ERRO"}">#${esc(k.id)} ${esc(k.status_label)}</span> `).join("") || "—"}
      <div class="lbl" style="margin-top:6px">ONUs do cliente</div>
      ${(c.fibras || []).map((f) => `
        <label class="opt"><input type="radio" name="fibra-${s.id}" value="${esc(f.id)}" ${f.mac_confere ? "checked" : ""}>
          #${esc(f.id)} · MAC <span class="val">${esc(f.mac)}</span> ${f.mac_confere ? '<span class="st SUCESSO">GPON confere</span>' : '<span class="st ERRO">não confere</span>'}
          · caixa ${esc(f.id_caixa_ftth) || "—"} / porta ${esc(f.ftth_porta || f.porta_ftth) || "—"}</label>`).join("") || '<div class="lbl">Nenhuma ONU cadastrada</div>'}
    </div>`).join("");
  const onus = (r.onus_final || []).length ? `<div class="lbl" style="margin-top:6px">ONUs com final do GPON informado</div>` +
    r.onus_final.map((o) => `<div class="val">#${esc(o.id)} ${esc(o.mac)} · cliente #${esc(o.id_cliente)} ${esc(o.razao) || ""}</div>`).join("") : "";
  return cands + onus;
}

function observacaoTecnicoHtml(s) {
  const plano = s.resolucao?.plano || {};
  const ex = s.extras || {};
  const obsTxt = String(ex.observacao || plano.observacao || "").trim();
  const trocaOnt = ex.troca_ont_solicitada === "1" || Boolean(plano.troca_ont_solicitada);
  const motivoTroca = String(ex.motivo_troca_ont || "").trim();
  const alertasParser = Array.isArray(ex.alertas_parser) ? ex.alertas_parser : [];
  const nivelParser = String(ex.nivel_confianca_parser || "");
  if (!obsTxt && !trocaOnt && !alertasParser.length) return "";
  const alertasBlock = alertasParser.length
    ? `<div class="alert ${nivelParser === "incompleto" ? "bad-alert" : "warn"}" style="margin-top:6px">
        <b>${nivelParser === "incompleto" ? "🔴 Inconsistência na leitura:" : "🟡 Pontos de atenção do parser:"}</b>
        <ul style="margin:4px 0 0 18px;padding:0">${alertasParser.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
      </div>`
    : "";
  const obsBlock = (obsTxt || trocaOnt)
    ? `<div class="obs-tecnico-box ${trocaOnt ? "obs-com-troca" : ""}">
        <div class="obs-tecnico-head">
          <strong>📝 Observação do técnico:</strong>
          ${trocaOnt ? `<span class="st badge-troca-obs" title="${esc(motivoTroca ? `Gatilho detectado: ${motivoTroca}` : "Intenção composta detectada na observação")}">🔁 Troca de ONT detectada na observação</span>` : ""}
        </div>
        ${obsTxt ? `<div class="obs-tecnico-txt">${esc(obsTxt)}</div>` : ""}
      </div>`
    : "";
  return `${obsBlock}${alertasBlock}`;
}

function seletorOnuAntigaHtml(s) {
  const r = s.resolucao || {};
  const plano = r.plano || {};
  const ex = s.extras || {};
  const isExecutando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO";
  const troca = s.tipo === "troca_equipamento";
  const mudanca = s.tipo === "mudanca_endereco";
  if (!troca && !mudanca) return "";

  const fibras = plano.fibras_antigas_disponiveis || r.candidatos?.[0]?.fibras || [];
  const origem = String(plano.onu_antiga_origem || "").trim();
  const resumo = plano.onu_antiga_resumo || null;
  const selOp = String(ex.id_fibra_antiga_operador || "").trim();
  const nenhumaOp = ex.nenhuma_onu_antiga_operador === "1" || ex.nenhuma_onu_antiga_operador === true || origem === "nenhuma";

  if (!fibras.length && !origem && !selOp && !nenhumaOp) return "";

  const curVal = nenhumaOp
    ? "__nenhuma__"
    : (selOp || String(resumo?.id || (fibras.length === 1 ? fibras[0]?.id : "") || ""));

  const optsHtml = [
    `<option value="">— Selecione a fibra antiga no cliente —</option>`,
    ...fibras.map((f) => {
      const fid = String(f.id || "");
      const fmac = String(f.mac || "—");
      const cx = f.id_caixa_ftth ? ` · Caixa #${f.id_caixa_ftth}` : "";
      const pt = (f.ftth_porta || f.porta_ftth) ? `/P${f.ftth_porta || f.porta_ftth}` : "";
      return `<option value="${esc(fid)}" ${curVal === fid ? "selected" : ""}>#${esc(fid)} · MAC ${esc(fmac)}${esc(cx)}${esc(pt)}</option>`;
    }),
    `<option value="__nenhuma__" ${curVal === "__nenhuma__" ? "selected" : ""}>Nenhuma / Manter ONU atual (sem desautorizar)</option>`,
  ].join("");

  const controlsHtml = `
    <div class="onu-antiga-controls">
      <select class="f-onu-antiga-sel" data-sid="${s.id}" ${isExecutando ? "disabled" : ""}>${optsHtml}</select>
      <button type="button" class="btn-mini ok" data-a="aplicar-onu-antiga" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>💾 Aplicar ONU Antiga</button>
    </div>`;

  const exigeEscolha = fibras.length > 1 || origem === "multiplas_pendente" || origem === "escolha_obrigatoria";
  if (exigeEscolha && !selOp && !nenhumaOp) {
    return `
      <div class="onu-antiga-box onu-antiga-warn">
        <div class="cto-box-head">
          <strong>⚠️ Selecionar ONU Antiga para Desautorizar (${fibras.length} fibra(s) no cliente)</strong>
          <span class="st PENDENTE">Escolha obrigatória</span>
        </div>
        <div class="cto-box-sub">Confirme qual fibra antiga deve ser desautorizada (ou escolha manter sem desautorizar em mudança sem troca de aparelho).</div>
        ${controlsHtml}
      </div>`;
  }

  if (origem === "inferida_ixc" && !selOp && !nenhumaOp) {
    const infId = resumo?.id || fibras[0]?.id || "?";
    const infMac = resumo?.mac || fibras[0]?.mac || "—";
    return `
      <details class="onu-antiga-box onu-antiga-inferida">
        <summary>
          <span class="onu-antiga-pill">🤖 ONU Antiga inferida do IXC (#${esc(infId)} · ${esc(infMac)})</span>
          <span class="meta">· clique para trocar ou manter sem desautorizar</span>
        </summary>
        ${controlsHtml}
      </details>`;
  }

  const labelAtual = nenhumaOp
    ? "✔ Nenhuma ONU antiga será desautorizada (mantendo equipamento)"
    : `✔ ONU Antiga selecionada: #${esc(selOp || resumo?.id || "?")} ${resumo?.mac ? `· ${esc(resumo.mac)}` : ""}`;

  return `
    <details class="onu-antiga-box">
      <summary>
        <span class="onu-antiga-pill">${labelAtual}</span>
        <span class="meta">· clique para alterar</span>
      </summary>
      ${controlsHtml}
    </details>`;
}

function corrigirDadosBoxHtml(s) {
  const r = s.resolucao || {};
  const plano = r.plano || {};
  const ex = s.extras || {};
  const isExecutando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO";
  const revisaoAssistida = ex.revisao_assistida === "1" || Boolean(plano.revisao_assistida);
  const papelMac = String(plano.papel_mac || r.papel_mac || "");
  const semCliente = !String(s.nome_cliente || "").trim() || Boolean(r.candidatos && r.candidatos.length === 0);
  const deveAbrir = revisaoAssistida || papelMac === "ANTIGA_JA_CADASTRADA" || semCliente;

  const idCliVal = String(ex.id_cliente_msg || plano.id_cliente_msg || "").trim();
  const obsVal = String(ex.observacao || plano.observacao || "").trim();
  const macAntigoVal = String(ex.mac4_antigo || "").trim();
  const ctoVal = String(ex.cto_operador || s.cto || "").trim();
  const portaVal = String(ex.porta_operador || s.porta || "").trim();

  const onusDisp = r.contexto_plano?.onus_nao_aut_disponiveis || [];
  const pillsOlt = (papelMac === "ANTIGA_JA_CADASTRADA" && onusDisp.length) ? `
    <div style="margin-top:8px">
      <div class="lbl">⚡ ONUs novas detectadas na OLT (clique p/ preencher GPON Novo):</div>
      <div class="olt-cand-pills">
        ${onusDisp.slice(0, 8).map((o) => {
          const macRaw = String(o.mac || o.serial || "").replace(/[^0-9A-Fa-f]/g, "").toUpperCase();
          const m4 = macRaw.slice(-4);
          return m4 ? `<button type="button" class="btn-mini pri" data-fill-mac4="${esc(m4)}" title="Serial completo: ${esc(macRaw)}">📡 ${esc(m4)} (${esc(o.ponid || "OLT")})</button>` : "";
        }).join("")}
      </div>
    </div>` : "";

  const statusTag = revisaoAssistida
    ? `<span class="st badge-revisao-assistida">Preencha os campos faltantes</span>`
    : (papelMac === "ANTIGA_JA_CADASTRADA"
      ? `<span class="st ERRO">Corrija o GPON invertido</span>`
      : `<span class="meta">Ajustar serviço, cliente ou GPON diretamente no card</span>`);

  return `
    <details class="corrigir-box ${deveAbrir ? "corrigir-highlight" : ""}" ${deveAbrir ? "open" : ""}>
      <summary>
        <span>✏️ Corrigir / Completar Dados</span>
        ${statusTag}
      </summary>
      ${pillsOlt}
      <div class="corrigir-grid">
        <label>Serviço
          <select class="f-corr-tipo" ${isExecutando ? "disabled" : ""}>
            <option value="instalacao" ${s.tipo === "instalacao" ? "selected" : ""}>Instalação</option>
            <option value="troca_equipamento" ${s.tipo === "troca_equipamento" ? "selected" : ""}>Troca de Equipamento</option>
            <option value="mudanca_endereco" ${s.tipo === "mudanca_endereco" ? "selected" : ""}>Mudança de Endereço</option>
          </select>
        </label>
        <label>ID Cliente (topo)
          <input type="text" class="f-corr-id-cli" inputmode="numeric" placeholder="ex.: 1001" value="${esc(idCliVal)}" ${isExecutando ? "disabled" : ""}>
        </label>
        <label>Nome do Cliente
          <input type="text" class="f-corr-nome" placeholder="Nome / Razão social" value="${esc(s.nome_cliente || "")}" ${isExecutando ? "disabled" : ""}>
        </label>
        <label>GPON Novo (4 hex)
          <input type="text" class="f-corr-mac4 val" maxlength="16" placeholder="ex.: D908" value="${esc(s.mac4 || "")}" ${isExecutando ? "disabled" : ""}>
        </label>
        <label>GPON Antigo (opc.)
          <input type="text" class="f-corr-mac4-antigo val" maxlength="16" placeholder="ex.: 1122" value="${esc(macAntigoVal)}" ${isExecutando ? "disabled" : ""}>
        </label>
        <label>CTO /Porta (opc.)
          <div style="display:flex;gap:5px">
            <input type="text" class="f-corr-cto" placeholder="CTO" value="${esc(ctoVal)}" style="width:55%" ${isExecutando ? "disabled" : ""}>
            <input type="text" class="f-corr-porta" inputmode="numeric" placeholder="Porta" value="${esc(portaVal)}" style="width:45%" ${isExecutando ? "disabled" : ""}>
          </div>
        </label>
        <label class="span-full">Observação
          <input type="text" class="f-corr-obs" placeholder="Observação operacional / intenção de troca…" value="${esc(obsVal)}" ${isExecutando ? "disabled" : ""}>
        </label>
      </div>
      <div class="corrigir-actions">
        <span class="meta">Ao salvar, o sistema recalcula o plano no IXC imediatamente e aprende de forma não-bloqueante.</span>
        <button type="button" class="act pri" data-a="corrigir-dados" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>🔄 Salvar &amp; Reprocessar no IXC</button>
      </div>
    </details>`;
}

function cardHtml(s) {
  const r = s.resolucao;
  const plano = r?.plano || {};
  const classif = plano.classificacao || s.classificacao || (r?.nivel === "pronto" ? "AUTOMATICO_COM_CONFIRMACAO" : (r ? "REQUER_ESCOLHA" : ""));
  const pronto = classif === "AUTOMATICO_COM_CONFIRMACAO" || r?.nivel === "pronto";
  const isManual = classif === "MANUAL";
  const isBloqueado = classif === "BLOQUEADO";
  const isExecutando = s.status === "PROCESSANDO" || s.status === "EM_EXECUCAO";
  const passos = plano.passos || s.passos || [];
  const temFalhaParcial = s.status === "FALHA_PARCIAL" || passos.some((p) => p.status === "FALHOU");
  const temStepWorkaround = passos.some((p) => p.codigo === "WORKAROUND_CAIXA_TEMPORARIA");
  const ex = s.extras || {};
  const troca = s.tipo === "troca_equipamento";
  const revisaoAssistida = ex.revisao_assistida === "1" || Boolean(plano.revisao_assistida);
  const idCliMsg = String(ex.id_cliente_msg || plano.id_cliente_msg || "").trim();
  const camposFalt = String(ex.campos_faltando_msg || "").split(",").map((x) => x.trim()).filter(Boolean);
  const macOpts = r ? (r.onus_final || []).map((o) => `<option value="${esc(o.mac)}">${esc(o.mac)} (cliente #${esc(o.id_cliente)})</option>`).join("") : "";

  const popOlt = (r?.pop || plano?.pop || r?.olt || plano?.olt)
    ? `${r?.pop || plano?.pop || "—"} / ${r?.olt || plano?.olt || "—"}` : "";
  const authInfo = ex.autenticacao_operador || r?.autenticacao || plano?.autenticacao || plano?.cola_manual?.autenticacao || "";
  const authUpper = String(authInfo || "").toUpperCase();
  const isIpoe = authUpper === "IPOE";
  const isPppoe = authUpper === "PPPOE";

  const cpCard = resolverCaixaPortaAtual(s);
  const chips = [
    ["CTO / Porta", `${cpCard.ctoDesc || "—"} / ${cpCard.porta || "—"}`],
    ["GPON", s.mac4 || "—"],
    popOlt ? ["POP / OLT", popOlt] : null,
    (plano.vlan || plano.perfil) ? ["VLAN / Perfil", `${plano.vlan || "—"} · Perfil ${plano.perfil || "—"}`] : null,
    (plano.id_contrato_selecionado || plano.cola_manual?.contrato) ? ["Contrato", `#${plano.id_contrato_selecionado || plano.cola_manual?.contrato}`] : null,
    plano.cola_manual?.login_sugerido ? ["Login", plano.cola_manual.login_sugerido] : null,
    s.taxa ? ["Taxa", s.taxa] : null,
    ex.patrimonio ? ["Patrimônio", ex.patrimonio] : null,
    (ex.latitude && ex.longitude) ? ["Pino GPS", `${ex.latitude}, ${ex.longitude}`] : null,
  ].filter(Boolean);

  const chipsHtml = chips.map(([k, v]) =>
    `<div class="chip"><span class="chip-k">${esc(k)}</span><span class="chip-v val">${esc(v)}</span></div>`
  ).join("");

  // Apenas alertas críticos ficam no topo; avisos detalhados ficam no bloco recolhível
  const alertasCriticos = [];
  if (revisaoAssistida) {
    const txtFalt = camposFalt.length ? `faltando: <b>${esc(camposFalt.join(", "))}</b>` : "dados incompletos na mensagem";
    alertasCriticos.push(
      `<div class="alert warn">🛡️ <b>Revisão Assistida:</b> solicitação encaminhada com ${txtFalt}. Complete abaixo e clique em <b>🔄 Salvar &amp; Reprocessar no IXC</b>.</div>`
    );
  }
  if (isBloqueado && (plano.motivos_bloqueio || []).length) {
    alertasCriticos.push(...plano.motivos_bloqueio.map((m) => `<div class="alert bad-alert">⛔ ${esc(m)}</div>`));
  } else if (!pronto && !isManual && r?.alertas?.length) {
    alertasCriticos.push(...r.alertas.slice(0, 2).map((a) => `<div class="alert warn">⚠ ${esc(a)}</div>`));
  }

  const abrirAvancado = (!pronto && !isManual && !isExecutando && !revisaoAssistida) || (!passos.length && !revisaoAssistida);
  const temPassoDestrutivo = passos.some((p) => p && p.destrutivo && p.status !== "CONCLUIDO" && p.status !== "IGNORADO");
  const podeAprovar = !temPassoDestrutivo || can("fila.destrutivo");
  const podeManual = can("fila.manual");
  const podeRejeitar = can("fila.rejeitar");

  const diagHtml = diagnosticoFinalHtml(s);
  const valFinalHtml = validacaoFinalHtml(s);
  const passosHtml = passosPlanoHtml(s);
  const temColunaDireita = Boolean((diagHtml && diagHtml.trim()) || (valFinalHtml && valFinalHtml.trim()) || (passosHtml && passosHtml.trim()));

  return `
  <div class="card card-rpa classif-${esc(classif || "PENDENTE")} ${isExecutando ? "card-running" : ""}" data-id="${s.id}" data-classif="${esc(classif)}">
    <div class="card-header-clean">
      <div class="card-title-block">
        <div class="card-title-line">
          <span class="card-id">#${s.id}</span>
          <strong class="card-cliente">${esc(s.nome_cliente || "Cliente não identificado")}</strong>
          ${idCliMsg ? `<span class="st badge-id-cadastro" title="${r?.cliente_origem === "id_cadastro_msg" ? "Cliente resolvido diretamente pelo ID do cadastro no IXC" : "ID do cadastro do cliente informado no topo da mensagem"}">🆔 Cadastro #${esc(idCliMsg)}</span>` : ""}
          ${tipoBadgeHtml(s)}
          ${revisaoAssistida ? '<span class="st badge-revisao-assistida">🛡️ REVISÃO ASSISTIDA</span>' : ""}
          ${ex.validacao ? '<span class="st sem-manual">🧪 VALIDAÇÃO</span>' : ""}
          ${isExecutando ? '<span class="st sem-run">⏳ EXECUTANDO</span>' : ""}
          ${temFalhaParcial ? '<span class="st ERRO">⚠ FALHA PARCIAL</span>' : ""}
        </div>
        <div class="card-subline">Técnico: <b>${esc(s.tecnico_nome)}</b> · ${fmt(s.criado_em)}</div>
      </div>
      <div class="card-controls-top">
        <div class="auth-toggle" title="Definir tipo de autenticação">
          <button type="button" class="auth-opt ${isIpoe ? "active-ipoe" : ""}" data-a="set-auth" data-auth="IPoE" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>IPoE</button>
          <button type="button" class="auth-opt ${isPppoe ? "active-pppoe" : ""}" data-a="set-auth" data-auth="PPPoE" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>PPPoE</button>
        </div>
        ${semaforoBadgeHtml(s)}
      </div>
    </div>

    <div class="card-body-2col ${temColunaDireita ? "" : "is-single-col"}">
      <div class="card-col-left">
        <div class="chips-bar">${chipsHtml}${(ex.latitude && ex.longitude) ? `<button type="button" class="btn-mini pri" data-ver-mapa-sol="${s.id}" title="Visualizar mapa de CTOs ao redor do pino GPS enviado">🗺️ Ver Mapa CTOs</button>` : ""}</div>
        ${observacaoTecnicoHtml(s)}
        ${validacaoOsHtml(s)}
        ${seletorContratoHtml(s)}
        ${seletorOnuAntigaHtml(s)}
        ${caixaPortaBoxHtml(s)}
        ${alertasCriticos.join("")}
        ${corrigirDadosBoxHtml(s)}
        ${colaManualHtml(s)}
      </div>
      ${temColunaDireita ? `
      <div class="card-col-right">
        ${diagHtml}
        ${valFinalHtml}
        ${passosHtml}
      </div>` : ""}
    </div>

    <details class="adv-details" ${abrirAvancado ? "open" : ""}>
      <summary>⚙ Detalhes do IXC e opções manuais ${(r?.alertas?.length && (pronto || isManual)) ? `(${r.alertas.length} ${r.alertas.length === 1 ? "aviso" : "avisos"})` : ""}</summary>
      <div class="adv-body">
        ${(r?.alertas || []).map((a) => `<div class="alert warn">⚠ ${esc(a)}</div>`).join("")}
        ${candidatosHtml(s)}
        <div class="form">
          <label>ID da caixa FTTH no IXC (opcional)
            <input type="text" class="f-caixa" inputmode="numeric" placeholder="ex.: 123" value="${esc(cpCard.idCaixa)}"></label>
          ${!temStepWorkaround && troca ? `
          <label>Caixa Temporária (ID) (opcional)
            <input type="text" class="f-caixa-temp" inputmode="numeric" placeholder="ex.: 99"></label>` : ""}
          ${troca ? `<label>Novo MAC da ONU (opcional)<select class="f-mac"><option value="">— não alterar —</option>${macOpts}</select></label>` : ""}
          <label>${pronto || isManual ? "Observação (opcional)" : "Justificativa"}
            <input type="text" class="f-just" placeholder="${pronto ? "Opcional no fluxo automático" : "Informe a justificativa"}"></label>
        </div>
      </div>
    </details>

    <div class="card-actions">
      ${!isManual ? (
        podeAprovar
          ? `<button class="act ok" data-a="aprovar" data-id="${s.id}" ${isBloqueado || isExecutando || revisaoAssistida ? "disabled" : ""}>✔ ${isExecutando ? "Executando…" : (pronto ? "Aprovar e Executar" : "Validar e Autorizar")}</button>`
          : `<span class="rbac-action-hint">🔒 Ação destrutiva — requer aprovação de Supervisor ou Admin</span>`
      ) : ""}
      ${isManual ? (
        podeManual
          ? `<button class="act ok" data-a="manual" data-id="${s.id}">✔ Marcar como concluído manualmente</button>`
          : `<span class="rbac-action-hint">🔒 Conclusão manual (PPPoE) restrita a Supervisor ou Admin</span>`
      ) : ""}
      ${temFalhaParcial ? `<button class="act warn-btn" data-a="retomar" data-id="${s.id}">↻ Retomar execução</button>` : ""}
      <button class="act neutral" data-a="reconsultar" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>↻ Reconsultar</button>
      ${podeRejeitar ? `<button class="act bad" data-a="rejeitar" data-id="${s.id}" ${isExecutando ? "disabled" : ""}>✖ Rejeitar</button>` : ""}
    </div>
  </div>`;
}

let recentDiagSig = "";
let recentPropostasKBSig = "";

function registrarPropostasConhecimento(sid, propostas) {
  if (!Array.isArray(propostas) || !propostas.length) return;
  propostas.forEach((p, i) => {
    if (!p || !p.tipo_regra || !p.origem) return;
    const chave = `${p.tipo_regra}|${p.origem}|${p.destino || ""}`;
    if (recentPropostasKB.some((x) => `${x.tipo_regra}|${x.origem}|${x.destino || ""}` === chave)) return;
    recentPropostasKB.unshift({
      uid: `kbp-${Date.now()}-${sid}-${i}`,
      sid: Number(sid),
      tipo_regra: p.tipo_regra,
      origem: p.origem,
      destino: p.destino || "",
      descricao: p.descricao || `${p.tipo_regra}: '${p.origem}' → '${p.destino || "automático"}'`,
      amostra_id: p.amostra_id || null,
      exemplo_texto: p.exemplo_texto || "",
      simInfo: null,
    });
  });
  if (recentPropostasKB.length > 4) recentPropostasKB = recentPropostasKB.slice(0, 4);
  recentPropostasKBSig = "";
  renderPropostasConhecimento();
}

function renderPropostasConhecimento() {
  const sec = $("#tab-pendentes");
  if (!sec) return;
  let slot = sec.querySelector("#pendentes-kb-propostas");
  if (!slot) {
    slot = document.createElement("div");
    slot.id = "pendentes-kb-propostas";
    slot.className = "kb-propostas-wrap";
    sec.prepend(slot);
  }
  const sig = JSON.stringify(recentPropostasKB);
  if (sig === recentPropostasKBSig) return;
  recentPropostasKBSig = sig;
  if (!recentPropostasKB.length) {
    slot.innerHTML = "";
    slot.hidden = true;
    return;
  }
  slot.hidden = false;
  slot.innerHTML = recentPropostasKB.map((p) => `
    <div class="kb-proposta-banner" data-kb-uid="${esc(p.uid)}">
      <div class="kb-proposta-main">
        <span>💡 A Base de Conhecimento notou um padrão na sua correção: <b>${esc(p.descricao)}</b>. Quer ensinar permanentemente?</span>
        <div class="kb-proposta-actions">
          <button type="button" class="btn-mini pri" data-kb-prop-act="simular" data-uid="${esc(p.uid)}">🧪 Simular impacto</button>
          <button type="button" class="btn-mini ok" data-kb-prop-act="salvar" data-uid="${esc(p.uid)}">✔ Salvar na Base</button>
          <button type="button" class="btn-mini neutral" data-kb-prop-act="dispensar" data-uid="${esc(p.uid)}">✖ Só desta vez</button>
        </div>
      </div>
      ${p.simInfo ? `<div class="kb-sim-inline">${esc(p.simInfo)}</div>` : ""}
    </div>`).join("");
}

function renderDiagnosticosRecentes() {
  const sec = $("#tab-pendentes");
  if (!sec) return;
  let slot = sec.querySelector("#pendentes-diag-recentes");
  if (!slot) {
    slot = document.createElement("div");
    slot.id = "pendentes-diag-recentes";
    slot.className = "diag-recentes-wrap";
    sec.prepend(slot);
  }
  const sig = JSON.stringify(recentDiagnosticos);
  if (sig === recentDiagSig) return;
  recentDiagSig = sig;
  if (!recentDiagnosticos.length) {
    slot.innerHTML = "";
    slot.hidden = true;
    return;
  }
  slot.hidden = false;
  slot.innerHTML = recentDiagnosticos.map((item) =>
    diagnosticoFinalHtml(
      { id: item.sid, nome_cliente: item.nome_cliente, tipo: item.tipo, cto: item.cto, porta: item.porta },
      item.diagnostico,
      { dismissSid: item.sid, tituloPrefixo: `#${item.sid} ${item.nome_cliente || ""}`.trim() }
    )
  ).join("");
}

function cardSigOf(s) {
  return JSON.stringify([
    s.id,
    s.status,
    s.tipo,
    s.nome_cliente,
    s.mac4,
    s.nivel,
    s.cto,
    s.porta,
    s.extras?.autenticacao_operador,
    s.extras?.id_contrato_operador,
    s.extras?.id_caixa_operador,
    s.extras?.cto_operador,
    s.extras?.porta_operador,
    s.extras?.revisao_assistida,
    s.extras?.campos_faltando_msg,
    s.extras?.id_cliente_msg,
    s.extras?.observacao,
    s.extras?.troca_ont_solicitada,
    s.extras?.motivo_troca_ont,
    s.extras?.mac4_antigo,
    s.extras?.id_fibra_antiga_operador,
    s.extras?.nenhuma_onu_antiga_operador,
    s.resolucao?.cliente_origem,
    s.resolucao?.papel_mac,
    s.resolucao?.autenticacao,
    s.resolucao?.validacao_os?.status,
    s.resolucao?.plano?.papel_mac,
    s.resolucao?.plano?.onu_antiga_origem,
    s.resolucao?.plano?.onu_antiga_resumo?.id,
    (s.resolucao?.plano?.fibras_antigas_disponiveis || []).length,
    s.resolucao?.plano?.troca_ont_solicitada,
    s.resolucao?.plano?.observacao,
    s.resolucao?.plano?.id_cliente_msg,
    s.resolucao?.plano?.revisao_assistida,
    s.resolucao?.plano?.contrato_validado,
    s.resolucao?.plano?.id_contrato_selecionado,
    s.resolucao?.plano?.id_caixa_ftth,
    s.resolucao?.plano?.cola_manual?.id_caixa_ftth,
    s.resolucao?.plano?.cola_manual?.cto,
    s.resolucao?.plano?.cola_manual?.porta,
    s.resolucao?.contexto_plano?.cto?.id,
    s.resolucao?.plano?.cto_alterada,
    s.resolucao?.plano?.pronto_aprovacao_final,
    s.resolucao?.plano?.vlan,
    s.resolucao?.plano?.classificacao,
    (s.resolucao?.plano?.checagens_finais || []).map((c) => [c.codigo, c.status, c.valor]),
    s.resolucao?.diagnostico?.veredito,
    (s.resolucao?.plano?.passos || s.passos || []).map((p) => [p.codigo, p.status]),
  ]);
}

let filaFiltroStatus = "todos";
let filaFiltroBusca = "";
let ultimaListaPendentes = [];

function classificarItemFila(s) {
  const r = s.resolucao;
  const plano = r?.plano || {};
  const classif = plano.classificacao || s.classificacao || (r?.nivel === "pronto" ? "AUTOMATICO_COM_CONFIRMACAO" : "");
  const passos = plano.passos || s.passos || [];
  const temFalha = s.status === "FALHA_PARCIAL" || passos.some((p) => p.status === "FALHOU");
  const revisao = (s.extras?.revisao_assistida === "1") || Boolean(plano.revisao_assistida);
  if (temFalha) return "falha";
  if (classif === "MANUAL") return "manual";
  if (revisao || classif === "REQUER_ESCOLHA" || classif === "BLOQUEADO") return "revisao";
  return "pronto";
}

function ensureFilaShell() {
  const sec = $("#tab-pendentes");
  if (!sec || sec.querySelector("#pendentes-list-wrap")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "⚡ Fila de Atendimento",
        subtitle: "Confira os dados já cruzados com o IXC e aprove autorizações em 1 clique.",
        tab: "pendentes",
        rightHtml: `<span id="fila-sync-ts" class="sync-ts-pill">Aguardando…</span><button type="button" class="btn-mini neutral" id="btn-fila-refresh">↻ Atualizar</button>`,
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div class="filter-bar" id="fila-filter-bar">
      <div class="filter-chips" id="fila-filter-chips" role="group" aria-label="Filtrar fila">
        <button type="button" class="filter-chip active" data-fila-filtro="todos">Todas <span class="subtab-cnt" id="fcnt-todos">0</span></button>
        <button type="button" class="filter-chip" data-fila-filtro="pronto">🟢 Prontas <span class="subtab-cnt" id="fcnt-pronto">0</span></button>
        <button type="button" class="filter-chip" data-fila-filtro="revisao">🟡 Revisão <span class="subtab-cnt" id="fcnt-revisao">0</span></button>
        <button type="button" class="filter-chip" data-fila-filtro="manual">✋ Manual <span class="subtab-cnt" id="fcnt-manual">0</span></button>
        <button type="button" class="filter-chip" data-fila-filtro="falha">⚠️ Falha <span class="subtab-cnt" id="fcnt-falha">0</span></button>
      </div>
      <input type="search" id="fila-busca-input" class="filter-search" placeholder="🔍 Buscar cliente, técnico, GPON ou CTO…">
    </div>
    <div id="pendentes-kb-propostas" class="kb-propostas-wrap" hidden></div>
    <div id="pendentes-diag-recentes" class="diag-recentes-wrap" hidden></div>
    <div id="pendentes-list-wrap" class="soft-fade"></div>`;
  recentDiagSig = "";
  recentPropostasKBSig = "";

  $("#btn-fila-refresh")?.addEventListener("click", () => { pendSig = ""; refresh(true); });
  $("#fila-filter-chips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-fila-filtro]");
    if (!btn) return;
    filaFiltroStatus = btn.dataset.filaFiltro || "todos";
    sec.querySelectorAll("button[data-fila-filtro]").forEach((b) =>
      b.classList.toggle("active", b.dataset.filaFiltro === filaFiltroStatus));
    pendSig = "";
    renderPendentes(ultimaListaPendentes);
  });
  $("#fila-busca-input")?.addEventListener("input", (e) => {
    filaFiltroBusca = (e.target.value || "").trim().toLowerCase();
    pendSig = "";
    renderPendentes(ultimaListaPendentes);
  });
}

function renderPendentes(list) {
  const allList = list || [];
  ultimaListaPendentes = allList;
  const cntEl = $("#cnt-pend");
  if (cntEl) {
    if (cntEl.textContent !== String(allList.length)) cntEl.textContent = allList.length;
    cntEl.classList.toggle("zero", allList.length === 0);
  }
  const sbCntEl = $("#sb-cnt-pend");
  if (sbCntEl) {
    if (sbCntEl.textContent !== String(allList.length)) sbCntEl.textContent = allList.length;
    sbCntEl.classList.toggle("zero", allList.length === 0);
    sbCntEl.hidden = allList.length === 0;
  }
  const mobDot = $("#mob-cnt-dot");
  if (mobDot) mobDot.hidden = allList.length === 0;
  pendentesById = {};
  allList.forEach((s) => { pendentesById[String(s.id)] = s; });

  ensureFilaShell();
  renderPropostasConhecimento();
  renderDiagnosticosRecentes();

  // Atualiza contadores dos chips de filtro
  const counts = { todos: allList.length, pronto: 0, revisao: 0, manual: 0, falha: 0 };
  allList.forEach((s) => { counts[classificarItemFila(s)] += 1; });
  Object.entries(counts).forEach(([k, v]) => {
    const el = $(`#fcnt-${k}`);
    if (el && el.textContent !== String(v)) el.textContent = String(v);
  });

  const filtered = allList.filter((s) => {
    if (filaFiltroStatus !== "todos" && classificarItemFila(s) !== filaFiltroStatus) return false;
    if (filaFiltroBusca) {
      const hay = `${s.id} ${s.nome_cliente || ""} ${s.tecnico_nome || ""} ${s.mac4 || ""} ${s.cto || ""} ${s.extras?.cto_operador || ""}`.toLowerCase();
      if (!hay.includes(filaFiltroBusca)) return false;
    }
    return true;
  });

  const wrap = $("#pendentes-list-wrap");
  if (document.activeElement && wrap.contains(document.activeElement) &&
      ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) {
    return;
  }
  const perCardSigs = filtered.map((s) => [String(s.id), cardSigOf(s)]);
  const sig = JSON.stringify([filaFiltroStatus, filaFiltroBusca, allList.length, perCardSigs]);
  if (sig === pendSig) return; // nada mudou — zero re-render
  pendSig = sig;

  if (!filtered.length) {
    if (!allList.length) {
      wrap.innerHTML = `
        <div class="empty-state-card">
          <div class="empty-state-ico">✅</div>
          <h3>Fila em dia!</h3>
          <p>Nenhuma solicitação aguardando aprovação agora. Assim que um técnico enviar uma mensagem no Telegram, ela aparece aqui automaticamente.</p>
          <div class="empty-state-actions">
            <button type="button" class="btn-mini pri" data-empty-goto="grupo">💬 Ver mensagens do Grupo</button>
            <button type="button" class="btn-mini neutral" id="btn-empty-refresh">↻ Verificar agora</button>
          </div>
        </div>`;
      wrap.querySelector("[data-empty-goto]")?.addEventListener("click", () => selectTab("grupo", true));
      wrap.querySelector("#btn-empty-refresh")?.addEventListener("click", () => { pendSig = ""; refresh(true); });
    } else {
      wrap.innerHTML = `
        <div class="empty-state-card">
          <div class="empty-state-ico">🔍</div>
          <h3>Nenhum pedido corresponde ao filtro</h3>
          <p>Existem <b>${allList.length}</b> pedido(s) na fila, mas nenhum bate com o filtro ou busca atual.</p>
          <div class="empty-state-actions">
            <button type="button" class="btn-mini pri" id="btn-empty-clear-filter">✕ Limpar filtros</button>
          </div>
        </div>`;
      wrap.querySelector("#btn-empty-clear-filter")?.addEventListener("click", () => {
        filaFiltroStatus = "todos";
        filaFiltroBusca = "";
        const inp = $("#fila-busca-input");
        if (inp) inp.value = "";
        $("#tab-pendentes")?.querySelectorAll("button[data-fila-filtro]").forEach((b) =>
          b.classList.toggle("active", b.dataset.filaFiltro === "todos"));
        pendSig = "";
        renderPendentes(ultimaListaPendentes);
      });
    }
    return;
  }

  // Reconciliação por card: só atualiza o card que realmente mudou
  const existing = new Map();
  wrap.querySelectorAll(":scope > .card[data-id]").forEach((el) => {
    existing.set(String(el.dataset.id), el);
  });
  const hadBefore = existing.size > 0;
  wrap.querySelectorAll(":scope > .empty, :scope > .empty-state-card").forEach((el) => el.remove());

  const seen = new Set();
  filtered.forEach((s, idx) => {
    const sid = String(s.id);
    seen.add(sid);
    const cSig = perCardSigs[idx][1];
    let el = existing.get(sid);
    if (!el) {
      const tmp = document.createElement("div");
      tmp.innerHTML = cardHtml(s).trim();
      el = tmp.firstElementChild;
      el.dataset.sig = cSig;
      if (hadBefore) el.classList.add("is-new-item");
    } else if (el.dataset.sig !== cSig) {
      const tmp = document.createElement("div");
      tmp.innerHTML = cardHtml(s).trim();
      const fresh = tmp.firstElementChild;
      fresh.dataset.sig = cSig;
      el.replaceWith(fresh);
      el = fresh;
    }
    const atIdx = wrap.children[idx];
    if (atIdx !== el) {
      wrap.insertBefore(el, atIdx || null);
    }
  });

  existing.forEach((el, sid) => {
    if (!seen.has(sid)) el.remove();
  });
}

function coletarPayloadCard(card, id) {
  const fibra = card.querySelector(`input[name="fibra-${id}"]:checked`);
  const confirmacoes = [...card.querySelectorAll(".chk-destrutivo:checked")].map((c) => c.value);
  const idCaixaTemp = (card.querySelector(".f-caixa-temp")?.value || "").trim();
  const portaTemp = (card.querySelector(".f-porta-temp")?.value || "").trim();
  const idCaixaCard = (card.querySelector(".f-cto-id")?.value || card.querySelector(".f-caixa")?.value || "").trim();
  return {
    id_fibra: fibra ? fibra.value : "",
    id_caixa_ftth: idCaixaCard,
    id_caixa_temporaria: idCaixaTemp,
    porta_temporaria: portaTemp,
    mac_novo: card.querySelector(".f-mac")?.value || "",
    justificativa: (card.querySelector(".f-just")?.value || "").trim(),
    confirmacoes,
  };
}

async function copiarTexto(val, btn) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(val);
    } else {
      const ta = document.createElement("textarea");
      ta.value = val;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    if (btn) {
      const orig = btn.textContent;
      btn.textContent = "✔ Copiado";
      setTimeout(() => { btn.textContent = orig; }, 1500);
    }
    toast(`Copiado: ${val}`);
  } catch (_) {
    toast("Não foi possível copiar automaticamente.");
  }
}

function registrarDiagnosticoRecente(sid, solBase, diagObj, resultadoTxt = "") {
  if (!diagObj || typeof diagObj !== "object") return;
  const numSid = Number(sid);
  recentDiagnosticos = recentDiagnosticos.filter((x) => Number(x.sid) !== numSid);
  recentDiagnosticos.unshift({
    sid: numSid,
    nome_cliente: solBase?.nome_cliente || diagObj.cliente || `Solicitação #${numSid}`,
    tipo: solBase?.tipo || diagObj.tipo_servico || "",
    cto: solBase?.extras?.cto_operador || solBase?.cto || diagObj.cto_label || "",
    porta: solBase?.extras?.porta_operador || solBase?.porta || diagObj.porta || "",
    diagnostico: diagObj,
    resultado: resultadoTxt || "",
  });
  if (recentDiagnosticos.length > 3) recentDiagnosticos = recentDiagnosticos.slice(0, 3);
  renderDiagnosticosRecentes();
}

$("#tab-pendentes").addEventListener("change", (e) => {
  const sel = e.target.closest(".f-cto-select");
  if (!sel) return;
  const card = sel.closest(".card");
  if (!card) return;
  const opt = sel.selectedOptions?.[0];
  if (!opt || !opt.value) return;
  const idInp = card.querySelector(".f-cto-id");
  const descInp = card.querySelector(".f-cto-desc");
  const advCaixa = card.querySelector(".f-caixa");
  if (idInp) idInp.value = opt.value;
  if (descInp && opt.dataset.desc) descInp.value = opt.dataset.desc;
  if (advCaixa) advCaixa.value = opt.value;
});

$("#tab-pendentes").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.classList?.contains("f-cto-busca")) {
    e.preventDefault();
    const card = e.target.closest(".card");
    const btn = card?.querySelector('button[data-a="buscar-cto"]');
    if (btn && !btn.disabled) btn.click();
  }
});

$("#tab-pendentes").addEventListener("click", async (e) => {
  const copyBtn = e.target.closest(".btn-copy");
  if (copyBtn) {
    await copiarTexto(copyBtn.dataset.copy || "", copyBtn);
    return;
  }
  const fillMacBtn = e.target.closest("button[data-fill-mac4]");
  if (fillMacBtn) {
    const cardFill = fillMacBtn.closest(".card");
    const inpMac = cardFill?.querySelector(".f-corr-mac4");
    const inpAnt = cardFill?.querySelector(".f-corr-mac4-antigo");
    if (inpMac) {
      const prev = inpMac.value.trim();
      if (prev && inpAnt && !inpAnt.value.trim()) inpAnt.value = prev;
      inpMac.value = fillMacBtn.dataset.fillMac4 || "";
      inpMac.focus();
      toast(`GPON Novo preenchido com ${inpMac.value}. Clique em "🔄 Salvar & Reprocessar no IXC".`);
    }
    return;
  }
  const kbPropBtn = e.target.closest("button[data-kb-prop-act]");
  if (kbPropBtn) {
    const uid = kbPropBtn.dataset.uid;
    const pAct = kbPropBtn.dataset.kbPropAct;
    const item = recentPropostasKB.find((x) => x.uid === uid);
    if (!item) return;
    if (pAct === "dispensar") {
      recentPropostasKB = recentPropostasKB.filter((x) => x.uid !== uid);
      recentPropostasKBSig = "";
      renderPropostasConhecimento();
      return;
    }
    if (pAct === "simular") {
      kbPropBtn.disabled = true;
      kbPropBtn.textContent = "⏳ Simulando…";
      try {
        const resSim = await post("/api/aprendizado/simular", {
          tipo_regra: item.tipo_regra,
          origem: item.origem,
          destino: item.destino,
        });
        if (resSim && resSim.ok && resSim.simulacao) {
          const sm = resSim.simulacao;
          const regArr = Array.isArray(sm.regressoes) ? sm.regressoes : (Array.isArray(sm.falhas) ? sm.falhas : []);
          const regsCnt = typeof sm.regressoes === "number" ? sm.regressoes : regArr.length;
          item.simInfo = sm.aprovado
            ? `✔ Shadow Replay aprovado: ${sm.total_casos || 0} casos validados · ${sm.recuperadas_do_historico || 0} mensagem(ns) do histórico recuperada(s) · 0 regressões.`
            : `⛔ Atenção: ${regsCnt} regressão(ões) detectada(s) no corpus${regArr.length ? ` (${regArr.join("; ")})` : ""}.`;
        } else {
          item.simInfo = `⚠ ${resSim?.erro || "Não foi possível simular agora."}`;
        }
        recentPropostasKBSig = "";
        renderPropostasConhecimento();
      } finally {
        kbPropBtn.disabled = false;
        kbPropBtn.textContent = "🧪 Simular impacto";
      }
      return;
    }
    if (pAct === "salvar") {
      kbPropBtn.disabled = true;
      kbPropBtn.textContent = "⏳ Salvando…";
      const resApr = await post("/api/aprendizado/aprender", {
        tipo_regra: item.tipo_regra,
        origem: item.origem,
        destino: item.destino,
        amostra_id: item.amostra_id || undefined,
        exemplo_texto: item.exemplo_texto || "",
      });
      if (resApr && resApr.ok) {
        toast("🧠 Padrão salvo permanentemente na Base de Conhecimento!");
        recentPropostasKB = recentPropostasKB.filter((x) => x.uid !== uid);
        recentPropostasKBSig = "";
        renderPropostasConhecimento();
      } else {
        kbPropBtn.disabled = false;
        kbPropBtn.textContent = "✔ Salvar na Base";
        toast("✖ " + (resApr?.erro || "Falha ao salvar regra na base."));
      }
      return;
    }
  }
  const dismissBtn = e.target.closest("button[data-dismiss-diag]");
  if (dismissBtn) {
    const dSid = Number(dismissBtn.dataset.dismissDiag);
    recentDiagnosticos = recentDiagnosticos.filter((x) => Number(x.sid) !== dSid);
    renderDiagnosticosRecentes();
    return;
  }
  const b = e.target.closest("button[data-a]");
  if (!b) return;
  const card = b.closest(".card");
  const id = b.dataset.id;
  const acao = b.dataset.a;
  const btns = card ? card.querySelectorAll("button[data-a]") : [];

  if (acao === "aplicar-onu-antiga") {
    const selVal = (card?.querySelector(".f-onu-antiga-sel")?.value || "").trim();
    if (!selVal) {
      toast("Selecione qual ONU antiga desautorizar ou escolha 'Nenhuma / Manter'.");
      return;
    }
    const payloadOnu = selVal === "__nenhuma__"
      ? { id_fibra_antiga_operador: "", nenhuma_onu_antiga_operador: "1" }
      : { id_fibra_antiga_operador: selVal, nenhuma_onu_antiga_operador: "" };
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${id}/corrigir`, payloadOnu);
      if (res && res.ok) {
        toast(selVal === "__nenhuma__"
          ? "✔ Configurado para manter a ONU atual sem desautorizar."
          : `✔ ONU antiga #${selVal} selecionada e plano recalculado!`);
        if (res.propostas_conhecimento?.length) {
          registrarPropostasConhecimento(id, res.propostas_conhecimento);
        }
      } else {
        toast("Erro ao aplicar ONU antiga: " + (res?.erro || "falha"));
      }
      pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  if (acao === "corrigir-dados") {
    const payloadCorr = {
      tipo: (card?.querySelector(".f-corr-tipo")?.value || "").trim(),
      id_cliente_msg: (card?.querySelector(".f-corr-id-cli")?.value || "").trim(),
      nome_cliente: (card?.querySelector(".f-corr-nome")?.value || "").trim(),
      mac4: (card?.querySelector(".f-corr-mac4")?.value || "").trim(),
      mac4_antigo: (card?.querySelector(".f-corr-mac4-antigo")?.value || "").trim(),
      cto: (card?.querySelector(".f-corr-cto")?.value || "").trim(),
      porta: (card?.querySelector(".f-corr-porta")?.value || "").trim(),
      observacao: (card?.querySelector(".f-corr-obs")?.value || "").trim(),
    };
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${id}/corrigir`, payloadCorr);
      if (res && res.ok) {
        toast(`🔄 Solicitação #${id} atualizada e reprocessada no IXC (${res.classificacao || res.nivel || "OK"})!`);
        if (res.propostas_conhecimento?.length) {
          registrarPropostasConhecimento(id, res.propostas_conhecimento);
        }
      } else {
        toast("✖ Erro ao corrigir solicitação: " + (res?.erro || "falha"));
      }
      pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  if (acao === "buscar-cto") {
    const q = (card?.querySelector(".f-cto-busca")?.value || "").trim();
    const resWrap = card?.querySelector(".cto-results-wrap");
    const sel = card?.querySelector(".f-cto-select");
    const stEl = card?.querySelector(".cto-search-status");
    const origTxt = b.textContent;
    b.disabled = true;
    b.textContent = "⏳ Buscando…";
    try {
      const res = await api(`/api/ixc/caixas-ftth?q=${encodeURIComponent(q)}`);
      if (resWrap) resWrap.hidden = false;
      if (res && res.ok) {
        const caixas = res.caixas || [];
        if (sel) {
          const curId = (card?.querySelector(".f-cto-id")?.value || "").trim();
          sel.innerHTML = `<option value="">— Selecione uma Caixa de Atendimento (${caixas.length}) —</option>` +
            caixas.map((c) => {
              const capTxt = c.capacidade ? ` · cap. ${c.capacidade}` : "";
              const selected = curId && String(c.id) === curId ? "selected" : "";
              return `<option value="${esc(c.id)}" data-desc="${esc(c.descricao)}" ${selected}>#${esc(c.id)} · ${esc(c.descricao || "Sem descrição")}${esc(capTxt)}</option>`;
            }).join("");
          if (caixas.length === 1) {
            sel.value = String(caixas[0].id || "");
            const idInp = card.querySelector(".f-cto-id");
            const descInp = card.querySelector(".f-cto-desc");
            const advCaixa = card.querySelector(".f-caixa");
            if (idInp) idInp.value = String(caixas[0].id || "");
            if (descInp && caixas[0].descricao) descInp.value = caixas[0].descricao;
            if (advCaixa) advCaixa.value = String(caixas[0].id || "");
          }
        }
        if (stEl) {
          stEl.textContent = caixas.length
            ? `${caixas.length} caixa(s) encontrada(s) no IXC. Selecione e clique em "💾 Aplicar Caixa/Porta".`
            : `Nenhuma caixa FTTH encontrada para "${q || "(vazio)"}". Você pode informar o ID manualmente.`;
        }
      } else {
        if (stEl) stEl.textContent = "⚠ " + (res?.erro || "Não foi possível consultar caixas no IXC.");
        toast("⚠ " + (res?.erro || "Erro ao consultar caixas no IXC."));
      }
    } finally {
      b.disabled = false;
      b.textContent = origTxt;
    }
    return;
  }

  if (acao === "aplicar-caixa-porta") {
    const idCaixa = (card?.querySelector(".f-cto-id")?.value || "").trim();
    const ctoDesc = (card?.querySelector(".f-cto-desc")?.value || "").trim();
    const porta = (card?.querySelector(".f-cto-porta")?.value || "").trim();
    if (!idCaixa && !ctoDesc && !porta) {
      toast("Informe ao menos a Caixa de Atendimento (ID ou descrição) ou a Porta.");
      return;
    }
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${id}/caixa-porta`, {
        id_caixa_ftth: idCaixa,
        cto_descricao: ctoDesc,
        porta,
      });
      if (res && res.ok) {
        const ocup = res.ocupante;
        const ocupMsg = ocup?.ocupada
          ? (ocup.contrato_ativo ? " ⛔ Atenção: porta ocupada por contrato ativo!" : " ⚠ Porta ocupada (contrato inativo/pré-contrato).")
          : " ✔ Porta livre.";
        toast(`💾 Caixa/Porta aplicada (#${res.id_caixa_ftth || "—"} ${res.cto_descricao || ""} / P${res.porta || "—"}).${ocupMsg}`);
      } else {
        toast("Erro ao aplicar Caixa/Porta: " + (res?.erro || "falha"));
      }
      pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  if (acao === "reconsultar") {
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      await post(`/api/solicitacoes/${id}/reconsultar`);
      pendSig = ""; toast("Consulta ao IXC atualizada.");
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  if (acao === "set-contrato") {
    const idCtr = b.dataset.contrato;
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${id}/contrato`, { id_contrato: idCtr });
      if (res && res.ok) {
        toast(`✔ Contrato #${res.id_contrato} validado! Plano recalculado.`);
      } else {
        toast("Erro ao validar contrato: " + (res?.erro || "falha"));
      }
      pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  if (acao === "set-auth") {
    const auth = b.dataset.auth;
    btns.forEach((x) => (x.disabled = true));
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${id}/autenticacao`, { autenticacao: auth });
      if (res && res.ok) {
        const vlanTxt = res.vlan ? ` · VLAN ${res.vlan}` : "";
        const modoTxt = res.classificacao === "MANUAL" ? " (Modo Manual / Cola Rápida)" : " (Automático RPA)";
        toast(`Autenticação definida: ${res.autenticacao}${vlanTxt}${modoTxt}`);
      } else {
        toast("Erro ao definir autenticação: " + (res?.erro || "falha"));
      }
      pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
    }
    return;
  }

  let body = {};
  if (acao === "rejeitar") {
    const motivo = prompt("Motivo da rejeição:");
    if (motivo === null) return;
    body = { motivo };
  } else if (acao === "manual") {
    const observacao = (card.querySelector(".f-just")?.value || "").trim();
    body = { observacao };
  } else {
    // aprovar ou retomar — 0 modais extras no happy path!
    body = coletarPayloadCard(card, id);
  }

  const solSnapshot = pendentesById[String(id)] || null;
  btns.forEach((x) => (x.disabled = true));
  setCardLoading(card, true, b);
  try {
    const res = await post(`/api/solicitacoes/${id}/${acao}`, body);
    if (res && res.ok) {
      toast(res.resultado || "Concluído.");
      if (res.diagnostico) {
        registrarDiagnosticoRecente(id, solSnapshot, res.diagnostico, res.resultado || "");
      }
    } else {
      toast("Erro: " + (res?.erro || "falha"));
      if (res?.diagnostico) {
        registrarDiagnosticoRecente(id, solSnapshot, res.diagnostico, res?.erro || "");
      }
      btns.forEach((x) => (x.disabled = false));
    }
    pendSig = "";
    await refresh(true);
  } finally {
    setCardLoading(card, false, b);
  }
});

$("#modal-container").addEventListener("click", async (e) => {
  const copyBtn = e.target.closest(".btn-copy");
  if (copyBtn) {
    await copiarTexto(copyBtn.dataset.copy || "", copyBtn);
  }
});

let connStatusCache = null;
let connPopupDismissedSig = "";
let connCheckInFlight = false;

let grupoFiltroModo = "todas";
let grupoFiltroBusca = "";
let ultimasGrupoMsgs = [];

function ensureGrupoShell() {
  const sec = $("#tab-grupo");
  if (!sec || sec.querySelector("#grupo-conn-card")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "💬 Mensagens do Grupo",
        subtitle: "Acompanhe o que chega do Telegram em tempo real e a saúde das conexões.",
        tab: "grupo",
        rightHtml: `<button type="button" class="btn-mini neutral" id="btn-ping-agora">↻ Testar conexões</button>`,
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div id="grupo-conn-status">
      <div class="card conn-bar-card" id="grupo-conn-card">
        <div class="conn-bar-head">
          <strong>📡 Status das Conexões</strong>
          <span class="meta" id="conn-last-meta">Aguardando teste…</span>
        </div>
        <div class="conn-pills-row">
          <div class="conn-pill conn-wait" id="conn-pill-ixc"><span class="conn-dot"></span><span class="conn-txt"><b>IXC:</b> Verificando…</span></div>
          <div class="conn-pill conn-wait" id="conn-pill-tg"><span class="conn-dot"></span><span class="conn-txt"><b>Telegram:</b> Verificando…</span></div>
        </div>
      </div>
    </div>
    <div class="filter-bar" id="grupo-filter-bar">
      <div class="filter-chips" id="grupo-filter-chips" role="group" aria-label="Filtrar mensagens do grupo">
        <button type="button" class="filter-chip active" data-grupo-filtro="todas">Todas <span class="subtab-cnt" id="gcnt-todas">0</span></button>
        <button type="button" class="filter-chip" data-grupo-filtro="onu">📡 Somente solicitações ONU <span class="subtab-cnt" id="gcnt-onu">0</span></button>
      </div>
      <input type="search" id="grupo-busca-input" class="filter-search" placeholder="🔍 Buscar por técnico ou texto…">
    </div>
    <div id="grupo-msgs-wrap" class="soft-fade"></div>`;
  const btn = $("#btn-ping-agora");
  if (btn) btn.onclick = () => checkConexoes(true);
  $("#grupo-filter-chips")?.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-grupo-filtro]");
    if (!b) return;
    grupoFiltroModo = b.dataset.grupoFiltro || "todas";
    sec.querySelectorAll("button[data-grupo-filtro]").forEach((x) =>
      x.classList.toggle("active", x.dataset.grupoFiltro === grupoFiltroModo));
    grupoMsgsSig = "";
    renderGrupo(ultimasGrupoMsgs);
  });
  $("#grupo-busca-input")?.addEventListener("input", (e) => {
    grupoFiltroBusca = (e.target.value || "").trim().toLowerCase();
    grupoMsgsSig = "";
    renderGrupo(ultimasGrupoMsgs);
  });
  $("#grupo-msgs-wrap")?.addEventListener("click", (e) => {
    if (e.target.closest("[data-grupo-goto-fila]")) {
      selectTab("pendentes", true);
    }
  });
}

function syncConnStatusDom() {
  const card = $("#grupo-conn-card");
  if (!card) return;
  const st = connStatusCache;
  const metaEl = $("#conn-last-meta");
  if (metaEl) {
    metaEl.textContent = st ? `Último ping: ${st.verificado_em || "agora"}` : "Aguardando teste…";
  }
  const applyPill = (pillEl, nome, obj) => {
    if (!pillEl) return;
    if (!obj) {
      pillEl.className = "conn-pill conn-wait";
      const txt = pillEl.querySelector(".conn-txt");
      if (txt) txt.innerHTML = `<b>${esc(nome)}:</b> Verificando…`;
      return;
    }
    const ok = Boolean(obj.ok);
    const det = ok
      ? `Online · ${obj.latencia_ms ?? "—"} ms (${obj.destino || ""})`
      : `Offline — ${obj.erro || "sem resposta"}`;
    pillEl.className = `conn-pill ${ok ? "conn-ok" : "conn-bad"}`;
    const txt = pillEl.querySelector(".conn-txt");
    if (txt) txt.innerHTML = `<b>${esc(nome)}:</b> ${esc(det)}`;
  };
  applyPill($("#conn-pill-ixc"), "IXC", st?.ixc);
  applyPill($("#conn-pill-tg"), "Telegram", st?.telegram);
  renderCfgConnSummary();
}

function renderCfgConnSummary() {
  const wrap = $("#cfg-conn-summary");
  if (!wrap) return;
  const st = connStatusCache;
  const pillHtml = (nome, obj, extraSuf = "") => {
    if (!obj) return `<div class="conn-pill conn-wait"><span class="conn-dot"></span><span><b>${esc(nome)}:</b> Verificando…</span></div>`;
    const ok = Boolean(obj.ok);
    const viaTxt = obj.via ? ` · ${obj.via}` : "";
    const destTxt = obj.destino ? ` (${obj.destino})` : "";
    const det = ok
      ? `Online · ${obj.latencia_ms ?? "—"} ms${viaTxt}${destTxt}${extraSuf}`
      : `Offline (${obj.erro || "sem resposta"})`;
    return `<div class="conn-pill ${ok ? "conn-ok" : "conn-bad"}"><span class="conn-dot"></span><span><b>${esc(nome)}:</b> ${esc(det)}</span></div>`;
  };
  const appPill = st?.app
    ? `<div class="conn-pill conn-ok"><span class="conn-dot"></span><span><b>App Local:</b> Online · ${esc(st.app.latencia_ms ?? "—")} ms${st.app.db_ms !== null && st.app.db_ms !== undefined ? ` (SQLite ${esc(st.app.db_ms)} ms)` : ""}</span></div>`
    : "";
  wrap.innerHTML = appPill + pillHtml("Telegram", st?.telegram) + pillHtml("IXC", st?.ixc);
}

function renderConnAlertPopup(st) {
  const pop = $("#conn-alert-popup");
  if (!pop) return;
  const erros = [];
  if (st?.ixc && !st.ixc.ok) {
    erros.push({ srv: "IXC", dest: st.ixc.destino, erro: st.ixc.erro });
  }
  if (st?.telegram && !st.telegram.ok) {
    erros.push({ srv: "Telegram", dest: st.telegram.destino, erro: st.telegram.erro });
  }
  if (!erros.length) {
    pop.hidden = true;
    connPopupDismissedSig = "";
    return;
  }
  const sig = JSON.stringify(erros);
  if (sig === connPopupDismissedSig) return;

  pop.innerHTML = `
    <div class="conn-popup-head">
      <strong>⚠️ Falha de Conexão Detectada</strong>
      <button type="button" class="conn-popup-close" id="btn-conn-pop-close" title="Fechar aviso">✕</button>
    </div>
    <div class="conn-popup-body">
      ${erros.map((e) => `
        <div class="conn-popup-item">
          <b>${esc(e.srv)}</b> <span class="meta">(${esc(e.dest || "—")})</span>
          <div class="conn-popup-err">${esc(e.erro || "Sem resposta")}</div>
        </div>`).join("")}
      <div class="conn-popup-foot">Registrado na auditoria às ${esc(st.verificado_em || "agora")}</div>
    </div>`;
  pop.hidden = false;
  const btnX = $("#btn-conn-pop-close");
  if (btnX) {
    btnX.onclick = () => {
      connPopupDismissedSig = sig;
      pop.hidden = true;
    };
  }
}

async function checkConexoes(forcar = false, alvo = "ambos") {
  if (connCheckInFlight) return;
  connCheckInFlight = true;
  const card = $("#grupo-conn-card");
  const btn = $("#btn-ping-agora");
  if (forcar) {
    if (btn) { btn.disabled = true; btn.textContent = "Testando…"; }
    setCardLoading(card, true, btn);
  }
  try {
    const qs = [];
    if (forcar) qs.push("forcar=1");
    if (alvo && alvo !== "ambos") qs.push(`alvo=${encodeURIComponent(alvo)}`);
    const st = await api(`/api/sistema/status-conexoes${qs.length ? "?" + qs.join("&") : ""}`);
    if (!st) return;
    connStatusCache = st;
    const hdrBtn = $("#btn-conn-drawer");
    const hdrLbl = $("#btn-conn-drawer-lbl");
    if (hdrBtn && hdrLbl) {
      const okAll = Boolean(st?.ok);
      hdrBtn.classList.toggle("is-ok", okAll);
      hdrBtn.classList.toggle("is-warn", !okAll);
      const isDemo = Boolean(st?.ixc?.modo_demo);
      const ixcMs = st?.ixc?.latencia_ms != null ? `${Math.round(Number(st.ixc.latencia_ms))}ms` : "off";
      hdrLbl.textContent = isDemo ? "🧪 Modo Demo" : (okAll ? `🟢 IXC ${ixcMs} + TG` : "⚠️ Falha Integração");
    }
    if ($("#status-drawer-bg")) renderStatusDrawerBody(st);
    renderConnAlertPopup(st);
    syncConnStatusDom();
    renderCfgConnSummary();
    if (tab === "inicio") {
      inicioSig = "";
      refresh(false);
    }
    if (forcar) {
      if (alvo === "telegram") {
        const tg = st.telegram || {};
        const appMs = st.app?.latencia_ms ?? "—";
        toast(tg.ok
          ? `🏓 Pong! App ${appMs} ms · Telegram ${tg.latencia_ms} ms (${tg.destino || "API"}${tg.via ? " via " + tg.via : ""}).`
          : `⚠ Falha no ping ao Telegram: ${tg.erro || "sem resposta"}`);
      } else {
        toast(st.ok ? "✔ Conexões com IXC e Telegram normais." : "⚠ Falha detectada em uma das conexões.");
      }
    }
  } finally {
    connCheckInFlight = false;
    if (forcar) {
      setCardLoading(card, false, btn);
      if (btn) { btn.disabled = false; btn.textContent = "↻ Testar agora"; }
    }
  }
}

function renderGrupo(msgs) {
  ensureGrupoShell();
  syncConnStatusDom();
  const list = msgs || [];
  ultimasGrupoMsgs = list;

  const onuCount = list.filter((m) => m.eh_onu).length;
  const gTodas = $("#gcnt-todas");
  const gOnu = $("#gcnt-onu");
  if (gTodas && gTodas.textContent !== String(list.length)) gTodas.textContent = String(list.length);
  if (gOnu && gOnu.textContent !== String(onuCount)) gOnu.textContent = String(onuCount);

  const filtered = list.filter((m) => {
    if (grupoFiltroModo === "onu" && !m.eh_onu) return false;
    if (grupoFiltroBusca) {
      const hay = `${m.autor || ""} ${m.texto || ""}`.toLowerCase();
      if (!hay.includes(grupoFiltroBusca)) return false;
    }
    return true;
  });

  const sig = JSON.stringify([grupoFiltroModo, grupoFiltroBusca, filtered.map((m) => [m.id, m.criado_em, m.autor, m.texto, m.eh_onu])]);
  if (sig === grupoMsgsSig) return;
  const hadPrevious = Boolean(grupoMsgsSig);
  grupoMsgsSig = sig;
  const wrap = $("#grupo-msgs-wrap");
  if (!wrap) return;
  wrap.innerHTML = filtered.length ? filtered.map((m, idx) =>
    `<div class="msg ${m.eh_onu ? "onu" : ""} ${hadPrevious && idx === 0 ? "is-new-item" : ""}">` +
      `<div class="msg-head-row">` +
        `<div class="meta">${esc(m.autor)} · ${fmt(m.criado_em)} ${m.eh_onu ? "· 📡 solicitação reconhecida" : ""}</div>` +
        `${m.eh_onu ? `<button type="button" class="btn-mini pri" data-grupo-goto-fila="1">⚡ Ver na Fila →</button>` : ""}` +
      `</div>` +
      `<div class="msg-body">${esc(String(m.texto || "").trim())}</div>` +
    `</div>`
  ).join("") : `
    <div class="empty-state-card">
      <div class="empty-state-ico">💬</div>
      <h3>${list.length ? "Nenhuma mensagem corresponde ao filtro" : "Nenhuma mensagem capturada ainda"}</h3>
      <p>${list.length ? "Tente limpar a busca ou trocar para 'Todas' para ver o histórico completo do grupo." : "Assim que os técnicos enviarem mensagens no grupo do Telegram, elas aparecerão aqui ao vivo."}</p>
    </div>`;
}

const table = (head, rows) => `<div class="table-wrap"><table><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
  <tbody>${rows.join("") || `<tr><td colspan="${head.length}" class="empty">Sem registros.</td></tr>`}</tbody></table></div>`;

// ==========================================================
// Aba Colaboradores & Liberação de Usuários (Admin)
// ==========================================================

function avatarHtml(u, cls = "avatar") {
  const nome = (u?.autor || u?.nome || "T").trim();
  const iniciais = esc(nome.split(" ").filter(Boolean).slice(0, 2).map((p) => p[0]).join("").toUpperCase() || "T");
  const tgId = u?.telegram_id || u?.id;
  if (!tgId) return `<div class="${cls}">${iniciais}</div>`;
  return `<img class="${cls}" src="/api/telegram/avatar/${esc(tgId)}" alt="${esc(nome)}" data-initials="${iniciais}" data-fallback-cls="${esc(cls)}">`;
}

let colabViewTab = "lista";

function applyColabViewTab() {
  const sec = $("#tab-colaboradores");
  const paneLista = $("#colab-pane-lista");
  const paneVincular = $("#colab-pane-vincular");
  if (!sec || !paneLista || !paneVincular) return;
  paneLista.hidden = colabViewTab !== "lista";
  paneVincular.hidden = colabViewTab !== "vincular";
  sec.querySelectorAll("button[data-colab-subtab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.colabSubtab === colabViewTab));
}

function ensureColabShell() {
  const sec = $("#tab-colaboradores");
  if (sec.querySelector("#colab-toolbar")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "👷 Equipe de Campo",
        subtitle: "Sincronize colaboradores do IXC, vincule contas do Telegram e gerencie escopos/validades.",
        tab: "colaboradores",
        rightHtml: `<button type="button" class="btn-mini neutral" id="btn-sync-colab">↻ Sincronizar com IXC</button>`,
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div class="subtabs-bar" id="colab-subtabs" role="tablist" aria-label="Visões da Equipe">
      <button type="button" class="subtab-btn active" data-colab-subtab="lista">📋 Equipe Cadastrada</button>
      <button type="button" class="subtab-btn" data-colab-subtab="vincular">➕ Vincular Técnico do Telegram</button>
    </div>

    <div id="colab-pane-lista">
      <div id="colab-resumo" class="card grid"></div>
      <div id="colab-toolbar" class="filter-bar">
        <input type="search" id="colab-busca" class="filter-search" placeholder="🔍 Buscar colaborador no IXC por nome, ID ou Telegram…">
        <select id="colab-filtro" class="sel-tg">
          <option value="elegiveis" selected>👷 Apenas elegíveis (Campo / VT / Central)</option>
          <option value="todos">Todos os colaboradores ativos</option>
          <option value="autorizados">✔ Com permissão liberada</option>
          <option value="bloqueados">✖ Sem permissão</option>
          <option value="aguardando">🕒 Vinculou Telegram (aguardando permissão)</option>
          <option value="nao_operacionais">🛡️ Não-operacionais / Bloqueados SbD</option>
          <option value="sem_cpf">⚠ Sem CPF no IXC ("não" / vazio)</option>
        </select>
      </div>
      <div id="colab-table-wrap"></div>
    </div>

    <div id="colab-pane-vincular" hidden>
      <div id="colab-liberacao" class="liberacao-box">
        <div class="liberacao-header">
          <div>
            <h2>⚡ Liberação e Vínculo de Usuários (Telegram)</h2>
            <div class="liberacao-sub">Valide a identidade do técnico por mensagens recentes do grupo ou pesquisando pelo @username</div>
          </div>
        </div>
        <div class="liberacao-grid">
          <div class="subcard">
            <h3>💬 Mensagens Capturadas no Grupo (Ao Vivo)</h3>
            <div id="feed-tg-capturados" class="feed-capturados">
              <div class="empty" style="padding:15px">Carregando usuários do grupo...</div>
            </div>
          </div>
          <div class="subcard">
            <h3>🔍 Buscar Usuário no Telegram</h3>
            <div class="busca-tg-form">
              <input type="text" id="input-busca-tg" placeholder="@username (ex: @joaofibra) ou ID...">
              <button class="act ok" id="btn-busca-tg">Buscar</button>
            </div>
            <div id="busca-tg-feedback" style="font-size:12px;color:var(--mut)">
              Digite o @ do técnico no Telegram para pré-visualizar a foto e dados antes de liberar.
            </div>
          </div>
        </div>
      </div>
    </div>
  `;

  $("#colab-subtabs")?.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-colab-subtab]");
    if (!b) return;
    colabViewTab = b.dataset.colabSubtab || "lista";
    applyColabViewTab();
  });
  applyColabViewTab();

  $("#colab-busca").addEventListener("input", () => drawColabTable());
  $("#colab-filtro").addEventListener("change", () => drawColabTable());
  const btn = $("#btn-sync-colab");
  if (btn) {
    $("#btn-sync-colab").addEventListener("click", async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      b.textContent = "⏳ Sincronizando...";
      activityStart("sync-colab", "Sincronizando Equipe IXC", "Atualizando lista de colaboradores ativos…", { module: "onu", tab: "colaboradores" });
      const res = await post("/api/colaboradores/sync");
      b.disabled = false;
      b.textContent = "↻ Sincronizar com IXC";
      if (res && res.ok) {
        toast(`Sincronizado: ${res.ativos} colaboradores ativos no IXC.`);
        activityFinish("sync-colab", true, "Equipe IXC sincronizada", `${res.ativos} colaboradores ativos atualizados.`);
        colabSig = "";
        refresh();
      } else {
        toast("Não foi possível sincronizar colaboradores do IXC.");
        activityFinish("sync-colab", false, "Falha ao sincronizar Equipe", (res && res.erro) || "Erro na comunicação com o IXC.");
      }
    });
  }

  // Busca de usuário no Telegram
  const triggerBuscaTg = async () => {
    const q = ($("#input-busca-tg")?.value || "").trim();
    if (!q) {
      toast("Digite o @username ou ID do Telegram.");
      return;
    }
    const btn = $("#btn-busca-tg");
    const fb = $("#busca-tg-feedback");
    btn.disabled = true;
    btn.textContent = "⏳ Buscando...";
    fb.innerHTML = `⏳ Consultando Telegram para <b>${esc(q)}</b>...`;
    try {
      const res = await api(`/api/telegram/buscar?q=${encodeURIComponent(q)}`);
      btn.disabled = false;
      btn.textContent = "Buscar";
      if (res && res.ok && res.usuario) {
        fb.innerHTML = `✅ Usuário <b>${esc(res.usuario.nome)}</b> encontrado! Abrindo preview...`;
        abrirModalValidacao(res.usuario);
      } else {
        fb.innerHTML = `<span style="color:var(--bad)">✖ ${esc(res?.erro || "Usuário não encontrado.")}</span>`;
      }
    } catch (e) {
      btn.disabled = false;
      btn.textContent = "Buscar";
      fb.innerHTML = `<span style="color:var(--bad)">✖ Erro na consulta do Telegram.</span>`;
    }
  };

  $("#btn-busca-tg").addEventListener("click", triggerBuscaTg);
  $("#input-busca-tg").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); triggerBuscaTg(); }
  });

  $("#colab-table-wrap").addEventListener("click", onColabAction);
  $("#colab-table-wrap").addEventListener("change", onColabComboChange);
  $("#feed-tg-capturados").addEventListener("click", onFeedCapturadoClick);
}

async function onColabComboChange(e) {
  const inp = e.target.closest("input.tg-combo-input");
  if (!inp) return;
  const colabId = inp.dataset.id;
  const raw = (inp.value || "").trim();
  if (!raw || !colabId) return;
  const idMatch = raw.match(/(?:ID:\s*)?(\d{5,})\s*\)?$/i);
  const tgId = idMatch ? idMatch[1] : (/^\d{5,}$/.test(raw) ? raw : "");
  if (!tgId) {
    toast("Selecione um usuário da lista ou digite o ID numérico do Telegram.");
    return;
  }
  const nomeMatch = raw.match(/^(.+?)\s*\(ID:\s*\d+\)$/i);
  const tgNome = nomeMatch ? nomeMatch[1].trim() : "";
  inp.disabled = true;
  try {
    const res = await post(`/api/colaboradores/${colabId}/vincular`, {
      telegram_id: tgId,
      telegram_nome: tgNome,
      liberar_permissao: true,
    });
    if (res && res.ok) {
      toast(`✅ Telegram vinculado ao colaborador #${colabId}.`);
      colabSig = "";
      refresh();
    } else {
      inp.disabled = false;
      toast("Erro ao vincular Telegram.");
    }
  } catch (_) {
    inp.disabled = false;
    toast("Erro ao vincular Telegram.");
  }
}

function renderCapturadosFeed(usuarios) {
  const container = $("#feed-tg-capturados");
  if (!container) return;
  if (!usuarios || !usuarios.length) {
    container.innerHTML = `<div class="empty" style="padding:15px">Nenhuma mensagem recebida no grupo ainda.</div>`;
    return;
  }

  container.innerHTML = usuarios.slice(0, 15).map((u) => {
    const statusVinc = u.vinculado_ixc_id
      ? `<span class="st ${u.permissao ? "SUCESSO" : "PENDENTE"}">${u.permissao ? "✔ Liberado" : "🕒 Aguarda liberação"} (#${u.vinculado_ixc_id})</span>`
      : `<span class="st ERRO">⚠ Não vinculado</span>`;
    const userTag = u.username ? `<span style="color:#60a5fa">@${esc(u.username)}</span>` : `<span class="val">ID: ${esc(u.telegram_id)}</span>`;
    const msgPreview = u.ultimo_texto ? `<div class="capturado-msg">"${esc(u.ultimo_texto.slice(0, 50))}${u.ultimo_texto.length > 50 ? "…" : ""}"</div>` : "";

    return `
      <div class="card-capturado">
        <div class="capturado-info">
          ${avatarHtml(u, "avatar")}
          <div class="capturado-detalhes">
            <div class="capturado-nome">${esc(u.autor || "Desconhecido")}</div>
            <div class="capturado-meta">${userTag} · ${statusVinc}</div>
            ${msgPreview}
          </div>
        </div>
        <button class="btn-mini ok" data-validar-tg="${esc(u.telegram_id)}" title="Conferir dados e liberar permissão">Validar / Liberar</button>
      </div>
    `;
  }).join("");
}

function onFeedCapturadoClick(e) {
  const btn = e.target.closest("button[data-validar-tg]");
  if (!btn) return;
  const tgId = btn.dataset.validarTg;
  const usuario = colabCache.usuarios_telegram.find((u) => String(u.telegram_id) === String(tgId));
  if (usuario) {
    abrirModalValidacao({
      telegram_id: usuario.telegram_id,
      username: usuario.username || null,
      nome: usuario.autor,
      ultimo_texto: usuario.ultimo_texto,
      ultima_msg: usuario.ultima_msg,
      vinculado_ixc_id: usuario.vinculado_ixc_id,
      vinculado_nome: usuario.vinculado_nome,
      permissao: usuario.permissao,
      origem: "mensagens_grupo",
    });
  }
}

function drawColabTable() {
  const { colaboradores, usuarios_telegram } = colabCache;
  renderCapturadosFeed(usuarios_telegram);

  const totalElegiveis = colaboradores.filter((c) => c.elegivel_operacional !== false).length;
  const totalPerm = colaboradores.filter((c) => c.permissao).length;
  const totalVinc = colaboradores.filter((c) => c.telegram_id).length;
  const totalOcultos = colaboradores.filter((c) => c.elegivel_operacional === false).length;

  $("#colab-resumo").innerHTML = `
    <div><div class="lbl">Elegíveis Campo / Central</div><div class="val">${totalElegiveis}</div></div>
    <div><div class="lbl">Com Permissão Liberada</div><div class="val" style="color:var(--ok)">${totalPerm}</div></div>
    <div><div class="lbl">Vinculados ao Telegram</div><div class="val">${totalVinc}</div></div>
    <div><div class="lbl">Não-Operacionais (SbD)</div><div class="val" style="color:var(--warn)">${totalOcultos}</div></div>
  `;

  const q = ($("#colab-busca")?.value || "").trim().toLowerCase();
  const filtro = $("#colab-filtro")?.value || "elegiveis";

  const filtrados = colaboradores.filter((c) => {
    const ehEleg = c.elegivel_operacional !== false;
    if (filtro === "elegiveis" && !ehEleg) return false;
    if (filtro === "nao_operacionais" && ehEleg) return false;
    if (filtro === "autorizados" && !c.permissao) return false;
    if (filtro === "bloqueados" && c.permissao) return false;
    if (filtro === "aguardando" && (!c.telegram_id || c.permissao)) return false;
    if (filtro === "sem_cpf" && c.cpf_valido) return false;
    if (!q) return true;
    const alvo = `${c.ixc_id} ${c.nome || ""} ${c.cpf || ""} ${c.telegram_nome || ""} ${c.telegram_username || ""} ${c.telegram_id || ""} ${c.motivo_elegibilidade || ""}`.toLowerCase();
    return alvo.includes(q);
  });

  const tgLivres = usuarios_telegram.filter((u) => !u.vinculado_ixc_id);
  const dlOpts = tgLivres.map((u) => {
    const userTag = u.username ? ` @${u.username}` : "";
    return `<option value="${esc(u.autor)}${esc(userTag)} (ID: ${esc(u.telegram_id)})"></option>`;
  }).join("");

  const rows = filtrados.map((c) => {
    const cpfBadge = c.cpf_valido
      ? `<span class="val">${esc(c.cpf)}</span>`
      : `<span class="st PENDENTE" title="Cadastro sem CPF válido em Documentos no IXC">Sem CPF (${esc(c.cpf || "não")})</span>`;

    const tgCell = c.telegram_id
      ? `<div style="display:flex;align-items:center;gap:8px">
          ${avatarHtml({ telegram_id: c.telegram_id, nome: c.telegram_nome || c.nome }, "avatar")}
          <div>
            <b>${esc(c.telegram_nome || c.telegram_username || "Usuário Telegram")}</b>
            ${c.telegram_username ? `<br><small style="color:#60a5fa">@${esc(c.telegram_username)}</small>` : ""}
            <span class="val" style="font-size:11px">(ID: ${esc(c.telegram_id)})</span>
            <div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap">
              <button class="btn-mini neutral" data-colab-act="abrir-validacao" data-id="${c.ixc_id}" title="Revisar preview e validar">🔍 Preview</button>
              <button class="btn-danger-outline" data-colab-act="desvincular" data-id="${c.ixc_id}">Desvincular</button>
            </div>
          </div>
        </div>`
      : `<div style="display:flex;flex-direction:column;gap:6px">
          <button class="btn-mini ok" data-colab-act="abrir-validacao" data-id="${c.ixc_id}">🔗 Validar / Liberar Telegram</button>
          <input type="search" class="tg-combo-input" list="dl-tg-livres" data-id="${c.ixc_id}" placeholder="🔍 Buscar do grupo ou digitar ID…" autocomplete="off">
        </div>`;

    const permBadge = c.permissao
      ? `<span class="st SUCESSO">✔ AUTORIZADO</span>`
      : `<span class="st ERRO">✖ SEM PERMISSÃO</span>`;
    const decidido = c.decidido_por ? `<br><small class="lbl">por ${esc(c.decidido_por)}</small>` : "";
    const escopoTags = [];
    if (Array.isArray(c.escopo_servicos) && c.escopo_servicos.length) {
      escopoTags.push(`<span class="st sem-manual" title="Serviços permitidos">🎯 ${esc(c.escopo_servicos.join(", "))}</span>`);
    }
    if (Array.isArray(c.escopo_pops) && c.escopo_pops.length) {
      escopoTags.push(`<span class="st sem-manual" title="POPs/OLTs permitidos">📡 ${esc(c.escopo_pops.join(", "))}</span>`);
    }
    if (c.permissao_expirada) {
      escopoTags.push(`<span class="st REJEITADA" title="Permissão temporária vencida">⛔ Expirada (${esc(c.permissao_expira_em)})</span>`);
    } else if (c.permissao_expira_em) {
      escopoTags.push(`<span class="st PENDENTE" title="Validade da permissão">⏳ até ${esc(c.permissao_expira_em)}</span>`);
    }
    const escopoHtml = escopoTags.length ? `<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap">${escopoTags.join("")}</div>` : "";

    const ehElegivel = c.elegivel_operacional !== false;
    const sbdTags = [];
    if (c.ixc_grupo_id) {
      sbdTags.push(`<span class="chip" title="Grupo IXC">Grupo #${esc(c.ixc_grupo_id)}</span>`);
    }
    if (Array.isArray(c.ixc_setores) && c.ixc_setores.length) {
      const nomesSet = c.ixc_setores.slice(0, 2).map((s) => s.nome).join(", ");
      sbdTags.push(`<span class="chip" title="${esc(c.motivo_elegibilidade || "")}">${esc(nomesSet)}</span>`);
    }
    if (!ehElegivel) {
      sbdTags.push(`<span class="st REJEITADA" title="${esc(c.motivo_elegibilidade || "Bloqueado SbD")}">🛡️ Não-operacional</span>`);
    } else if (c.override_elegibilidade) {
      sbdTags.push(`<span class="st PENDENTE" title="Override ADM por ${esc(c.override_por || "admin")}">🔓 Override ADM</span>`);
    }
    const sbdHtml = sbdTags.length ? `<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap">${sbdTags.join("")}</div>` : "";

    const btnPerm = c.permissao
      ? `<button class="btn-danger-outline" data-colab-act="permissao" data-perm="0" data-id="${c.ixc_id}">✖ Revogar</button>`
      : (ehElegivel
          ? `<button class="btn-ok-outline" data-colab-act="permissao" data-perm="1" data-id="${c.ixc_id}">✔ Liberar permissão</button>`
          : (isAdminUser
              ? `<button class="btn-mini neutral" data-colab-act="override-sbd" data-id="${c.ixc_id}" title="${esc(c.motivo_elegibilidade || "")}">🔓 Exceção ADM</button>`
              : `<span class="lbl">Bloqueio SbD</span>`));
    const btnEscopo = `<button class="act neutral" data-colab-act="escopo" data-id="${c.ixc_id}" title="Definir tipos de serviço, POPs/OLTs, janela e validade" style="margin-top:4px">🎯 Escopo</button>`;

    return `<tr>
      <td class="val">#${c.ixc_id}</td>
      <td><b>${esc(c.nome)}</b>${c.celular ? `<br><small class="lbl">${esc(c.celular)}</small>` : ""}${sbdHtml}${escopoHtml}</td>
      <td>${cpfBadge}</td>
      <td>${tgCell}</td>
      <td>${permBadge}${decidido}</td>
      <td>${btnPerm}<br>${btnEscopo}</td>
    </tr>`;
  });

  $("#colab-table-wrap").innerHTML = `<datalist id="dl-tg-livres">${dlOpts}</datalist>` + table(
    ["ID IXC", "Colaborador (Ativo no IXC)", "CPF (Documentos)", "Vínculo Telegram", "Status Permissão", "Ação Admin"],
    rows
  );
}

// ==========================================================
// Modal de Preview & Validação de Usuário
// ==========================================================

function abrirModalValidacao(usuarioTg, preIxcId = null) {
  const container = $("#modal-container");
  if (!container) return;

  const colabs = colabCache.colaboradores || [];
  let colabSelecionadoId = preIxcId || usuarioTg?.vinculado_ixc_id;

  // Se não foi selecionado ainda, verifica se há sugestão por nome parecido
  if (!colabSelecionadoId && usuarioTg) {
    if (usuarioTg.sugestoes_ixc && usuarioTg.sugestoes_ixc.length > 0) {
      colabSelecionadoId = usuarioTg.sugestoes_ixc[0].ixc_id;
    } else {
      const nomeTg = (usuarioTg.nome || "").toLowerCase();
      const match = colabs.find((c) => {
        const nc = (c.nome || "").toLowerCase();
        return nc.includes(nomeTg) || nomeTg.includes(nc);
      });
      if (match) colabSelecionadoId = match.ixc_id;
    }
  }

  const renderModalContent = () => {
    const colabAtual = colabs.find((c) => String(c.ixc_id) === String(colabSelecionadoId));

    const sugestoesHtml = (usuarioTg?.sugestoes_ixc || []).map((s) => `
      <div class="sugestao-pill" data-sel-ixc="${s.ixc_id}">
        <span>✨ Sugestão: <b>#${s.ixc_id} - ${esc(s.nome)}</b></span>
        <span style="font-size:11px;opacity:0.8">Clique para selecionar</span>
      </div>
    `).join("");

    const colabOpts = colabs.map((c) => `
      <option value="${c.ixc_id}" ${String(c.ixc_id) === String(colabSelecionadoId) ? "selected" : ""}>
        #${c.ixc_id} - ${esc(c.nome)} ${c.permissao ? "(✔ Autorizado)" : ""} ${c.telegram_id ? `[Já vinculado a ID ${c.telegram_id}]` : ""}
      </option>
    `).join("");

    const dadosColabHtml = colabAtual ? `
      <div class="cand" style="background:var(--surface-inset);border-color:var(--pri)">
        <div style="font-size:14px;font-weight:700">${esc(colabAtual.nome)}</div>
        <div class="grid" style="margin-top:6px">
          <div><div class="lbl">ID no IXC</div><div class="val">#${colabAtual.ixc_id}</div></div>
          <div><div class="lbl">CPF (Documentos)</div><div class="val">${colabAtual.cpf_valido ? esc(colabAtual.cpf) : '<span style="color:var(--warn)">Sem CPF no IXC</span>'}</div></div>
          <div><div class="lbl">Celular / Contato</div><div class="val">${esc(colabAtual.celular || "Não cadastrado")}</div></div>
          <div><div class="lbl">Status Atual</div><div class="val">${colabAtual.permissao ? '<span style="color:var(--ok)">✔ Permissão Liberada</span>' : '<span style="color:var(--bad)">✖ Sem Permissão</span>'}</div></div>
        </div>
      </div>
    ` : `<div class="alert warn">Nenhum colaborador selecionado. Escolha um na lista acima.</div>`;

    const msgCapturadaHtml = usuarioTg?.ultimo_texto ? `
      <div class="preview-tg-msg">
        <div class="lbl" style="color:#60a5fa;margin-bottom:2px">💬 Última mensagem capturada no grupo:</div>
        <div>"${esc(usuarioTg.ultimo_texto)}"</div>
        <div class="meta" style="margin-top:4px">${fmt(usuarioTg.ultima_msg)}</div>
      </div>
    ` : "";

    container.innerHTML = `
      <div class="modal-backdrop" id="modal-validacao-bg">
        <div class="modal-dialog">
          <div class="modal-header">
            <h2>👤 Validação e Liberação de Usuário</h2>
            <button class="modal-close" id="btn-modal-close">&times;</button>
          </div>
          <div class="modal-body">
            <div class="preview-grid">
              <!-- Card Preview Telegram -->
              <div class="preview-card-tg">
                <div class="lbl">Conta do Telegram</div>
                ${avatarHtml(usuarioTg, "avatar-lg")}
                <div class="preview-tg-nome">${esc(usuarioTg.nome || "Usuário Telegram")}</div>
                ${usuarioTg.username ? `<div class="preview-tg-username">@${esc(usuarioTg.username)}</div>` : '<div style="font-size:11px;color:var(--mut)">Sem @username público</div>'}
                <div class="preview-tg-id">ID: ${esc(usuarioTg.telegram_id)}</div>
                ${msgCapturadaHtml}
              </div>

              <!-- Associação com Colaborador IXC -->
              <div class="preview-colab-sec">
                <div class="lbl">Vincular ao Cadastro do Colaborador (IXC)</div>
                ${sugestoesHtml}
                <select id="modal-sel-colab" class="sel-tg" style="width:100%">
                  <option value="">— Selecione o colaborador no IXC —</option>
                  ${colabOpts}
                </select>
                ${dadosColabHtml}

                <label class="check-liberar">
                  <input type="checkbox" id="modal-chk-liberar" ${!colabAtual || !colabAtual.permissao ? "checked" : ""}>
                  <span>✔ Liberar permissão imediatamente após vincular</span>
                </label>
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button class="act neutral" id="btn-modal-cancelar">Cancelar</button>
            <button class="act ok" id="btn-modal-confirmar" ${!colabAtual ? "disabled" : ""}>✔ Confirmar Vínculo e Liberar Acesso</button>
          </div>
        </div>
      </div>
    `;

    // Eventos do modal
    const fechar = () => fecharModalSuave(container);
    $("#btn-modal-close").onclick = fechar;
    $("#btn-modal-cancelar").onclick = fechar;
    $("#modal-validacao-bg").onclick = (e) => { if (e.target.id === "modal-validacao-bg") fechar(); };

    document.querySelectorAll(".sugestao-pill").forEach((p) => {
      p.onclick = () => {
        colabSelecionadoId = p.dataset.selIxc;
        renderModalContent();
      };
    });

    $("#modal-sel-colab").onchange = (e) => {
      colabSelecionadoId = e.target.value;
      renderModalContent();
    };

    $("#btn-modal-confirmar").onclick = async (e) => {
      if (!colabSelecionadoId) {
        toast("Selecione um colaborador do IXC para vincular.");
        return;
      }
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "⏳ Gravando vínculo...";
      const liberar = $("#modal-chk-liberar")?.checked ?? true;

      const res = await post(`/api/colaboradores/${colabSelecionadoId}/vincular`, {
        telegram_id: usuarioTg.telegram_id,
        telegram_username: usuarioTg.username,
        telegram_nome: usuarioTg.nome,
        liberar_permissao: liberar,
      });

      if (res && res.ok) {
        toast(`✅ Vínculo confirmado para o colaborador #${colabSelecionadoId}${liberar ? " com permissão liberada!" : "."}`);
        fechar();
        colabSig = "";
        refresh();
      } else {
        btn.disabled = false;
        btn.textContent = "✔ Confirmar Vínculo e Liberar Acesso";
        toast("Erro ao confirmar vínculo.");
      }
    };
  };

  renderModalContent();
}

async function onColabAction(e) {
  const b = e.target.closest("button[data-colab-act]");
  if (!b) return;
  const act = b.dataset.colabAct;
  const id = b.dataset.id;

  if (act === "abrir-validacao") {
    const colab = (colabCache.colaboradores || []).find((c) => String(c.ixc_id) === String(id));
    if (colab && colab.telegram_id) {
      abrirModalValidacao({
        telegram_id: colab.telegram_id,
        username: colab.telegram_username,
        nome: colab.telegram_nome || colab.nome,
        vinculado_ixc_id: colab.ixc_id,
        vinculado_nome: colab.nome,
        permissao: colab.permissao,
        origem: "colaboradores",
      }, colab.ixc_id);
    } else {
      const q = prompt("Digite o @username ou ID do Telegram para validar:") || "";
      if (!q.trim()) return;
      toast(`Consultando Telegram para ${q}...`);
      const res = await api(`/api/telegram/buscar?q=${encodeURIComponent(q.trim())}`);
      if (res && res.ok && res.usuario) {
        abrirModalValidacao(res.usuario, id);
      } else {
        toast(res?.erro || "Usuário não encontrado no Telegram.");
      }
    }
  } else if (act === "permissao") {
    const perm = b.dataset.perm === "1";
    const executarPerm = async () => {
      b.disabled = true;
      const res = await post(`/api/colaboradores/${id}/permissao`, { permissao: perm });
      if (res && res.ok) {
        toast(perm ? `Permissão liberada para o colaborador #${id}.` : `Permissão revogada para #${id}.`);
        colabSig = "";
        refresh();
      } else {
        b.disabled = false;
        toast(res?.erro || "Erro ao atualizar permissão.");
      }
    };
    if (!perm) {
      const colab = (colabCache.colaboradores || []).find((c) => String(c.ixc_id) === String(id));
      abrirModalConfirmacaoAcao({
        titulo: "Revogar permissão",
        mensagem: `Deseja revogar a permissão de ${colab?.nome || `#${id}`} para enviar solicitações pelo Telegram?`,
        confirmLabel: "✖ Revogar",
        confirmCls: "bad",
        onConfirm: executarPerm,
      });
    } else {
      await executarPerm();
    }
  } else if (act === "override-sbd") {
    const colabObj = (colabCache.colaboradores || []).find((c) => String(c.ixc_id) === String(id));
    const motivo = prompt(`Exceção SbD para ${colabObj?.nome || "#" + id} (${colabObj?.motivo_elegibilidade || "conta não-operacional"}).\nInforme o motivo obrigatório (mín. 5 caracteres):`);
    if (!motivo || motivo.trim().length < 5) {
      if (motivo !== null) toast("Motivo deve ter ao menos 5 caracteres.");
      return;
    }
    const res = await post(`/api/colaboradores/${id}/override-elegibilidade`, { override: true, motivo: motivo.trim() });
    if (res && res.ok) {
      toast(`Exceção SbD registrada para #${id}. Agora você pode liberar a permissão.`);
      colabSig = "";
      refresh();
    } else {
      toast(res?.erro || "Não foi possível registrar exceção SbD.");
    }
  } else if (act === "escopo") {
    const colab = (colabCache.colaboradores || []).find((c) => String(c.ixc_id) === String(id));
    if (colab) abrirModalEscopoColaborador(colab);
  } else if (act === "desvincular") {
    const colab = (colabCache.colaboradores || []).find((c) => String(c.ixc_id) === String(id));
    abrirModalConfirmacaoAcao({
      titulo: "Desvincular Telegram",
      mensagem: `Desvincular o Telegram de ${colab?.nome || `#${id}`}? O técnico não será reconhecido até novo vínculo.`,
      confirmLabel: "Desvincular",
      confirmCls: "bad",
      onConfirm: async () => {
        b.disabled = true;
        await post(`/api/colaboradores/${id}/vincular`, { telegram_id: null });
        toast("Telegram desvinculado.");
        colabSig = "";
        refresh();
      },
    });
  } else if (act === "vincular") {
    const sel = $(`select.sel-tg[data-id="${id}"]`);
    let tgId = sel ? sel.value : "";
    let tgNome = sel?.selectedOptions?.[0]?.dataset?.nome || "";
    if (!tgId) {
      toast("Selecione um usuário do grupo ou escolha digitar o ID.");
      return;
    }
    if (tgId === "__manual__") {
      tgId = (prompt("Digite o ID numérico do Telegram do colaborador:") || "").trim();
      if (!tgId || !/^\d+$/.test(tgId)) {
        toast("ID do Telegram inválido.");
        return;
      }
      tgNome = (prompt("Nome/apelido no Telegram (opcional):") || "").trim();
    }
    b.disabled = true;
    const res = await post(`/api/colaboradores/${id}/vincular`, { telegram_id: tgId, telegram_nome: tgNome, liberar_permissao: true });
    if (res && res.ok) {
      toast(`Telegram vinculado ao colaborador #${id}.`);
      colabSig = "";
      refresh();
    } else {
      b.disabled = false;
      toast("Erro ao vincular Telegram.");
    }
  }
}

function abrirModalEscopoColaborador(colab) {
  const container = $("#modal-container");
  if (!container || !colab) return;
  const servsAtuais = new Set(Array.isArray(colab.escopo_servicos) ? colab.escopo_servicos : []);
  const popsAtuais = Array.isArray(colab.escopo_pops) ? colab.escopo_pops.join(", ") : "";
  const expAtual = colab.permissao_expira_em ? String(colab.permissao_expira_em).slice(0, 10) : "";
  const opcoesServ = [
    ["instalacao", "Instalação"],
    ["troca_equipamento", "Troca de equipamento"],
    ["mudanca_endereco", "Mudança de endereço"],
  ];
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-escopo-bg">
      <div class="modal-dialog" style="max-width:480px">
        <div class="modal-header">
          <h2>🎯 Escopo de Campo — ${esc(colab.nome)} (#${esc(colab.ixc_id)})</h2>
          <button type="button" class="modal-close" id="btn-esc-close">&times;</button>
        </div>
        <form id="form-escopo-colab" class="modal-body" style="display:flex;flex-direction:column;gap:12px">
          <div class="alert info" style="margin:0">
            Deixe em branco para permitir todos. Pedidos fora do escopo entram automaticamente em <b>🛡️ Revisão Assistida</b>.
          </div>
          <div>
            <b>Tipos de serviço permitidos</b>
            <div style="display:flex;flex-direction:column;gap:6px;margin-top:6px">
              ${opcoesServ.map(([k, lbl]) => `
                <label style="display:flex;align-items:center;gap:8px">
                  <input type="checkbox" name="esc_serv" value="${esc(k)}" ${servsAtuais.has(k) ? "checked" : ""}>
                  <span>${esc(lbl)}</span>
                </label>`).join("")}
            </div>
          </div>
          <label style="display:flex;flex-direction:column;gap:4px">
            <span><b>POPs / OLTs / Prefixos de CTO autorizados</b> (separados por vírgula)</span>
            <input id="esc-pops" type="text" value="${esc(popsAtuais)}" placeholder="Ex.: POP-CENTRO, OLT-02, CTO-N">
          </label>
          <label style="display:flex;flex-direction:column;gap:4px">
            <span><b>Expiração da permissão</b> (opcional — técnico temporário)</span>
            <input id="esc-expira" type="date" value="${esc(expAtual)}">
          </label>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
            <label style="display:flex;flex-direction:column;gap:4px">
              <span><b>Janela Início (Zero-Touch)</b></span>
              <input id="esc-janela-ini" type="time" value="${esc(colab.janela_inicio || "")}">
            </label>
            <label style="display:flex;flex-direction:column;gap:4px">
              <span><b>Janela Fim (Zero-Touch)</b></span>
              <input id="esc-janela-fim" type="time" value="${esc(colab.janela_fim || "")}">
            </label>
          </div>
          <label style="display:flex;align-items:center;gap:8px">
            <input id="esc-titular-os" type="checkbox" ${colab.exigir_titularidade_os ? "checked" : ""}>
            <span>Exigir titularidade da O.S. no IXC para este técnico</span>
          </label>
          <label style="display:flex;align-items:center;gap:8px">
            <input id="esc-coringa-os" type="checkbox" ${colab.coringa_os ? "checked" : ""}>
            <span>Técnico Coringa (pode atender O.S. de outros técnicos)</span>
          </label>
          <div class="modal-footer" style="padding:8px 0 0;border-top:none">
            <button type="button" class="act neutral" id="btn-esc-cancelar">Cancelar</button>
            <button type="submit" class="act ok" id="btn-esc-salvar">Salvar Escopo</button>
          </div>
        </form>
      </div>
    </div>`;
  const fechar = () => fecharModalSuave(container);
  $("#btn-esc-close")?.addEventListener("click", fechar);
  $("#btn-esc-cancelar")?.addEventListener("click", fechar);
  $("#modal-escopo-bg")?.addEventListener("click", (ev) => {
    if (ev.target.id === "modal-escopo-bg") fechar();
  });
  $("#form-escopo-colab")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const servicos = Array.from(container.querySelectorAll('input[name="esc_serv"]:checked')).map((el) => el.value);
    const pops = ($("#esc-pops")?.value || "").split(",").map((s) => s.trim()).filter(Boolean);
    const expira = ($("#esc-expira")?.value || "").trim() || null;
    const btn = $("#btn-esc-salvar");
    if (btn) btn.disabled = true;
    try {
      const res = await post(`/api/colaboradores/${colab.ixc_id}/escopo`, {
        escopo_servicos: servicos,
        escopo_pops: pops,
        permissao_expira_em: expira,
        janela_inicio: ($("#esc-janela-ini")?.value || "").trim() || null,
        janela_fim: ($("#esc-janela-fim")?.value || "").trim() || null,
        exigir_titularidade_os: Boolean($("#esc-titular-os")?.checked),
        coringa_os: Boolean($("#esc-coringa-os")?.checked),
      });
      if (res && res.ok) {
        fechar();
        toast(`✅ Escopo atualizado para ${colab.nome}.`);
        colabSig = "";
        refresh();
      } else {
        toast("❌ " + ((res && res.erro) || "Falha ao salvar escopo."));
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}

async function refreshColaboradores() {
  ensureColabShell();
  // Não sobrescreve a tabela se o usuário estiver digitando na busca ou select
  if (document.activeElement && (document.activeElement.classList.contains("sel-tg") || document.activeElement.id === "input-busca-tg")) return;
  const data = await api("/api/colaboradores");
  if (!data) return;
  const sig = JSON.stringify(data);
  if (sig === colabSig) return;
  colabSig = sig;
  colabCache = data;
  drawColabTable();
}

let ultimoStatusIntegridade = null;

async function verificarIntegridadeAuditoria(silencioso = false) {
  const btn = $("#btn-verificar-integridade");
  const badge = $("#badge-integridade");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Verificando hashes...";
  }
  const res = await api("/api/auditoria/integridade");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "🔒 Verificar Integridade da Cadeia de Hashes";
  }
  if (!res) return;
  ultimoStatusIntegridade = res;
  if (badge) {
    if (res.integro) {
      badge.className = "st sem-auto";
      badge.textContent = `✔ Cadeia Íntegra (${res.total_verificados ?? 0} hashes SHA-256 verificados)`;
    } else {
      badge.className = "st sem-bloqueado";
      badge.textContent = `⛔ Falha de integridade detectada (registro #${res.falha_id ?? "?"})`;
    }
  }
  if (!silencioso) {
    toast(res.integro
      ? `Integridade confirmada: ${res.total_verificados ?? 0} registros verificados.`
      : `Alerta: falha de integridade no registro #${res.falha_id}!`);
  }
}

let auditoriaCache = [];
let audFiltroBusca = "";
let audFiltroModo = "";
let audFiltroEvento = "";

let audOcultarAuth = true;
let audApenasCriticas = false;
let audExpandedIds = new Set();

function ensureAuditoriaShell() {
  const sec = $("#tab-auditoria");
  if (!sec || sec.querySelector("#auditoria-table-wrap")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "🔒 Auditoria Imutável SHA-256",
        subtitle: "Registro criptográfico de todas as aprovações, alterações de política e acessos.",
        tab: "auditoria",
        rightHtml: `
          <button type="button" class="btn-mini neutral" id="btn-verificar-integridade">🔒 Verificar Integridade</button>
          <a class="btn-mini ok btn-link" href="/api/auditoria/csv" download="auditoria.csv">⬇ Exportar CSV</a>`,
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div class="filter-bar" id="aud-filter-bar">
      <div class="filter-chips">
        <span id="badge-integridade" class="st PROCESSANDO">🔒 Hash SHA-256 ativo</span>
        <button type="button" id="aud-btn-ocultar-auth" class="aud-toggle-chip ${audOcultarAuth ? "active" : ""}" title="Ocultar LOGIN_PAINEL e LOGOUT_PAINEL">🙈 Ocultar login/logout</button>
        <button type="button" id="aud-btn-criticas" class="aud-toggle-chip ${audApenasCriticas ? "active" : ""}" title="Exibir apenas alterações de política, escopo, permissões e modo real">⚡ Apenas críticas</button>
        <select id="aud-filtro-modo" class="sel-tg" aria-label="Filtrar modo">
          <option value="">Todos os modos</option>
          <option value="REAL">🔴 REAL</option>
          <option value="SIMULACAO">🧪 SIMULACAO</option>
        </select>
        <select id="aud-filtro-evento" class="sel-tg" aria-label="Filtrar evento">
          <option value="">Todos os eventos</option>
        </select>
      </div>
      <input type="search" id="aud-filtro-busca" class="filter-search" placeholder="🔍 Buscar ator, detalhe ou #ID…">
    </div>
    <div id="auditoria-table-wrap"></div>`;

  $("#btn-verificar-integridade")?.addEventListener("click", () => verificarIntegridadeAuditoria(false));
  $("#aud-btn-ocultar-auth")?.addEventListener("click", (e) => {
    audOcultarAuth = !audOcultarAuth;
    e.currentTarget.classList.toggle("active", audOcultarAuth);
    renderAuditoria(auditoriaCache);
  });
  $("#aud-btn-criticas")?.addEventListener("click", (e) => {
    audApenasCriticas = !audApenasCriticas;
    e.currentTarget.classList.toggle("active", audApenasCriticas);
    renderAuditoria(auditoriaCache);
  });
  $("#aud-filtro-modo")?.addEventListener("change", (e) => { audFiltroModo = e.target.value || ""; renderAuditoria(auditoriaCache); });
  $("#aud-filtro-evento")?.addEventListener("change", (e) => { audFiltroEvento = e.target.value || ""; renderAuditoria(auditoriaCache); });
  $("#aud-filtro-busca")?.addEventListener("input", (e) => { audFiltroBusca = (e.target.value || "").trim().toLowerCase(); renderAuditoria(auditoriaCache); });
  $("#auditoria-table-wrap")?.addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-aud-expand]");
    if (!tr) return;
    const aid = String(tr.dataset.audExpand || "");
    if (!aid) return;
    if (audExpandedIds.has(aid)) audExpandedIds.delete(aid);
    else audExpandedIds.add(aid);
    renderAuditoria(auditoriaCache);
  });
}

function renderAuditoria(a) {
  auditoriaCache = a || [];
  ensureAuditoriaShell();

  const badgeEl = $("#badge-integridade");
  if (badgeEl) {
    if (ultimoStatusIntegridade) {
      badgeEl.className = ultimoStatusIntegridade.integro ? "st sem-auto" : "st sem-bloqueado";
      badgeEl.textContent = ultimoStatusIntegridade.integro
        ? `✔ Cadeia Íntegra (${ultimoStatusIntegridade.total_verificados ?? 0} hashes)`
        : `⛔ Quebra detectada (#${ultimoStatusIntegridade.falha_id ?? "?"})`;
    } else {
      badgeEl.className = "st PROCESSANDO";
      badgeEl.textContent = "🔒 Hash SHA-256 ativo";
    }
  }

  // Popula opções de evento dinamicamente
  const evSel = $("#aud-filtro-evento");
  if (evSel) {
    const eventosUnicos = Array.from(new Set(auditoriaCache.map((x) => x.evento).filter(Boolean))).sort();
    const curVal = audFiltroEvento;
    evSel.innerHTML = `<option value="">Todos os eventos</option>` +
      eventosUnicos.map((ev) => `<option value="${esc(ev)}" ${ev === curVal ? "selected" : ""}>${esc(ev)}</option>`).join("");
  }

  const EVENTOS_CRITICOS = new Set([
    "ALTERACAO_MODO", "MODO_REAL", "POLITICAS_OPERACIONAIS", "ESCOPO_COLABORADOR",
    "PERMISSAO_COLABORADOR", "OVERRIDE_ELEGIBILIDADE_SBD", "REVOGACAO_AUTOMATICA_SBD",
    "HOMOLOGACAO_DESTINO_TELEGRAM", "USUARIO_PAINEL", "APROVAR_SOLICITACAO", "REJEITAR_SOLICITACAO",
  ]);

  const filtered = auditoriaCache.filter((x) => {
    const evUp = String(x.evento || "").toUpperCase();
    if (audOcultarAuth && (evUp === "LOGIN_PAINEL" || evUp === "LOGOUT_PAINEL")) return false;
    if (audApenasCriticas && !EVENTOS_CRITICOS.has(evUp) && !(x.antes_json || x.depois_json)) return false;
    if (audFiltroModo && String(x.modo || "").toUpperCase() !== audFiltroModo) return false;
    if (audFiltroEvento && String(x.evento || "") !== audFiltroEvento) return false;
    if (audFiltroBusca) {
      const hay = `${x.ator || ""} ${x.detalhe || ""} ${x.evento || ""} ${x.solicitacao_id || ""}`.toLowerCase();
      if (!hay.includes(audFiltroBusca)) return false;
    }
    return true;
  });

  const rows = [];
  filtered.forEach((x, idx) => {
    const aid = String(x.id || idx);
    const modoVal = (x.modo || "").toUpperCase();
    const modoHtml = modoVal
      ? `<span class="st ${modoVal === "REAL" ? "ERRO" : "PROCESSANDO"}">${esc(modoVal)}</span>`
      : `<span class="lbl">—</span>`;
    const temDiff = Boolean(x.antes_json || x.depois_json || x.antes || x.depois);
    const diffHtml = fmtAntesDepois(x.antes_json ?? x.antes, x.depois_json ?? x.depois) || `<span class="lbl">—</span>`;
    const hashFull = x.hash_atual || "";
    const hashShort = hashFull ? hashFull.slice(0, 10) : "—";
    const hashHtml = hashFull
      ? `<code class="hash-short" title="SHA-256: ${esc(hashFull)}">${esc(hashShort)}</code>`
      : `<span class="lbl">—</span>`;

    rows.push(`<tr ${temDiff ? `class="aud-row-expandable" data-aud-expand="${esc(aid)}" title="Clique para expandir diff"` : ""}>
      <td>${fmt(x.criado_em)}</td>
      <td><span class="st ${esc(x.evento)}">${esc(x.evento)}</span></td>
      <td>${modoHtml}</td>
      <td>${x.solicitacao_id ? "#" + x.solicitacao_id : "—"}</td>
      <td>${esc(x.ator)}</td>
      <td>${esc(x.detalhe)}</td>
      <td>${diffHtml}${temDiff ? ` <span class="lbl">${audExpandedIds.has(aid) ? "▲" : "▼"}</span>` : ""}</td>
      <td>${hashHtml}</td>
    </tr>`);

    if (temDiff && audExpandedIds.has(aid)) {
      let aObj = {};
      let dObj = {};
      try { aObj = typeof (x.antes_json ?? x.antes) === "string" ? JSON.parse(x.antes_json ?? x.antes) : (x.antes_json ?? x.antes ?? {}); } catch (_) {}
      try { dObj = typeof (x.depois_json ?? x.depois) === "string" ? JSON.parse(x.depois_json ?? x.depois) : (x.depois_json ?? x.depois ?? {}); } catch (_) {}
      const keys = Array.from(new Set([...Object.keys(aObj || {}), ...Object.keys(dObj || {})]));
      const itemsHtml = keys.length
        ? keys.map((k) => `<div class="aud-diff-item"><div class="lbl">${esc(k)}</div><div><span style="color:var(--bad)">${esc(JSON.stringify(aObj?.[k] ?? "—"))}</span> → <span style="color:var(--ok)">${esc(JSON.stringify(dObj?.[k] ?? "—"))}</span></div></div>`).join("")
        : `<div class="aud-diff-item">${diffHtml}</div>`;
      rows.push(`<tr class="aud-diff-detail"><td colspan="8"><div class="aud-diff-grid">${itemsHtml}</div></td></tr>`);
    }
  });

  const wrap = $("#auditoria-table-wrap");
  if (wrap) {
    wrap.innerHTML = table(
      ["Data", "Evento", "Modo", "Solicitação", "Ator", "Detalhe", "Antes → Depois", "Hash"],
      rows
    );
  }
  if (!ultimoStatusIntegridade) {
    verificarIntegridadeAuditoria(true);
  }
}

function abrirModalDiagnostico(sol) {
  const container = $("#modal-container");
  if (!container || !sol) return;
  const diagHtml = diagnosticoFinalHtml(sol);
  if (!diagHtml) {
    toast("Esta solicitação não possui diagnóstico da ONU registrado.");
    return;
  }
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-diag-bg">
      <div class="modal-dialog" style="max-width:780px">
        <div class="modal-header">
          <h2>🩺 Diagnóstico Final — Solicitação #${esc(sol.id)} (${esc(sol.nome_cliente || "Cliente")})</h2>
          <button type="button" class="modal-close" id="btn-diag-close">&times;</button>
        </div>
        <div class="modal-body">${diagHtml}</div>
        <div class="modal-footer">
          <button type="button" class="act neutral" id="btn-diag-fechar">Fechar</button>
        </div>
      </div>
    </div>`;
  const fechar = () => fecharModalSuave(container);
  $("#btn-diag-close").onclick = fechar;
  $("#btn-diag-fechar").onclick = fechar;
  $("#modal-diag-bg").onclick = (ev) => { if (ev.target.id === "modal-diag-bg") fechar(); };
}

let historicoCache = [];
let histFiltroStatus = "";
let histFiltroTipo = "";
let histFiltroBusca = "";

function ensureHistoricoShell() {
  const sec = $("#tab-historico");
  if (!sec || sec.querySelector("#hist-table-wrap")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "📋 Histórico de Ativações",
        subtitle: "Consulte solicitações concluídas, diagnósticos ópticos RX/TX e retome falhas parciais.",
        tab: "historico",
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div class="filter-bar" id="hist-filter-bar">
      <div class="filter-chips">
        <select id="hist-filtro-status" class="sel-tg" aria-label="Filtrar status">
          <option value="">Todos os status</option>
          <option value="CONCLUIDO">✅ Concluído</option>
          <option value="FALHA_PARCIAL">⚠️ Falha Parcial</option>
          <option value="REJEITADA">✖ Rejeitada</option>
          <option value="ERRO">❌ Erro</option>
        </select>
        <select id="hist-filtro-tipo" class="sel-tg" aria-label="Filtrar serviço">
          <option value="">Todos os serviços</option>
          <option value="instalacao">⚡ Instalação</option>
          <option value="troca_equipamento">🔧 Troca de Equipamento</option>
          <option value="mudanca_endereco">🚚 Mudança de Endereço</option>
        </select>
      </div>
      <input type="search" id="hist-filtro-busca" class="filter-search" placeholder="🔍 Buscar cliente, técnico, GPON ou CTO…">
    </div>
    <div id="hist-table-wrap"></div>`;

  $("#hist-filtro-status")?.addEventListener("change", (e) => { histFiltroStatus = e.target.value || ""; historicoSig = ""; renderHistoricoTabela(); });
  $("#hist-filtro-tipo")?.addEventListener("change", (e) => { histFiltroTipo = e.target.value || ""; historicoSig = ""; renderHistoricoTabela(); });
  $("#hist-filtro-busca")?.addEventListener("input", (e) => { histFiltroBusca = (e.target.value || "").trim().toLowerCase(); historicoSig = ""; renderHistoricoTabela(); });
}

function renderHistoricoTabela() {
  ensureHistoricoShell();
  const filtered = (historicoCache || []).filter((s) => {
    const stUp = String(s.status || "").toUpperCase();
    if (histFiltroStatus) {
      const doneSet = ["CONCLUIDO", "EXECUTADA", "SUCESSO", "CONCLUIDO_MANUAL", "CONCLUIDA_MANUAL"];
      if (histFiltroStatus === "CONCLUIDO" ? !doneSet.includes(stUp) : stUp !== histFiltroStatus) return false;
    }
    if (histFiltroTipo && String(s.tipo || "") !== histFiltroTipo) return false;
    if (histFiltroBusca) {
      const hay = `${s.id} ${s.nome_cliente || ""} ${s.tecnico_nome || ""} ${s.mac4 || ""} ${s.cto || ""} ${s.extras?.cto_operador || ""}`.toLowerCase();
      if (!hay.includes(histFiltroBusca)) return false;
    }
    return true;
  });

  const wrap = $("#hist-table-wrap");
  if (!wrap) return;
  wrap.innerHTML = table(
    ["# / Data", "Cliente & Serviço", "Técnico", "Rede", "Status", "Decisão", "Resultado & Diagnóstico"],
    filtered.map((s) => {
      const info = TIPO_UI[s.tipo] || { ico: "📡", lbl: TIPOS[s.tipo] || s.tipo, cls: "tipo-instalacao" };
      const diag = extrairDiagnostico(s);
      const ver = diag ? String(diag.veredito || "OK").toUpperCase() : "";
      const diagBtn = diag
        ? `<div style="margin-top:4px;display:flex;gap:5px;align-items:center;flex-wrap:wrap">
             <span class="st ${ver === "OK" ? "SUCESSO" : (ver === "ATENCAO" ? "PENDENTE" : "ERRO")}">${ver === "OK" ? "✅ OK" : (ver === "ATENCAO" ? "⚠️ Atenção" : "❌ Verificar")}</span>
             <button type="button" class="btn-mini pri" data-ver-diag="${s.id}">🩺 Diagnóstico</button>
           </div>`
        : "";
      const ctoVal = s.extras?.cto_operador || s.cto || "—";
      const portaVal = s.extras?.porta_operador || s.porta || "—";
      return `<tr data-sol-row="${s.id}">
        <td><b>#${s.id}</b><br><small class="lbl">${fmt(s.criado_em)}</small></td>
        <td><b>${esc(s.nome_cliente || "—")}</b><br><span class="st tipo-badge ${info.cls}" style="margin-top:3px">${info.ico} ${esc(info.lbl)}</span></td>
        <td>${esc(s.tecnico_nome || "—")}</td>
        <td><span>${esc(ctoVal)} / ${esc(portaVal)}</span><br><small class="val">${esc(s.mac4 || "—")}</small>${s.taxa ? ` · <small class="lbl">${esc(s.taxa)}</small>` : ""}</td>
        <td><span class="st ${esc(s.status)}">${esc(s.status)}</span></td>
        <td>${esc(s.decidido_por) || "—"}<br><small class="lbl">${fmt(s.decidido_em)}</small></td>
        <td>${esc(s.resultado || "")}${diagBtn}
          ${s.status === "FALHA_PARCIAL" ? `<div style="margin-top:4px"><button class="btn-mini warn-btn" data-retomar-hist="${s.id}">↻ Retomar execução</button></div>` : ""}
        </td></tr>`;
    })
  );
}

$("#tab-historico").addEventListener("click", async (e) => {
  const bDiag = e.target.closest("button[data-ver-diag]");
  if (bDiag) {
    const sol = historicoById[String(bDiag.dataset.verDiag)];
    if (sol) abrirModalDiagnostico(sol);
    return;
  }
  const b = e.target.closest("button[data-retomar-hist]");
  if (!b) return;
  const sid = b.dataset.retomarHist;
  const solSnapshot = historicoById[String(sid)] || null;
  b.disabled = true;
  const res = await post(`/api/solicitacoes/${sid}/retomar`, {});
  if (res && res.ok) {
    toast(res.resultado || `Solicitação #${sid} retomada com sucesso.`);
    if (res.diagnostico) registrarDiagnosticoRecente(sid, solSnapshot, res.diagnostico, res.resultado || "");
  } else {
    toast("Erro ao retomar: " + (res?.erro || "falha"));
    b.disabled = false;
  }
  pendSig = "";
  refresh();
});

// ==========================================================
// Aba Templates Editáveis (Admin)
// ==========================================================
let tplCache = null;
let tplTipoAtual = "instalacao";

async function renderTemplatesTab(forcar = false) {
  const sec = $("#tab-templates");
  if (!sec) return;
  if (!forcar && sec.querySelector("#tpl-editor-box")) return;
  if (!tplCache || forcar) {
    if (!sec.querySelector("#tpl-editor-box")) {
      sec.innerHTML = `<div class="card"><div class="empty">⏳ Carregando editor de templates…</div></div>`;
    }
    try {
      tplCache = await api("/api/templates");
    } catch (e) {
      tplCache = { ok: false, erro: String(e?.message || e) };
    }
  }
  if (!tplCache || !tplCache.servicos) {
    const motivo = tplCache?.erro || "Endpoint /api/templates não retornou serviços.";
    sec.innerHTML = `
      <div class="card">
        <div class="alert bad-alert">✖ Não foi possível carregar os templates: ${esc(motivo)}</div>
        <div class="card-subline" style="margin:8px 0">Se o servidor web já estava rodando antes da atualização, reinicie o bot/painel e clique em recarregar.</div>
        <button type="button" class="act ok" id="btn-tpl-retry">↻ Tentar novamente</button>
      </div>`;
    const retryBtn = $("#btn-tpl-retry");
    if (retryBtn) retryBtn.onclick = () => { tplCache = null; renderTemplatesTab(true); };
    return;
  }

  const servicos = tplCache.servicos;
  const variaveis = tplCache.variaveis || [];
  if (!servicos[tplTipoAtual]) tplTipoAtual = Object.keys(servicos)[0];
  const cfg = servicos[tplTipoAtual] || {};
  const obrs = new Set(cfg.campos_obrigatorios || []);

  const servOpts = Object.entries(servicos).map(([k, v]) =>
    `<option value="${esc(k)}" ${k === tplTipoAtual ? "selected" : ""}>${esc(v.rotulo || k)} ${v.habilitado ? "✔" : "(desativado)"}</option>`
  ).join("");

  const varChips = variaveis.map((v) =>
    `<button type="button" class="tpl-var-chip" data-insert-var="${esc(v.token)}" title="${esc(v.dica)}">${esc(v.token)} <small>${esc(v.rotulo)}</small></button>`
  ).join("");

  const obrChecks = [
    ["nome", "Nome do Cliente"],
    ["cto", "CTO / Caixa"],
    ["porta", "Porta FTTH"],
    ["mac4", "GPON / MAC (4 dígitos)"],
    ["taxa", "Taxa / Pagamento"],
  ].map(([k, lbl]) =>
    `<label class="tpl-chk"><input type="checkbox" class="tpl-obr" value="${k}" ${obrs.has(k) ? "checked" : ""}> ${esc(lbl)}</label>`
  ).join("");

  const tplTexto = cfg.template || "{servico}\n\n{nome}\n\nCTO: {cto}\nPorta: {porta}\nMac: {mac4}\nTaxa: {taxa}";

let tplSubTab = "editor";

function applyTplSubTab() {
  const sec = $("#tab-templates");
  if (!sec) return;
  const panes = {
    editor: $("#tpl-pane-editor"),
    propostas: $("#tpl-pane-propostas"),
    regras: $("#tpl-pane-regras"),
  };
  Object.entries(panes).forEach(([k, el]) => {
    if (el) el.hidden = tplSubTab !== k;
  });
  sec.querySelectorAll("button[data-tpl-subtab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.tplSubtab === tplSubTab));
}

  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "🧩 Modelos &amp; Conhecimento",
        subtitle: "Edite padrões de mensagem, teste leituras ao vivo com semáforo e gerencie regras aprendidas.",
        tab: "templates",
      })
    : "";

  sec.innerHTML = `
    ${headHtml}
    <div id="tpl-dirty-bar" class="dirty-state-bar" hidden>
      <span>⚠️ Existem alterações não salvas no editor de template.</span>
    </div>
    <div class="subtabs-bar" id="tpl-subtabs" role="tablist" aria-label="Seções de Modelos">
      <button type="button" class="subtab-btn active" data-tpl-subtab="editor">📝 Editor &amp; Teste ao Vivo</button>
      <button type="button" class="subtab-btn" data-tpl-subtab="propostas">📥 Propostas &amp; Amostras</button>
      <button type="button" class="subtab-btn" data-tpl-subtab="regras">📚 Regras Ativas &amp; Versões</button>
    </div>

    <div id="tpl-pane-editor">
    <div id="tpl-editor-box" class="tpl-grid">
      <div class="card">
        <div class="tpl-head">
          <h2>📝 Editor de Template Editável</h2>
          <select id="tpl-servico-sel" class="sel-tg">${servOpts}</select>
        </div>

        <div class="tpl-meta-row">
          <label>Rótulo do serviço
            <input type="text" id="tpl-rotulo" value="${esc(cfg.rotulo || tplTipoAtual)}">
          </label>
          <label class="tpl-chk" style="align-self:end;padding-bottom:6px">
            <input type="checkbox" id="tpl-habilitado" ${cfg.habilitado ? "checked" : ""}> Serviço habilitado no bot
          </label>
        </div>

        <div class="lbl" style="margin:10px 0 6px">Clique para inserir variável no modelo:</div>
        <div class="tpl-vars">${varChips}</div>

        <label class="lbl" style="display:block;margin:10px 0 4px">Modelo da mensagem (aceita {variavel} ou rótulos customizados como "Caixa: {cto}")</label>
        <textarea id="tpl-textarea" class="tpl-area" rows="9">${esc(tplTexto)}</textarea>

        <div class="tpl-meta-row" style="margin-top:10px">
          <label style="flex:1">Palavras-chave de detecção (separadas por vírgula)
            <input type="text" id="tpl-keywords" value="${esc((cfg.palavras_chave || []).join(", "))}">
          </label>
        </div>

        <div class="lbl" style="margin:10px 0 6px">Campos obrigatórios</div>
        <div class="tpl-obrs">${obrChecks}</div>

        <div class="card-actions" style="margin-top:14px">
          <button type="button" class="act ok" id="btn-tpl-salvar">💾 Salvar Template</button>
          <button type="button" class="act neutral" id="btn-tpl-copiar">📋 Copiar modelo p/ Telegram</button>
        </div>
      </div>

      <div class="card">
        <h2 style="font-size:15px;margin:0 0 8px">🧪 Testar Reconhecimento ao Vivo</h2>
        <div class="card-subline" style="margin-bottom:10px">Cole uma mensagem real (mesmo com erros de digitação, ID no topo ou observação) para ver o parser + Base de Conhecimento em ação.</div>
        <textarea id="tpl-test-input" class="tpl-area" rows="8" placeholder="Ex.:&#10;1001&#10;Cliente Exemplo&#10;&#10;Mudança de endereço&#10;&#10;Observação; será necessário trocar o equipamento devido o antigo aparelho está piscando Los&#10;&#10;CTO: 7&#10;PORTA: 14&#10;Mac: D9.08&#10;Forma de pagamento: Débito"></textarea>
        <div class="card-actions" style="margin-top:10px">
          <button type="button" class="act ok" id="btn-tpl-testar">▶ Testar Parser</button>
<button type="button" class="act pri" id="btn-tpl-simular-decisao" title="Simular decisão completa (Parser → Escopo → Geo-CTO → Motor de Regras) sem gravar no IXC">🔬 Simular Decisão (Dry-Run)</button>
          <button type="button" class="act neutral" id="btn-tpl-preencher-ex">✨ Preencher exemplo</button>
          <button type="button" class="act neutral" id="btn-tpl-preencher-exemplo-obs" title="Preencher cenário de campo com ID no topo e observação">🛡️ Exemplo ID + Obs</button>
        </div>
        <div id="tpl-test-output" style="margin-top:12px"></div>
      </div>
    </div>
    </div>

    <div id="tpl-pane-propostas" hidden>
      <div id="tpl-learning-wrap" class="card">
        <div class="tpl-head">
          <div>
            <h2>📥 Amostras &amp; Propostas aguardando aprovação</h2>
            <div class="card-subline">Ciclo <code>OBSERVADA → PROPOSTA → CONFIRMADA</code> com Shadow Replay no histórico real e sem PII.</div>
          </div>
          <div id="learn-kpis" class="adm-kpis"></div>
        </div>
        <div class="kb-toolbar-bar">
          <div class="kb-toolbar-group">
            <span class="lbl">Filtrar estágio:</span>
            <select id="learn-filtro-estagio" class="sel-tg">
              <option value="TODOS">Todas pendentes</option>
              <option value="PROPOSTA">💡 Propostas prontas</option>
              <option value="PROPOSTA_LLM">🤖 Propostas da IA</option>
              <option value="OBSERVADA">👁️ Observadas</option>
            </select>
            <span id="learn-llm-pill" class="kb-airgap-seal">🔒 Air-Gap · DB Isolado</span>
          </div>
        </div>
        <div id="learn-amostras-list"><div class="empty" style="padding:16px">Carregando…</div></div>
      </div>
    </div>

    <div id="tpl-pane-regras" hidden>
      <div class="card">
        <div class="tpl-head">
          <div>
            <h2>📚 Regras Ativas, Ensino Manual &amp; Versões</h2>
            <div class="card-subline">Ensine sinônimos com simulação de impacto, acompanhe telemetria ou faça rollback em 1 clique.</div>
          </div>
          <div class="kb-toolbar-group">
            <button type="button" class="btn-mini pri" id="btn-kb-exportar" title="Baixar backup JSON da Base de Conhecimento (sem dados pessoais)">⬇ Exportar Base</button>
            <button type="button" class="btn-mini neutral" id="btn-kb-importar" title="Importar arquivo JSON da Base de Conhecimento">⬆ Importar Base</button>
            <input type="file" id="inp-kb-importar-file" accept=".json,application/json" hidden>
          </div>
        </div>

        <div class="subcard" style="margin-bottom:12px">
          <h3>➕ Ensinar nova regra manualmente</h3>
          <div class="learn-form-row">
            <select id="learn-manual-tipo" class="sel-tg">
              <option value="sinonimo_rotulo">Rótulo (ex.: forma de pagamento → taxa)</option>
              <option value="sinonimo_servico">Serviço (ex.: subir onu → instalacao)</option>
              <option value="alias_taxa">Taxa (ex.: sem taxa → isento)</option>
              <option value="gatilho_troca_ont">Gatilho de Troca (Obs) (ex.: piscando los)</option>
              <option value="alias_caixa_ftth">Apelido de Caixa FTTH (ex.: cdoi rack → 1371)</option>
              <option value="ignorar_ruido">Ignorar Ruído (conversa comum)</option>
            </select>
            <input type="text" id="learn-manual-origem" placeholder="Termo de origem (ex.: piscando los, cdoi rack, cxa)">
            <input type="text" id="learn-manual-destino" placeholder="Destino (ex.: cto, instalacao, 1371 — opc. em gatilho/ruído)">
            <button type="button" class="btn-mini pri" id="btn-learn-manual-simular">🧪 Simular Impacto (Shadow Replay)</button>
            <button type="button" class="act ok" id="btn-learn-manual-salvar">✔ Aprender Regra</button>
          </div>
          <div id="learn-manual-sim-out"></div>
        </div>

        <div class="tpl-grid">
          <div class="subcard">
            <h3>📚 Regras ativas &amp; Telemetria de Uso</h3>
            <div id="learn-regras-list"><div class="empty" style="padding:16px">Carregando…</div></div>
          </div>
          <div class="subcard">
            <h3>🕒 Versões da Base (Rollback em 1 clique)</h3>
            <div id="learn-versoes-list"><div class="empty" style="padding:12px">Carregando versões…</div></div>
          </div>
        </div>
      </div>
    </div>
  `;

  $("#tpl-subtabs")?.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tpl-subtab]");
    if (!b) return;
    tplSubTab = b.dataset.tplSubtab || "editor";
    applyTplSubTab();
  });
  applyTplSubTab();

  $("#tpl-servico-sel").onchange = (e) => {
    tplTipoAtual = e.target.value;
    renderTemplatesTab(true);
  };

  sec.querySelectorAll(".tpl-var-chip").forEach((btn) => {
    btn.onclick = () => {
      const ta = $("#tpl-textarea");
      const token = btn.dataset.insertVar || "";
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      ta.value = ta.value.slice(0, start) + token + ta.value.slice(end);
      ta.focus();
      ta.setSelectionRange(start + token.length, start + token.length);
    };
  });

  $("#btn-tpl-copiar").onclick = async (e) => {
    const rotulo = ($("#tpl-rotulo")?.value || tplTipoAtual).trim();
    const modelo = ($("#tpl-textarea")?.value || "").replace(/\{servi[cç]o[^{}]*\}/gi, rotulo);
    await copiarTexto(modelo, e.currentTarget);
  };

  $("#btn-tpl-salvar").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const obrsSel = Array.from(sec.querySelectorAll(".tpl-obr:checked")).map((c) => c.value);
    const payload = {
      rotulo: ($("#tpl-rotulo")?.value || "").trim(),
      habilitado: Boolean($("#tpl-habilitado")?.checked),
      template: $("#tpl-textarea")?.value || "",
      palavras_chave: $("#tpl-keywords")?.value || "",
      campos_obrigatorios: obrsSel,
    };
    const res = await post(`/api/templates/${encodeURIComponent(tplTipoAtual)}`, payload);
    btn.disabled = false;
    if (res && res.ok) {
      setDirtyState("templates", false);
      toast(`✅ Template '${payload.rotulo}' salvo e ativo no bot!`);
      tplCache = null;
      await renderTemplatesTab(true);
    } else {
      toast("Erro ao salvar template: " + (res?.erro || "falha"));
    }
  };

  $("#tpl-editor-box")?.addEventListener("input", () => setDirtyState("templates", true));
  $("#tpl-editor-box")?.addEventListener("change", (ev) => {
    if (ev.target && ev.target.id === "tpl-servico-sel") return;
    setDirtyState("templates", true);
  });

  $("#btn-tpl-preencher-ex").onclick = () => {
    const rotulo = ($("#tpl-rotulo")?.value || "Instalação").trim();
    const exTxt = ($("#tpl-textarea")?.value || "")
      .replace(/\{servi[cç]o[^{}]*\}/gi, rotulo)
      .replace(/\{nome[^{}]*\}/gi, "João Pedro Ferreira")
      .replace(/\{cto[^{}]*\}/gi, "54")
      .replace(/\{porta[^{}]*\}/gi, "14")
      .replace(/\{mac4_antigo[^{}]*\}/gi, "1122")
      .replace(/\{mac4[^{}]*\}/gi, "E6C0")
      .replace(/\{taxa[^{}]*\}/gi, "isento")
      .replace(/\{endereco[^{}]*\}/gi, "Rua das Flores, 120")
      .replace(/\{patrimonio[^{}]*\}/gi, "PAT-9981");
    $("#tpl-test-input").value = exTxt;
  };

  $("#btn-tpl-preencher-exemplo-obs").onclick = () => {
    $("#tpl-test-input").value = [
      "1001",
      "Cliente Teste Blindagem",
      "",
      "Mudança de endereço",
      "",
      "Observação; será necessário trocar o equipamento devido o antigo aparelho está piscando Los",
      "",
      "CTO: 7",
      "PORTA: 14",
      "Mac: D9.08",
      "Forma de pagamento: Débito",
    ].join("\n");
  };

  $("#btn-tpl-simular-decisao")?.addEventListener("click", async () => {
    const texto = $("#tpl-test-input")?.value || "";
    const out = $("#tpl-test-output");
    if (out) out.innerHTML = `<div class="alert info">🔬 Executando simulação ponta-a-ponta (Dry-Run)…</div>`;
    const res = await post("/api/aprendizado/simular-decisao", { texto });
    if (!res || !res.ok) {
      if (out) out.innerHTML = `<div class="alert bad-alert">✖ ${esc(res?.erro || "Falha na simulação.")}</div>`;
      return;
    }
    const cls = res.cor === "ok" ? "info" : (res.cor === "warn" ? "warn" : "bad-alert");
    const etapasHtml = (res.etapas || []).map((et) =>
      `<li><b>${esc(et.etapa)}:</b> [${esc(et.status)}] ${esc(et.detalhe)}</li>`
    ).join("");
    if (out) {
      out.innerHTML = `
        <div class="alert ${cls}">
          <b>Veredito Dry-Run:</b> ${esc(res.veredito)}
          <ul style="margin:6px 0 0 18px;padding:0;font-size:12px">${etapasHtml}</ul>
        </div>`;
    }
  });

  $("#btn-tpl-testar").onclick = async () => {
    const texto = $("#tpl-test-input")?.value || "";
    const out = $("#tpl-test-output");
    out.innerHTML = `<div class="alert info">⏳ Testando…</div>`;
    const res = await post("/api/templates/testar", { texto });
    if (!res || !res.reconhecido) {
      const sug = res?.sugestao_aprendizado?.sugestao;
      const sugHtml = sug && sug.origem
        ? `<div class="alert warn" style="margin-top:8px">💡 Sugestão detectada: <b>${esc(sug.descricao)}</b>
            <button type="button" class="btn-mini ok" id="btn-tpl-ensinar-sug" style="margin-left:8px">🧠 Ensinar agora</button>
          </div>`
        : "";
      out.innerHTML = `<div class="alert bad-alert">✖ ${esc(res?.erro || "Mensagem não reconhecida.")}</div>${sugHtml}`;
      const btnSug = $("#btn-tpl-ensinar-sug");
      if (btnSug && sug) {
        btnSug.onclick = async () => {
          const r = await post("/api/aprendizado/aprender", {
            tipo_regra: sug.tipo_regra,
            origem: sug.origem,
            destino: sug.destino,
            exemplo_texto: texto,
          });
          if (r && r.ok) {
            toast(`🧠 Regra aprendida! Testando novamente…`);
            await refreshAprendizado();
            $("#btn-tpl-testar").click();
          } else {
            toast("✖ " + (r?.erro || "Falha ao aprender regra."));
          }
        };
      }
      return;
    }
    const d = res.dados || {};
    const extrasStr = d.extras && Object.keys(d.extras).length
      ? Object.entries(d.extras).map(([k, v]) => `${k}=${v}`).join(" · ")
      : "—";
    const confPct = Math.round((typeof d.confianca === "number" ? d.confianca : 1) * 100);
    const nivel = String(d.nivel_confianca || ((d.faltando || []).length ? "incompleto" : "confiavel"));
    const alertas = Array.isArray(d.alertas) ? d.alertas : [];
    const corrHtml = (d.correcoes || []).length
      ? `<div class="alert info">🧠 Correções automáticas aplicadas (${confPct}%): ${esc(d.correcoes.join(" · "))}</div>`
      : "";
    let statusBanner = "";
    if ((d.faltando || []).length) {
      statusBanner = `<div class="alert bad-alert">🔴 Campos obrigatórios faltando: ${esc(d.faltando.join(", "))} (Confiança: ${confPct}% · entrará em 🛡️ Revisão Assistida se política ativa)</div>`;
    } else if (nivel === "incompleto") {
      statusBanner = `<div class="alert bad-alert">🔴 Inconsistência detectada nos dados — bloqueado para conferência (Confiança: ${confPct}%)</div>`;
    } else if (nivel === "revisao" || alertas.length) {
      statusBanner = `<div class="alert warn">🟡 Revisão humana recomendada — campos lidos, mas há pontos de atenção (Confiança: ${confPct}%)</div>`;
    } else {
      statusBanner = `<div class="alert info">🟢 Leitura confiável — todos os campos obrigatórios validados sem alertas (Confiança: ${confPct}%)</div>`;
    }
    const alertasHtml = alertas.length
      ? `<div class="alert warn" style="margin-top:6px"><b>Pontos de atenção:</b><ul style="margin:6px 0 0 18px;padding:0">${alertas.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div>`
      : "";
    out.innerHTML = `
      ${statusBanner}
      ${alertasHtml}
      ${corrHtml}
      <div class="chips-bar">
        <div class="chip"><span class="chip-k">Serviço</span><span class="chip-v">${esc(d.rotulo)}</span></div>
        <div class="chip"><span class="chip-k">Cliente</span><span class="chip-v">${esc(d.nome || "—")}</span></div>
        <div class="chip"><span class="chip-k">ID Topo</span><span class="chip-v">${esc(d.extras?.id_cliente_msg || "—")}</span></div>
        <div class="chip"><span class="chip-k">CTO</span><span class="chip-v">${esc(d.cto || "—")}</span></div>
        <div class="chip"><span class="chip-k">Porta</span><span class="chip-v">${esc(d.porta || "—")}</span></div>
        <div class="chip"><span class="chip-k">MAC4</span><span class="chip-v">${esc(d.mac4 || "—")}</span></div>
        <div class="chip"><span class="chip-k">Taxa</span><span class="chip-v">${esc(d.taxa || "—")}</span></div>
        <div class="chip"><span class="chip-k">Extras</span><span class="chip-v">${esc(extrasStr)}</span></div>
      </div>`;
  };

  $("#learn-filtro-estagio").onchange = () => refreshAprendizado();

  const selManualTipo = $("#learn-manual-tipo");
  const inpManualDest = $("#learn-manual-destino");
  if (selManualTipo && inpManualDest) {
    selManualTipo.onchange = () => {
      const t = selManualTipo.value;
      if (t === "gatilho_troca_ont") inpManualDest.placeholder = "Opcional (automático: troca_ont)";
      else if (t === "ignorar_ruido") inpManualDest.placeholder = "Opcional (automático: ruido)";
      else if (t === "alias_caixa_ftth") inpManualDest.placeholder = "ID da Caixa FTTH no IXC (ex.: 1371)";
      else inpManualDest.placeholder = "Destino (ex.: cto, porta, mac4, instalacao, isento)";
    };
  }

  $("#btn-learn-manual-simular").onclick = async (ev) => {
    const btn = ev.currentTarget;
    const out = $("#learn-manual-sim-out");
    const tipo_regra = $("#learn-manual-tipo")?.value || "sinonimo_rotulo";
    const origem = ($("#learn-manual-origem")?.value || "").trim();
    const destino = ($("#learn-manual-destino")?.value || "").trim();
    if (!origem) {
      toast("Informe o termo de origem para simular no Shadow Replay.");
      return;
    }
    btn.disabled = true;
    btn.textContent = "⏳ Simulando…";
    try {
      const res = await post("/api/aprendizado/simular", { tipo_regra, origem, destino });
      if (out) out.innerHTML = formatarResultadoSimulacaoHtml(res);
    } finally {
      btn.disabled = false;
      btn.textContent = "🧪 Simular Impacto (Shadow Replay)";
    }
  };

  $("#btn-learn-manual-salvar").onclick = async () => {
    const tipo_regra = $("#learn-manual-tipo")?.value || "sinonimo_rotulo";
    const origem = ($("#learn-manual-origem")?.value || "").trim();
    const destino = ($("#learn-manual-destino")?.value || "").trim();
    const res = await post("/api/aprendizado/aprender", { tipo_regra, origem, destino });
    if (res && res.ok) {
      toast(`🧠 Regra aprendida e validada (${res.regressao?.total_casos || 0} casos OK)!`);
      $("#learn-manual-origem").value = "";
      $("#learn-manual-destino").value = "";
      const out = $("#learn-manual-sim-out");
      if (out) out.innerHTML = "";
      await refreshAprendizado();
    } else {
      toast("✖ " + (res?.erro || "Erro ao salvar regra."));
    }
  };

  $("#btn-kb-exportar").onclick = async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const res = await api("/api/aprendizado/exportar");
      if (!res || !res.ok) {
        toast("✖ " + (res?.erro || "Não foi possível exportar a Base de Conhecimento."));
        return;
      }
      const blob = new Blob([JSON.stringify(res, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const stamp = new Date().toISOString().slice(0, 10);
      a.href = url;
      a.download = `knowledge_base_${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      toast("⬇ Base de Conhecimento exportada (JSON sem dados pessoais)!");
    } finally {
      btn.disabled = false;
    }
  };

  const inpImport = $("#inp-kb-importar-file");
  $("#btn-kb-importar").onclick = () => {
    if (inpImport) {
      inpImport.value = "";
      inpImport.click();
    }
  };
  if (inpImport) {
    inpImport.onchange = async () => {
      const file = inpImport.files?.[0];
      if (!file) return;
      try {
        const rawTxt = await file.text();
        const parsed = JSON.parse(rawTxt);
        if (!confirm(`Importar Base de Conhecimento do arquivo "${file.name}"? Um snapshot de versão será salvo automaticamente antes da importação.`)) {
          return;
        }
        const res = await post("/api/aprendizado/importar", parsed);
        if (res && res.ok) {
          toast("✅ Base de Conhecimento importada com sucesso!");
          await refreshAprendizado();
        } else {
          toast("✖ Erro ao importar base: " + (res?.erro || "arquivo inválido"));
        }
      } catch (err) {
        toast("✖ Arquivo JSON inválido: " + String(err?.message || err));
      }
    };
  }

  await refreshAprendizado();
}

const TIPO_REGRA_LBL = {
  sinonimo_rotulo: "Rótulo",
  sinonimo_servico: "Serviço",
  alias_taxa: "Taxa",
  gatilho_troca_ont: "Gatilho de Troca (Obs)",
  alias_caixa_ftth: "Apelido de Caixa FTTH",
  ignorar_ruido: "Ignorar Ruído",
};

function formatarResultadoSimulacaoHtml(res) {
  if (!res || !res.ok || !res.simulacao) {
    return `<div class="learn-sim-result sim-bad">✖ ${esc(res?.erro || "Falha ao executar Shadow Replay.")}</div>`;
  }
  const s = res.simulacao;
  const regList = Array.isArray(s.regressoes) ? s.regressoes : (Array.isArray(s.falhas) ? s.falhas : []);
  const regCnt = typeof s.regressoes === "number" ? s.regressoes : regList.length;
  const rec = Number(s.recuperadas_do_historico || 0);
  const tot = Number(s.total_casos || 0);
  if (s.aprovado) {
    const exRec = (s.exemplos_recuperados || []).length
      ? `<div class="meta" style="margin-top:4px">Exemplos recuperados: ${s.exemplos_recuperados.slice(0, 2).map((x) => `<code>${esc(String(x).slice(0, 60))}</code>`).join(" · ")}</div>`
      : "";
    return `<div class="learn-sim-result sim-ok">✔ <b>Shadow Replay aprovado:</b> ${tot} casos Golden validados · <b>${rec}</b> mensagem(ns) do histórico seriam recuperadas · <b>0 regressões</b>.${exRec}</div>`;
  }
  return `<div class="learn-sim-result sim-bad">⛔ <b>Bloqueado por regressão (${regCnt}):</b> ${esc(regList.join(" | ") || "Quebra detectada no Golden Corpus.")}</div>`;
}

function estagioBadgeAmostraHtml(a) {
  const est = String(a?.estagio || "OBSERVADA").toUpperCase();
  if (est === "PROPOSTA_LLM") return `<span class="st st-estagio-llm">🤖 PROPOSTA IA</span>`;
  if (est === "PROPOSTA") return `<span class="st st-estagio-proposta">💡 PROPOSTA</span>`;
  return `<span class="st st-estagio-obs">👁️ OBSERVADA</span>`;
}

function tipoRegraOptionsHtml(selectedVal) {
  const opts = [
    ["sinonimo_rotulo", "Rótulo"],
    ["sinonimo_servico", "Serviço"],
    ["alias_taxa", "Taxa"],
    ["gatilho_troca_ont", "Gatilho de Troca (Obs)"],
    ["alias_caixa_ftth", "Apelido de Caixa FTTH"],
    ["ignorar_ruido", "Ignorar Ruído"],
  ];
  return opts.map(([val, lbl]) =>
    `<option value="${val}" ${selectedVal === val ? "selected" : ""}>${lbl}</option>`
  ).join("");
}

function formatarProviderKbLlm(providerRaw) {
  const p = String(providerRaw || "off").trim().toLowerCase();
  if (p === "ollama") return "Ollama Local";
  if (p === "openai_compat") return "OpenAI-Compat";
  return "Desligado (100% Determinístico)";
}

async function refreshAprendizado() {
  const kpiEl = $("#learn-kpis");
  const amEl = $("#learn-amostras-list");
  const rgEl = $("#learn-regras-list");
  const verEl = $("#learn-versoes-list");
  if (!amEl || !rgEl) return;

  const estFiltro = $("#learn-filtro-estagio")?.value || "TODOS";
  const url = `/api/aprendizado?status=PENDENTE${estFiltro && estFiltro !== "TODOS" ? `&estagio=${encodeURIComponent(estFiltro)}` : ""}`;
  const data = await api(url);
  if (!data || !data.ok) return;

  const llmSt = data.llm_status || null;
  const llmAtiva = Boolean(llmSt && (llmSt.habilitado || (llmSt.provider && String(llmSt.provider).toLowerCase() !== "off")));
  const pillLlm = $("#learn-llm-pill");
  if (pillLlm) {
    pillLlm.textContent = llmAtiva
      ? `🧠 IA Isolada Ativa (${formatarProviderKbLlm(llmSt.provider)} · PII Anonimizado)`
      : `🔒 Air-Gap · Motor 100% Determinístico`;
  }

  const m = data.metricas || {};
  if (kpiEl) {
    kpiEl.innerHTML = `
      <span class="st PENDENTE">Pendentes: ${m.amostras_pendentes || 0}</span>
      <span class="st SUCESSO">Regras ativas: ${m.regras_ativas || 0}</span>
      <span class="st" style="background:#1e3a8a;color:#bfdbfe">Aprendidas: ${m.amostras_aprendidas || 0}</span>
    `;
  }

  const amostras = data.amostras || [];
  if (!amostras.length) {
    amEl.innerHTML = `<div class="empty" style="padding:18px">Nenhuma amostra neste filtro. O parser e a Base de Conhecimento estão cobrindo tudo!</div>`;
  } else {
    amEl.innerHTML = amostras.map((a) => {
      const sug = a.sugestao || {};
      let impObj = a.impacto || null;
      if (!impObj && typeof a.impacto_json === "string" && a.impacto_json.trim().startsWith("{")) {
        try { impObj = JSON.parse(a.impacto_json); } catch (_) { impObj = null; }
      }
      const impPreHtml = impObj && typeof impObj === "object" && ("aprovado" in impObj || "recuperadas_do_historico" in impObj)
        ? formatarResultadoSimulacaoHtml({ ok: true, simulacao: impObj })
        : "";
      const feedbackBadge = a.origem_feedback === "correcao_operador"
        ? `<span class="st" style="background:#0f766e;color:#ccfbf1">✏️ Correção no Card</span>`
        : "";

      return `
        <div class="learn-sample" data-amostra-id="${a.id}">
          <div class="learn-sample-head">
            <div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap">
              ${estagioBadgeAmostraHtml(a)}
              ${feedbackBadge}
              <span class="st PENDENTE">${esc(a.motivo)}</span>
            </div>
            <span class="meta">${esc(a.autor || "Técnico")} · <b>${a.ocorrencias || 1}x</b></span>
          </div>
          <pre class="learn-sample-txt">${esc(a.texto)}</pre>
          ${sug.descricao ? `<div class="meta" style="margin-bottom:6px;color:#93c5fd">Sugestão: <b>${esc(sug.descricao)}</b></div>` : ""}
          <div class="learn-sample-controls">
            <select class="sel-tg learn-a-tipo">${tipoRegraOptionsHtml(sug.tipo_regra || "sinonimo_rotulo")}</select>
            <input type="text" class="learn-a-origem" placeholder="Termo" value="${esc(sug.origem || "")}">
            <input type="text" class="learn-a-destino" placeholder="Destino" value="${esc(sug.destino || "")}">
            <button type="button" class="btn-mini pri btn-learn-simular" title="Executar Shadow Replay contra Golden Corpus + últimas 100 mensagens">🧪 Simular Impacto (Shadow Replay)</button>
            ${llmAtiva ? `<button type="button" class="btn-mini neutral btn-learn-ia" title="Analisar amostra anonimizada com IA isolada">🧠 Pedir sugestão da IA</button>` : ""}
            <button type="button" class="btn-mini ok btn-learn-aprovar">✔ Aprender</button>
            <button type="button" class="btn-mini neutral btn-learn-ignorar" title="Descartar amostra">✖</button>
          </div>
          <div class="learn-sample-sim-out">${impPreHtml}</div>
        </div>`;
    }).join("");

    amEl.querySelectorAll(".btn-learn-simular").forEach((btn) => {
      btn.onclick = async () => {
        const box = btn.closest(".learn-sample");
        const out = box.querySelector(".learn-sample-sim-out");
        const tipo_regra = box.querySelector(".learn-a-tipo").value;
        const origem = box.querySelector(".learn-a-origem").value.trim();
        const destino = box.querySelector(".learn-a-destino").value.trim();
        if (!origem) {
          toast("Preencha o termo de origem para simular o impacto.");
          return;
        }
        btn.disabled = true;
        const origTxt = btn.textContent;
        btn.textContent = "⏳ Simulando…";
        try {
          const res = await post("/api/aprendizado/simular", { tipo_regra, origem, destino });
          if (out) out.innerHTML = formatarResultadoSimulacaoHtml(res);
        } finally {
          btn.disabled = false;
          btn.textContent = origTxt;
        }
      };
    });

    amEl.querySelectorAll(".btn-learn-ia").forEach((btn) => {
      btn.onclick = async () => {
        const box = btn.closest(".learn-sample");
        const id = Number(box.dataset.amostraId);
        btn.disabled = true;
        const origTxt = btn.textContent;
        btn.textContent = "⏳ Consultando IA…";
        try {
          const res = await post(`/api/aprendizado/llm/analisar/${id}`, {});
          if (res && res.ok) {
            toast("🤖 Sugestão da IA gerada (anonimizada + validada em Shadow Replay)!");
            await refreshAprendizado();
          } else {
            toast("⚠ " + (res?.erro || "IA não retornou proposta válida para esta amostra."));
          }
        } finally {
          btn.disabled = false;
          btn.textContent = origTxt;
        }
      };
    });

    amEl.querySelectorAll(".btn-learn-aprovar").forEach((btn) => {
      btn.onclick = async () => {
        const box = btn.closest(".learn-sample");
        const id = Number(box.dataset.amostraId);
        const res = await post("/api/aprendizado/aprender", {
          amostra_id: id,
          tipo_regra: box.querySelector(".learn-a-tipo").value,
          origem: box.querySelector(".learn-a-origem").value.trim(),
          destino: box.querySelector(".learn-a-destino").value.trim(),
          exemplo_texto: box.querySelector(".learn-sample-txt").textContent,
        });
        if (res && res.ok) {
          toast("🧠 Regra aprendida e ativada na Base de Conhecimento!");
          await refreshAprendizado();
        } else {
          toast("✖ " + (res?.erro || "Erro ao aprender regra."));
        }
      };
    });

    amEl.querySelectorAll(".btn-learn-ignorar").forEach((btn) => {
      btn.onclick = async () => {
        const box = btn.closest(".learn-sample");
        const id = Number(box.dataset.amostraId);
        await post(`/api/aprendizado/amostras/${id}/ignorar`, {});
        toast("Amostra ignorada.");
        await refreshAprendizado();
      };
    });
  }

  const regras = data.regras || [];
  if (!regras.length) {
    rgEl.innerHTML = `<div class="empty" style="padding:18px">Nenhuma regra customizada ainda. O motor fuzzy já corrige erros comuns automaticamente.</div>`;
  } else {
    rgEl.innerHTML = table(
      ["Tipo", "Termo", "Destino", "Uso", "Status", "Ações"],
      regras.map((r) => {
        const usos = Number(r.usos || 0);
        const corr = Number(r.correcoes_apos_uso || 0);
        const degradada = usos >= 2 && (corr / usos) > 0.2;
        const usoHtml = `<span class="regra-uso-pill ${degradada ? "regra-uso-warn" : ""}" title="${corr ? `${corr} correção(ões) posterior(es)` : "Zero retrabalho registrado"}">${usos}x${degradada ? " ⚠" : ""}</span>`;
        const srcTag = r.origem_criacao === "llm" ? ` <small class="lbl" title="Sugerida pela IA e aprovada por humano">🤖</small>` : "";
        return `
        <tr>
          <td><span class="st" style="background:#334155">${esc(TIPO_REGRA_LBL[r.tipo_regra] || r.tipo_regra)}</span>${srcTag}</td>
          <td class="val">${esc(r.origem)}</td>
          <td class="val">${esc(r.destino || "—")}</td>
          <td>${usoHtml}</td>
          <td><span class="st ${r.ativa ? "SUCESSO" : "PENDENTE"}">${r.ativa ? "Ativa" : "Pausada"}</span></td>
          <td>
            <button type="button" class="btn-mini neutral btn-regra-toggle" data-id="${r.id}" data-next="${r.ativa ? "0" : "1"}">${r.ativa ? "Pausar" : "Ativar"}</button>
            <button type="button" class="btn-mini bad btn-regra-del" data-id="${r.id}" title="Remover regra">🗑</button>
          </td>
        </tr>`;
      })
    );

    rgEl.querySelectorAll(".btn-regra-toggle").forEach((btn) => {
      btn.onclick = async () => {
        await post(`/api/aprendizado/regras/${btn.dataset.id}/toggle`, { ativa: btn.dataset.next === "1" });
        await refreshAprendizado();
      };
    });
    rgEl.querySelectorAll(".btn-regra-del").forEach((btn) => {
      btn.onclick = async () => {
        await post(`/api/aprendizado/regras/${btn.dataset.id}/remover`, {});
        toast("Regra removida.");
        await refreshAprendizado();
      };
    });
  }

  if (verEl) {
    let versoes = data.versoes;
    if (!Array.isArray(versoes)) {
      const vRes = await api("/api/aprendizado/versoes?limit=8");
      versoes = vRes?.versoes || [];
    }
    if (!versoes.length) {
      verEl.innerHTML = `<div class="empty" style="padding:12px">Nenhuma versão registrada ainda. Cada aprovação ou importação cria um ponto de restauração.</div>`;
    } else {
      verEl.innerHTML = `<div class="kb-versoes-list">${versoes.map((v) => `
        <div class="kb-versao-row">
          <div>
            <b>v#${esc(v.id)}</b> · <span>${esc(v.motivo || "Snapshot")}</span>
            <div class="meta">${fmt(v.criado_em)} · por ${esc(v.operador || "sistema")}</div>
          </div>
          <button type="button" class="btn-mini warn-btn btn-kb-rollback" data-vid="${v.id}">↩ Rollback</button>
        </div>`).join("")}</div>`;

      verEl.querySelectorAll(".btn-kb-rollback").forEach((btn) => {
        btn.onclick = async () => {
          const vid = btn.dataset.vid;
          if (!confirm(`Restaurar a Base de Conhecimento para a versão #${vid}?`)) return;
          btn.disabled = true;
          const res = await post(`/api/aprendizado/rollback/${vid}`, {});
          btn.disabled = false;
          if (res && res.ok) {
            toast(`↩ Base de Conhecimento restaurada para a versão #${vid}!`);
            await refreshAprendizado();
          } else {
            toast("✖ Erro no rollback: " + (res?.erro || "falha"));
          }
        };
      });
    }
  }
}

// ==========================================================
// Aba Visão ADM: Equipamentos a Subir, Agenda do Dia & Recibo
// ==========================================================
let admEquipSig = "";
let admAgendaSig = "";
let admDataSel = new Date().toISOString().slice(0, 10);

let admViewMode = "ambos";

function applyAdmViewMode() {
  const container = $("#adm-panels-container");
  const secEquip = $("#adm-sec-equip");
  const secAgenda = $("#adm-sec-agenda");
  if (!container || !secEquip || !secAgenda) return;
  secEquip.hidden = admViewMode === "agenda";
  secAgenda.hidden = admViewMode === "equip";
  container.classList.toggle("adm-unificada-grid", admViewMode === "ambos");
  $("#tab-visao_adm")?.querySelectorAll("button[data-adm-view]").forEach((b) =>
    b.classList.toggle("active", b.dataset.admView === admViewMode));
}

function ensureAdmShell() {
  const sec = $("#tab-visao_adm");
  if (!sec || sec.querySelector("#adm-equip-wrap")) return;
  const headHtml = window.COP_TUTORIAL
    ? window.COP_TUTORIAL.renderModuleHead({
        title: "📡 Visão ADM — OLT & Agenda do Dia",
        subtitle: "Cruzamento em tempo real entre ONUs aguardando liberação e ativações auditadas.",
        tab: "visao_adm",
        rightHtml: `<button type="button" class="btn-mini neutral" id="btn-adm-reload">↻ Atualizar OLT</button>`,
      })
    : "";
  sec.innerHTML = `
    ${headHtml}
    <div class="subtabs-bar" id="adm-subtabs" role="tablist" aria-label="Modo de visualização ADM">
      <button type="button" class="subtab-btn active" data-adm-view="ambos">⊞ Visão Unificada</button>
      <button type="button" class="subtab-btn" data-adm-view="equip">⚡ Equipamentos na OLT</button>
      <button type="button" class="subtab-btn" data-adm-view="agenda">📅 Agenda do Dia</button>
    </div>

    <div id="adm-panels-container" class="adm-unificada-grid">
      <div class="adm-section" id="adm-sec-equip">
        <div class="adm-sec-head">
          <div>
            <h2>⚡ Equipamentos a Subir <small class="card-subline">(Tempo Real · OLT ↔ Telegram)</small></h2>
          </div>
          <div class="adm-sec-actions">
            <div id="adm-equip-kpis" class="adm-kpis"></div>
          </div>
        </div>
        <div id="adm-onu-radar" class="onu-radar-box"></div>
        <div id="adm-equip-wrap" class="soft-fade"><div class="empty">Consultando OLT e solicitações…</div></div>
      </div>

      <div class="adm-section" id="adm-sec-agenda">
        <div class="adm-sec-head">
          <div>
            <h2>📅 Agenda do Dia &amp; Histórico Auditado <small class="card-subline">(SHA-256)</small></h2>
          </div>
          <div class="adm-sec-actions">
            <span id="adm-hash-badge" class="st PENDENTE">🔒 Verificando SHA-256…</span>
            <button type="button" class="btn-mini neutral" id="btn-adm-check-hash">🔒 Validar Cadeia</button>
            <a class="btn-mini neutral btn-link" href="/api/auditoria/csv" download="auditoria.csv">⬇ CSV</a>
          </div>
        </div>
        <div class="card toolbar" style="margin-bottom:10px">
          <input type="date" id="adm-data" value="${esc(admDataSel)}" style="max-width:165px">
          <input type="text" id="adm-filtro-op" placeholder="Filtrar operador…">
          <input type="text" id="adm-filtro-tec" placeholder="Filtrar técnico…">
          <select id="adm-filtro-pot">
            <option value="">Todas as potências</option>
            <option value="normal">● Normal (-15 a -23 dBm)</option>
            <option value="alerta">▲ Alerta (-23 a -27 dBm)</option>
            <option value="critico">✖ Crítico (&lt; -27 dBm)</option>
          </select>
          <button type="button" class="btn-mini btn-ghost" id="btn-adm-clear-filters" title="Limpar filtros da agenda">✕ Limpar</button>
        </div>
        <div id="adm-agenda-wrap" class="soft-fade"><div class="empty">Carregando agenda do dia…</div></div>
      </div>
    </div>
  `;

  $("#adm-subtabs")?.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-adm-view]");
    if (!b) return;
    admViewMode = b.dataset.admView || "ambos";
    applyAdmViewMode();
  });
  $("#btn-adm-clear-filters")?.addEventListener("click", () => {
    admDataSel = new Date().toISOString().slice(0, 10);
    if ($("#adm-data")) $("#adm-data").value = admDataSel;
    if ($("#adm-filtro-op")) $("#adm-filtro-op").value = "";
    if ($("#adm-filtro-tec")) $("#adm-filtro-tec").value = "";
    if ($("#adm-filtro-pot")) $("#adm-filtro-pot").value = "";
    admAgendaSig = "";
    refreshVisaoAdm(false, true);
  });
  applyAdmViewMode();

  $("#btn-adm-reload").onclick = () => refreshVisaoAdm(true, true);
  let admFilterDebounce = null;
  const agendarFiltroAdm = () => {
    if (admFilterDebounce) clearTimeout(admFilterDebounce);
    admFilterDebounce = setTimeout(() => { admAgendaSig = ""; refreshVisaoAdm(false, true); }, 240);
  };
  $("#btn-adm-check-hash").onclick = async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    btn.classList.add("btn-busy");
    try {
      const res = await api("/api/adm/auditoria/verificar-integridade");
      if (res) {
        atualizarBadgeHashAdm(res);
        toast(res.integro ? `Cadeia SHA-256 íntegra (${res.total_verificados} nós).` : `Quebra detectada no registro #${res.falha_id}!`);
      }
    } finally {
      btn.disabled = false;
      btn.classList.remove("btn-busy");
    }
  };
  $("#adm-data").onchange = (e) => { admDataSel = e.target.value; admAgendaSig = ""; refreshVisaoAdm(false, true); };
  $("#adm-filtro-op").oninput = agendarFiltroAdm;
  $("#adm-filtro-tec").oninput = agendarFiltroAdm;
  $("#adm-filtro-pot").onchange = () => { admAgendaSig = ""; refreshVisaoAdm(false, true); };

  $("#adm-equip-wrap").addEventListener("click", onAdmEquipClick);
  $("#adm-agenda-wrap").addEventListener("click", onAdmAgendaClick);
}

function atualizarBadgeHashAdm(info) {
  const el = $("#adm-hash-badge");
  if (!el || !info) return;
  if (info.integro) {
    el.className = "st SUCESSO";
    el.textContent = `✔ SHA-256 Íntegra (${info.total_verificados || 0} nós)`;
  } else {
    el.className = "st ERRO";
    el.textContent = `✖ Quebra no nó #${info.falha_id}`;
  }
}

function admEstadoBadge(estado) {
  if (estado === "PRONTA_PARA_SUBIR") return `<span class="st sem-auto">✔ PRONTA PARA SUBIR</span>`;
  if (estado === "HARDWARE_IDENTIFICADO") return `<span class="st sem-escolha">⚡ HARDWARE NA OLT (SEM O.S.)</span>`;
  return `<span class="st sem-manual">⏳ AGUARDANDO SINAL ÓPTICO</span>`;
}

function admCardKey(it, idx) {
  if (it.solicitacao_id) return `sol-${it.solicitacao_id}`;
  if (it.serial || it.onu_olt_id) return `onu-${it.serial || it.onu_olt_id}`;
  return `idx-${idx}`;
}

function admCardInnerHtml(it) {
  const authUpper = String(it.autenticacao || "IPoE").toUpperCase();
  const isIpoe = authUpper === "IPOE";
  const isPppoe = authUpper === "PPPOE";
  const sid = it.solicitacao_id;
  const prevoo = (it.checklist_prevoo || []).map((c) =>
    `<span class="prevoo-item ${c.ok ? "ok" : "pend"}">${c.ok ? "✔" : "○"} ${esc(c.texto)}</span>`
  ).join("");

  return `
    <div class="card-header-clean">
      <div>
        <div class="card-title-line">
          ${admEstadoBadge(it.estado)}
          ${it.tipo ? `<span class="st tipo-badge ${(TIPO_UI[it.tipo] || {}).cls || "tipo-instalacao"}">${(TIPO_UI[it.tipo] || { ico: "📡" }).ico} ${esc(TIPOS[it.tipo] || it.tipo)}</span>` : ""}
          ${it.validacao ? '<span class="st sem-manual">🧪 VALIDAÇÃO</span>' : ""}
          ${sid ? `<span class="card-id">#${sid}</span>` : ""}
          <strong class="card-cliente">${esc(it.cliente || "Aguardando cliente")}</strong>
          ${it.contrato ? `<span class="lbl">Contrato #${esc(it.contrato)}</span>` : ""}
        </div>
        <div class="card-subline">
          OLT: <b>${esc(it.olt_nome)}</b>
          ${it.pon_id ? ` · PON <span class="val">${esc(it.pon_id)}</span>` : ""}
          ${it.cto ? ` · CTO <b>${esc(it.cto)}</b>${it.porta ? ` [Porta ${esc(it.porta)}]` : ""}` : ""}
          · Serial: <span class="val">${esc(it.serial || it.mac4 || "—")}</span>
          ${it.perfil ? ` · Perfil <b>${esc(it.perfil)}</b>` : ""}
        </div>
      </div>
      ${sid ? `
      <div class="card-controls-top">
        <div class="auth-toggle">
          <button type="button" class="auth-opt ${isIpoe ? "active-ipoe" : ""}" data-adm-act="auth" data-auth="IPoE" data-sid="${sid}">IPoE${it.vlan_ipoe ? ` (${esc(it.vlan_ipoe)})` : ""}</button>
          <button type="button" class="auth-opt ${isPppoe ? "active-pppoe" : ""}" data-adm-act="auth" data-auth="PPPoE" data-sid="${sid}">PPPoE${it.vlan_pppoe ? ` (${esc(it.vlan_pppoe)})` : ""}</button>
        </div>
      </div>` : ""}
    </div>

    <div class="prevoo-bar">${prevoo}</div>

    ${sid ? `
    <div class="card-actions">
      ${isPppoe
        ? `<button type="button" class="act ok" data-adm-act="manual" data-sid="${sid}">✔ Concluir Manual (PPPoE)</button>`
        : `<button type="button" class="act ok" data-adm-act="subir" data-sid="${sid}" data-auth="IPoE">🚀 Subir e Autorizar Equipamento</button>`}
      <button type="button" class="act neutral" data-adm-act="ver-pendentes" data-sid="${sid}">📋 Abrir Checklist Completa</button>
      <button type="button" class="act bad" data-adm-act="rejeitar" data-sid="${sid}">✖ Dispensar</button>
    </div>` : `<div class="card-subline">Aguardando o técnico enviar o template no grupo do Telegram com o final <b class="val">${esc(it.mac4)}</b>.</div>`}`;
}

function renderAdmOnuRadar(scan) {
  const box = $("#adm-onu-radar");
  if (!box) return;
  const s = scan || {};
  const varrendo = Boolean(s.varrendo);
  const total = Number(s.total_onus_olt || 0);
  const amostra = Array.isArray(s.amostra_onus) ? s.amostra_onus : [];
  const statusPill = varrendo
    ? `<span class="st PROCESSANDO">🔄 Varrendo OLTs em segundo plano…</span>`
    : (s.erro
      ? `<span class="st ERRO">⚠️ OLT indisponível</span>`
      : `<span class="st sem-auto">🟢 ${total} ONU(s) na OLT${s.atualizado_em ? ` · ${esc(s.atualizado_em)}` : ""}</span>`);

  const chipsHtml = amostra.length
    ? `<div class="onu-radar-grid">${amostra.slice(0, 12).map((o) => `
        <div class="onu-sample-chip ${o.casada ? "is-matched" : ""}">
          <div class="onu-sample-top">
            <strong class="val">${esc(o.mac4 || o.mac || "—")}</strong>
            <span class="st ${o.casada ? "SUCESSO" : "PENDENTE"}" style="font-size:10px">${o.casada ? `🔗 #${esc(o.solicitacao_id)}` : "Livre"}</span>
          </div>
          <div class="onu-sample-meta">${esc(o.olt || "OLT")}${o.pon ? ` · PON ${esc(o.pon)}` : ""}</div>
          <div class="onu-sample-sub val" title="${esc(o.mac || "")}">${esc(o.modelo || o.mac || "")}</div>
        </div>`).join("")}</div>`
    : `<div class="onu-radar-empty">${varrendo ? "Buscando ONUs não autorizadas sem travar o painel…" : "Nenhuma ONU não autorizada detectada no último ciclo."}</div>`;

  box.innerHTML = `
    <div class="onu-radar-head">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <strong>📡 Radar de ONUs Não Autorizadas</strong>
        ${statusPill}
      </div>
      <span class="meta">Execução isolada em background · não trava outros módulos</span>
    </div>
    ${varrendo ? `<div class="inc-progress-indet" style="width:100%;height:4px;margin:8px 0"><div class="inc-progress-bar"></div></div>` : ""}
    ${chipsHtml}`;
}

function renderAdmEquipamentos(data) {
  const r = data?.resumo || {};
  const itens = data?.itens || [];
  renderAdmOnuRadar(data?.olt_scan);
  const kpis = $("#adm-equip-kpis");
  if (kpis) {
    const kpiHtml = `
      <span class="st sem-auto">${r.prontas || 0} Prontas</span>
      <span class="st sem-escolha">${r.hardware_sem_os || 0} Na OLT s/ O.S.</span>
      <span class="st sem-manual">${r.aguardando_sinal || 0} Aguard. Sinal</span>`;
    if (kpis.dataset.sig !== kpiHtml) {
      kpis.dataset.sig = kpiHtml;
      kpis.innerHTML = kpiHtml;
    }
  }
  const wrap = $("#adm-equip-wrap");
  if (!wrap) return;
  if (!itens.length) {
    wrap.innerHTML = `<div class="card empty" style="padding:24px">Nenhum equipamento pendente para subir no momento.${r.erro_olt ? `<br><small class="lbl">OLT offline/indisponível: ${esc(r.erro_olt)}</small>` : ""}</div>`;
    return;
  }

  // Reconciliação por chave de card: evita destruir cards existentes (zero flicker/pulo)
  const existingMap = new Map();
  wrap.querySelectorAll(".adm-card[data-adm-key]").forEach((el) => {
    existingMap.set(el.dataset.admKey, el);
  });
  const hadAnyBefore = existingMap.size > 0;
  // Remove placeholder .empty caso existisse
  wrap.querySelectorAll(":scope > .empty").forEach((el) => el.remove());

  const seenKeys = new Set();
  itens.forEach((it, idx) => {
    const key = admCardKey(it, idx);
    seenKeys.add(key);
    const sigItem = JSON.stringify(it);
    const cls = `card adm-card adm-estado-${it.estado}`;
    let cardEl = existingMap.get(key);
    if (!cardEl) {
      cardEl = document.createElement("div");
      cardEl.className = hadAnyBefore ? `${cls} is-new-item` : cls;
      cardEl.dataset.admKey = key;
      cardEl.dataset.sig = sigItem;
      cardEl.innerHTML = admCardInnerHtml(it);
    } else {
      cardEl.className = cls;
      if (cardEl.dataset.sig !== sigItem) {
        cardEl.dataset.sig = sigItem;
        cardEl.innerHTML = admCardInnerHtml(it);
      }
    }
    const currentAtIdx = wrap.children[idx];
    if (currentAtIdx !== cardEl) {
      wrap.insertBefore(cardEl, currentAtIdx || null);
    }
  });

  existingMap.forEach((el, key) => {
    if (!seenKeys.has(key)) el.remove();
  });
}

function renderAdmAgenda(data) {
  if (data?.integridade) atualizarBadgeHashAdm(data.integridade);
  const wrap = $("#adm-agenda-wrap");
  if (!wrap) return;
  const regs = data?.registros || [];
  const rows = regs.map((r) => {
    const hora = r.horario ? r.horario.slice(11, 19) || r.horario : "—";
    let potHtml = `<span class="lbl">Sem leitura</span>`;
    if (r.potencia_rx !== null && r.potencia_rx !== undefined) {
      const cor = r.potencia_nivel === "normal" ? "SUCESSO" : (r.potencia_nivel === "alerta" ? "PENDENTE" : "ERRO");
      const txTxt = r.potencia_tx !== null && r.potencia_tx !== undefined ? ` / ${r.potencia_tx} dBm` : "";
      potHtml = `<span class="val">${r.potencia_rx} dBm${txTxt}</span> <span class="st ${cor}">${esc(r.potencia_status)}</span>`;
    }
    const hashHtml = r.hash_atual
      ? `<span class="hash-short" title="${esc(r.hash_atual)}">${esc(r.hash_atual.slice(0, 10))}…</span> ${r.hash_valido ? '<span style="color:var(--ok);font-weight:700">✔</span>' : '<span style="color:var(--bad)">✖</span>'}`
      : "—";
    const modoBadge = String(r.modo || "").toUpperCase() === "PPPOE"
      ? `<span class="st sem-manual">PPPoE</span>`
      : `<span class="st sem-auto">IPoE</span>`;
    return `<tr>
      <td class="val">${esc(hora)}</td>
      <td><b>${esc(r.operador)}</b></td>
      <td>${esc(r.tecnico)}</td>
      <td><b>${esc(r.cliente)}</b>${r.contrato ? ` <small class="lbl">#${esc(r.contrato)}</small>` : ""}<br><small class="lbl">CTO ${esc(r.cto)} · P${esc(r.porta)}</small></td>
      <td class="val">${esc(r.serial)}</td>
      <td>${modoBadge}</td>
      <td>${potHtml}</td>
      <td>${hashHtml}</td>
      <td><button type="button" class="btn-mini neutral" data-recibo-id="${r.solicitacao_id}">📄 Recibo</button></td>
    </tr>`;
  });
  wrap.innerHTML = table(
    ["Hora", "Operador", "Técnico", "Cliente / CTO", "Serial GPON", "Modo", "Potência RX/TX", "Hash SHA-256", "Comprovante"],
    rows
  );
}

async function onAdmEquipClick(e) {
  const b = e.target.closest("button[data-adm-act]");
  if (!b) return;
  const act = b.dataset.admAct;
  const sid = b.dataset.sid;
  const card = b.closest(".card");

  if (act === "ver-pendentes") {
    document.querySelector('nav button[data-tab="pendentes"]')?.click();
    return;
  }
  if (act === "auth") {
    b.disabled = true;
    setCardLoading(card, true, b);
    try {
      const res = await post(`/api/solicitacoes/${sid}/autenticacao`, { autenticacao: b.dataset.auth });
      if (res && res.ok) toast(`Modo alterado para ${res.autenticacao}${res.vlan ? ` (VLAN ${res.vlan})` : ""}.`);
      else toast("Erro: " + (res?.erro || "falha"));
      admEquipSig = ""; pendSig = "";
      await refreshVisaoAdm(false, false);
    } finally {
      setCardLoading(card, false, b);
      b.disabled = false;
    }
    return;
  }
  if (act === "subir") {
    b.disabled = true;
    setCardLoading(card, true, b);
    try {
      const res = await post("/api/adm/autorizar", { solicitacao_id: Number(sid), autenticacao: b.dataset.auth || "IPoE" });
      if (res && res.ok) {
        toast(res.resultado || `Equipamento #${sid} autorizado!`);
        if (res.diagnostico) {
          abrirModalDiagnostico({
            id: Number(sid),
            nome_cliente: res.diagnostico.cliente || `Solicitação #${sid}`,
            tipo: res.diagnostico.tipo_servico || "",
            resolucao: { diagnostico: res.diagnostico },
          });
        }
      } else {
        toast("Atenção: " + (res?.erro || "Verifique a checklist completa em Pendentes."));
      }
      admEquipSig = ""; admAgendaSig = ""; pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
      b.disabled = false;
    }
    return;
  }
  if (act === "manual") {
    const obs = prompt("Observação da conclusão manual PPPoE (opcional):") ?? "";
    b.disabled = true;
    setCardLoading(card, true, b);
    try {
      const res = await post("/api/adm/autorizar", { solicitacao_id: Number(sid), autenticacao: "PPPoE", concluir_manual: true, observacao: obs });
      if (res && res.ok) toast(res.resultado || "Concluído manualmente.");
      else toast("Erro: " + (res?.erro || "falha"));
      admEquipSig = ""; admAgendaSig = ""; pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
      b.disabled = false;
    }
    return;
  }
  if (act === "rejeitar") {
    const motivo = prompt("Motivo para dispensar/rejeitar:");
    if (motivo === null) return;
    b.disabled = true;
    setCardLoading(card, true, b);
    try {
      await post(`/api/solicitacoes/${sid}/rejeitar`, { motivo });
      toast(`Solicitação #${sid} dispensada.`);
      admEquipSig = ""; admAgendaSig = ""; pendSig = "";
      await refresh(true);
    } finally {
      setCardLoading(card, false, b);
      b.disabled = false;
    }
    return;
  }
}

async function onAdmAgendaClick(e) {
  const b = e.target.closest("button[data-recibo-id]");
  if (!b) return;
  const sid = b.dataset.reciboId;
  const res = await api(`/api/adm/auditoria/recibo/${sid}`);
  if (!res || !res.ok || !res.recibo) {
    toast("Não foi possível carregar o recibo.");
    return;
  }
  const rc = res.recibo;
  const container = $("#modal-container");
  const potTxt = rc.potencia?.rx_dbm !== null && rc.potencia?.rx_dbm !== undefined
    ? `${rc.potencia.rx_dbm} dBm (${rc.potencia.status})`
    : "Sem leitura registrada";
  const textoCopiar = [
    `COMPROVANTE DE AUTORIZAÇÃO — ${rc.recibo_id}`,
    `Solicitação: #${rc.solicitacao_id} (${rc.status})`,
    `Cliente: ${rc.cliente || "—"} | Contrato: ${rc.contrato || "—"}`,
    `CTO/Porta: ${rc.cto || "—"} / P${rc.porta || "—"} | Serial: ${rc.serial || "—"}`,
    `Modo: ${rc.modo_autenticacao} | VLAN: ${rc.vlan_uplink || "—"} | Perfil: ${rc.perfil || "—"}`,
    `Login: ${rc.login || "—"} | Potência RX: ${potTxt}`,
    `Operador: ${rc.operador} | Técnico: ${rc.tecnico || "—"} | Data: ${rc.decidido_em || "—"}`,
    `Hash SHA-256: ${rc.rastreabilidade_sha256?.hash_atual || "—"}`,
  ].join("\n");

  container.innerHTML = `
    <div class="modal-backdrop" id="modal-recibo-bg">
      <div class="modal-dialog">
        <div class="modal-header">
          <h2>📄 Recibo Auditável — ${esc(rc.recibo_id)}</h2>
          <button class="modal-close" id="btn-recibo-close">&times;</button>
        </div>
        <div class="modal-body">
          <div class="chips-bar">
            <div class="chip"><span class="chip-k">Cliente</span><span class="chip-v">${esc(rc.cliente || "—")}</span></div>
            <div class="chip"><span class="chip-k">Contrato</span><span class="chip-v">${esc(rc.contrato || "—")}</span></div>
            <div class="chip"><span class="chip-k">CTO/Porta</span><span class="chip-v">${esc(rc.cto || "—")} / P${esc(rc.porta || "—")}</span></div>
            <div class="chip"><span class="chip-k">Serial</span><span class="chip-v">${esc(rc.serial || "—")}</span></div>
            <div class="chip"><span class="chip-k">Modo</span><span class="chip-v">${esc(rc.modo_autenticacao)}</span></div>
            <div class="chip"><span class="chip-k">Potência RX</span><span class="chip-v">${esc(potTxt)}</span></div>
            <div class="chip"><span class="chip-k">Operador</span><span class="chip-v">${esc(rc.operador)}</span></div>
            <div class="chip"><span class="chip-k">Técnico</span><span class="chip-v">${esc(rc.tecnico || "—")}</span></div>
          </div>
          <div class="subcard">
            <h3>🔒 Selo Criptográfico SHA-256</h3>
            <div style="font-size:12px">
              <div><span class="lbl">Integridade da Cadeia:</span> ${rc.rastreabilidade_sha256?.cadeia_integra ? '<span class="st SUCESSO">✔ ÍNTEGRA</span>' : '<span class="st ERRO">✖ INVÁLIDA</span>'}</div>
              <div style="margin-top:6px"><span class="lbl">Hash Anterior:</span> <span class="val" style="font-size:11px">${esc(rc.rastreabilidade_sha256?.hash_anterior || "—")}</span></div>
              <div style="margin-top:4px"><span class="lbl">Hash Atual:</span> <span class="val" style="font-size:11px;color:#93c5fd">${esc(rc.rastreabilidade_sha256?.hash_atual || "—")}</span></div>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="act ok" id="btn-recibo-copy">📋 Copiar Comprovante p/ O.S.</button>
          <button type="button" class="act neutral" id="btn-recibo-fechar">Fechar</button>
        </div>
      </div>
    </div>`;

  const fechar = () => fecharModalSuave(container);
  $("#btn-recibo-close").onclick = fechar;
  $("#btn-recibo-fechar").onclick = fechar;
  $("#modal-recibo-bg").onclick = (ev) => { if (ev.target.id === "modal-recibo-bg") fechar(); };
  $("#btn-recibo-copy").onclick = (ev) => copiarTexto(textoCopiar, ev.currentTarget);
}

let admRefreshInFlight = false;

async function refreshVisaoAdm(forcarOlt = false, showFade = false) {
  if (admRefreshInFlight && !forcarOlt) return;
  admRefreshInFlight = true;
  ensureAdmShell();
  const eqWrap = $("#adm-equip-wrap");
  const agWrap = $("#adm-agenda-wrap");
  const btnReload = $("#btn-adm-reload");
  if (showFade || forcarOlt) {
    if (agWrap && showFade && !forcarOlt) agWrap.classList.add("is-loading", "is-loading-bar");
    if (btnReload && forcarOlt) {
      btnReload.disabled = true;
      btnReload.classList.add("btn-busy");
      btnReload.textContent = "Disparando varredura…";
    }
  }
  try {
    const [eq, ag] = await Promise.all([
      api(`/api/adm/equipamentos-a-subir${forcarOlt ? "?forcar=1" : ""}`),
      api(`/api/adm/agenda-do-dia?data=${encodeURIComponent(admDataSel || "")}&operador=${encodeURIComponent($("#adm-filtro-op")?.value || "")}&tecnico=${encodeURIComponent($("#adm-filtro-tec")?.value || "")}&status_potencia=${encodeURIComponent($("#adm-filtro-pot")?.value || "")}`),
    ]);
    if (eq) {
      const sig = JSON.stringify(eq);
      if (sig !== admEquipSig) {
        admEquipSig = sig;
        renderAdmEquipamentos(eq);
      }
      const scan = eq.olt_scan;
      if (scan) {
        if (scan.varrendo) {
          activityStart("olt-scan", "Varrendo ONUs nas OLTs", "Atualização em segundo plano — pode usar outros módulos.", { module: "onu", tab: "visao_adm" });
        } else if (_activityJobs.has("olt-scan") && _activityJobs.get("olt-scan").status === "running") {
          if (scan.erro) {
            activityFinish("olt-scan", false, "Falha na varredura de OLTs", scan.erro);
          } else {
            activityFinish("olt-scan", true, "OLTs atualizadas", `${scan.total_onus_olt || 0} ONU(s) não autorizada(s) detectada(s).`);
          }
        }
      }
      if (forcarOlt && eq.olt_scan?.varrendo) {
        toast("📡 Varredura de OLTs iniciada em segundo plano — você pode usar outros módulos normalmente.");
      }
    }
    if (ag) {
      const sig = JSON.stringify(ag);
      if (sig !== admAgendaSig) {
        admAgendaSig = sig;
        renderAdmAgenda(ag);
      }
    }
  } finally {
    admRefreshInFlight = false;
    if (eqWrap) eqWrap.classList.remove("is-loading", "is-loading-bar");
    if (agWrap) agWrap.classList.remove("is-loading", "is-loading-bar");
    if (btnReload && forcarOlt) {
      btnReload.disabled = false;
      btnReload.classList.remove("btn-busy");
      btnReload.textContent = "↻ Atualizar OLT";
    }
  }
}

function syncModeSwitches(modo, expiraEm = null, motivo = "") {
  const isReal = modo === "real";
  document.body?.classList.toggle("is-sim-mode", !isReal);
  document.body?.classList.toggle("is-real-mode", isReal);
  const expiraTxt = (isReal && expiraEm)
    ? new Date(Number(expiraEm) * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })
    : "";
  ["#modo", "#modo-cfg"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    el.dataset.modo = modo;
    el.classList.toggle("is-real", isReal);
    el.classList.toggle("is-sim", !isReal);
    el.setAttribute("aria-checked", String(isReal));
    el.title = isReal
      ? `Modo GRAVAÇÃO REAL ativo${expiraTxt ? ` (reverte às ${expiraTxt})` : ""}${motivo ? ` — ${motivo}` : ""} · clique para voltar para Simulação`
      : "Modo SIMULAÇÃO ativo — clique para ativar Gravação Real";
    const lbl = el.querySelector(".mode-switch-lbl");
    if (lbl) lbl.textContent = isReal ? (expiraTxt ? `Real (${expiraTxt})` : "Real") : "Simulação";
  });
  const hint = $("#modo-cfg-hint");
  if (hint) {
    hint.className = isReal ? "alert bad-alert" : "alert info";
    const extra = isReal
      ? `${expiraTxt ? ` · Reversão automática às <b>${esc(expiraTxt)}</b>.` : " · Sem reversão automática."}${motivo ? ` Motivo: <i>${esc(motivo)}</i>.` : ""}`
      : "";
    hint.innerHTML = isReal
      ? `🔴 <b>Modo Gravação Real ativo:</b> aprovações gravam diretamente no IXC e autorizam ONTs nas OLTs.${extra}`
      : "🧪 <b>Modo Simulação ativo:</b> nenhuma alteração é enviada para o IXC. Ideal para conferência e homologação.";
  }
}

async function refresh(forcar = false) {
  if (refreshInFlight && !forcar) return;
  refreshInFlight = true;
  try {
    const st = await api("/api/state");
    if (!st) return;
    if ($("#modo")?.dataset.modo !== st.modo) {
      syncModeSwitches(st.modo, st.modo_real_expira_em, st.modo_real_motivo);
    }
    const stMap = st.stats || {};
    const nPend = Number(stMap.PENDENTE || 0) + Number(stMap.PLANEJADA || 0);
    const nProc = Number(stMap.PROCESSANDO || 0) + Number(stMap.EM_EXECUCAO || 0);
    const nextStatsSig = `${nPend}|${nProc}`;
    if (nextStatsSig !== statsSig) {
      statsSig = nextStatsSig;
      // Cabeçalho limpo: apenas indicadores sutis da fila ativa (histórico fica na aba KPIs)
      const activePills = [];
      if (nPend > 0) {
        activePills.push(`<span class="hdr-stat-pill is-queue" title="Solicitações aguardando ação na fila">⏳ <b>${nPend}</b> na fila</span>`);
      }
      if (nProc > 0) {
        activePills.push(`<span class="hdr-stat-pill is-proc" title="Solicitações em processamento automático no IXC/OLT">⚡ <b>${nProc}</b> em processamento</span>`);
      }
      if (nPend === 0 && nProc === 0) {
        activePills.push(`<span class="hdr-stat-pill is-idle" title="Nenhuma solicitação aguardando ação">✔ Fila em dia</span>`);
      }
      const statsEl = $("#stats");
      if (statsEl) statsEl.innerHTML = activePills.join("");
    }
    renderPendentes(st.pendentes);
    marcarSyncTimestamp("#fila-sync-ts");
    if (tab === "inicio") renderInicioTab(st);
    if (activeModule === "onu" && tab === "visao_adm") refreshVisaoAdm(false, false);
    else if (_activityJobs.get("olt-scan")?.status === "running") {
      api("/api/adm/equipamentos-a-subir").then((eqBg) => {
        const sc = eqBg?.olt_scan;
        if (sc && !sc.varrendo) {
          if (sc.erro) activityFinish("olt-scan", false, "Falha na varredura de OLTs", sc.erro);
          else activityFinish("olt-scan", true, "OLTs atualizadas", `${sc.total_onus_olt || 0} ONU(s) não autorizada(s) detectada(s).`, { module: "onu", tab: "visao_adm" });
        }
      }).catch(() => {});
    }
    const nProcLive = Number(st?.stats?.PROCESSANDO || 0) + Number(st?.stats?.EM_EXECUCAO || 0);
    if (nProcLive > 0) {
      activityStart("fila-exec", `Executando ${nProcLive} autorização(ões)`, "Provisionamento em andamento no IXC/OLT…", { module: "onu", tab: "pendentes" });
    } else if (_activityJobs.get("fila-exec")?.status === "running") {
      activityFinish("fila-exec", true, "Autorização concluída", "Confira o resultado e sinal RX/TX na Fila ou Histórico.", { module: "onu", tab: "pendentes" });
    }
    if (tab === "grupo") renderGrupo(st.mensagens);
    if (tab === "colaboradores") await refreshColaboradores();
    if (tab === "templates") await renderTemplatesTab(false);
    if (tab === "kpis" && isAdminUser) await refreshKpis(false, false);
    if (tab === "acessos" && isAdminUser) await refreshAcessos();
    if (tab === "config") {
      renderCfgConnSummary();
      await refreshConfigBlindagem(false);
      await refreshLanStatus();
    }
    if (tab === "historico") {
      const h = await api("/api/solicitacoes");
      historicoCache = h || [];
      const nextHistSig = JSON.stringify([histFiltroStatus, histFiltroTipo, histFiltroBusca, historicoCache.map((s) => [s.id, s.status, s.decidido_em, s.resultado, s.resolucao?.diagnostico?.veredito])]);
      if (nextHistSig !== historicoSig) {
        historicoSig = nextHistSig;
        historicoById = {};
        historicoCache.forEach((s) => { historicoById[String(s.id)] = s; });
        renderHistoricoTabela();
      }
      if (pendingHistHighlightId) {
        const targetId = pendingHistHighlightId;
        pendingHistHighlightId = "";
        const rowEl = document.querySelector(`#tab-historico tr[data-sol-row="${CSS.escape(String(targetId))}"]`);
        if (rowEl) {
          rowEl.classList.remove("kpi-jump-highlight");
          void rowEl.offsetWidth;
          rowEl.classList.add("kpi-jump-highlight");
          rowEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }
    }
    if (tab === "auditoria") {
      const a = await api("/api/auditoria");
      const nextAudSig = JSON.stringify([(a || []).length, a?.[0]?.id, a?.[0]?.hash_atual, ultimoStatusIntegridade]);
      if (nextAudSig !== auditoriaSig) {
        auditoriaSig = nextAudSig;
        renderAuditoria(a);
      }
    }
  } finally {
    refreshInFlight = false;
  }
}

async function initSession() {
  const me = await api("/api/auth/me");
  if (!me || !me.ok) return false;
  csrfToken = me.csrf_token || "";
  isAdminUser = Boolean(me.is_admin);
  papelUsuario = String(me.papel || (isAdminUser ? "admin" : "operador"));
  permissoesUsuario = Array.isArray(me.permissoes) ? me.permissoes : [];
  document.body.dataset.papel = papelUsuario;
  operadorNome = String(me.operador || (isAdminUser ? "admin" : "operador"));
  inicioSig = "";
  syncSidebarPermissions();
  document.querySelectorAll("nav button[data-tab]").forEach((btn) => {
    btn.hidden = !canTab(btn.dataset.tab);
  });
  syncNavSeparators();
  const modoTopBtn = $("#modo");
  if (modoTopBtn) {
    modoTopBtn.disabled = !can("sistema.modo_real");
  }
  const cardGeo = $("#card-geo-cto");
  if (cardGeo) cardGeo.dataset.geoAllowed = can("geo.gerir") ? "1" : "0";
  applyCfgSubTab();
  if (!canTab(tab)) {
    tab = "inicio";
  }
  const badge = $("#operador-badge");
  if (badge) {
    const icone = { admin: "🛡️", supervisor: "🧭", operador: "👤" }[papelUsuario] || "👤";
    badge.textContent = `${icone} ${me.operador || papelUsuario}`;
    badge.classList.toggle("is-admin-pill", isAdminUser);
    const papelTxt = `Perfil: ${papelUsuario}`;
    badge.title = me.sessoes_ativas > 1
      ? `${papelTxt} (${me.sessoes_ativas} sessões ativas)`
      : papelTxt;
  }
  const sb = $("#admin-module-sidebar");
  if (sb) {
    try {
      if (localStorage.getItem("onupilot_sb_collapsed") === "1") {
        sb.classList.add("is-collapsed");
        const tgl = $("#btn-sb-collapse");
        if (tgl) tgl.textContent = "▶";
      }
    } catch (_) {}
  }
  return true;
}

function setBootOverlay({ visible, title, sub, entering = false }) {
  const el = $("#app-boot-overlay");
  if (!el) return;
  const tEl = $("#app-boot-title");
  const sEl = $("#app-boot-sub");
  if (title !== undefined && tEl) tEl.textContent = title;
  if (sub !== undefined && sEl) sEl.textContent = sub;
  if (visible) {
    el.hidden = false;
    el.classList.remove("is-hidden");
    el.classList.toggle("is-entering", Boolean(entering));
  } else {
    if (prefersReducedMotion()) {
      el.hidden = true;
      el.classList.add("is-hidden");
      return;
    }
    el.classList.add("is-hidden");
    setTimeout(() => {
      if (el.classList.contains("is-hidden")) el.hidden = true;
    }, 300);
  }
}

(async () => {
  let justLoggedUser = "";
  try {
    justLoggedUser = (sessionStorage.getItem("onupilot_just_logged_in") || "").trim();
    if (justLoggedUser) sessionStorage.removeItem("onupilot_just_logged_in");
  } catch (_) {}

  const bootStartedAt = performance.now();
  if (justLoggedUser) {
    setBootOverlay({
      visible: true,
      title: `Olá, ${justLoggedUser}`,
      sub: "Preparando seu painel operacional…",
    });
  }

  // Timeout de segurança para nunca manter a tela bloqueada
  const safetyHide = setTimeout(() => setBootOverlay({ visible: false }), 1800);

  const ok = await initSession();
  if (!ok) {
    clearTimeout(safetyHide);
    return;
  }

  const bootHash = (window.location.hash || "").replace(/^#/, "").trim();
  let savedMod = "onu";
  try { savedMod = sessionStorage.getItem("onupilot_active_module") || "onu"; } catch (_) {}
  if (bootHash === "inconformidades") {
    savedMod = "inconformidades";
  } else if (bootHash && VALID_TABS.includes(bootHash)) {
    savedMod = "onu";
    tab = bootHash;
  }

  window.addEventListener("hashchange", () => {
    const h = (window.location.hash || "").replace(/^#/, "").trim();
    if (h === "inconformidades" && can("qualidade.inconformidades")) {
      if (activeModule !== "inconformidades") selectModule("inconformidades");
    } else if (h && VALID_TABS.includes(h)) {
      if (activeModule !== "onu" || tab !== h) selectTab(h, true);
    }
  });

  let firstRefreshPromise;
  if (savedMod === "inconformidades" && can("qualidade.inconformidades")) {
    selectModule("inconformidades");
    firstRefreshPromise = Promise.resolve(refresh());
  } else {
    selectTab(tab, false);
    firstRefreshPromise = Promise.resolve(refresh());
  }

  try {
    await Promise.race([
      firstRefreshPromise,
      new Promise((resolve) => setTimeout(resolve, 1200)),
    ]);
  } catch (_) {}

  const minMs = prefersReducedMotion() ? 0 : (justLoggedUser ? 160 : 80);
  const elapsed = performance.now() - bootStartedAt;
  if (elapsed < minMs) {
    await new Promise((resolve) => setTimeout(resolve, minMs - elapsed));
  }
  clearTimeout(safetyHide);
  setBootOverlay({ visible: false });

  checkConexoes(false);
  pollingTimer = setInterval(refresh, 3000);
  setInterval(() => checkConexoes(false), 20000);
})();

function abrirModalAtivarModoReal() {
  const container = $("#modal-container");
  if (!container) return;
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-modo-real-bg">
      <div class="modal-dialog" style="max-width:480px">
        <div class="modal-header">
          <h2>🔴 Ativar Modo Gravação Real</h2>
          <button type="button" class="modal-close" id="btn-mr-close">&times;</button>
        </div>
        <form id="form-modo-real" class="modal-body" style="display:flex;flex-direction:column;gap:12px">
          <div class="alert bad-alert" style="margin:0">
            Aprovações passarão a gravar diretamente no <b>IXC</b> e autorizar ONUs nas OLTs.
          </div>
          <label style="display:flex;flex-direction:column;gap:4px">
            <span><b>Motivo da ativação</b> (obrigatório)</span>
            <input id="mr-motivo" type="text" required minlength="5" maxlength="200" placeholder="Ex.: Operação turno da manhã" autocomplete="off">
          </label>
          <label style="display:flex;flex-direction:column;gap:4px">
            <span><b>Reverter automaticamente para Simulação após</b></span>
            <select id="mr-horas">
              <option value="2">2 horas</option>
              <option value="4" selected>4 horas (recomendado)</option>
              <option value="8">8 horas</option>
              <option value="12">12 horas</option>
              <option value="0">Não reverter automaticamente (manual)</option>
            </select>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px">
            <span><b>Reconfirme sua senha de administrador</b></span>
            <input id="mr-senha" type="password" required autocomplete="current-password" placeholder="Digite sua senha atual">
          </label>
          <div id="mr-erro" class="alert bad-alert" hidden style="margin:0"></div>
          <div class="modal-footer" style="padding:8px 0 0;border-top:none">
            <button type="button" class="act neutral" id="btn-mr-cancelar">Cancelar</button>
            <button type="submit" class="act bad" id="btn-mr-confirmar">Ativar Modo Real</button>
          </div>
        </form>
      </div>
    </div>`;
  const fechar = () => fecharModalSuave(container);
  $("#btn-mr-close")?.addEventListener("click", fechar);
  $("#btn-mr-cancelar")?.addEventListener("click", fechar);
  $("#modal-modo-real-bg")?.addEventListener("click", (ev) => {
    if (ev.target.id === "modal-modo-real-bg") fechar();
  });
  $("#mr-motivo")?.focus();
  $("#form-modo-real")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const motivo = ($("#mr-motivo")?.value || "").trim();
    const senha = $("#mr-senha")?.value || "";
    const horas = Number($("#mr-horas")?.value || "0");
    const errEl = $("#mr-erro");
    const btnOk = $("#btn-mr-confirmar");
    if (errEl) { errEl.hidden = true; errEl.textContent = ""; }
    if (btnOk) btnOk.disabled = true;
    try {
      const res = await post("/api/sistema/modo", {
        modo: "real",
        motivo,
        senha,
        reverter_em_horas: horas,
      });
      if (res && res.ok) {
        fechar();
        syncModeSwitches(res.modo, res.expira_em, res.motivo);
        toast("🔴 Modo GRAVAÇÃO REAL ativado!");
        refresh(true);
      } else if (errEl) {
        errEl.textContent = (res && res.erro) || "Falha ao ativar Modo Real.";
        errEl.hidden = false;
      }
    } finally {
      if (btnOk) btnOk.disabled = false;
    }
  });
}

async function toggleModoOperacao(triggerEl) {
  const atual = triggerEl?.dataset?.modo || $("#modo")?.dataset?.modo || "simulacao";
  const proximo = atual === "simulacao" ? "real" : "simulacao";
  if (proximo === "real") {
    abrirModalAtivarModoReal();
    return;
  }
  ["#modo", "#modo-cfg"].forEach((s) => { const b = $(s); if (b) b.disabled = true; });
  try {
    const res = await post("/api/sistema/modo", { modo: proximo });
    if (res && res.ok) {
      syncModeSwitches(res.modo, res.expira_em, res.motivo);
      toast("🧪 Modo SIMULAÇÃO ativado (nada será gravado no IXC).");
      refresh(true);
    } else {
      toast("✖ " + (res?.erro || "Falha ao alterar modo."));
    }
  } finally {
    ["#modo", "#modo-cfg"].forEach((s) => { const b = $(s); if (b) b.disabled = false; });
  }
}

["#modo", "#modo-cfg"].forEach((sel) => {
  const el = $(sel);
  if (el) el.onclick = () => toggleModoOperacao(el);
});

async function initBuildBadge() {
  const b = $("#build-badge");
  if (!b) return;
  const st = await api("/api/sistema/upgrade-status");
  if (!st || !st.ok) return;
  const bid = st.build_id || "local";
  b.dataset.buildId = bid;
  b.textContent = `📦 ${bid.slice(0, 18)}`;
  const u = st.ultimo_upgrade;
  if (u && u.timestamp) {
    const resumo = u.ok
      ? `Último upgrade OK em ${u.timestamp} (${u.arquivos_validados || 0} arquivos validados)`
      : `Último upgrade com aviso em ${u.timestamp}: ${u.erro || "verifique logs"}`;
    b.title = `Build: ${bid} · ${resumo}`;
  } else {
    b.title = `Build em execução: ${bid}`;
  }
}

function aguardarVoltaServidor(buildAnterior) {
  setTimeout(() => {
    const checkBack = setInterval(async () => {
      try {
        const r = await fetch("/api/health", { cache: "no-store" });
        if (r.ok) {
          const d = await r.json().catch(() => ({}));
          // Só recarrega quando o processo novo subir (build_id diferente) ou após fallback
          if (!buildAnterior || !d.build_id || d.build_id !== buildAnterior) {
            clearInterval(checkBack);
            window.location.reload();
          }
        }
      } catch (_) {}
    }, 900);
  }, 1400);
}

initBuildBadge();

const selAtualizacao = $("#sel-atualizacao");
const btnSyncSalvar = $("#btn-sync-salvar");
const syncActionsGroup = $("#sync-actions-group");
const btnGitEnviar = $("#btn-git-enviar");
const btnGitReceber = $("#btn-git-receber");

if (btnSyncSalvar && selAtualizacao) {
  btnSyncSalvar.onclick = async () => {
    const modoSel = selAtualizacao.value || "checar";
    if (modoSel === "upgrade_local") {
      const ok = confirm(
        "⬆️ Executar UPGRADE COMPLETO local do sistema agora?\n\n" +
        "Etapas automáticas:\n" +
        "1. Backup do banco SQLite (data/backups/)\n" +
        "2. Verificação de dependências (requirements.txt)\n" +
        "3. Validação de sintaxe (pré-voo) e migração do banco\n" +
        "4. Subida da nova versão com recarga limpa do navegador"
      );
      if (!ok) return;
      const buildAnt = $("#build-badge")?.dataset?.buildId || "";
      btnSyncSalvar.disabled = true;
      btnSyncSalvar.textContent = "⏳ Atualizando…";
      if (pollingTimer) clearInterval(pollingTimer);
      const res = await post("/api/sistema/upgrade", { git_pull: false });
      if (!res || !res.ok) {
        toast("✖ " + (res?.erro || "Não foi possível iniciar o upgrade."));
        btnSyncSalvar.disabled = false;
        btnSyncSalvar.textContent = "💾 Salvar";
        pollingTimer = setInterval(refresh, 3000);
        return;
      }
      toast("⬆️ Upgrade em andamento (backup + pré-voo + migração)… recarregando automaticamente.");
      aguardarVoltaServidor(buildAnt || res.build_id || "");
      return;
    }

    // Checar atualização / Sincronizar GitHub -> consulta status e exibe botões Enviar e Receber
    btnSyncSalvar.disabled = true;
    btnSyncSalvar.textContent = "⏳ Checando…";
    const st = await api("/api/sistema/git-status?fetch=1");
    btnSyncSalvar.disabled = false;
    btnSyncSalvar.textContent = "💾 Salvar";

    if (syncActionsGroup) syncActionsGroup.hidden = false;
    if (!st || !st.ok) {
      toast("⚠ " + (st?.erro || "Não foi possível checar o GitHub."));
      return;
    }
    const loc = st.alteracoes_locais || 0;
    const env = (st.para_enviar || 0) + (loc > 0 ? 1 : 0);
    const rec = st.para_receber || 0;
    if (btnGitEnviar) btnGitEnviar.textContent = env > 0 ? `⬆️ Enviar (${loc || st.para_enviar})` : "⬆️ Enviar";
    if (btnGitReceber) btnGitReceber.textContent = rec > 0 ? `⬇️ Receber (${rec})` : "⬇️ Receber";
    const resumo = `Git ${st.branch} (${st.commit}): ${loc} alteração(ões) local(is) · ${st.para_enviar} p/ enviar · ${rec} p/ receber`;
    const fb = $("#cfg-git-feedback");
    if (fb) {
      fb.textContent = st.aviso ? `${resumo} · Aviso: ${st.aviso}` : `✔ ${resumo}`;
    }
    toast(st.aviso ? `${resumo} (aviso: ${st.aviso})` : `✔ ${resumo}`);
  };
}

if (btnGitEnviar) {
  btnGitEnviar.onclick = async () => {
    const ok = confirm(
      "⬆️ Enviar as alterações locais para o seu repositório privado no GitHub?\n\n" +
      "(.env, banco SQLite e exports permanecem protegidos no .gitignore)"
    );
    if (!ok) return;
    btnGitEnviar.disabled = true;
    btnGitEnviar.textContent = "⏳ Enviando…";
    const res = await post("/api/sistema/git-enviar", {});
    btnGitEnviar.disabled = false;
    btnGitEnviar.textContent = "⬆️ Enviar";
    if (res && res.ok) {
      toast(`✅ ${res.mensagem || "Enviado para o GitHub com sucesso!"}`);
    } else {
      toast("✖ " + (res?.erro || "Falha ao enviar para o GitHub."));
    }
  };
}

if (btnGitReceber) {
  btnGitReceber.onclick = async () => {
    const ok = confirm(
      "⬇️ Receber atualizações do GitHub (git pull) e aplicar upgrade automático se houver novidades?"
    );
    if (!ok) return;
    const buildAnt = $("#build-badge")?.dataset?.buildId || "";
    btnGitReceber.disabled = true;
    btnGitReceber.textContent = "⏳ Recebendo…";
    const res = await post("/api/sistema/git-receber", {});
    if (res && res.ok) {
      toast(`✅ ${res.mensagem || "Repositório atualizado!"}`);
      if (res.reiniciando) {
        if (pollingTimer) clearInterval(pollingTimer);
        aguardarVoltaServidor(buildAnt || res.build_id || "");
        return;
      }
    } else {
      toast("✖ " + (res?.erro || "Falha ao receber atualizações."));
    }
    btnGitReceber.disabled = false;
    btnGitReceber.textContent = "⬇️ Receber";
  };
}

let lanStateCache = null;

async function refreshLanStatus() {
  const badge = $("#lan-status-badge");
  const btn = $("#btn-lan-toggle");
  const btnCopy = $("#btn-lan-copiar");
  const box = $("#lan-info-box");
  if (!badge || !btn || !box) return;
  const r = await api("/api/sistema/lan");
  if (!r || !r.ok) return;
  lanStateCache = r;
  if (r.lan_aberta) {
    badge.className = "st SUCESSO";
    badge.textContent = "🟢 Aberto para LAN";
    btn.className = "act bad";
    btn.textContent = "⛔ Fechar LAN e Remover Acesso";
    if (btnCopy) { btnCopy.hidden = false; btnCopy.dataset.url = r.url_lan; }
    box.innerHTML = `Outros PCs na mesma rede podem acessar: <b><code>${esc(r.url_lan)}</code></b>`;
  } else {
    badge.className = "st PENDENTE";
    badge.textContent = "🔒 Somente este PC";
    btn.className = "act ok";
    btn.textContent = "🌐 Abrir para LAN";
    if (btnCopy) btnCopy.hidden = true;
    box.innerHTML = `Modo local ativo (<code>${esc(r.url_local)}</code>). Ao abrir para LAN, o link será <b><code>${esc(r.url_lan)}</code></b>.`;
  }
}

$("#btn-lan-copiar")?.addEventListener("click", async (e) => {
  const url = e.currentTarget.dataset.url || lanStateCache?.url_lan || "";
  if (url) await copiarTexto(url, e.currentTarget);
});

$("#btn-lan-toggle")?.addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const abrir = !(lanStateCache && lanStateCache.lan_aberta);
  const msg = abrir
    ? `Abrir o painel para outros computadores na rede local (${lanStateCache?.url_lan || "LAN"})? Fica ativo enquanto o servidor estiver aberto no CMD.`
    : "Fechar acesso da rede local, remover regra do firewall e encerrar sessões externas?";
  if (!confirm(msg)) return;
  btn.disabled = true;
  btn.textContent = abrir ? "⏳ Abrindo LAN…" : "⏳ Fechando LAN…";
  const res = await post("/api/sistema/lan", { abrir });
  btn.disabled = false;
  if (!res || !res.ok) {
    toast("✖ " + (res?.erro || "Falha ao alterar modo LAN."));
    refreshLanStatus();
    return;
  }
  await refreshLanStatus();
  const box = $("#lan-info-box");
  if (abrir && !res.firewall_ok && res.comando_firewall && box) {
    box.innerHTML = `Aberto em <b><code>${esc(res.url_lan)}</code></b> (ativo enquanto o CMD estiver aberto).<br><small>⚠️ Se outro PC não conseguir abrir, rode no PowerShell como Admin: <code>${esc(res.comando_firewall)}</code></small>`;
  }
  toast(abrir ? `🌐 LAN aberta em ${res.url_lan} (sem reiniciar!)` : `⛔ LAN fechada (${res.sessoes_encerradas || 0} sessão(ões) externa(s) encerrada(s)).`);
});

const btnReloadSrv = $("#btn-reload-srv");
if (btnReloadSrv) {
  btnReloadSrv.onclick = async () => {
    if (!confirm("Reiniciar o bot e o painel agora? (Leva ~2 segundos e recarrega a página automaticamente)")) return;
    const buildAnt = $("#build-badge")?.dataset?.buildId || "";
    btnReloadSrv.disabled = true;
    btnReloadSrv.textContent = "⏳ Reiniciando…";
    if (pollingTimer) clearInterval(pollingTimer);
    const res = await post("/api/sistema/reiniciar", {});
    if (!res || !res.ok) {
      toast("✖ " + (res?.erro || "Não foi possível reiniciar."));
      btnReloadSrv.disabled = false;
      btnReloadSrv.textContent = "🔄 Reiniciar Servidor";
      pollingTimer = setInterval(refresh, 3000);
      return;
    }
    toast("🔄 Reiniciando servidor… aguardando reconexão automática.");
    aguardarVoltaServidor(buildAnt || res.build_id || "");
  };
}

const btnCfgPingTg = $("#btn-cfg-ping-tg");
if (btnCfgPingTg) {
  btnCfgPingTg.onclick = async () => {
    btnCfgPingTg.disabled = true;
    btnCfgPingTg.classList.add("btn-busy");
    try {
      await checkConexoes(true, "telegram");
    } finally {
      btnCfgPingTg.disabled = false;
      btnCfgPingTg.classList.remove("btn-busy");
    }
  };
}

const btnCfgPing = $("#btn-cfg-ping");
if (btnCfgPing) {
  btnCfgPing.onclick = async () => {
    btnCfgPing.disabled = true;
    btnCfgPing.classList.add("btn-busy");
    try {
      await checkConexoes(true, "ambos");
    } finally {
      btnCfgPing.disabled = false;
      btnCfgPing.classList.remove("btn-busy");
    }
  };
}

async function executarLogoutSuave({ todas = false } = {}) {
  isLoggingOut = true;
  if (pollingTimer) clearInterval(pollingTimer);
  const nomeOp = (
    (typeof operadorAtual === "string" && operadorAtual.trim())
    || ($("#operador-badge")?.textContent || "").replace(/^[^\p{L}\p{N}]+/u, "").trim()
    || "operador"
  );
  setBootOverlay({
    visible: true,
    title: `Até logo, ${nomeOp}`,
    sub: todas ? "Encerrando todas as sessões com segurança…" : "Encerrando sessão com segurança…",
    entering: true,
  });
  const minDelay = prefersReducedMotion() ? 0 : 540;
  try {
    await Promise.all([
      post("/api/auth/logout", todas ? { todas: true } : {}).catch(() => {}),
      new Promise((resolve) => setTimeout(resolve, minDelay)),
    ]);
  } catch (_) {}
  try {
    sessionStorage.removeItem("onupilot_active_tab");
    sessionStorage.removeItem("onupilot_just_logged_in");
  } catch (_) {}
  window.location.href = "/?logout=1";
}

const btnLogoutAll = $("#btn-logout-all");
if (btnLogoutAll) {
  btnLogoutAll.onclick = async () => {
    if (!confirm("Encerrar todas as sessões autenticadas deste operador e sair?")) return;
    btnLogoutAll.disabled = true;
    await executarLogoutSuave({ todas: true });
  };
}

const btnLogout = $("#btn-logout");
if (btnLogout) {
  btnLogout.onclick = async () => {
    btnLogout.disabled = true;
    await executarLogoutSuave({ todas: false });
  };
}

// ==========================================================
// Aba Config: Políticas Operacionais & Motor IA Isolado (KB)
// ==========================================================
let cfgPoliticasTs = 0;

function aplicarPoliticasDom(p) {
  if (!p || typeof p !== "object") return;
  const selOnu = $("#pol-onu-antiga");
  const chkRev = $("#pol-revisao-assistida");
  const chkObs = $("#pol-intencao-composta");
  const chkTopo = $("#pol-id-cliente-topo");
  const chkMapa = $("#pol-mapa-cto-ativo");
  const inpLim = $("#pol-limiar-proposta");
  const inpMinAm = $("#pol-min-amostra-trein");
  const inpGatMapa = $("#pol-gatilhos-mapa-cto");
  const inpGat = $("#pol-gatilhos-troca");
  const fb = $("#pol-feedback");

  if (selOnu && p.onu_antiga_ausente) selOnu.value = p.onu_antiga_ausente;
  if (chkRev && typeof p.incompleta_para_fila_assistida === "boolean") chkRev.checked = p.incompleta_para_fila_assistida;
  if (chkObs && typeof p.detectar_intencao_composta === "boolean") chkObs.checked = p.detectar_intencao_composta;
  if (chkTopo && typeof p.usar_id_cliente_topo === "boolean") chkTopo.checked = p.usar_id_cliente_topo;
  if (chkMapa && typeof p.mapa_cto_avulso_habilitado === "boolean") chkMapa.checked = p.mapa_cto_avulso_habilitado;
  if (inpLim && p.limiar_ocorrencias_proposta !== undefined) inpLim.value = String(p.limiar_ocorrencias_proposta);
  if (inpMinAm && p.kpi_min_amostra_treinamento !== undefined) inpMinAm.value = String(p.kpi_min_amostra_treinamento);
  if ($("#al-cto-rx-limiar") && p.alerta_cto_rx_limiar !== undefined) $("#al-cto-rx-limiar").value = String(p.alerta_cto_rx_limiar);
  if ($("#al-fila-sla-min") && p.alerta_fila_sla_min !== undefined) $("#al-fila-sla-min").value = String(p.alerta_fila_sla_min);
  if ($("#al-resumo-horario") && p.resumo_turno_horario) $("#al-resumo-horario").value = String(p.resumo_turno_horario);
  if ($("#al-proativo-ativo") && typeof p.alerta_proativo_habilitado === "boolean") $("#al-proativo-ativo").checked = p.alerta_proativo_habilitado;
  if ($("#al-resumo-ativo") && typeof p.resumo_turno_habilitado === "boolean") $("#al-resumo-ativo").checked = p.resumo_turno_habilitado;
  if (inpGatMapa && Array.isArray(p.gatilhos_mapa_cto)) {
    inpGatMapa.value = p.gatilhos_mapa_cto.join(", ");
  }
  if (inpGat && Array.isArray(p.gatilhos_troca_ont_observacao)) {
    inpGat.value = p.gatilhos_troca_ont_observacao.join(", ");
  }
  if (fb) fb.textContent = "✔ Políticas ativas em rules_config.json (hot-reload sem reiniciar).";
}

function aplicarStatusKbLlmDom(st) {
  if (!st || typeof st !== "object") return;
  const provEl = $("#kb-llm-provider");
  const modEl = $("#kb-llm-modelo");
  const dbEl = $("#kb-llm-db-path");
  const provRaw = String(st.provider || "off").toLowerCase();
  if (provEl) provEl.textContent = formatarProviderKbLlm(provRaw);
  if (modEl) modEl.textContent = provRaw === "off" ? "— (desligado)" : (st.modelo || st.model || "qwen2.5:3b");
  if (dbEl) dbEl.textContent = st.kb_db_path || st.database_path || "data/knowledge_base.db";
}

function aplicarStatusGeoDom(st) {
  if (!st || typeof st !== "object") return;
  const atEl = $("#geo-ativas-val");
  const ixcEl = $("#geo-ixc-val");
  const pendEl = $("#geo-pendentes-val");
  const fbEl = $("#cfg-geo-feedback");
  if (atEl) atEl.textContent = `${Number(st.ativas || 0)} (${Number(st.inativas || 0)} inativas)`;
  if (ixcEl) ixcEl.textContent = `${Number(st.vinculadas_ixc || 0)} / ${Number(st.ativas || 0)}`;
  if (pendEl) pendEl.textContent = String(Number(st.auditorias_pendentes || 0));
  if (fbEl && st.atualizado_em) {
    fbEl.textContent = `✔ Último sync KML: ${fmt(st.atualizado_em)} · Raio ${st.raio_padrao_m || 250}m→${st.raio_expandido_m || 600}m (${st.geo_db_path || "geo_cto.db"} cifrado).`;
  }
}

function bytesToBase64(bytes) {
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function base64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function cifrarUploadKmlEmTransito(rawBytes, ticket) {
  if (!window.crypto || !window.crypto.subtle || !ticket?.key_b64 || !ticket?.ticket_id) {
    return null;
  }
  const keyBytes = base64ToBytes(ticket.key_b64);
  const cryptoKey = await window.crypto.subtle.importKey(
    "raw",
    keyBytes,
    { name: "AES-GCM" },
    false,
    ["encrypt"]
  );
  const nonce = window.crypto.getRandomValues(new Uint8Array(12));
  const ts = Math.floor(Date.now() / 1000);
  const ctx = "kml-upload";
  const aadStr = `v1|AES-256-GCM|${ts}|${ctx}|${ticket.ticket_id}`;
  const aadBytes = new TextEncoder().encode(aadStr);
  const ctBuf = await window.crypto.subtle.encrypt(
    { name: "AES-GCM", iv: nonce, additionalData: aadBytes },
    cryptoKey,
    rawBytes
  );
  return {
    v: 1,
    alg: "AES-256-GCM",
    ts,
    context: ctx,
    ticket_id: ticket.ticket_id,
    nonce: bytesToBase64(nonce),
    ciphertext: bytesToBase64(new Uint8Array(ctBuf)),
  };
}

async function refreshConfigBlindagem(forcar = false) {
  const now = Date.now();
  if (!forcar && cfgPoliticasTs && (now - cfgPoliticasTs) < 25000) return;
  const cardPol = $("#card-politicas");
  const editandoPol = Boolean(!forcar && cardPol && document.activeElement && cardPol.contains(document.activeElement));

  const [polRes, llmRes, geoRes, tgDestRes] = await Promise.all([
    editandoPol ? Promise.resolve(null) : api("/api/sistema/politicas"),
    api("/api/aprendizado/llm/status"),
    isAdminUser ? api("/api/admin/geo/status") : Promise.resolve(null),
    isAdminUser ? api("/api/admin/telegram/destinos") : Promise.resolve(null),
  ]);
  cfgPoliticasTs = now;
  if (polRes && polRes.ok && polRes.politicas && !editandoPol) {
    aplicarPoliticasDom(polRes.politicas);
  }
  if (llmRes && llmRes.ok) {
    aplicarStatusKbLlmDom(llmRes);
  }
  if (geoRes && geoRes.ok) {
    aplicarStatusGeoDom(geoRes);
  }
  if (tgDestRes && tgDestRes.ok) {
    renderTelegramDestinos(tgDestRes.destinos || []);
  }
}

function renderTelegramDestinos(destinos) {
  const wrap = $("#tg-destinos-list");
  if (!wrap) return;
  const lista = Array.isArray(destinos) ? destinos : [];
  if (!lista.length) {
    wrap.innerHTML = `<div class="kpi-empty-mini">Nenhum canal registrado ainda. Envie <code>/homologar_canal</code> no grupo do Telegram ou registre o Chat ID acima.</div>`;
    return;
  }
  const rows = lista.map((d) => {
    const st = String(d.status || "PENDENTE").toUpperCase();
    const stCls = st === "APROVADO" ? "SUCESSO" : (st === "REVOGADO" ? "REJEITADA" : "PENDENTE");
    const escopos = Array.isArray(d.escopos) && d.escopos.length ? d.escopos.join(", ") : "—";
    const acoes = st === "APROVADO"
      ? `<button type="button" class="btn-mini pri" data-tg-dest-act="testar" data-cid="${esc(d.chat_id)}">📨 Testar</button>
         <button type="button" class="btn-danger-outline" data-tg-dest-act="revogar" data-cid="${esc(d.chat_id)}">✖ Revogar</button>`
      : `<button type="button" class="btn-ok-outline" data-tg-dest-act="aprovar" data-cid="${esc(d.chat_id)}">✔ Homologar ADM</button>`;
    return `<tr>
      <td class="val">${esc(d.chat_id)}</td>
      <td><b>${esc(d.titulo || "Canal")}</b><br><small class="lbl">${esc(d.tipo || "group")}</small></td>
      <td><span class="st ${stCls}">${esc(st)}</span></td>
      <td><small>${esc(escopos)}</small></td>
      <td><small>${esc(d.aprovado_por || "—")}</small></td>
      <td><div style="display:flex;gap:6px;flex-wrap:wrap">${acoes}</div></td>
    </tr>`;
  });
  wrap.innerHTML = table(["Chat ID", "Grupo / Canal", "Status SbD", "Escopos", "Homologado por", "Ação ADM"], rows);
}

$("#btn-al-salvar")?.addEventListener("click", async () => {
  const payload = {
    alerta_proativo_habilitado: Boolean($("#al-proativo-ativo")?.checked),
    resumo_turno_habilitado: Boolean($("#al-resumo-ativo")?.checked),
    alerta_cto_rx_limiar: Math.max(2, parseInt($("#al-cto-rx-limiar")?.value || "3", 10) || 3),
    alerta_fila_sla_min: Math.max(5, parseInt($("#al-fila-sla-min")?.value || "20", 10) || 20),
    resumo_turno_horario: $("#al-resumo-horario")?.value || "18:30",
  };
  const res = await post("/api/sistema/politicas", payload);
  if (res && res.ok) {
    if (res.politicas) aplicarPoliticasDom(res.politicas);
    toast("🛡️ Regras de alertas proativos e resumo de turno salvas!");
  } else {
    toast(res?.erro || "Erro ao salvar regras de alerta.");
  }
});

$("#btn-tg-dest-reg")?.addEventListener("click", async () => {
  const chatId = ($("#tg-dest-reg-id")?.value || "").trim();
  const titulo = ($("#tg-dest-reg-titulo")?.value || "").trim();
  if (!chatId) { toast("Informe o Chat ID."); return; }
  const res = await post("/api/admin/telegram/destinos/registrar", { chat_id: chatId, titulo });
  if (res && res.ok) {
    $("#tg-dest-reg-id").value = "";
    $("#tg-dest-reg-titulo").value = "";
    toast("Canal registrado como PENDENTE para homologação ADM.");
    const listRes = await api("/api/admin/telegram/destinos");
    if (listRes?.ok) renderTelegramDestinos(listRes.destinos || []);
  } else {
    toast(res?.erro || "Falha ao registrar canal.");
  }
});

$("#tg-destinos-list")?.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-tg-dest-act]");
  if (!b) return;
  const act = b.dataset.tgDestAct;
  const cid = b.dataset.cid;
  if (!cid) return;
  b.disabled = true;
  try {
    if (act === "aprovar") {
      const res = await post(`/api/admin/telegram/destinos/${encodeURIComponent(cid)}/aprovar`, {
        escopos: ["alertas_cto_sla", "resumo_turno", "orientacao_tecnicos"],
      });
      if (res?.ok) toast(`✔ Canal ${cid} homologado e auditado em SHA-256.`);
      else toast(res?.erro || "Falha ao homologar.");
    } else if (act === "revogar") {
      const res = await post(`/api/admin/telegram/destinos/${encodeURIComponent(cid)}/revogar`, {});
      if (res?.ok) toast(`Canal ${cid} revogado.`);
      else toast(res?.erro || "Falha ao revogar.");
    } else if (act === "testar") {
      const res = await post(`/api/admin/telegram/destinos/${encodeURIComponent(cid)}/testar`, {});
      if (res?.ok) toast(`📨 Mensagem de validação enviada ao canal ${cid}.`);
      else toast(res?.erro || "Falha ao enviar teste.");
    }
    const listRes = await api("/api/admin/telegram/destinos");
    if (listRes?.ok) renderTelegramDestinos(listRes.destinos || []);
  } finally {
    b.disabled = false;
  }
});

const btnPolSalvar = $("#btn-pol-salvar");
if (btnPolSalvar) {
  btnPolSalvar.onclick = async () => {
    const cardPol = $("#card-politicas");
    const fb = $("#pol-feedback");
    const gatilhosMapaRaw = ($("#pol-gatilhos-mapa-cto")?.value || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const gatilhosRaw = ($("#pol-gatilhos-troca")?.value || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const limiarNum = Math.max(1, parseInt($("#pol-limiar-proposta")?.value || "2", 10) || 2);
    const minAmostraNum = Math.max(1, parseInt($("#pol-min-amostra-trein")?.value || "5", 10) || 5);
    const payload = {
      onu_antiga_ausente: $("#pol-onu-antiga")?.value || "inferir_ixc_confirmar",
      incompleta_para_fila_assistida: Boolean($("#pol-revisao-assistida")?.checked),
      detectar_intencao_composta: Boolean($("#pol-intencao-composta")?.checked),
      usar_id_cliente_topo: Boolean($("#pol-id-cliente-topo")?.checked),
      mapa_cto_avulso_habilitado: Boolean($("#pol-mapa-cto-ativo")?.checked),
      limiar_ocorrencias_proposta: limiarNum,
      kpi_min_amostra_treinamento: minAmostraNum,
      gatilhos_mapa_cto: gatilhosMapaRaw,
      gatilhos_troca_ont_observacao: gatilhosRaw,
    };
    btnPolSalvar.disabled = true;
    setCardLoading(cardPol, true, btnPolSalvar);
    try {
      const res = await post("/api/sistema/politicas", payload);
      if (res && res.ok) {
        if (res.politicas) aplicarPoliticasDom(res.politicas);
        setDirtyState("config", false);
        cfgPoliticasTs = Date.now();
        if (fb) fb.textContent = `✔ Políticas salvas e auditadas às ${new Date().toLocaleTimeString("pt-BR")}.`;
        toast("🛡️ Políticas operacionais salvas com sucesso!");
      } else {
        if (fb) fb.textContent = `✖ ${res?.erro || "Erro ao salvar políticas."}`;
        toast("✖ " + (res?.erro || "Falha ao salvar políticas."));
      }
    } finally {
      setCardLoading(cardPol, false, btnPolSalvar);
      btnPolSalvar.disabled = false;
    }
  };
}

const btnKbLlmTestar = $("#btn-kb-llm-testar");
if (btnKbLlmTestar) {
  btnKbLlmTestar.onclick = async () => {
    const cardKb = $("#card-kb-llm");
    const fb = $("#cfg-kb-llm-feedback");
    btnKbLlmTestar.disabled = true;
    setCardLoading(cardKb, true, btnKbLlmTestar);
    try {
      const res = await post("/api/aprendizado/llm/testar", {});
      await refreshConfigBlindagem(true);
      if (res && res.ok) {
        const msg = res.mensagem || res.detalhe || `Motor KB (${formatarProviderKbLlm(res.provider)}) respondeu com sucesso${res.latencia_ms ? ` em ${res.latencia_ms} ms` : ""}.`;
        if (fb) fb.textContent = `✔ ${msg}`;
        toast(`🔌 ${msg}`);
      } else {
        const prov = String(res?.provider || "off").toLowerCase();
        const aviso = prov === "off"
          ? "Motor IA está desligado (modo 100% determinístico ativo). Defina KB_LLM_PROVIDER=ollama ou openai_compat no .env se desejar ativá-lo."
          : (res?.erro || "Não foi possível conectar ao motor KB.");
        if (fb) fb.textContent = `ℹ️ ${aviso}`;
        toast(prov === "off" ? "ℹ️ Motor IA está desligado (100% Determinístico)." : `⚠ ${aviso}`);
      }
    } finally {
      setCardLoading(cardKb, false, btnKbLlmTestar);
      btnKbLlmTestar.disabled = false;
    }
  };
}

const inpGeoKmlFile = $("#inp-geo-kml-file");
const btnGeoUpload = $("#btn-geo-upload");
if (btnGeoUpload && inpGeoKmlFile) {
  btnGeoUpload.onclick = () => {
    inpGeoKmlFile.value = "";
    inpGeoKmlFile.click();
  };
  inpGeoKmlFile.onchange = async () => {
    const file = inpGeoKmlFile.files?.[0];
    if (!file) return;
    const cardGeo = $("#card-geo-cto");
    const fb = $("#cfg-geo-feedback");
    btnGeoUpload.disabled = true;
    setCardLoading(cardGeo, true, btnGeoUpload);
    try {
      const buf = await file.arrayBuffer();
      const rawBytes = new Uint8Array(buf);
      let payload = { filename: file.name };
      const ticket = await post("/api/admin/geo/transit-key", {});
      const envelope = ticket?.ok ? await cifrarUploadKmlEmTransito(rawBytes, ticket) : null;
      if (envelope) {
        payload.envelope = envelope;
      } else {
        payload.file_b64 = bytesToBase64(rawBytes);
      }
      let res = await post("/api/admin/geo/kml/sync", payload);
      if (!res?.ok && payload.envelope && String(res?.erro || "").includes("expirada")) {
        const retryTk = await post("/api/admin/geo/transit-key", {});
        const retryEnv = retryTk?.ok ? await cifrarUploadKmlEmTransito(rawBytes, retryTk) : null;
        if (retryEnv) {
          res = await post("/api/admin/geo/kml/sync", { filename: file.name, envelope: retryEnv });
        }
      }
      if (res && res.ok) {
        await refreshConfigBlindagem(true);
        kpisSig = "";
        const msg = `Malha KML sincronizada (${res.modo_transito || "AES-256-GCM"}): ${res.processadas} CTOs ativas · ${res.vinculadas_ixc} vinculadas ao IXC · ${res.inativadas} inativadas.`;
        if (fb) fb.textContent = `✔ ${msg}`;
        toast(`🗺️ ${msg}`);
      } else {
        if (fb) fb.textContent = `✖ ${res?.erro || "Falha ao importar KML/KMZ."}`;
        toast("✖ " + (res?.erro || "Falha ao importar KML/KMZ."));
      }
    } catch (err) {
      toast("✖ Erro ao processar arquivo KML/KMZ: " + String(err?.message || err));
    } finally {
      setCardLoading(cardGeo, false, btnGeoUpload);
      btnGeoUpload.disabled = false;
    }
  };
}

const btnGeoVincularIxc = $("#btn-geo-vincular-ixc");
if (btnGeoVincularIxc) {
  btnGeoVincularIxc.onclick = async () => {
    const cardGeo = $("#card-geo-cto");
    btnGeoVincularIxc.disabled = true;
    setCardLoading(cardGeo, true, btnGeoVincularIxc);
    try {
      const res = await post("/api/admin/geo/vincular-ixc", {});
      if (res && res.ok) {
        await refreshConfigBlindagem(true);
        toast(`🔗 Vínculo IXC atualizado: ${res.novos_vinculos || 0} novo(s) vínculo(s) em ${res.total_ativas || 0} CTOs.`);
      } else {
        toast("⚠ " + (res?.erro || "Não foi possível consultar rad_caixa_ftth no IXC."));
      }
    } finally {
      setCardLoading(cardGeo, false, btnGeoVincularIxc);
      btnGeoVincularIxc.disabled = false;
    }
  };
}

// ==========================================================
// Aba Admin-Only 📊 KPIs: Executivo, Diagnóstico de Erros & Adaptação
// ==========================================================
const KPI_FAMILIA_UI = {
  envio_tecnico: {
    icone: "📝",
    rotulo: "Envio / Padrão da Mensagem",
    curto: "Envio / Mensagem",
    cls: "fam-envio",
    desc: "Campos ausentes, MAC invertido ou formato fora do modelo no Telegram.",
  },
  regras_negocio: {
    icone: "🛡️",
    rotulo: "Travas & Regras de Negócio",
    curto: "Travas de Negócio",
    cls: "fam-negocio",
    desc: "Proteções automáticas: sem O.S. aberta, técnico divergente, porta ocupada ou múltiplos contratos.",
  },
  infra_ixc_olt: {
    icone: "📡",
    rotulo: "Infraestrutura OLT / IXC / Óptico",
    curto: "Infra OLT/IXC/Óptico",
    cls: "fam-infra",
    desc: "Sinal óptico crítico/LOS, ONU ausente na OLT, IP de bloqueio ou falha de comunicação.",
  },
  rejeicao_operacional: {
    icone: "⛔",
    rotulo: "Rejeição Operacional da Central",
    curto: "Rejeições da Central",
    cls: "fam-rejeicao",
    desc: "Solicitações dispensadas manualmente pelo operador com justificativa registrada.",
  },
};

function fmtKpiPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "0.0";
  return Number(val).toFixed(1);
}

function fmtTempoPoupado(minRaw) {
  const m = Math.max(0, Math.round(Number(minRaw || 0)));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `${h}h ${rem}m (${m} min)` : `${h}h (${m} min)`;
}

function buildKpisQueryString() {
  const params = new URLSearchParams();
  params.set("periodo", kpisFiltro.periodo || "30d");
  if (kpisFiltro.data_inicio) params.set("data_inicio", kpisFiltro.data_inicio);
  if (kpisFiltro.data_fim) params.set("data_fim", kpisFiltro.data_fim);
  if (kpisFiltro.tipo) params.set("tipo", kpisFiltro.tipo);
  if (kpisFiltro.tecnico) params.set("tecnico", kpisFiltro.tecnico);
  return params.toString();
}

function syncKpisFilterUi(tecnicosDisponiveis = null) {
  const qs = buildKpisQueryString();
  const csvLink = $("#btn-kpi-csv");
  if (csvLink) csvLink.href = `/api/admin/kpis/csv?${qs}`;
  const pdfLink = $("#btn-kpi-pdf");
  if (pdfLink) pdfLink.href = `/api/admin/kpis/relatorio?${qs}`;

  const hasCustomDates = Boolean(kpisFiltro.data_inicio || kpisFiltro.data_fim);
  document.querySelectorAll("#kpi-controls-card button[data-kpi-periodo]").forEach((btn) => {
    const active = !hasCustomDates && btn.dataset.kpiPeriodo === kpisFiltro.periodo;
    btn.classList.toggle("active", active);
  });

  const inpIni = $("#kpi-date-ini");
  const inpFim = $("#kpi-date-fim");
  if (inpIni && document.activeElement !== inpIni && inpIni.value !== kpisFiltro.data_inicio) {
    inpIni.value = kpisFiltro.data_inicio;
  }
  if (inpFim && document.activeElement !== inpFim && inpFim.value !== kpisFiltro.data_fim) {
    inpFim.value = kpisFiltro.data_fim;
  }

  const selTipo = $("#kpi-sel-tipo");
  if (selTipo && document.activeElement !== selTipo && selTipo.value !== kpisFiltro.tipo) {
    selTipo.value = kpisFiltro.tipo;
  }

  const selTec = $("#kpi-sel-tecnico");
  if (selTec && Array.isArray(tecnicosDisponiveis) && document.activeElement !== selTec) {
    const lista = Array.from(new Set(tecnicosDisponiveis.filter(Boolean)));
    if (kpisFiltro.tecnico && !lista.includes(kpisFiltro.tecnico)) {
      lista.unshift(kpisFiltro.tecnico);
    }
    const optsSig = JSON.stringify([lista, kpisFiltro.tecnico]);
    if (selTec.dataset.optsSig !== optsSig) {
      selTec.dataset.optsSig = optsSig;
      selTec.innerHTML = `<option value="">👷 Todos os técnicos</option>` +
        lista.map((t) => `<option value="${esc(t)}" ${t === kpisFiltro.tecnico ? "selected" : ""}>${esc(t)}</option>`).join("");
    }
    selTec.value = kpisFiltro.tecnico;
  }

  const btnClear = $("#btn-kpi-clear");
  if (btnClear) {
    const hasExtraFilter = Boolean(
      kpisFiltro.tecnico || kpisFiltro.tipo || kpisFiltro.data_inicio || kpisFiltro.data_fim || kpisFiltro.periodo !== "30d"
    );
    btnClear.hidden = !hasExtraFilter;
  }
}

let kpisSubTab = "geral";

function applyKpisSubTab() {
  const wrap = $("#kpi-content-wrap");
  if (!wrap) return;
  const map = {
    geral: [".kpi-exec-grid", ".kpi-two-col"],
    rede: ["#kpi-rede-ixc-section"],
    erros: ["#kpi-erros-section"],
    tecnicos: ["#kpi-tecnicos-section", "#kpi-permissoes-ociosas-section"],
    geo: ["#kpi-geo-section"],
  };
  const allSels = [".kpi-exec-grid", ".kpi-two-col", "#kpi-rede-ixc-section", "#kpi-erros-section", "#kpi-tecnicos-section", "#kpi-geo-section", "#kpi-permissoes-ociosas-section"];
  allSels.forEach((sel) => {
    const el = wrap.querySelector(sel);
    if (!el) return;
    if (kpisSubTab === "tudo") el.hidden = false;
    else el.hidden = !(map[kpisSubTab] || []).includes(sel);
  });
  $("#tab-kpis")?.querySelectorAll("button[data-kpi-subtab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.kpiSubtab === kpisSubTab));
}

function ensureKpisShell() {
  const sec = $("#tab-kpis");
  if (!sec || sec.querySelector("#kpi-controls-card")) return;

  sec.innerHTML = `
    <div class="card kpi-header-card" id="kpi-controls-card">
      <div class="kpi-top-row">
        <div>
          <div class="kpi-title-row">
            <h2>📊 KPIs Executivos</h2>
            <span class="kpi-admin-seal">🔒 Visão Exclusiva Admin</span>
          </div>
          <p class="kpi-subtitle">Acompanhamento consolidado de aprovações, rejeições, diagnóstico raiz de falhas e desenvolvimento construtivo dos técnicos em campo.</p>
        </div>
        <div class="kpi-top-actions">
          <span id="kpi-updated-at" class="sync-ts-pill">Aguardando leitura…</span>
          <button type="button" id="btn-kpi-refresh" class="btn-mini pri" title="Recalcular indicadores agora">↻ Atualizar</button>
          <a id="btn-kpi-csv" class="btn-mini ok btn-link" href="/api/admin/kpis/csv?periodo=30d" download="relatorio_kpis_onupilot.csv" title="Baixar relatório executivo completo em CSV">⬇ Exportar CSV</a>
          <a id="btn-kpi-pdf" class="btn-mini neutral btn-link" href="/api/admin/kpis/relatorio?periodo=30d" target="_blank" rel="noopener" title="Abrir Relatório Executivo A4 para imprimir ou salvar como PDF">📄 Exportar PDF Executivo</a>
          <button type="button" id="btn-kpi-quality-guide" class="btn-mini neutral" title="Práticas de Gestão da Qualidade (Pareto, Lean, PDCA, RCA)">🎓 Guia de Qualidade</button>
        </div>
      </div>

      <div class="kpi-filters-bar">
        <div class="kpi-period-group" role="group" aria-label="Período rápido">
          <button type="button" class="kpi-period-btn" data-kpi-periodo="hoje">Hoje</button>
          <button type="button" class="kpi-period-btn" data-kpi-periodo="7d">7 dias</button>
          <button type="button" class="kpi-period-btn active" data-kpi-periodo="30d">30 dias</button>
          <button type="button" class="kpi-period-btn" data-kpi-periodo="90d">90 dias</button>
          <button type="button" class="kpi-period-btn" data-kpi-periodo="tudo">Tudo</button>
        </div>

        <div class="kpi-date-range">
          <label class="kpi-inline-lbl">De <input type="date" id="kpi-date-ini" aria-label="Data inicial"></label>
          <label class="kpi-inline-lbl">Até <input type="date" id="kpi-date-fim" aria-label="Data final"></label>
        </div>

        <select id="kpi-sel-tipo" class="sel-tg kpi-filter-sel" aria-label="Filtrar por tipo de serviço">
          <option value="">📡 Todos os serviços</option>
          <option value="instalacao">⚡ Instalação</option>
          <option value="troca_equipamento">🔧 Troca de Equipamento</option>
          <option value="mudanca_endereco">🚚 Mudança de Endereço</option>
        </select>

        <select id="kpi-sel-tecnico" class="sel-tg kpi-filter-sel" aria-label="Filtrar por técnico">
          <option value="">👷 Todos os técnicos</option>
        </select>

        <button type="button" id="btn-kpi-clear" class="btn-mini neutral" hidden title="Restaurar filtros padrão (30 dias, todos)">✕ Limpar filtros</button>
      </div>
    </div>

    <div class="subtabs-bar" id="kpi-subtabs" role="tablist" aria-label="Seções de KPIs">
      <button type="button" class="subtab-btn active" data-kpi-subtab="geral">📊 Visão Geral</button>
      <button type="button" class="subtab-btn" data-kpi-subtab="rede">🔥 Rede &amp; IXC</button>
      <button type="button" class="subtab-btn" data-kpi-subtab="erros">🔍 Erros &amp; Pareto</button>
      <button type="button" class="subtab-btn" data-kpi-subtab="tecnicos">👷 Técnicos &amp; Desempenho</button>
      <button type="button" class="subtab-btn" data-kpi-subtab="geo">🗺️ Geo-CTO</button>
      <button type="button" class="subtab-btn" data-kpi-subtab="tudo">📈 Tudo</button>
    </div>

    <div id="kpi-content-wrap" class="soft-fade">
      <div class="empty">⏳ Calculando indicadores executivos e diagnóstico inteligente…</div>
    </div>
  `;

  $("#kpi-subtabs")?.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-kpi-subtab]");
    if (!b) return;
    kpisSubTab = b.dataset.kpiSubtab || "tudo";
    applyKpisSubTab();
  });

  const controls = $("#kpi-controls-card");
  controls.addEventListener("click", (e) => {
    const pBtn = e.target.closest("button[data-kpi-periodo]");
    if (pBtn) {
      kpisFiltro.periodo = pBtn.dataset.kpiPeriodo;
      kpisFiltro.data_inicio = "";
      kpisFiltro.data_fim = "";
      kpisSig = "";
      syncKpisFilterUi();
      refreshKpis(true, true);
      return;
    }
  });

  $("#btn-kpi-refresh").addEventListener("click", () => {
    kpisSig = "";
    refreshKpis(true, true);
  });

  $("#btn-kpi-quality-guide")?.addEventListener("click", () => {
    if (window.COP_TUTORIAL) window.COP_TUTORIAL.openKpiQualityModal(getTutorialCtx(), true);
  });

  $("#btn-kpi-clear").addEventListener("click", () => {
    kpisFiltro = { periodo: "30d", data_inicio: "", data_fim: "", tipo: "", tecnico: "" };
    kpisFamiliaErroSel = "todas";
    kpisSig = "";
    syncKpisFilterUi(kpisCache?.filtros?.tecnicos_disponiveis || []);
    refreshKpis(true, true);
  });

  const onDateChange = () => {
    kpisFiltro.data_inicio = ($("#kpi-date-ini")?.value || "").trim();
    kpisFiltro.data_fim = ($("#kpi-date-fim")?.value || "").trim();
    if (kpisFiltro.data_inicio || kpisFiltro.data_fim) {
      kpisFiltro.periodo = "custom";
    } else if (kpisFiltro.periodo === "custom") {
      kpisFiltro.periodo = "30d";
    }
    kpisSig = "";
    syncKpisFilterUi();
    refreshKpis(true, true);
  };
  $("#kpi-date-ini").addEventListener("change", onDateChange);
  $("#kpi-date-fim").addEventListener("change", onDateChange);

  $("#kpi-sel-tipo").addEventListener("change", (e) => {
    kpisFiltro.tipo = e.target.value || "";
    kpisSig = "";
    syncKpisFilterUi();
    refreshKpis(true, true);
  });

  $("#kpi-sel-tecnico").addEventListener("change", (e) => {
    kpisFiltro.tecnico = e.target.value || "";
    kpisSig = "";
    syncKpisFilterUi();
    refreshKpis(true, true);
  });

  $("#kpi-content-wrap").addEventListener("click", onKpisContentClick);
}

function renderKpiTendenciaSvg(tendencia) {
  const dias = Array.isArray(tendencia) ? tendencia : [];
  if (!dias.length) {
    return `<div class="kpi-empty-mini">Sem solicitações registradas no intervalo selecionado para plotar tendência diária.</div>`;
  }

  const W = 620;
  const H = 204;
  const padL = 34;
  const padR = 12;
  const padT = 14;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const maxTotal = Math.max(1, ...dias.map((d) =>
    Number(d.total ?? ((Number(d.sucessos || 0) + Number(d.rejeitadas || 0) + Number(d.falhas || 0) + Number(d.pendentes || 0))))
  ));
  const yTop = maxTotal <= 4 ? 4 : Math.ceil(maxTotal * 1.12);

  const ticks = [0, Math.round(yTop / 2), yTop];
  const gridLines = ticks.map((tk) => {
    const y = Math.round(padT + plotH - (tk / yTop) * plotH);
    return `
      <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="rgba(148,163,184,0.14)" stroke-dasharray="${tk === 0 ? "0" : "3,3"}" />
      <text x="${padL - 7}" y="${y + 4}" text-anchor="end" fill="#94a3b8" font-size="10.5">${tk}</text>`;
  }).join("");

  const n = dias.length;
  const slotW = plotW / n;
  const barW = Math.max(6, Math.min(34, slotW * 0.66));
  const labelEvery = n <= 12 ? 1 : (n <= 24 ? 2 : Math.ceil(n / 10));

  const barsSvg = dias.map((d, i) => {
    const suc = Math.max(0, Number(d.sucessos || 0));
    const rej = Math.max(0, Number(d.rejeitadas || 0));
    const fal = Math.max(0, Number(d.falhas || 0));
    const pen = Math.max(0, Number(d.pendentes || 0));
    const tot = suc + rej + fal + pen;

    const x = padL + i * slotW + (slotW - barW) / 2;
    const hSuc = (suc / yTop) * plotH;
    const hFal = (fal / yTop) * plotH;
    const hRej = (rej / yTop) * plotH;
    const hPen = (pen / yTop) * plotH;

    let curY = padT + plotH;
    const rects = [];
    const pushSeg = (hSeg, color) => {
      if (hSeg <= 0) return;
      curY -= hSeg;
      rects.push(`<rect x="${x.toFixed(1)}" y="${curY.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, hSeg).toFixed(1)}" rx="2" fill="${color}" />`);
    };
    pushSeg(hSuc, "#22c55e");
    pushSeg(hFal, "#f59e0b");
    pushSeg(hRej, "#ef4444");
    pushSeg(hPen, "#64748b");

    const dataIso = String(d.data || "");
    const parts = dataIso.split("-");
    const dataCurta = parts.length === 3 ? `${parts[2]}/${parts[1]}` : dataIso.slice(5);
    const showLbl = (i % labelEvery === 0) || (i === n - 1);
    const tip = `${dataCurta}${parts[0] ? `/${parts[0]}` : ""} — Total: ${tot} | Sucessos: ${suc} | Rejeitadas: ${rej} | Falhas: ${fal}${pen ? ` | Pendentes: ${pen}` : ""}`;

    return `
      <g class="kpi-svg-bar-grp">
        <title>${esc(tip)}</title>
        <rect x="${(padL + i * slotW).toFixed(1)}" y="${padT}" width="${slotW.toFixed(1)}" height="${plotH}" fill="transparent" />
        ${rects.join("")}
        ${tot > 0 && n <= 16 ? `<text x="${(x + barW / 2).toFixed(1)}" y="${Math.max(11, curY - 4).toFixed(1)}" text-anchor="middle" fill="#cbd5e1" font-size="9.5" font-weight="600">${tot}</text>` : ""}
        ${showLbl ? `<text x="${(x + barW / 2).toFixed(1)}" y="${H - 11}" text-anchor="middle" fill="#94a3b8" font-size="10">${esc(dataCurta)}</text>` : ""}
      </g>`;
  }).join("");

  return `
    <div class="kpi-chart-legend">
      <span><i class="kpi-dot" style="background:#22c55e"></i>Sucessos</span>
      <span><i class="kpi-dot" style="background:#ef4444"></i>Rejeitadas</span>
      <span><i class="kpi-dot" style="background:#f59e0b"></i>Falhas</span>
      <span><i class="kpi-dot" style="background:#64748b"></i>Pendentes</span>
    </div>
    <div class="kpi-svg-wrap">
      <svg viewBox="0 0 ${W} ${H}" class="kpi-trend-svg" role="img" aria-label="Gráfico de tendência diária de solicitações">
        ${gridLines}
        ${barsSvg}
      </svg>
    </div>`;
}

function renderKpiPorServicoHtml(porServico) {
  const lista = Array.isArray(porServico) ? porServico : [];
  if (!lista.length) {
    return `<div class="kpi-empty-mini">Sem dados por tipo de serviço no período.</div>`;
  }
  return `<div class="kpi-serv-list">${lista.map((sv) => {
    const info = TIPO_UI[sv.tipo] || { ico: "📡", lbl: sv.rotulo || TIPOS[sv.tipo] || sv.tipo };
    const tot = Math.max(0, Number(sv.total || 0));
    const suc = Math.max(0, Number(sv.sucessos || 0));
    const rej = Math.max(0, Number(sv.rejeitadas || 0));
    const fal = Math.max(0, Number(sv.falhas || 0));
    const taxa = fmtKpiPct(sv.taxa_sucesso_pct);
    const wSuc = tot > 0 ? (suc / tot) * 100 : 0;
    const wRej = tot > 0 ? (rej / tot) * 100 : 0;
    const wFal = tot > 0 ? (fal / tot) * 100 : 0;
    return `
      <div class="kpi-serv-row">
        <div class="kpi-serv-head">
          <span class="kpi-serv-name">${info.ico} <b>${esc(sv.rotulo || info.lbl)}</b> <small class="meta">(${tot} solic.)</small></span>
          <span class="kpi-serv-metrics">
            <span class="kpi-m-ok">✅ ${suc}</span>
            <span class="kpi-m-bad">⛔ ${rej}</span>
            ${fal > 0 ? `<span class="kpi-m-warn">⚠️ ${fal}</span>` : ""}
            <span class="st ${Number(sv.taxa_sucesso_pct || 0) >= 80 ? "SUCESSO" : (tot === 0 ? "" : "PENDENTE")}">${taxa}% aprovação</span>
          </span>
        </div>
        <div class="kpi-stack-bar" title="Sucessos: ${suc} | Rejeitadas: ${rej} | Falhas: ${fal}">
          <span class="seg-ok" style="width:${wSuc.toFixed(1)}%"></span>
          <span class="seg-warn" style="width:${wFal.toFixed(1)}%"></span>
          <span class="seg-bad" style="width:${wRej.toFixed(1)}%"></span>
        </div>
      </div>`;
  }).join("")}</div>`;
}

function renderKpiFunilHtml(funil, totalSolicitacoes) {
  const f = funil || {};
  const etapas = [
    { lbl: "✨ Perfeitas de 1ª (Zero-Touch)", val: Number(f.perfeitas_primeira || 0), cls: "fn-ok", hint: "Chegaram completas no padrão e seguiram direto" },
    { lbl: "🔤 Corrigidas via Fuzzy (Typos)", val: Number(f.corrigidas_fuzzy || 0), cls: "fn-cyan", hint: "Pequenos erros de digitação absorvidos automaticamente" },
    { lbl: "🛟 Revisão Assistida na Fila", val: Number(f.revisao_assistida || 0), cls: "fn-warn", hint: "Encaminhadas à fila para complemento seguro" },
    { lbl: "✏️ Corrigidas no Painel (Central)", val: Number(f.corrigidas_operador || 0), cls: "fn-purple", hint: "Dados ajustados pelo operador antes da subida" },
    { lbl: "🚫 Incompletas / Retidas no Grupo", val: Number(f.incompletas_bloqueadas || 0), cls: "fn-bad", hint: "Mensagens sem dados mínimos para abrir card" },
  ];
  const baseMax = Math.max(
    1,
    Number(totalSolicitacoes || 0),
    ...etapas.map((e) => e.val)
  );
  return `<div class="kpi-funnel-list">${etapas.map((e) => {
    const pct = Math.min(100, (e.val / baseMax) * 100);
    return `
      <div class="kpi-funnel-item" title="${esc(e.hint)}">
        <div class="kpi-funnel-top">
          <span>${esc(e.lbl)}</span>
          <strong class="val">${e.val}</strong>
        </div>
        <div class="kpi-funnel-track">
          <div class="kpi-funnel-fill ${e.cls}" style="width:${pct.toFixed(1)}%"></div>
        </div>
        <div class="kpi-funnel-sub">${esc(e.hint)}</div>
      </div>`;
  }).join("")}</div>`;
}

function renderKpiSaudeInsightsHtml(saude) {
  const s = saude || {};
  const insights = Array.isArray(s.insights_produtivos) ? s.insights_produtivos : [];
  const topRegras = Array.isArray(s.top_regras_uteis) ? s.top_regras_uteis : [];

  const insightsHtml = insights.length
    ? insights.map((ins) => {
        const tipo = String(ins.tipo || "dica").toLowerCase();
        const ico = tipo === "positivo" ? "✅" : (tipo === "atencao" ? "⚠️" : "💡");
        const cls = tipo === "positivo" ? "ins-ok" : (tipo === "atencao" ? "ins-warn" : "ins-info");
        return `
          <div class="kpi-insight-item ${cls}">
            <div class="kpi-insight-title">${ico} <b>${esc(ins.titulo || "Insight Operacional")}</b></div>
            <div class="kpi-insight-txt">${esc(ins.texto || "")}</div>
          </div>`;
      }).join("")
    : `<div class="kpi-empty-mini">O motor analítico gerará recomendações automáticas conforme novas solicitações forem processadas.</div>`;

  const topRegrasHtml = topRegras.length
    ? `<div class="kpi-kb-top-rules">
        <span class="lbl">Regras mais acionadas:</span>
        ${topRegras.slice(0, 5).map((r) => {
          if (typeof r === "string") return `<span class="regra-uso-pill">${esc(r)}</span>`;
          const orig = r.origem || r.termo || "regra";
          const dest = r.destino ? ` → ${r.destino}` : "";
          const usos = r.usos !== undefined ? ` (${r.usos}x)` : "";
          return `<span class="regra-uso-pill">${esc(`${orig}${dest}${usos}`)}</span>`;
        }).join(" ")}
      </div>`
    : "";

  return `
    <div class="kpi-insights-stack">${insightsHtml}</div>
    <div class="kpi-kb-strip">
      <div class="kpi-kb-stat"><span class="lbl">Msgs no Grupo</span><b class="val">${Number(s.mensagens_grupo_total || 0)}</b> <small class="meta">(${Number(s.mensagens_onu_detectadas || 0)} ONU)</small></div>
      <div class="kpi-kb-stat"><span class="lbl">Regras KB Ativas</span><b class="val">${Number(s.regras_kb_ativas || 0)}</b></div>
      <div class="kpi-kb-stat"><span class="lbl">Usos da KB</span><b class="val">${Number(s.usos_regras_kb || 0)}x</b></div>
      <div class="kpi-kb-stat"><span class="lbl">Amostras Pendentes</span><b class="val">${Number(s.amostras_pendentes_kb || 0)}</b></div>
    </div>
    ${topRegrasHtml}`;
}

function renderKpiErrosInnerHtml(errosData) {
  const ie = errosData || {};
  const totalOc = Number(ie.total_ocorrencias || 0);
  const porFamRaw = Array.isArray(ie.por_familia) ? ie.por_familia : [];
  const famMap = {};
  porFamRaw.forEach((f) => { if (f && f.familia) famMap[f.familia] = f; });

  const ordemFamilias = ["envio_tecnico", "regras_negocio", "infra_ixc_olt", "rejeicao_operacional"];
  const cardsFamiliaHtml = ordemFamilias.map((famKey) => {
    const ui = KPI_FAMILIA_UI[famKey];
    const dados = famMap[famKey] || {};
    const qtd = Number(dados.quantidade || 0);
    const pct = fmtKpiPct(dados.percentual || (totalOc > 0 ? (qtd / totalOc) * 100 : 0));
    const isSel = kpisFamiliaErroSel === famKey;
    return `
      <button type="button" class="kpi-fam-card is-compact ${ui.cls} ${isSel ? "active" : ""}" data-kpi-err-fam="${famKey}" title="${esc(dados.descricao || ui.desc)}">
        <div class="kpi-fam-top">
          <span class="kpi-fam-ico">${esc(dados.icone || ui.icone)}</span>
          <span class="kpi-fam-pct">${pct}%</span>
        </div>
        <div class="kpi-fam-qtd val">${qtd}</div>
        <div class="kpi-fam-title">${esc(dados.rotulo || ui.curto)}</div>
        <div class="kpi-fam-bar"><span style="width:${Math.min(100, Number(pct)).toFixed(1)}%"></span></div>
      </button>`;
  }).join("");

  const topCausasAll = Array.isArray(ie.top_causas) ? ie.top_causas : [];
  const topCausas = kpisFamiliaErroSel === "todas"
    ? topCausasAll
    : topCausasAll.filter((c) => c.familia === kpisFamiliaErroSel);

  const maxCausaOc = Math.max(1, ...topCausas.map((c) => Number(c.ocorrencias || 0)));
  const paretoRows = topCausas.slice(0, 8).map((c, idx) => {
    const famUi = KPI_FAMILIA_UI[c.familia] || KPI_FAMILIA_UI.envio_tecnico;
    const oc = Number(c.ocorrencias || 0);
    const pct = fmtKpiPct(c.percentual);
    const barW = Math.min(100, (oc / maxCausaOc) * 100);
    return `
      <tr>
        <td class="val"><b>#${idx + 1}</b></td>
        <td><span class="kpi-fam-tag ${famUi.cls}">${famUi.icone} ${esc(famUi.curto)}</span></td>
        <td>
          <b>${esc(c.titulo || c.codigo || "Ocorrência")}</b>
          <div class="kpi-pareto-bar" style="margin-top:5px;max-width:260px"><span class="${famUi.cls}" style="width:${barW.toFixed(1)}%"></span></div>
        </td>
        <td class="val" style="white-space:nowrap"><b>${oc}x</b> <span class="meta">(${pct}%)</span></td>
        <td>
          <details class="passo-more">
            <summary>💡 Ver causa e solução</summary>
            <div style="margin-top:6px;font-size:12px;line-height:1.45">
              <div><span class="lbl">Motivo:</span> ${esc(c.explicacao || "Desvio operacional identificado.")}</div>
              <div style="margin-top:4px"><span class="lbl">Ação:</span> <b>${esc(c.acao_recomendada || "Revisar dados no painel.")}</b></div>
            </div>
          </details>
        </td>
      </tr>`;
  });
  const paretoHtml = paretoRows.length
    ? table(["#", "Família", "Causa Raiz", "Freq.", "Plano de Ação"], paretoRows)
    : `<div class="kpi-empty-mini">✅ Nenhuma causa de erro registrada${kpisFamiliaErroSel !== "todas" ? " nesta família" : " no período selecionado"}.</div>`;

  const incAll = Array.isArray(ie.incidentes_recentes) ? ie.incidentes_recentes : [];
  const incidentes = kpisFamiliaErroSel === "todas"
    ? incAll
    : incAll.filter((inc) => inc.familia === kpisFamiliaErroSel);

  const incRows = incidentes.map((inc) => {
    const famUi = KPI_FAMILIA_UI[inc.familia] || KPI_FAMILIA_UI.envio_tecnico;
    const sid = inc.solicitacao_id;
    const idHtml = sid ? `<span class="val">#${esc(sid)}</span>` : `<span class="meta">Audit</span>`;
    const cliTecHtml = `
      <div><b>${esc(inc.tecnico || "—")}</b></div>
      <div class="meta">${esc(inc.cliente || "—")}${inc.tipo ? ` · ${esc(TIPOS[inc.tipo] || inc.tipo)}` : ""}</div>`;
    const brutoHtml = inc.detalhe_bruto
      ? `<details class="passo-more"><summary>Ver detalhe técnico</summary><div class="passo-detalhe val" style="font-size:11px;margin-top:4px">${esc(inc.detalhe_bruto)}</div></details>`
      : "";
    const acaoBtn = sid
      ? `<button type="button" class="btn-mini pri" data-kpi-ver-sol="${esc(sid)}" title="Localizar solicitação #${esc(sid)} na Fila ou Histórico">🔎 Ver Histórico</button>`
      : `<span class="meta">—</span>`;

    return `
      <tr>
        <td>${idHtml}</td>
        <td style="white-space:nowrap">${fmt(inc.data_hora)}</td>
        <td>${cliTecHtml}</td>
        <td><span class="kpi-fam-tag ${famUi.cls}">${famUi.icone} ${esc(famUi.curto)}</span></td>
        <td><b>${esc(inc.titulo_amigavel || inc.codigo || "Ocorrência")}</b>${brutoHtml}</td>
        <td>${esc(inc.causa_raiz || "—")}</td>
        <td class="kpi-action-cell">💡 ${esc(inc.acao_recomendada || "—")}</td>
        <td>${acaoBtn}</td>
      </tr>`;
  });

  const filtroAtivoLbl = kpisFamiliaErroSel === "todas"
    ? "Todas as 4 famílias"
    : (KPI_FAMILIA_UI[kpisFamiliaErroSel]?.rotulo || kpisFamiliaErroSel);

  return `
    <div class="kpi-sec-head">
      <div>
        <h3>🔍 Central Inteligente de Diagnóstico de Erros</h3>
        <p class="kpi-sec-sub">Tradução automática de códigos técnicos, travas de negócio e falhas ópticas em causas compreensíveis e ações práticas. Clique em uma família para filtrar.</p>
      </div>
      <div class="kpi-err-toolbar">
        <span class="st ${totalOc === 0 ? "SUCESSO" : "PENDENTE"}">${totalOc} ocorrência(s) mapeada(s)</span>
        <button type="button" class="btn-mini ${kpisFamiliaErroSel === "todas" ? "pri" : "neutral"}" data-kpi-err-fam="todas">Todas (${totalOc})</button>
      </div>
    </div>

    <div class="kpi-fam-grid">${cardsFamiliaHtml}</div>

    <div class="kpi-err-filter-banner">
      <span>Exibindo diagnóstico para: <b>${esc(filtroAtivoLbl)}</b></span>
      ${kpisFamiliaErroSel !== "todas" ? `<button type="button" class="btn-mini neutral" data-kpi-err-fam="todas">✕ Mostrar todas as famílias</button>` : ""}
    </div>

    <div class="kpi-subblock">
      <h4 class="kpi-sub-title">📊 Top Causas Raiz (Pareto &amp; Plano de Ação)</h4>
      ${paretoHtml}
    </div>

    <div class="kpi-subblock">
      <h4 class="kpi-sub-title">🧾 Incidentes Recentes Explicados (${incidentes.length})</h4>
      ${incidentes.length
        ? table(["#ID", "Data/Hora", "Técnico / Cliente", "Família", "O que ocorreu", "Causa Raiz", "Como Resolver / Prevenir", "Ação"], incRows)
        : `<div class="kpi-empty-mini">Nenhum incidente detalhado para o filtro selecionado.</div>`}
    </div>`;
}

function renderKpiTecnicosHtml(tecnicos) {
  const lista = Array.isArray(tecnicos) ? tecnicos : [];
  if (!lista.length) {
    return `<div class="kpi-empty-mini">Nenhum envio de técnico registrado para os filtros atuais.</div>`;
  }

  const rows = lista.map((t) => {
    const ind = Math.max(0, Math.min(100, Number(t.indice_adaptacao || 0)));
    const nivel = String(t.nivel_adaptacao || (ind >= 85 ? "excelente" : (ind >= 65 ? "em_adaptacao" : "requer_apoio")));
    const rotuloNivel = t.rotulo_nivel || (nivel === "amostra_insuficiente" ? "Amostra insuficiente" : (nivel === "excelente" ? "Excelente" : (nivel === "em_adaptacao" ? "Em Adaptação" : "Requer Treinamento")));
    const nivCls = nivel === "amostra_insuficiente" ? "adap-neutral" : (nivel === "excelente" ? "adap-ok" : (nivel === "em_adaptacao" ? "adap-warn" : "adap-bad"));
    const barCls = nivel === "amostra_insuficiente" ? "bar-neutral" : (nivel === "excelente" ? "bar-ok" : (nivel === "em_adaptacao" ? "bar-warn" : "bar-bad"));

    const revTotal = Number(t.em_revisao_assistida || 0) + Number(t.corrigidos_operador || 0);
    const incomp = Number(t.incompletas_grupo || 0);

    let rxHtml = `<span class="meta">—</span>`;
    if (t.rx_medio_dbm !== null && t.rx_medio_dbm !== undefined && !Number.isNaN(Number(t.rx_medio_dbm))) {
      const rxNum = Number(t.rx_medio_dbm);
      const rxQual = classificarSinalRx(rxNum, "");
      rxHtml = `<span class="val">${rxNum.toFixed(1)} dBm</span> <span class="sig-pill ${esc(rxQual.cls)}">${esc(rxQual.lbl)}</span>`;
      if (Number(t.alertas_opticos || 0) > 0) {
        rxHtml += `<div class="meta" style="color:var(--tx-warn-soft)">⚠ ${Number(t.alertas_opticos)} alerta(s) RX</div>`;
      }
    } else if (Number(t.alertas_opticos || 0) > 0) {
      rxHtml = `<span class="sig-pill warn">⚠ ${Number(t.alertas_opticos)} alerta(s)</span>`;
    }

    const isFilteredThis = kpisFiltro.tecnico && kpisFiltro.tecnico.toLowerCase() === String(t.tecnico || "").toLowerCase();
    const btnTec = isFilteredThis
      ? `<button type="button" class="btn-mini pri" data-kpi-filtrar-tec="" title="Voltar a exibir todos os técnicos">✕ Ver todos</button>`
      : `<button type="button" class="btn-mini neutral" data-kpi-filtrar-tec="${esc(t.tecnico)}" title="Filtrar todo o relatório de KPIs para ${esc(t.tecnico)}">🎯 Filtrar</button>`;
    const btnDossie = `<button type="button" class="btn-mini pri" data-kpi-dossie-tec="${esc(t.tecnico)}" title="Abrir Dossiê Completo e enviar feedback no Telegram">📋 Dossiê</button>`;

    return `
      <tr>
        <td><b>${esc(t.tecnico || "Técnico")}</b></td>
        <td class="val"><b>${Number(t.total_envios || 0)}</b></td>
        <td>
          <span class="kpi-m-ok">✅ ${Number(t.sucessos || 0)}</span> ·
          <span class="kpi-m-bad">⛔ ${Number(t.rejeitadas || 0)}</span>
          ${Number(t.falhas || 0) > 0 ? ` · <span class="kpi-m-warn">⚠️ ${Number(t.falhas)}</span>` : ""}
        </td>
        <td class="val">${Number(t.envios_perfeitos || 0)}</td>
        <td class="val">${Number(t.com_correcao_fuzzy || 0)}</td>
        <td class="val">${revTotal} rev. / ${incomp} inc.</td>
        <td style="min-width:170px">
          <div class="kpi-adap-cell">
            <div class="kpi-adap-top">
              <strong class="val">${ind.toFixed(1)}%</strong>
              <span class="kpi-adap-badge ${nivCls}">${esc(rotuloNivel)}</span>
            </div>
            <div class="prog-track kpi-adap-track"><div class="prog-fill ${barCls}" style="width:${ind.toFixed(1)}%"></div></div>
          </div>
        </td>
        <td style="white-space:nowrap">${rxHtml}</td>
        <td><b>${esc(t.principal_erro || "Nenhum desvio recorrente")}</b></td>
        <td class="kpi-orientacao-cell">${esc(t.orientacao_construtiva || "Manter padrão atual de preenchimento.")}</td>
        <td><div style="display:flex;gap:4px;flex-wrap:wrap">${btnDossie}${btnTec}</div></td>
      </tr>`;
  });

  return table(
    [
      "Técnico",
      "Envios",
      "Sucessos / Rejeitadas",
      "Perfeitas de 1ª",
      "Typos Fuzzy",
      "Revisão / Incomp.",
      "Índice de Adaptação",
      "Média Óptica RX",
      "Principal Ponto de Atenção",
      "Orientação Construtiva p/ Feedback",
      "Ação",
    ],
    rows
  );
}

function renderKpiGeoAuditoriaHtml(geoData) {
  const g = geoData || {};
  const total = Number(g.total_auditadas || 0);
  const verde = Number(g.verde || 0);
  const amarelo = Number(g.amarelo || 0);
  const vermelho = Number(g.vermelho || 0);
  const pendVerde = Number(g.pendentes_verde || 0);
  const pendTotal = Number(g.pendentes_validacao || 0);
  const malhaAtivas = Number(g.malha_ativas || 0);
  const mediaDist = g.distancia_media_m !== null && g.distancia_media_m !== undefined
    ? `${Number(g.distancia_media_m).toFixed(1)}m`
    : "—";

  const itens = Array.isArray(g.itens_recentes) ? g.itens_recentes : [];
  const rows = itens.map((it) => {
    const niv = String(it.nivel_alerta || "VERDE").toUpperCase();
    const nivCls = niv === "VERDE" ? "geo-pill-verde" : (niv === "AMARELO" ? "geo-pill-amarelo" : "geo-pill-vermelho");
    const nivIco = niv === "VERDE" ? "🟢" : (niv === "AMARELO" ? "🟡" : "🔴");
    const stVal = String(it.status_validacao || "PENDENTE").toUpperCase();
    const stCls = stVal === "APROVADO" ? "SUCESSO" : (stVal === "CORRIGIDO" ? "sem-manual" : "PENDENTE");
    const distTxt = it.distancia_metros !== null && it.distancia_metros !== undefined ? `${it.distancia_metros}m` : "—";
    const sidBtn = it.solicitacao_id
      ? `<button type="button" class="btn-mini neutral" data-kpi-ver-sol="${esc(it.solicitacao_id)}">#${esc(it.solicitacao_id)}</button>`
      : `<span class="val">${esc(it.os_externa_id || "—")}</span>`;
    const btnMapaGeo = `<button type="button" class="btn-mini pri" data-kpi-geo-mapa="${it.id}" title="Visualizar mapa com GPS do técnico e CTO">🗺️ Mapa</button>`;
    const acoesHtml = stVal === "PENDENTE"
      ? `<div style="display:flex;gap:5px;flex-wrap:wrap">
           ${btnMapaGeo}
           <button type="button" class="btn-mini ok" data-kpi-geo-id="${it.id}" data-kpi-geo-st="APROVADO">✔ Aprovar</button>
           <button type="button" class="btn-mini warn-btn" data-kpi-geo-id="${it.id}" data-kpi-geo-st="CORRIGIDO">✏️ Corrigido</button>
         </div>`
      : `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">${btnMapaGeo}<span class="meta">por ${esc(it.validado_por || "admin")}</span></div>`;

    return `
      <tr>
        <td>${sidBtn}</td>
        <td style="white-space:nowrap">${fmt(it.criado_em)}</td>
        <td><b>${esc(it.tecnico_nome || "—")}</b></td>
        <td class="val"><b>${esc(it.codigo_erp_selecionado || "—")}</b>${it.ixc_caixa_id ? ` <small class="lbl">(IXC #${esc(it.ixc_caixa_id)})</small>` : ""}</td>
        <td class="val">${esc(distTxt)}</td>
        <td><span class="st ${nivCls}">${nivIco} ${esc(niv)}</span></td>
        <td><span class="st ${stCls}">${esc(stVal)}</span></td>
        <td>${acoesHtml}</td>
      </tr>`;
  });

  return `
    <div class="kpi-sec-head">
      <div>
        <h3>🗺️ Auditoria Geográfica de Fim do Dia (Geo-CTO Cifrado)</h3>
        <p class="kpi-sec-sub">Conferência sem trava operacional entre o GPS enviado no Telegram e a coordenada da CTO na malha KML (<code>VERDE &lt;= 80m</code> · <code>AMARELO 81–200m</code> · <code>VERMELHO &gt; 200m</code>).</p>
      </div>
      <div class="kpi-err-toolbar">
        <span class="meta">Malha: <b>${malhaAtivas}</b> CTOs · Média GPS: <b>${esc(mediaDist)}</b></span>
        ${pendVerde > 0
          ? `<button type="button" class="btn-mini ok" data-kpi-geo-lote="1">✅ Aprovar Lote Verde (${pendVerde})</button>`
          : `<span class="st SUCESSO">✔ Lote Verde em dia (${pendTotal} pend.)</span>`}
      </div>
    </div>

    <div class="geo-semaforo-strip">
      <div class="geo-sem-box is-verde"><span>🟢 Verde (&lt;= 80m)</span><b class="val">${verde}</b></div>
      <div class="geo-sem-box is-amarelo"><span>🟡 Amarelo (81–200m)</span><b class="val">${amarelo}</b></div>
      <div class="geo-sem-box is-vermelho"><span>🔴 Vermelho (&gt; 200m)</span><b class="val">${vermelho}</b></div>
      <div class="geo-sem-box"><span>📋 Total Auditadas</span><b class="val">${total}</b></div>
    </div>

    <div class="geo-map-toolbar">
      <div class="geo-layer-toggles">
        <label class="aud-toggle-chip active"><input type="checkbox" id="geo-lyr-ctos" checked hidden> 📍 CTOs da Malha</label>
        <label class="aud-toggle-chip active"><input type="checkbox" id="geo-lyr-aud" checked hidden> 📡 GPS Técnico vs. CTO</label>
        <label class="aud-toggle-chip active"><input type="checkbox" id="geo-lyr-hot" checked hidden> 🔥 Hotspots RX ≤ -25 dBm</label>
        <label class="aud-toggle-chip active"><input type="checkbox" id="geo-lyr-lot" checked hidden> ⚠️ Lotação ≥ 80%</label>
      </div>
      <span class="lbl" id="geo-map-status">Carregando mapa interativo…</span>
    </div>
    <div id="kpi-geo-interactive-map" class="geo-leaflet-wrap"></div>

    ${rows.length
      ? table(["Solic./O.S.", "Data/Hora", "Técnico", "CTO Selecionada", "Distância GPS", "Semáforo", "Validação", "Ação"], rows)
      : `<div class="kpi-empty-mini">Nenhuma ativação com localização GPS auditada neste período. Importe o arquivo <code>.kml</code>/<code>.kmz</code> em <b>⚙️ Config</b> para ativar a seleção e auditoria geográfica no Telegram.</div>`}
  `;
}

let _kpiGeoLeafletMap = null;
async function initKpiGeoInteractiveMap(kpiData) {
  const el = $("#kpi-geo-interactive-map");
  const stEl = $("#geo-map-status");
  if (!el || typeof L === "undefined") {
    if (stEl) stEl.textContent = "Leaflet indisponível.";
    return;
  }
  if (_kpiGeoLeafletMap) {
    try { _kpiGeoLeafletMap.remove(); } catch (_) {}
    _kpiGeoLeafletMap = null;
  }
  const map = L.map(el, { zoomControl: true, attributionControl: true }).setView([-23.55, -46.63], 13);
  _kpiGeoLeafletMap = map;
  L.tileLayer("/api/geo/tiles/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "© OpenStreetMap (Proxy Local / Fallback)",
  }).addTo(map);

  const lyrCtos = L.layerGroup().addTo(map);
  const lyrAud = L.layerGroup().addTo(map);
  const lyrHot = L.layerGroup().addTo(map);
  const lyrLot = L.layerGroup().addTo(map);

  const bindToggle = (id, lyr) => {
    const chk = $(id);
    if (!chk) return;
    chk.onchange = () => {
      chk.parentElement?.classList.toggle("active", chk.checked);
      if (chk.checked) map.addLayer(lyr);
      else map.removeLayer(lyr);
    };
  };
  bindToggle("#geo-lyr-ctos", lyrCtos);
  bindToggle("#geo-lyr-aud", lyrAud);
  bindToggle("#geo-lyr-hot", lyrHot);
  bindToggle("#geo-lyr-lot", lyrLot);

  const geoRes = await api("/api/admin/geo/mapa-interativo").catch(() => null);
  const ctos = Array.isArray(geoRes?.ctos) ? geoRes.ctos : [];
  const auds = Array.isArray(geoRes?.auditorias) ? geoRes.auditorias : [];
  const bounds = [];

  const ctoByCode = new Map();
  ctos.forEach((c) => {
    const la = Number(c.latitude);
    const lo = Number(c.longitude);
    if (Number.isNaN(la) || Number.isNaN(lo)) return;
    ctoByCode.set(String(c.codigo_erp || "").toUpperCase(), [la, lo]);
    ctoByCode.set(String(c.nome || "").toUpperCase(), [la, lo]);
    bounds.push([la, lo]);
    L.circleMarker([la, lo], {
      radius: 4, color: "#38bdf8", fillColor: "#0284c7", fillOpacity: 0.75, weight: 1,
    }).bindPopup(`<b>${esc(c.codigo_erp || c.nome)}</b><br>IXC: ${esc(c.ixc_caixa_id || "—")}`).addTo(lyrCtos);
  });

  auds.forEach((a) => {
    const gLa = Number(a.gps_lat);
    const gLo = Number(a.gps_lon);
    const cLa = Number(a.cto_lat);
    const cLo = Number(a.cto_lon);
    if (!Number.isNaN(gLa) && !Number.isNaN(gLo)) {
      bounds.push([gLa, gLo]);
      const cor = a.nivel_alerta === "VERMELHO" ? "#ef4444" : (a.nivel_alerta === "AMARELO" ? "#f59e0b" : "#22c55e");
      L.circleMarker([gLa, gLo], {
        radius: 6, color: "#fff", fillColor: cor, fillOpacity: 0.9, weight: 2,
      }).bindPopup(`<b>${esc(a.tecnico_nome || "Técnico")}</b><br>CTO: ${esc(a.codigo_erp_selecionado || "—")}<br>Dist: ${Math.round(Number(a.distancia_metros || 0))}m`).addTo(lyrAud);
      if (!Number.isNaN(cLa) && !Number.isNaN(cLo)) {
        L.polyline([[gLa, gLo], [cLa, cLo]], { color: cor, weight: 2, dashArray: "4 4" }).addTo(lyrAud);
      }
    }
  });

  const hotCtos = Array.isArray(kpiData?.hotspots_rede?.top_ctos) ? kpiData.hotspots_rede.top_ctos : [];
  hotCtos.forEach((h) => {
    const pt = ctoByCode.get(String(h.cto || h.codigo_erp || "").toUpperCase());
    if (!pt) return;
    L.circle(pt, { radius: 85, color: "#ef4444", fillColor: "#ef4444", fillOpacity: 0.28, weight: 1.5 })
      .bindPopup(`<b>🔥 Hotspot ${esc(h.cto || "")}</b><br>${Number(h.alertas_rx || h.total || 0)} alertas RX ≤ -25 dBm`).addTo(lyrHot);
  });

  const lotCtos = Array.isArray(kpiData?.lotacao_ctos?.caixas) ? kpiData.lotacao_ctos.caixas : [];
  lotCtos.forEach((l) => {
    if (Number(l.ocupacao_pct || 0) < 80) return;
    const pt = ctoByCode.get(String(l.codigo || l.nome || "").toUpperCase());
    if (!pt) return;
    L.circle(pt, { radius: 60, color: "#f59e0b", fillColor: "#f59e0b", fillOpacity: 0.25, weight: 2 })
      .bindPopup(`<b>⚠️ Lotação ${esc(l.codigo || l.nome)}</b><br>${l.ocupacao_pct}% (${l.ocupadas}/${l.capacidade})`).addTo(lyrLot);
  });

  if (bounds.length) {
    map.fitBounds(bounds, { padding: [24, 24], maxZoom: 16 });
  }
  if (stEl) {
    stEl.textContent = `${ctos.length} CTOs · ${auds.length} auditorias · ${hotCtos.length} hotspots`;
  }
  setTimeout(() => { try { map.invalidateSize(); } catch (_) {} }, 180);
}

function fmtDeltaPill(val, sufixo = "%", invertido = false, label = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
  const n = Number(val);
  const bom = invertido ? n <= 0 : n >= 0;
  const seta = n > 0 ? "▲" : (n < 0 ? "▼" : "●");
  const cls = n === 0 ? "PROCESSANDO" : (bom ? "SUCESSO" : "ERRO");
  const sinal = n > 0 ? "+" : "";
  return `<span class="st ${cls}" title="${esc(label)}" style="font-size:10.5px">${seta} ${sinal}${n}${sufixo}</span>`;
}

function renderKpiRedeIxcHtml(data) {
  const hs = data.hotspots_rede || {};
  const topCtos = Array.isArray(hs.top_ctos) ? hs.top_ctos : [];
  const reinc = Array.isArray(data.reincidencia) ? data.reincidencia : [];
  const ixc = data.ixc_insights || {};
  const ag = ixc.agenda_ixc || {};
  const lot = Array.isArray(ixc.ctos_lotacao) ? ixc.ctos_lotacao : [];

  const agendaCard = ixc.disponivel
    ? `<div class="kpi-exec-grid" style="margin-bottom:14px">
        <div class="card kpi-stat-card">
          <div class="kpi-stat-lbl">📅 O.S. Agendadas Hoje (IXC)</div>
          <div class="kpi-stat-val val">${Number(ag.os_abertas_hoje || 0)}</div>
          <div class="kpi-stat-sub">Atualizado às ${esc(ixc.atualizado_em || "agora")} (cache 60s)</div>
        </div>
        <div class="card kpi-stat-card kpi-card-ok">
          <div class="kpi-stat-lbl">✅ Ativadas pela Central Hoje</div>
          <div class="kpi-stat-val-row">
            <span class="kpi-stat-val val">${Number(ag.os_concluidas_central_hoje || 0)}</span>
            ${ag.taxa_aderencia_pct !== null && ag.taxa_aderencia_pct !== undefined
              ? `<span class="st SUCESSO">${fmtKpiPct(ag.taxa_aderencia_pct)}% da agenda</span>` : ""}
          </div>
          <div class="kpi-stat-sub">Cruzamento automático Central × Agenda IXC</div>
        </div>
        <div class="card kpi-stat-card ${lot.length ? "kpi-card-bad" : ""}">
          <div class="kpi-stat-lbl">📦 CTOs ≥ 80% Ocupadas (IXC)</div>
          <div class="kpi-stat-val val">${lot.length}</div>
          <div class="kpi-stat-sub">${lot.length ? "Avaliar expansão de splitter/caixa" : "Nenhuma caixa crítica detectada"}</div>
        </div>
      </div>`
    : `<div class="alert info" style="margin-bottom:12px">📡 Consultas em tempo real ao IXC (Agenda e Lotação de CTO) indisponíveis no momento.</div>`;

  const ctoRows = topCtos.map((c) => `<tr>
    <td><b>${esc(c.cto)}</b></td>
    <td class="val">${c.total}</td>
    <td class="val">${c.rx_ruins > 0 ? `<span class="st ERRO">${c.rx_ruins}</span>` : "0"}</td>
    <td class="val">${c.trocas}</td>
    <td class="val">${c.media_rx_dbm !== null && c.media_rx_dbm !== undefined ? `${c.media_rx_dbm} dBm` : "—"}</td>
  </tr>`);

  const reincRows = reinc.map((rc) => `<tr>
    <td><b>${esc(rc.cliente)}</b></td>
    <td class="val"><span class="st PENDENTE">${rc.total}x</span></td>
    <td>${esc((rc.tipos || []).map((t) => TIPOS[t] || t).join(", "))}</td>
    <td>${esc((rc.tecnicos || []).join(", ") || "—")}</td>
    <td>${rc.ultimo_id ? `<button type="button" class="btn-mini pri" data-kpi-ver-sol="${esc(rc.ultimo_id)}">#${esc(rc.ultimo_id)}</button>` : "—"}</td>
  </tr>`);

  const lotRows = lot.map((lx) => `<tr>
    <td><b>${esc(lx.descricao)}</b> <small class="lbl">#${esc(lx.id)}</small></td>
    <td class="val">${lx.ocupadas} / ${lx.capacidade}</td>
    <td class="val">${lx.livres} livre(s)</td>
    <td><span class="st ${lx.pct >= 95 ? "ERRO" : "PENDENTE"}">${lx.pct}%</span></td>
  </tr>`);

  return `
    ${agendaCard}
    <div class="kpi-two-col">
      <div class="card kpi-panel-card">
        <div class="kpi-sec-head">
          <div>
            <h3>🔥 Hotspots de Fibra (CTOs com mais alertas/trocas)</h3>
            <p class="kpi-sec-sub">CTOs com concentração de sinal RX &lt; -25 dBm, trocas por LOS ou falhas.</p>
          </div>
        </div>
        ${ctoRows.length
          ? table(["CTO", "Envios", "RX Ruim", "Trocas", "Média RX"], ctoRows)
          : `<div class="kpi-empty-mini">✔ Nenhum hotspot crítico de CTO no período.</div>`}
      </div>

      <div class="card kpi-panel-card">
        <div class="kpi-sec-head">
          <div>
            <h3>🔁 Alerta de Reincidência (Retrabalho)</h3>
            <p class="kpi-sec-sub">Clientes com 2 ou mais ativações/trocas no período selecionado.</p>
          </div>
        </div>
        ${reincRows.length
          ? table(["Cliente", "Qtd", "Serviços", "Técnicos", "Última"], reincRows)
          : `<div class="kpi-empty-mini">✔ Nenhuma reincidência de cliente no período.</div>`}
      </div>
    </div>

    ${lotRows.length ? `
    <div class="card kpi-panel-card" style="margin-top:14px">
      <div class="kpi-sec-head">
        <div>
          <h3>📦 CTOs Próximas da Lotação (≥ 80% no IXC)</h3>
          <p class="kpi-sec-sub">Caixas FTTH com poucas portas disponíveis para planejamento de rede externa.</p>
        </div>
      </div>
      ${table(["Caixa FTTH", "Ocupação", "Portas Livres", "Uso"], lotRows)}
    </div>` : ""}
  `;
}

function renderKpisDashboard(data, { animarContadores = false } = {}) {
  const wrap = $("#kpi-content-wrap");
  if (!wrap || !data) return;

  const r = data.resumo || {};
  const dlt = data.deltas || {};
  const dltLbl = dlt.periodo_anterior_label || "vs período anterior";
  const totalSol = Number(r.total_solicitacoes || 0);
  const sucessos = Number(r.sucessos || 0);
  const sucAuto = Number(r.sucessos_automaticos || 0);
  const sucMan = Number(r.sucessos_manuais || 0);
  const rejeitadas = Number(r.rejeitadas || 0);
  const falhas = Number(r.falhas || 0);
  const pendentes = Number(r.pendentes || 0);
  const decididas = sucessos + rejeitadas + falhas;
  const optPctTxt = r.qualidade_optica_ok_pct !== null && r.qualidade_optica_ok_pct !== undefined
    ? `${fmtKpiPct(r.qualidade_optica_ok_pct)}% RX saudável`
    : "Sem aferições RX";

  wrap.innerHTML = `
    <!-- Bloco 1: Placar Executivo (6 KPI Cards) -->
    <div class="kpi-exec-grid">
      <div class="card kpi-stat-card">
        <div class="kpi-stat-lbl">📋 Total de Solicitações</div>
        <div class="kpi-stat-val-row">
          <span class="kpi-stat-val val" id="kpi-val-total">${totalSol}</span>
          ${dlt.disponivel ? fmtDeltaPill(dlt.total_diff_pct, "%", false, dltLbl) : ""}
        </div>
        <div class="kpi-stat-sub">${pendentes} pendente(s) na fila · ${decididas} decidida(s)</div>
      </div>

      <div class="card kpi-stat-card kpi-card-ok">
        <div class="kpi-stat-lbl">✅ Sucessos Consolidados</div>
        <div class="kpi-stat-val-row">
          <span class="kpi-stat-val val" id="kpi-val-sucessos">${sucessos}</span>
          <span class="st SUCESSO">${fmtKpiPct(r.taxa_sucesso_pct)}%</span>
          ${dlt.disponivel ? fmtDeltaPill(dlt.sucesso_diff_pp, "pp", false, dltLbl) : ""}
        </div>
        <div class="kpi-stat-sub">🤖 <b>${sucAuto}</b> Automático IPoE · ✋ <b>${sucMan}</b> Manual PPPoE</div>
      </div>

      <div class="card kpi-stat-card kpi-card-bad">
        <div class="kpi-stat-lbl">❌ Rejeitadas &amp; Falhas</div>
        <div class="kpi-stat-val-row">
          <span class="kpi-stat-val val" id="kpi-val-erros">${rejeitadas + falhas}</span>
          <span class="st ${rejeitadas + falhas > 0 ? "ERRO" : "SUCESSO"}">${fmtKpiPct(r.taxa_rejeicao_pct)}%</span>
          ${dlt.disponivel ? fmtDeltaPill(dlt.erros_diff_pct, "%", true, dltLbl) : ""}
        </div>
        <div class="kpi-stat-sub">⛔ <b>${rejeitadas}</b> Rejeitada(s) · ⚠️ <b>${falhas}</b> Falha(s)/Parciais</div>
      </div>

      <div class="card kpi-stat-card kpi-card-cyan">
        <div class="kpi-stat-lbl">⚡ Automação de 1ª (Zero-Touch)</div>
        <div class="kpi-stat-val val">${fmtKpiPct(r.taxa_zero_touch_pct)}%</div>
        <div class="kpi-stat-sub">Chegaram completas de 1ª e subiram sem retrabalho</div>
      </div>

      <div class="card kpi-stat-card kpi-card-pri">
        <div class="kpi-stat-lbl">⏱️ SLA Médio de Atendimento</div>
        <div class="kpi-stat-val val">${esc(r.sla_medio_formatado || "—")}</div>
        <div class="kpi-stat-sub">Do envio pelo técnico no grupo até decisão/conclusão</div>
      </div>

      <div class="card kpi-stat-card kpi-card-prod">
        <div class="kpi-stat-lbl">🧠 Produtividade &amp; Óptica</div>
        <div class="kpi-stat-val val">${esc(fmtTempoPoupado(r.tempo_economizado_minutos))}</div>
        <div class="kpi-stat-sub">Poupados na Central · 🔬 <b>${esc(optPctTxt)}</b> (${Number(r.total_com_diagnostico_optico || 0)})</div>
      </div>
    </div>

    <!-- Bloco 2: Gráficos Visuais + Funil & Insights (Grid 2 colunas) -->
    <div class="kpi-two-col">
      <div class="card kpi-panel-card">
        <div class="kpi-sec-head">
          <div>
            <h3>📈 Tendência Diária de Atendimento</h3>
            <p class="kpi-sec-sub">Evolução diária empilhada (passe o mouse sobre cada barra para ver os totais exatos do dia).</p>
          </div>
        </div>
        ${renderKpiTendenciaSvg(data.tendencia_diaria)}

        <div class="kpi-divider"></div>
        <h4 class="kpi-sub-title">🛠️ Desempenho por Tipo de Serviço</h4>
        ${renderKpiPorServicoHtml(data.por_servico)}
      </div>

      <div class="card kpi-panel-card">
        <div class="kpi-sec-head">
          <div>
            <h3>🎯 Funil de Qualidade das Mensagens</h3>
            <p class="kpi-sec-sub">Como as solicitações chegam do Telegram e quanto a triagem automática absorve sem travar a operação.</p>
          </div>
        </div>
        ${renderKpiFunilHtml(data.funil_qualidade, totalSol)}

        <div class="kpi-divider"></div>
        <h4 class="kpi-sub-title">💡 Insights Automáticos de Gestão &amp; Base de Conhecimento</h4>
        ${renderKpiSaudeInsightsHtml(data.saude_automacao)}
      </div>
    </div>

    <!-- Bloco 2b: Inteligência de Rede & IXC (Hotspots, Reincidência, Agenda e Lotação CTO) -->
    <div id="kpi-rede-ixc-section">
      ${renderKpiRedeIxcHtml(data)}
    </div>

    <!-- Bloco 3: Central Inteligente de Diagnóstico de Erros -->
    <div class="card kpi-panel-card" id="kpi-erros-section">
      ${renderKpiErrosInnerHtml(data.inteligencia_erros)}
    </div>

    <!-- Bloco 4: Adaptação & Evolução dos Técnicos -->
    <div class="card kpi-panel-card" id="kpi-tecnicos-section">
      <div class="kpi-sec-head">
        <div>
          <h3>👷 Adaptação &amp; Evolução dos Técnicos em Campo</h3>
          <p class="kpi-sec-sub">Índice construtivo (0–100%) para orientar treinamentos objetivos por técnico, cruzando aderência ao modelo, qualidade óptica RX e causas recorrentes.</p>
        </div>
        ${kpisFiltro.tecnico ? `<span class="st sem-manual">🎯 Filtrado: ${esc(kpisFiltro.tecnico)}</span>` : ""}
      </div>
      ${renderKpiTecnicosHtml(data.adaptacao_tecnicos)}
    </div>

    <!-- Bloco 5: Auditoria Geográfica de Fim do Dia (Geo-CTO) -->
    <div class="card kpi-panel-card" id="kpi-geo-section">
      ${renderKpiGeoAuditoriaHtml(data.auditoria_geo)}
    </div>

    <!-- Bloco 6: Permissões Ociosas ou Expiradas (PoLP) -->
    <div class="card kpi-panel-card" id="kpi-permissoes-ociosas-section">
      <div class="kpi-sec-head">
        <div>
          <h3>🛡️ Permissões Ociosas ou Expiradas (PoLP)</h3>
          <p class="kpi-sec-sub">Técnicos com permissão liberada no Telegram sem envio há 30+ dias ou com validade expirada — revise ou revogue na aba Equipe.</p>
        </div>
        <span class="st ${(data.permissoes_ociosas || []).length ? "PENDENTE" : "sem-auto"}">
          ${(data.permissoes_ociosas || []).length} alerta(s)
        </span>
      </div>
      ${(data.permissoes_ociosas || []).length
        ? `<div style="overflow-x:auto"><table>
            <thead><tr><th>IXC ID</th><th>Técnico</th><th>Última solicitação</th><th>Ociosidade</th><th>Validade</th></tr></thead>
            <tbody>
              ${(data.permissoes_ociosas || []).map((oc) => `<tr>
                <td class="val">#${esc(oc.ixc_id)}</td>
                <td><b>${esc(oc.nome)}</b></td>
                <td>${esc(oc.ultima_solicitacao || "Nunca utilizou")}</td>
                <td>${oc.dias_sem_uso !== null && oc.dias_sem_uso !== undefined ? `${esc(oc.dias_sem_uso)} dias` : "Sem histórico"}</td>
                <td>${oc.permissao_expirada ? `<span class="st REJEITADA">⛔ Expirada (${esc(oc.permissao_expira_em)})</span>` : esc(oc.permissao_expira_em || "Sem expiração")}</td>
              </tr>`).join("")}
            </tbody>
          </table></div>`
        : `<div class="alert info" style="margin:0">✔ Nenhuma permissão ociosa há mais de 30 dias ou expirada.</div>`}
    </div>
  `;
  applyKpisSubTab();
  initKpiGeoInteractiveMap(data);
}

async function onKpisContentClick(e) {
  const famBtn = e.target.closest("[data-kpi-err-fam]");
  if (famBtn) {
    const nextFam = famBtn.dataset.kpiErrFam || "todas";
    kpisFamiliaErroSel = (kpisFamiliaErroSel === nextFam && nextFam !== "todas") ? "todas" : nextFam;
    const errSec = $("#kpi-erros-section");
    if (errSec && kpisCache) {
      errSec.innerHTML = renderKpiErrosInnerHtml(kpisCache.inteligencia_erros);
    }
    return;
  }

  const tecBtn = e.target.closest("button[data-kpi-filtrar-tec]");
  if (tecBtn) {
    const alvoTec = tecBtn.dataset.kpiFiltrarTec || "";
    kpisFiltro.tecnico = alvoTec;
    kpisSig = "";
    syncKpisFilterUi(kpisCache?.filtros?.tecnicos_disponiveis || []);
    toast(alvoTec ? `🎯 Exibindo KPIs filtrados para ${alvoTec}.` : "Exibindo KPIs de todos os técnicos.");
    await refreshKpis(true, true);
    $("#kpi-controls-card")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }

  const geoLoteBtn = e.target.closest("button[data-kpi-geo-lote]");
  if (geoLoteBtn) {
    geoLoteBtn.disabled = true;
    try {
      const res = await post("/api/admin/geo/auditoria/aprovar-lote", {});
      if (res && res.ok) {
        toast(`✅ ${res.aprovados_em_lote || 0} ativação(ões) de nível VERDE aprovada(s) em lote!`);
        kpisSig = "";
        await refreshKpis(true, false);
      } else {
        toast("✖ " + (res?.erro || "Falha ao aprovar lote verde."));
      }
    } finally {
      geoLoteBtn.disabled = false;
    }
    return;
  }

  const geoValBtn = e.target.closest("button[data-kpi-geo-id]");
  if (geoValBtn) {
    const idAud = geoValBtn.dataset.kpiGeoId;
    const novoSt = geoValBtn.dataset.kpiGeoSt || "APROVADO";
    geoValBtn.disabled = true;
    try {
      const res = await post(`/api/admin/geo/auditoria/${encodeURIComponent(idAud)}/validar`, {
        status_validacao: novoSt,
      });
      if (res && res.ok) {
        toast(`🗺️ Auditoria geográfica #${idAud} marcada como ${novoSt}.`);
        kpisSig = "";
        await refreshKpis(true, false);
      } else {
        toast("✖ " + (res?.erro || "Falha ao validar item geográfico."));
      }
    } finally {
      geoValBtn.disabled = false;
    }
    return;
  }

  const solBtn = e.target.closest("button[data-kpi-ver-sol]");
  if (solBtn) {
    const sid = String(solBtn.dataset.kpiVerSol || "").trim();
    if (!sid) return;
    if (pendentesById[sid]) {
      selectTab("pendentes", true);
      setTimeout(() => {
        const cardEl = document.querySelector(`#tab-pendentes .card[data-id="${CSS.escape(sid)}"]`);
        if (cardEl) {
          cardEl.classList.remove("kpi-jump-highlight");
          void cardEl.offsetWidth;
          cardEl.classList.add("kpi-jump-highlight");
          cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }, 120);
      toast(`🔎 Solicitação #${sid} localizada na Fila ativa.`);
      return;
    }
    pendingHistHighlightId = sid;
    historicoSig = "";
    selectTab("historico", true);
    toast(`🔎 Abrindo solicitação #${sid} no Histórico…`);
  }
}

async function refreshKpis(forcar = false, showLoading = false) {
  if (!isAdminUser) return;
  ensureKpisShell();
  const now = Date.now();
  if (kpisInFlight && !forcar) return;
  if (!forcar && kpisLastFetchTs && (now - kpisLastFetchTs) < 15000) return;

  const controls = $("#kpi-controls-card");
  const wrap = $("#kpi-content-wrap");
  const btnRefresh = $("#btn-kpi-refresh");
  const editandoFiltros = Boolean(
    !forcar && controls && document.activeElement && controls.contains(document.activeElement)
  );
  if (editandoFiltros) return;

  kpisInFlight = true;
  if (showLoading) {
    if (wrap && !kpisCache && !wrap.querySelector(".kpi-exec-grid")) {
      wrap.innerHTML = `<div class="kpi-exec-grid">${Array.from({ length: 6 }, () => `
        <div class="skeleton-card">
          <div class="skeleton-line is-sm"></div>
          <div class="skeleton-line is-lg"></div>
          <div class="skeleton-line is-md"></div>
        </div>`).join("")}</div>`;
    }
    setCardLoading(wrap, true, btnRefresh);
    if (btnRefresh) btnRefresh.disabled = true;
  }
  try {
    const qs = buildKpisQueryString();
    const res = await api(`/api/admin/kpis?${qs}`);
    kpisLastFetchTs = Date.now();

    if (!res || !res.ok) {
      if (wrap) {
        wrap.innerHTML = `<div class="card"><div class="alert bad-alert">✖ ${esc(res?.erro || "Não foi possível carregar o relatório de KPIs.")}</div></div>`;
      }
      return;
    }

    kpisCache = res;
    syncKpisFilterUi(res.filtros?.tecnicos_disponiveis || []);

    const updEl = $("#kpi-updated-at");
    if (updEl) {
      marcarSyncTimestamp(updEl);
    }

    const sigObj = {
      filtros: res.filtros,
      resumo: res.resumo,
      funil: res.funil_qualidade,
      servicos: res.por_servico,
      tendencia: res.tendencia_diaria,
      erros: res.inteligencia_erros,
      tecnicos: res.adaptacao_tecnicos,
      saude: res.saude_automacao,
      geo: res.auditoria_geo,
    };
    const nextSig = JSON.stringify(sigObj);
    if (nextSig !== kpisSig) {
      kpisSig = nextSig;
      renderKpisDashboard(res, { animarContadores: Boolean(showLoading) });
      if (showLoading) {
        animarNumero($("#kpi-val-total"), res.resumo?.total_solicitacoes || 0);
        animarNumero($("#kpi-val-sucessos"), res.resumo?.sucessos || 0);
        animarNumero($("#kpi-val-erros"), Number(res.resumo?.rejeitadas || 0) + Number(res.resumo?.falhas || 0));
      }
    }
  } finally {
    kpisInFlight = false;
    if (showLoading) {
      setCardLoading(wrap, false, btnRefresh);
      if (btnRefresh) btnRefresh.disabled = false;
    }
  }
}

// ==========================================================
// Visão Geral Unificada: Boas-vindas c/ Vídeo (1º Acesso por Usuário) + Cockpit Gerencial
// ==========================================================
function saudacaoHorario() {
  const h = new Date().getHours();
  if (h < 12) return "Bom dia";
  if (h < 18) return "Boa tarde";
  return "Boa noite";
}

let welcomeForceOpen = false;
let welcomeZoneSig = "";
let lastHomeStateCache = null;
let hubKpi7dCache = null;
let hubKpi7dTs = 0;
let hubKpi7dInFlight = false;
let hubOltCache = null;
let hubOltTs = 0;
let hubOltInFlight = false;

function getWelcomeStorageKey() {
  return `onupilot_welcome_home_v2_${operadorNome || "user"}`;
}

function isWelcomeHomeExpanded() {
  if (welcomeForceOpen) return true;
  try {
    return localStorage.getItem(getWelcomeStorageKey()) === "0";
  } catch (_) {
    return false;
  }
}

function setWelcomeHomeDismissed(dismissed) {
  welcomeForceOpen = !dismissed;
  try {
    localStorage.setItem(getWelcomeStorageKey(), dismissed ? "1" : "0");
  } catch (_) {}
}

function reabrirBoasVindasNaHome() {
  welcomeForceOpen = true;
  welcomeZoneSig = "";
  inicioSig = "";
  selectTab("inicio", true);
  setTimeout(() => {
    document.getElementById("hub-welcome-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 80);
}

function abrirModalBoasVindas() {
  reabrirBoasVindasNaHome();
}

async function ensureHubManagerSnapshot() {
  const now = Date.now();
  if (canTab("kpis") && !hubKpi7dInFlight && (!hubKpi7dTs || (now - hubKpi7dTs) > 60000)) {
    hubKpi7dInFlight = true;
    api("/api/admin/kpis?periodo=7d")
      .then((res) => {
        hubKpi7dTs = Date.now();
        if (res && res.ok) {
          hubKpi7dCache = res;
          inicioSig = "";
          if (tab === "inicio") renderInicioTab(lastHomeStateCache || {});
        }
      })
      .catch(() => {})
      .finally(() => { hubKpi7dInFlight = false; });
  }

  if (canTab("visao_adm") && !hubOltInFlight && (!hubOltTs || (now - hubOltTs) > 45000)) {
    hubOltInFlight = true;
    api("/api/adm/equipamentos-a-subir")
      .then((eq) => {
        hubOltTs = Date.now();
        if (eq && eq.ok !== false) {
          hubOltCache = eq;
          inicioSig = "";
          if (tab === "inicio") renderInicioTab(lastHomeStateCache || {});
        }
      })
      .catch(() => {})
      .finally(() => { hubOltInFlight = false; });
  }
}

function buildWelcomeRoleConfig() {
  if (papelUsuario === "admin") {
    return {
      papelNome: "Administrador",
      papelTag: "🛡️ Administrador",
      steps: [
        ["Central de ONU & Radar OLT", "Autorize pedidos da Fila em 1 clique com varredura assíncrona de OLTs em segundo plano e proteção manual obrigatória para PPPoE."],
        ["Auditoria de Inconformidades IXC", "Audite sob demanda as 7 regras (R1–R7: SLA invertido, fechamentos rasos, inconformidades sem resolução e O.S. duplicadas) em modo 100% leitura com prova documental."],
        ["Governança, KPIs & Rede Local", "Monitore indicadores de 7/30 dias, hotspots FTTH, malha Geo-CTO cifrada, perfis RBAC e liberação dinâmica para a rede local (LAN)."],
      ],
      features: [
        "Auditoria IXC (R1–R7 + Prova)",
        "Radar OLT em Background",
        "Monitor Global de Processos",
        "Hotspots FTTH & Lotação CTO",
        "Compartilhamento LAN 1-Clique",
        "Tema Claro / Escuro",
      ],
    };
  }
  if (papelUsuario === "supervisor") {
    return {
      papelNome: "Supervisor",
      papelTag: "🧭 Supervisor",
      steps: [
        ["Coordenação da Fila & Visão ADM", "Valide solicitações dos técnicos e acompanhe ONUs não autorizadas nas OLTs cruzadas com a agenda do dia sem travar o painel."],
        ["Equipe de Campo & Escopo", "Sincronize técnicos do IXC, vincule contas do Telegram e configure escopo operacional ou validade temporária."],
        ["Histórico & Auditoria SHA-256", "Revise diagnósticos ópticos RX/TX pós-autorização e exporte a trilha criptográfica de auditoria."],
      ],
      features: [
        "Radar OLT em Background",
        "Monitor Global de Processos",
        "Escopo & Validade por Técnico",
        "Auditoria SHA-256",
        "Tema Claro / Escuro",
      ],
    };
  }
  return {
    papelNome: "Operador",
    papelTag: "👤 Operador",
    steps: [
      ["Recebimento Automático no Telegram", "Pedidos enviados no grupo chegam na Fila já cruzados com cliente, contrato, O.S. e sinal da OLT."],
      ["Conferência Assistida & Segura", "Avisos em amarelo destacam observações de campo ou dados faltantes; casos PPPoE exibem a Cola Rápida manual."],
      ["Autorização em 1 Clique", "Aprove a subida, confira o diagnóstico RX/TX e acompanhe qualquer tarefa pelo indicador no canto inferior direito."],
    ],
    features: [
      "Fila com Semáforo Visual",
      "Diagnóstico Óptico RX/TX",
      "Monitor Global de Processos",
      "Atalhos Rápidos & Ajuda (F1)",
      "Tema Claro / Escuro",
    ],
  };
}

function renderWelcomeZoneHtml(expanded, ctxBar) {
  const cfg = buildWelcomeRoleConfig();
  const saud = saudacaoHorario();
  if (!expanded) {
    return `
      <div class="card hub-compact-bar" id="hub-welcome-panel">
        <div class="hub-compact-left">
          <div class="hub-role-row" style="margin-bottom:4px">
            <span class="hub-role-tag ${isAdminUser ? "is-adm" : "is-op"}">${cfg.papelTag}</span>
            <span id="hub-welcome-mode-tag" class="hub-mode-tag ${ctxBar.isReal ? "is-real" : "is-sim"}">${ctxBar.isReal ? "🔴 Modo Real" : "🧪 Modo Simulação"}</span>
            <span id="hub-welcome-conn-pill" class="hub-conn-pill ${ctxBar.connAllOk ? "is-ok" : "is-warn"}">${ctxBar.connIco} ${esc(ctxBar.connLabel)}</span>
          </div>
          <h2>${saud}, ${esc(operadorNome || "operador")}</h2>
          <p id="hub-welcome-sub" class="hub-welcome-sub">${esc(ctxBar.resumoHumano)}</p>
        </div>
        <div class="hub-compact-actions" id="hub-welcome-actions">
          ${ctxBar.filaCtaHtml}
          <button type="button" class="btn-mini neutral" id="btn-expand-welcome" title="Exibir vídeo demonstrativo e guia rápido do seu perfil">🎬 Vídeo &amp; Guia</button>
          <button type="button" class="btn-mini btn-ghost" id="btn-iniciar-tour" title="Iniciar tour guiado pelos menus (30s)">🎯 Tour</button>
        </div>
      </div>`;
  }

  const stepsHtml = cfg.steps.map(([tit, desc], idx) => `
    <div class="hub-onb-step">
      <span class="hub-step-num">${idx + 1}</span>
      <div>
        <strong>${esc(tit)}</strong>
        <p>${esc(desc)}</p>
      </div>
    </div>`).join("");

  const featsHtml = cfg.features.map((f) => `<span class="hub-feat-chip">✦ ${esc(f)}</span>`).join("");

  return `
    <div class="card hub-onboarding-card" id="hub-welcome-panel">
      <div class="hub-onb-top">
        <div>
          <div class="hub-role-row" style="margin-bottom:6px">
            <span class="hub-role-tag ${isAdminUser ? "is-adm" : "is-op"}">${cfg.papelTag}</span>
            <span class="st sem-auto">Boas-vindas &amp; Apresentação do Perfil</span>
          </div>
          <h2>${saud}, ${esc(operadorNome || "operador")} — Guia Rápido da Plataforma</h2>
          <p class="hub-welcome-sub">Apresentação personalizada para o perfil <b>${esc(cfg.papelNome)}</b>: assista à demonstração resumida e veja os recursos disponíveis para sua conta.</p>
        </div>
        <button type="button" class="btn-mini neutral btn-nowrap" id="btn-dismiss-welcome" title="Marcar apresentação como concluída e recolher para o modo compacto">✔ Concluir e recolher</button>
      </div>

      <div class="hub-onb-grid">
        <div class="hub-video-col">
          <div class="hub-video-frame" style="padding:18px;display:flex;flex-direction:column;justify-content:center;gap:12px;background:linear-gradient(135deg,rgba(15,23,42,.92),rgba(30,41,59,.85));border-radius:12px;border:1px solid rgba(56,189,248,.22)">
            <div style="font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#38bdf8">Fluxo Ponta a Ponta · ONU Pilot IXC</div>
            <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px">
              <div style="padding:10px 12px;border-radius:8px;background:rgba(15,23,42,.65);border:1px solid rgba(148,163,184,.18)">
                <div style="font-weight:700;font-size:13px;color:#f8fafc">1. Telegram &amp; Geo-CTO</div>
                <div style="font-size:12px;color:#94a3b8;margin-top:3px">Parser tolerante a erros e seleção visual de CTO por GPS cifrado.</div>
              </div>
              <div style="padding:10px 12px;border-radius:8px;background:rgba(15,23,42,.65);border:1px solid rgba(148,163,184,.18)">
                <div style="font-weight:700;font-size:13px;color:#f8fafc">2. Conferência IXC + OLT</div>
                <div style="font-size:12px;color:#94a3b8;margin-top:3px">Trava de O.S., checagem de porta ocupada, VLAN e perfil.</div>
              </div>
              <div style="padding:10px 12px;border-radius:8px;background:rgba(15,23,42,.65);border:1px solid rgba(148,163,184,.18)">
                <div style="font-weight:700;font-size:13px;color:#f8fafc">3. Provisionamento 1-Clique</div>
                <div style="font-size:12px;color:#94a3b8;margin-top:3px">IPoE automatizado ou Cola Rápida PPPoE com modo Simulação.</div>
              </div>
              <div style="padding:10px 12px;border-radius:8px;background:rgba(15,23,42,.65);border:1px solid rgba(148,163,184,.18)">
                <div style="font-weight:700;font-size:13px;color:#f8fafc">4. Diagnóstico &amp; Auditoria</div>
                <div style="font-size:12px;color:#94a3b8;margin-top:3px">Polling RX/TX + IP pós-subida e cadeia imutável SHA-256.</div>
              </div>
            </div>
          </div>
          <div class="hub-video-caption">
            <span>⚡ Arquitetura integrada: Telegram → Fila Operacional → OLT/IXC → Diagnóstico RX/TX</span>
          </div>
        </div>

        <div class="hub-steps-col">
          <div class="hub-onb-steps-list">${stepsHtml}</div>
          <div class="hub-feats-box">
            <span class="lbl">Recursos ativos no seu perfil:</span>
            <div class="hub-feats-list">${featsHtml}</div>
          </div>
          <div class="hub-onb-actions">
            ${ctxBar.filaCtaHtml}
            <button type="button" class="act pri" id="btn-iniciar-tour">🎯 Iniciar Tour Guiado (30s)</button>
            <button type="button" class="btn-mini btn-ghost" id="btn-dismiss-welcome-foot">Ocultar apresentação</button>
          </div>
        </div>
      </div>
    </div>`;
}

function renderAdminManagerCockpitHtml(ctx) {
  const { nPend, nProc, connLabel, connAllOk } = ctx;
  const sc = hubOltCache?.olt_scan || {};
  const oltVal = hubOltCache
    ? (sc.varrendo && !sc.ultima_atualizacao ? "…" : String(sc.total_onus_olt ?? (hubOltCache.itens || []).length ?? 0))
    : "—";
  const oltSub = sc.varrendo ? "Varrendo OLTs…" : "Não autorizadas";

  const kpi = hubKpi7dCache;
  const agHoje = kpi?.ixc_insights?.disponivel
    ? String(Number(kpi.ixc_insights.agenda_ixc?.os_abertas_hoje || 0))
    : "—";

  const incSum = window.COP_INCONFORMIDADES?.getLastSummary ? window.COP_INCONFORMIDADES.getLastSummary() : null;
  const incBodyHtml = incSum
    ? `
      <div class="hub-mod-metrics">
        <div class="hub-mini-kpi is-bad"><span class="lbl">Total</span><strong class="val">${incSum.total}</strong><small>${esc(incSum.setor)}</small></div>
        <div class="hub-mini-kpi"><span class="lbl">Raso / SLA</span><strong class="val">${incSum.raso_sla}</strong><small>Regras R1 + R2</small></div>
        <div class="hub-mini-kpi is-warn"><span class="lbl">O.S. Duplicadas</span><strong class="val">${incSum.dup_os}</strong><small>Somente O.S. (R3)</small></div>
        <div class="hub-mini-kpi"><span class="lbl">Inconf. / Ocorr.</span><strong class="val">${incSum.sem_res_172}</strong><small>Sem resolução (R5)</small></div>
      </div>
      <div class="hub-mod-meta">Última leitura: ${incSum.tickets} tickets · ${incSum.os} O.S. (${esc(String(incSum.dias))} · ${esc(incSum.hora)})</div>`
    : `
      <div class="hub-mod-metrics">
        <div class="hub-mini-kpi"><span class="lbl">Catálogo</span><strong class="val">R1–R7</strong><small>7 regras configuráveis</small></div>
        <div class="hub-mini-kpi"><span class="lbl">Segurança</span><strong class="val">100%</strong><small>Somente leitura IXC</small></div>
        <div class="hub-mini-kpi"><span class="lbl">Fontes</span><strong class="val">3</strong><small>Ticket, Msg e O.S.</small></div>
        <div class="hub-mini-kpi"><span class="lbl">Saída</span><strong class="val">CSV/PDF</strong><small>Prova documental</small></div>
      </div>
      <div class="hub-mod-meta">Nenhuma varredura executada nesta sessão — dispare uma análise rápida abaixo.</div>`;

  // Mini-resumo KPIs 7 dias + Hotspots CTO
  let kpi7dSectionHtml = `
    <div class="card" style="margin-top:16px">
      <div class="empty" style="padding:18px">⏳ Carregando resumo gerencial dos últimos 7 dias e hotspots de CTO…</div>
    </div>`;

  if (kpi && kpi.resumo) {
    const r = kpi.resumo || {};
    const dlt = kpi.deltas || {};
    const dltLbl = dlt.periodo_anterior_label || "vs 7d anteriores";
    const totalSol = Number(r.total_solicitacoes || 0);
    const sucessos = Number(r.sucessos || 0);
    const rejFal = Number(r.rejeitadas || 0) + Number(r.falhas || 0);
    const optPct = r.qualidade_optica_ok_pct !== null && r.qualidade_optica_ok_pct !== undefined
      ? `${fmtKpiPct(r.qualidade_optica_ok_pct)}%`
      : "—";

    const topCtos = Array.isArray(kpi.hotspots_rede?.top_ctos) ? kpi.hotspots_rede.top_ctos.slice(0, 4) : [];
    const lotCtos = Array.isArray(kpi.ixc_insights?.ctos_lotacao) ? kpi.ixc_insights.ctos_lotacao.slice(0, 4) : [];
    const reincCount = Array.isArray(kpi.reincidencia) ? kpi.reincidencia.length : 0;

    const hotspotsListHtml = topCtos.length
      ? `<div class="table-wrap"><table>
          <thead><tr><th>CTO</th><th>Envios</th><th>RX Ruim</th><th>Trocas</th><th>Média RX</th></tr></thead>
          <tbody>${topCtos.map((c) => `<tr>
            <td><b>${esc(c.cto)}</b></td>
            <td class="val">${c.total}</td>
            <td class="val">${c.rx_ruins > 0 ? `<span class="st ERRO">${c.rx_ruins}</span>` : "0"}</td>
            <td class="val">${c.trocas}</td>
            <td class="val">${c.media_rx_dbm !== null && c.media_rx_dbm !== undefined ? `${c.media_rx_dbm} dBm` : "—"}</td>
          </tr>`).join("")}</tbody>
        </table></div>`
      : `<div class="kpi-empty-mini">✔ Nenhum hotspot crítico de sinal RX (&lt; -25 dBm) nos últimos 7 dias.</div>`;

    const lotacaoListHtml = lotCtos.length
      ? `<div class="table-wrap"><table>
          <thead><tr><th>Caixa FTTH</th><th>Ocupação</th><th>Livres</th><th>Uso</th></tr></thead>
          <tbody>${lotCtos.map((lx) => `<tr>
            <td><b>${esc(lx.descricao)}</b> <small class="lbl">#${esc(lx.id)}</small></td>
            <td class="val">${lx.ocupadas}/${lx.capacidade}</td>
            <td class="val">${lx.livres}</td>
            <td><span class="st ${lx.pct >= 95 ? "ERRO" : "PENDENTE"}">${lx.pct}%</span></td>
          </tr>`).join("")}</tbody>
        </table></div>`
      : `<div class="kpi-empty-mini">✔ Nenhuma CTO com ocupação ≥ 80% detectada na consulta atual.</div>`;

    kpi7dSectionHtml = `
      <div class="hub-mgr-section">
        <div class="hub-sec-head hub-sec-head-row">
          <div>
            <h3>📊 Indicadores Gerenciais · Últimos 7 Dias</h3>
            <p class="hub-sec-sub">Síntese executiva de aprovação, eficiência Zero-Touch, SLA e saúde óptica.</p>
          </div>
          <button type="button" class="btn-mini pri" data-goto-tab="kpis">Ver Dashboard de KPIs →</button>
        </div>

        <div class="hub-kpi7-grid">
          <div class="card kpi-stat-card">
            <div class="kpi-stat-lbl">Solicitações (7 dias)</div>
            <div class="kpi-stat-val-row">
              <span class="kpi-stat-val val">${totalSol}</span>
              ${dlt.disponivel ? fmtDeltaPill(dlt.total_diff_pct, "%", false, dltLbl) : ""}
            </div>
            <div class="kpi-stat-sub">${sucessos} ${sucessos === 1 ? "aprovada" : "aprovadas"} · ${rejFal} ${rejFal === 1 ? "rejeitada/falha" : "rejeitadas/falhas"}</div>
          </div>

          <div class="card kpi-stat-card kpi-card-ok">
            <div class="kpi-stat-lbl">Taxa de Sucesso</div>
            <div class="kpi-stat-val-row">
              <span class="kpi-stat-val val">${fmtKpiPct(r.taxa_sucesso_pct)}%</span>
              ${dlt.disponivel ? fmtDeltaPill(dlt.sucesso_diff_pp, "pp", false, dltLbl) : ""}
            </div>
            <div class="kpi-stat-sub">🤖 ${Number(r.sucessos_automaticos || 0)} IPoE · ✋ ${Number(r.sucessos_manuais || 0)} PPPoE</div>
          </div>

          <div class="card kpi-stat-card kpi-card-cyan">
            <div class="kpi-stat-lbl">Zero-Touch &amp; SLA Médio</div>
            <div class="kpi-stat-val-row">
              <span class="kpi-stat-val val">${fmtKpiPct(r.taxa_zero_touch_pct)}%</span>
              <span class="st PROCESSANDO">${esc(r.sla_medio_formatado || "—")}</span>
            </div>
            <div class="kpi-stat-sub">Subida de 1ª sem retrabalho · tempo médio</div>
          </div>

          <div class="card kpi-stat-card kpi-card-prod">
            <div class="kpi-stat-lbl">Qualidade Óptica &amp; Retrabalho</div>
            <div class="kpi-stat-val-row">
              <span class="kpi-stat-val val">${esc(optPct)}</span>
              <span class="st ${reincCount > 0 ? "PENDENTE" : "SUCESSO"}">${reincCount} reincid.</span>
            </div>
            <div class="kpi-stat-sub">Aferições RX saudáveis · clientes c/ 2+ ativações</div>
          </div>
        </div>
      </div>

      <div class="hub-mgr-section">
        <div class="hub-sec-head hub-sec-head-row">
          <div>
            <h3>🔥 Hotspots de Fibra &amp; Lotação de CTOs</h3>
            <p class="hub-sec-sub">Caixas com maior incidência de alerta óptico nos últimos 7 dias e capacidade física no IXC.</p>
          </div>
          <button type="button" class="btn-mini neutral" data-hub-kpi-subtab="rede">Abrir Rede &amp; IXC →</button>
        </div>

        <div class="kpi-two-col">
          <div class="card kpi-panel-card">
            <div class="kpi-sec-head">
              <div>
                <h3>Hotspots de CTO (7 dias)</h3>
                <p class="kpi-sec-sub">Concentração de RX &lt; -25 dBm ou trocas recorrentes.</p>
              </div>
            </div>
            ${hotspotsListHtml}
          </div>

          <div class="card kpi-panel-card">
            <div class="kpi-sec-head">
              <div>
                <h3>CTOs Próximas da Lotação (≥ 80% IXC)</h3>
                <p class="kpi-sec-sub">Planejamento preventivo de expansão de portas FTTH.</p>
              </div>
            </div>
            ${lotacaoListHtml}
          </div>
        </div>
      </div>`;
  }

  return `
    <div class="mod-hub-grid hub-live-mod-grid">
      <div class="card hub-live-mod-card is-onu">
        <div class="mod-hub-top">
          <span class="st sem-auto">OPERAÇÃO FTTH AO VIVO</span>
          <span id="hub-cockpit-conn" class="hub-conn-mini ${connAllOk ? "is-ok" : "is-warn"}">${esc(connLabel)}</span>
        </div>
        <h3>⚡ Central de Autorização de ONU</h3>
        <p class="hub-live-mod-desc">Fila ativa do Telegram, radar assíncrono de OLTs Huawei, agenda do dia e histórico óptico.</p>

        <div class="hub-mod-metrics">
          <div id="hub-kpi-pend-box" class="hub-mini-kpi ${nPend > 0 ? "is-warn" : "is-ok"}"><span class="lbl">Na Fila</span><strong id="hub-val-pend" class="val">${nPend}</strong><small>Aguardando</small></div>
          <div class="hub-mini-kpi"><span class="lbl">Executando</span><strong id="hub-val-proc" class="val">${nProc}</strong><small>Em curso</small></div>
          <div class="hub-mini-kpi"><span class="lbl">Radar OLT</span><strong id="hub-val-olt" class="val">${esc(oltVal)}</strong><small id="hub-sub-olt">${esc(oltSub)}</small></div>
          <div class="hub-mini-kpi"><span class="lbl">Agenda Hoje</span><strong id="hub-val-agenda" class="val">${esc(agHoje)}</strong><small>O.S. IXC</small></div>
        </div>

        <div class="hub-live-mod-actions">
          <button type="button" id="hub-cockpit-cta" class="act ${nPend > 0 ? "ok" : "pri"}" data-goto-tab="pendentes">⚡ Abrir Fila${nPend > 0 ? ` (${nPend})` : ""} →</button>
          <button type="button" class="btn-mini neutral" data-goto-tab="visao_adm">📡 Visão ADM / OLT</button>
          <button type="button" class="btn-mini neutral" data-goto-tab="grupo">💬 Grupo</button>
        </div>
      </div>

      <div class="card hub-live-mod-card is-inc">
        <div class="mod-hub-top">
          <span class="st PROCESSANDO">QUALIDADE IXC · SOMENTE LEITURA</span>
          <span class="hub-conn-mini">🛡️ Somente Admin</span>
        </div>
        <h3>📑 Auditoria de Inconformidades</h3>
        <p class="hub-live-mod-desc">Auditoria sob demanda de Atendimentos, aba Mensagens e O.S. com Pareto por operador e exportação.</p>

        ${incBodyHtml}

        <div class="hub-live-mod-actions">
          <button type="button" class="act pri" data-open-module="inconformidades">📑 Abrir Módulo →</button>
          <button type="button" class="btn-mini ok" data-hub-inc-quick="7" title="Abrir e analisar automaticamente os últimos 7 dias de Manutenções (#8)">🔍 Analisar 7d (Manutenções)</button>
        </div>
      </div>
    </div>

    ${kpi7dSectionHtml}`;
}

function renderOperatorHomeHtml(ctx) {
  const { nPend, nProc, isReal, connIco, connLabel, connSub } = ctx;
  const cards = [
    `<button type="button" class="hub-card ${nPend > 0 ? "has-pend" : ""}" data-goto-tab="pendentes">
      <div class="hub-card-top">
        <span class="hub-ico op-ico">⚡</span>
        ${nPend > 0 ? `<span class="hub-badge-live">${nPend} aguardando</span>` : `<span class="hub-shortcut">Alt+2</span>`}
      </div>
      <strong>Fila de Atendimento</strong>
      <span>Confira os pedidos enviados no Telegram e aprove em 1 clique.</span>
      <div class="hub-card-foot">Abrir Fila →</div>
    </button>`,
  ];
  if (canTab("visao_adm")) {
    cards.push(`
      <button type="button" class="hub-card" data-goto-tab="visao_adm">
        <div class="hub-card-top"><span class="hub-ico op-ico">📡</span><span class="hub-shortcut">Alt+1</span></div>
        <strong>Visão ADM (OLT &amp; Agenda)</strong>
        <span>ONUs aguardando autorização nas OLTs cruzadas com a agenda do dia.</span>
        <div class="hub-card-foot">Abrir Visão ADM →</div>
      </button>`);
  }
  cards.push(`
    <button type="button" class="hub-card" data-goto-tab="grupo">
      <div class="hub-card-top"><span class="hub-ico op-ico">💬</span><span class="hub-shortcut">Alt+3</span></div>
      <strong>Mensagens do Grupo</strong>
      <span>Acompanhe o feed do Telegram em tempo real e a saúde das conexões.</span>
      <div class="hub-card-foot">Abrir Grupo →</div>
    </button>`);
  if (canTab("historico")) {
    cards.push(`
      <button type="button" class="hub-card" data-goto-tab="historico">
        <div class="hub-card-top"><span class="hub-ico op-ico">📋</span><span class="hub-shortcut">Alt+4</span></div>
        <strong>Histórico de Ativações</strong>
        <span>Consulte ativações concluídas e diagnósticos ópticos RX/TX.</span>
        <div class="hub-card-foot">Abrir Histórico →</div>
      </button>`);
  }
  if (canTab("colaboradores")) {
    cards.push(`
      <button type="button" class="hub-card is-admin-card" data-goto-tab="colaboradores">
        <div class="hub-card-top"><span class="hub-ico adm-ico">👷</span><span class="hub-shortcut">Alt+6</span></div>
        <strong>Equipe de Campo</strong>
        <span>Gerencie vínculo Telegram, permissões e escopo dos técnicos.</span>
        <div class="hub-card-foot">Abrir Equipe →</div>
      </button>`);
  }
  if (canTab("auditoria")) {
    cards.push(`
      <button type="button" class="hub-card is-admin-card" data-goto-tab="auditoria">
        <div class="hub-card-top"><span class="hub-ico adm-ico">🔒</span><span class="hub-shortcut">Alt+5</span></div>
        <strong>Auditoria SHA-256</strong>
        <span>Consulte a trilha criptográfica de operações e exporte em CSV.</span>
        <div class="hub-card-foot">Abrir Auditoria →</div>
      </button>`);
  }

  return `
    <div class="hub-status-strip is-4col">
      <div class="hub-stat-pill">
        <span class="hub-stat-ico">⚡</span>
        <div>
          <div class="hub-stat-val">${nPend === 0 ? "Fila em dia" : `${nPend} pendente${nPend > 1 ? "s" : ""}`}</div>
          <div class="hub-stat-lbl">Aguardando aprovação</div>
        </div>
      </div>
      <div class="hub-stat-pill">
        <span class="hub-stat-ico">🔄</span>
        <div>
          <div class="hub-stat-val">${nProc} em andamento</div>
          <div class="hub-stat-lbl">Processando agora</div>
        </div>
      </div>
      <div class="hub-stat-pill">
        <span class="hub-stat-ico">${isReal ? "🔴" : "🧪"}</span>
        <div>
          <div class="hub-stat-val">${isReal ? "Gravação Real" : "Simulação"}</div>
          <div class="hub-stat-lbl">${isReal ? "Alterações vão ao IXC" : "Seguro para testes"}</div>
        </div>
      </div>
      <div class="hub-stat-pill">
        <span class="hub-stat-ico">${connIco}</span>
        <div>
          <div class="hub-stat-val">${esc(connLabel)}</div>
          <div class="hub-stat-lbl">${esc(connSub)}</div>
        </div>
      </div>
    </div>

    <div class="hub-section">
      <div class="hub-sec-head">
        <div>
          <h3>Áreas de Trabalho</h3>
          <p class="hub-sec-sub">Acesse diretamente os recursos liberados para o seu perfil.</p>
        </div>
      </div>
      <div class="hub-cards-grid">${cards.join("")}</div>
    </div>`;
}

function renderInicioTab(st) {
  const sec = $("#tab-inicio");
  if (!sec) return;
  if (st) lastHomeStateCache = st;

  ensureHubManagerSnapshot();

  if (!sec.querySelector("#hub-welcome-zone")) {
    sec.innerHTML = `
      <div class="hub-wrap">
        <div id="hub-welcome-zone"></div>
        <div id="hub-dashboard-zone"></div>
      </div>`;
    welcomeZoneSig = "";
    inicioSig = "";
  }

  const stMap = st?.stats || {};
  const nPend = Number(stMap.PENDENTE || 0) + Number(stMap.PLANEJADA || 0);
  const nProc = Number(stMap.PROCESSANDO || 0) + Number(stMap.EM_EXECUCAO || 0);
  const modo = st?.modo || $("#modo")?.dataset?.modo || "simulacao";
  const isReal = modo === "real";

  const connIxcOk = connStatusCache?.ixc?.ok;
  const connTgOk = connStatusCache?.telegram?.ok;
  const connAllOk = Boolean(connStatusCache && connIxcOk && connTgOk);
  const connStateKey = connStatusCache ? `${connIxcOk ? 1 : 0}${connTgOk ? 1 : 0}` : "wait";

  const connLabel = !connStatusCache
    ? "Verificando conexões…"
    : (connAllOk ? "IXC e Telegram OK" : (!connIxcOk && !connTgOk ? "IXC e Telegram offline" : (!connIxcOk ? "IXC offline" : "Telegram offline")));
  const connIco = !connStatusCache ? "⏳" : (connAllOk ? "🟢" : "🔴");
  const connSub = !connStatusCache
    ? "Testando conectividade"
    : (connAllOk ? "Conexões saudáveis" : "Clique em Grupo para detalhes");

  const resumoHumano = nPend > 0
    ? `Há ${nPend} ${nPend === 1 ? "solicitação" : "solicitações"} aguardando conferência na Fila.`
    : (nProc > 0
      ? `Há ${nProc} ativação${nProc > 1 ? "ões" : ""} em execução neste momento.`
      : "Fila operacional em dia — nenhuma pendência aguardando ação.");

  const filaCtaHtml = nPend > 0
    ? `<button type="button" class="act ok hub-cta-btn" data-goto-tab="pendentes">⚡ Atender ${nPend} pedido${nPend > 1 ? "s" : ""} →</button>`
    : `<button type="button" class="act pri hub-cta-btn" data-goto-tab="pendentes">⚡ Abrir Fila →</button>`;

  const expanded = isWelcomeHomeExpanded();
  // Quando expandido com o vídeo, não inclui contadores voláteis na assinatura p/ nunca interromper reprodução
  const nextWelcomeSig = expanded
    ? `exp|${operadorNome}|${papelUsuario}|${nPend > 0 ? 1 : 0}`
    : `cmp|${operadorNome}|${papelUsuario}|${nPend}|${nProc}|${modo}|${connStateKey}`;

  const wZone = sec.querySelector("#hub-welcome-zone");
  const vidEl = wZone?.querySelector("video");
  const videoPlaying = Boolean(vidEl && !vidEl.paused && !vidEl.ended);
  const wStructSig = `${expanded ? "exp" : "cmp"}|${operadorNome}|${papelUsuario}`;
  if (wZone && !expanded && wZone.dataset.structSig === wStructSig && $("#hub-welcome-conn-pill")) {
    welcomeZoneSig = nextWelcomeSig;
    const modeTag = $("#hub-welcome-mode-tag");
    if (modeTag) {
      modeTag.className = `hub-mode-tag ${isReal ? "is-real" : "is-sim"}`;
      modeTag.textContent = isReal ? "🔴 Modo Real" : "🧪 Modo Simulação";
    }
    const connPill = $("#hub-welcome-conn-pill");
    if (connPill) {
      connPill.className = `hub-conn-pill ${connAllOk ? "is-ok" : "is-warn"}`;
      connPill.textContent = `${connIco} ${connLabel}`;
    }
    const subEl = $("#hub-welcome-sub");
    if (subEl) subEl.textContent = resumoHumano;
    const ctaBtn = wZone.querySelector("#hub-welcome-actions button[data-goto-tab='pendentes']");
    if (ctaBtn) {
      ctaBtn.className = `act ${nPend > 0 ? "ok" : "pri"} hub-cta-btn`;
      ctaBtn.textContent = nPend > 0 ? `⚡ Atender ${nPend} pedido${nPend > 1 ? "s" : ""} →` : "⚡ Abrir Fila →";
    }
  } else if (wZone && nextWelcomeSig !== welcomeZoneSig && !videoPlaying) {
    welcomeZoneSig = nextWelcomeSig;
    wZone.dataset.structSig = wStructSig;
    wZone.innerHTML = renderWelcomeZoneHtml(expanded, {
      isReal,
      connAllOk,
      connIco,
      connLabel,
      resumoHumano,
      filaCtaHtml,
    });
  }

  const incSum = window.COP_INCONFORMIDADES?.getLastSummary ? window.COP_INCONFORMIDADES.getLastSummary() : null;
  const oltKey = hubOltCache ? `${hubOltCache?.olt_scan?.varrendo ? 1 : 0}:${hubOltCache?.olt_scan?.total_onus_olt ?? ""}` : "0";
  const kpiKey = hubKpi7dCache ? `${hubKpi7dTs}:${hubKpi7dCache?.resumo?.total_solicitacoes ?? ""}` : "0";
  const incKey = incSum ? `${incSum.total}:${incSum.hora}` : "0";

  const isAdmCockpit = can("qualidade.inconformidades") && canTab("kpis");
  const dashStructSig = `${operadorNome}|${papelUsuario}|${permissoesUsuario.join(",")}|${isAdmCockpit ? "adm" : "op"}|${kpiKey}|${incKey}`;
  const nextDashSig = `${dashStructSig}|${nPend}|${nProc}|${modo}|${connStateKey}|${oltKey}`;
  const dZone = sec.querySelector("#hub-dashboard-zone");
  if (dZone && isAdmCockpit && dZone.dataset.structSig === dashStructSig && $("#hub-val-olt")) {
    inicioSig = nextDashSig;
    const sc = hubOltCache?.olt_scan || {};
    const oltVal = hubOltCache
      ? (sc.varrendo && !sc.ultima_atualizacao ? "…" : String(sc.total_onus_olt ?? (hubOltCache.itens || []).length ?? 0))
      : "—";
    const oltSub = sc.varrendo ? "Varrendo OLTs…" : "Não autorizadas";
    const connEl = $("#hub-cockpit-conn");
    if (connEl) {
      connEl.className = `hub-conn-mini ${connAllOk ? "is-ok" : "is-warn"}`;
      connEl.textContent = connLabel;
    }
    const pendBox = $("#hub-kpi-pend-box");
    if (pendBox) pendBox.className = `hub-mini-kpi ${nPend > 0 ? "is-warn" : "is-ok"}`;
    const pendEl = $("#hub-val-pend");
    if (pendEl) pendEl.textContent = String(nPend);
    const procEl = $("#hub-val-proc");
    if (procEl) procEl.textContent = String(nProc);
    const oltEl = $("#hub-val-olt");
    if (oltEl) oltEl.textContent = oltVal;
    const oltSubEl = $("#hub-sub-olt");
    if (oltSubEl) oltSubEl.textContent = oltSub;
    const ctaEl = $("#hub-cockpit-cta");
    if (ctaEl) {
      ctaEl.className = `act ${nPend > 0 ? "ok" : "pri"}`;
      ctaEl.textContent = `⚡ Abrir Fila${nPend > 0 ? ` (${nPend})` : ""} →`;
    }
  } else if (dZone && nextDashSig !== inicioSig) {
    inicioSig = nextDashSig;
    dZone.dataset.structSig = dashStructSig;
    const ctx = { nPend, nProc, isReal, connAllOk, connIco, connLabel, connSub };
    dZone.innerHTML = isAdmCockpit
      ? renderAdminManagerCockpitHtml(ctx)
      : renderOperatorHomeHtml(ctx);
  }
}

let cfgSubTab = "operacao";

function applyCfgSubTab(nextGroup = null) {
  if (nextGroup) cfgSubTab = nextGroup;
  const sec = $("#tab-config");
  if (!sec) return;
  sec.querySelectorAll("[data-cfg-group]").forEach((card) => {
    const grp = card.dataset.cfgGroup;
    if (card.id === "card-geo-cto" && card.dataset.geoAllowed === "0") {
      card.hidden = true;
      return;
    }
    const show = grp === cfgSubTab;
    card.hidden = !show;
    if (show) {
      triggerEnterAnimation(card, "subtab-entering");
    }
  });
  sec.querySelectorAll("button[data-cfg-subtab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.cfgSubtab === cfgSubTab));
}

$("#cfg-subtabs")?.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-cfg-subtab]");
  if (!b) return;
  applyCfgSubTab(b.dataset.cfgSubtab || "operacao");
});

$("#tab-config .cfg-grid")?.addEventListener("input", () => setDirtyState("config", true));
$("#tab-config .cfg-grid")?.addEventListener("change", () => setDirtyState("config", true));

(() => {
  try {
    const saved = sessionStorage.getItem("onupilot_inc_last_summary");
    if (saved) {
      const parsed = JSON.parse(saved);
      if (parsed && typeof parsed.total === "number") {
        window.COP_SYNC_INC_BADGE?.(parsed.total);
      }
    }
  } catch (_) {}
})();

document.getElementById("tab-inicio")?.addEventListener("click", (e) => {
  if (e.target.closest("#btn-iniciar-tour")) {
    if (window.COP_TUTORIAL) window.COP_TUTORIAL.startTour(getTutorialCtx());
    return;
  }
  if (e.target.closest("#btn-dismiss-welcome") || e.target.closest("#btn-dismiss-welcome-foot")) {
    setWelcomeHomeDismissed(true);
    welcomeZoneSig = "";
    renderInicioTab(lastHomeStateCache || {});
    return;
  }
  if (e.target.closest("#btn-expand-welcome")) {
    setWelcomeHomeDismissed(false);
    welcomeZoneSig = "";
    renderInicioTab(lastHomeStateCache || {});
    return;
  }

  const openModBtn = e.target.closest("[data-open-module]");
  if (openModBtn) {
    selectModule(openModBtn.dataset.openModule);
    return;
  }

  const quickIncBtn = e.target.closest("[data-hub-inc-quick]");
  if (quickIncBtn) {
    const dias = quickIncBtn.dataset.hubIncQuick || "7";
    selectModule("inconformidades");
    if (window.COP_INCONFORMIDADES?.quickAnalyze) {
      window.COP_INCONFORMIDADES.quickAnalyze(dias, "8");
    }
    return;
  }

  const kpiSubBtn = e.target.closest("[data-hub-kpi-subtab]");
  if (kpiSubBtn) {
    kpisSubTab = kpiSubBtn.dataset.hubKpiSubtab || "rede";
    selectTab("kpis", true);
    applyKpisSubTab();
    return;
  }

  const cardBtn = e.target.closest("[data-goto-tab]");
  if (cardBtn) {
    const destTab = cardBtn.dataset.gotoTab;
    const scrollCardId = cardBtn.dataset.scrollCard || "";
    selectTab(destTab, true);
    if (scrollCardId) {
      const targetPre = document.getElementById(scrollCardId);
      if (destTab === "config" && targetPre?.dataset?.cfgGroup) {
        applyCfgSubTab(targetPre.dataset.cfgGroup);
      }
      setTimeout(() => {
        const targetEl = document.getElementById(scrollCardId);
        if (targetEl && !targetEl.hidden) {
          targetEl.classList.remove("kpi-jump-highlight");
          void targetEl.offsetWidth;
          targetEl.classList.add("kpi-jump-highlight");
          targetEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }, 140);
    }
  }
});

function abrirModalPreviewMapaGeo({ url, titulo, subtitulo = "" }) {
  const container = $("#modal-container");
  if (!container || !url) return;
  const cacheBustUrl = `${url}${url.includes("?") ? "&" : "?"}_t=${Date.now()}`;
  container.innerHTML = `
    <div class="modal-backdrop" id="modal-geo-preview-bg">
      <div class="modal-dialog" style="max-width:820px">
        <div class="modal-header">
          <div>
            <h2>${esc(titulo || "Mapa de Campo (Geo-CTO)")}</h2>
            ${subtitulo ? `<p class="cfg-desc" style="margin-top:3px">${esc(subtitulo)}</p>` : ""}
          </div>
          <button type="button" class="modal-close" id="btn-geo-prev-close" aria-label="Fechar">&times;</button>
        </div>
        <div class="modal-body">
          <div id="geo-prev-loading" class="alert info">🗺️ Renderizando recorte cartográfico em memória…</div>
          <div id="geo-prev-err" class="alert bad-alert" hidden></div>
          <div class="geo-map-preview-wrap" id="geo-prev-wrap" hidden>
            <img id="geo-prev-img" class="geo-map-preview-img" alt="Mapa de CTOs Geo-CTO">
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="act neutral" id="btn-geo-prev-ok">Fechar</button>
        </div>
      </div>
    </div>`;

  const fechar = () => fecharModalSuave(container);
  $("#btn-geo-prev-close")?.addEventListener("click", fechar);
  $("#btn-geo-prev-ok")?.addEventListener("click", fechar);
  $("#modal-geo-preview-bg")?.addEventListener("click", (ev) => {
    if (ev.target && ev.target.id === "modal-geo-preview-bg") fechar();
  });

  const imgEl = $("#geo-prev-img");
  const loadEl = $("#geo-prev-loading");
  const errEl = $("#geo-prev-err");
  const wrapEl = $("#geo-prev-wrap");
  if (imgEl) {
    imgEl.addEventListener("load", () => {
      if (loadEl) loadEl.hidden = true;
      if (wrapEl) wrapEl.hidden = false;
    });
    imgEl.addEventListener("error", () => {
      if (loadEl) loadEl.hidden = true;
      if (errEl) {
        errEl.textContent = "Não foi possível carregar o mapa PNG (verifique se a malha KML possui CTOs num raio de 600m ou se a sessão permanece ativa).";
        errEl.hidden = false;
      }
    });
    imgEl.src = cacheBustUrl;
  }
}

document.addEventListener("click", (e) => {
  const solMapBtn = e.target.closest("button[data-ver-mapa-sol]");
  if (solMapBtn) {
    const sid = solMapBtn.dataset.verMapaSol;
    if (!sid) return;
    const sol = pendentesById[sid] || null;
    abrirModalPreviewMapaGeo({
      url: `/api/solicitacoes/${encodeURIComponent(sid)}/mapa.png`,
      titulo: `🗺️ Mapa de CTOs — Solicitação #${sid}`,
      subtitulo: sol ? `Cliente: ${sol.nome_cliente || "—"} · CTO informada: ${sol.cto || "Pendente"}` : "",
    });
    return;
  }

  const audMapBtn = e.target.closest("button[data-kpi-geo-mapa]");
  if (audMapBtn) {
    const audId = audMapBtn.dataset.kpiGeoMapa;
    if (!audId) return;
    abrirModalPreviewMapaGeo({
      url: `/api/admin/geo/auditoria/${encodeURIComponent(audId)}/mapa.png`,
      titulo: `🗺️ Conferência GPS — Auditoria #${audId}`,
      subtitulo: "Comparativo entre o pino enviado pelo técnico no Telegram e a CTO selecionada na malha KML.",
    });
    return;
  }

  if (e.target.closest("#btn-conn-drawer, #hub-welcome-conn-pill, #hub-cockpit-conn")) {
    abrirStatusDrawer();
    return;
  }

  const dossieBtn = e.target.closest("button[data-kpi-dossie-tec]");
  if (dossieBtn) {
    abrirDossieTecnicoDrawer(dossieBtn.dataset.kpiDossieTec || "");
  }
});

async function abrirDossieTecnicoDrawer(nomeTec) {
  if (!nomeTec) return;
  const existing = $("#dossie-drawer-bg");
  if (existing) existing.remove();
  const bg = document.createElement("div");
  bg.id = "dossie-drawer-bg";
  bg.className = "help-drawer-bg";
  bg.innerHTML = `
    <div class="help-drawer" role="dialog" aria-modal="true" aria-label="Dossiê do Técnico">
      <div class="help-drawer-head">
        <div>
          <span class="help-context-tag">Dossiê Operacional · 30 dias</span>
          <h3>👷 ${esc(nomeTec)}</h3>
          <p class="help-drawer-sub">Curva semanal, média óptica, top 3 erros e feedback direto no Telegram.</p>
        </div>
        <button type="button" class="help-close-btn" id="btn-dossie-close" aria-label="Fechar">&times;</button>
      </div>
      <div class="help-drawer-body" id="dossie-drawer-body">
        <div class="empty" style="padding:24px">⏳ Carregando histórico do técnico…</div>
      </div>
      <div class="help-drawer-foot">
        <button type="button" class="act pri" id="btn-dossie-enviar-tg" disabled>📤 Enviar orientação no Telegram</button>
        <button type="button" class="act neutral" id="btn-dossie-fechar-foot">Fechar</button>
      </div>
    </div>`;
  document.body.appendChild(bg);
  const closeDrawer = () => {
    const dr = bg.querySelector(".help-drawer");
    bg.classList.add("is-closing");
    if (dr) dr.classList.add("is-closing");
    setTimeout(() => bg.remove(), 220);
  };
  $("#btn-dossie-close")?.addEventListener("click", closeDrawer);
  $("#btn-dossie-fechar-foot")?.addEventListener("click", closeDrawer);
  bg.addEventListener("click", (ev) => { if (ev.target === bg) closeDrawer(); });

  const res = await api(`/api/admin/kpis/tecnico-dossie?tecnico=${encodeURIComponent(nomeTec)}`).catch(() => null);
  const bodyEl = $("#dossie-drawer-body");
  const btnEnv = $("#btn-dossie-enviar-tg");
  if (!res || !res.ok) {
    if (bodyEl) bodyEl.innerHTML = `<div class="alert bad-alert">${esc(res?.erro || "Falha ao carregar dossiê.")}</div>`;
    return;
  }
  const r = res.resumo || {};
  const errs = Array.isArray(res.top_erros) ? res.top_erros : [];
  const col = res.colaborador;
  const tgStatusTxt = col?.telegram_id && col?.permissao
    ? `✔ Vínculo validado (#${col.telegram_id})`
    : `⚠️ Sem DM validado (usará canal homologado pelo ADM)`;

  if (bodyEl) {
    bodyEl.innerHTML = `
      <div class="status-drawer-metrics">
        <div class="status-metric-box"><div class="lbl">Envios (30d)</div><div class="val" style="font-size:16px">${Number(r.total_envios || 0)}</div></div>
        <div class="status-metric-box"><div class="lbl">Índice Adaptação</div><div class="val" style="font-size:16px">${Number(r.indice_adaptacao || 0).toFixed(1)}%</div></div>
        <div class="status-metric-box"><div class="lbl">RX Médio</div><div class="val" style="font-size:16px">${r.rx_medio_dbm != null ? `${Number(r.rx_medio_dbm).toFixed(1)} dBm` : "—"}</div></div>
        <div class="status-metric-box"><div class="lbl">Canal Telegram</div><div style="font-size:12px;margin-top:4px">${esc(tgStatusTxt)}</div></div>
      </div>
      <div class="help-section">
        <h4>Top 3 Desvios / Erros no Período</h4>
        ${errs.length
          ? `<ul style="margin:6px 0 0 18px;padding:0;font-size:12.5px">${errs.map((er) => `<li><b>${esc(er.titulo || er.codigo)}</b> (${Number(er.total || 0)}x)</li>`).join("")}</ul>`
          : `<div class="alert info" style="margin:0">✔ Nenhum erro recorrente nos últimos 30 dias.</div>`}
      </div>
      <div class="help-section">
        <h4>Mensagem de Orientação (editável)</h4>
        <textarea id="dossie-msg-txt" rows="5" style="width:100%">${esc(res.mensagem_sugerida || "")}</textarea>
      </div>`;
  }
  if (btnEnv) {
    btnEnv.disabled = false;
    btnEnv.onclick = async () => {
      const msg = ($("#dossie-msg-txt")?.value || "").trim();
      if (msg.length < 5) { toast("Digite uma orientação válida."); return; }
      btnEnv.disabled = true;
      const sendRes = await post("/api/admin/kpis/tecnico-feedback", { tecnico: nomeTec, mensagem: msg });
      if (sendRes && sendRes.ok) {
        toast(`📤 Orientação enviada (${sendRes.enviado_para || "Telegram"}) e auditada!`);
        closeDrawer();
      } else {
        btnEnv.disabled = false;
        toast(sendRes?.erro || "Falha ao enviar orientação.");
      }
    };
  }
}

function renderStatusDrawerBody(st) {
  const body = $("#status-drawer-body");
  if (!body) return;
  if (!st) {
    body.innerHTML = `<div class="empty" style="padding:24px">⏳ Consultando latência de IXC, Telegram e SQLite…</div>`;
    return;
  }
  const ixc = st.ixc || {};
  const tg = st.telegram || {};
  const appInfo = st.app || {};
  const syncs = st.sincronizacoes || {};
  const colabSync = syncs.colaboradores || {};
  const geoSync = syncs.geo_cto || {};
  const fila = st.fila || {};
  const fails = Array.isArray(st.falhas_recentes) ? st.falhas_recentes : [];

  body.innerHTML = `
    <div class="status-drawer-metrics">
      <div class="status-metric-box">
        <div class="lbl">API IXC</div>
        <div class="val" style="font-size:15px;color:${ixc.ok ? "var(--ok)" : "var(--bad)"}">${ixc.ok ? `Online · ${ixc.latencia_ms ?? "—"} ms` : "Offline"}</div>
        <small class="lbl">${esc(ixc.destino || "—")}</small>
      </div>
      <div class="status-metric-box">
        <div class="lbl">Telegram Bot API</div>
        <div class="val" style="font-size:15px;color:${tg.ok ? "var(--ok)" : "var(--bad)"}">${tg.ok ? `Online · ${tg.latencia_ms ?? "—"} ms` : "Offline"}</div>
        <small class="lbl">${esc(tg.via || tg.destino || "Polling ativo")}</small>
      </div>
      <div class="status-metric-box">
        <div class="lbl">App Local &amp; SQLite</div>
        <div class="val" style="font-size:15px">${esc(appInfo.latencia_ms ?? "—")} ms</div>
        <small class="lbl">SQLite: ${esc(appInfo.db_ms ?? "—")} ms · Fila: ${Number(fila.pendentes || 0)} pend / ${Number(fila.processando || 0)} exec</small>
      </div>
      <div class="status-metric-box">
        <div class="lbl">Últimas Sincronizações</div>
        <div style="font-size:12px;margin-top:4px">👷 Colabs: <b>${esc(colabSync.ts || "—")}</b> (${Number(colabSync.ativos || 0)} ativos)</div>
        <div style="font-size:12px;margin-top:2px">🗺️ Geo-CTO: <b>${esc(geoSync.atualizado_em || "—")}</b> (${Number(geoSync.total_ctos || 0)} CTOs)</div>
      </div>
    </div>
    <div class="help-section">
      <h4>Últimas Falhas HTTP / Timeout (${fails.length})</h4>
      ${fails.length
        ? `<div class="status-fail-list">${fails.map((f) => `<div class="status-fail-item"><b>${esc(f.servico || f.srv || "Integração")}</b> · ${esc(f.hora || f.ts || "")}<br>${esc(f.erro || f.detalhe || "Erro")}</div>`).join("")}</div>`
        : `<div class="alert info" style="margin:0">✔ Nenhuma falha recente registrada desde o início da sessão.</div>`}
    </div>
    <div class="lbl" style="margin-top:10px">Última verificação: ${esc(st.verificado_em || "—")}</div>`;
}

function abrirStatusDrawer() {
  const existing = $("#status-drawer-bg");
  if (existing) existing.remove();
  const bg = document.createElement("div");
  bg.id = "status-drawer-bg";
  bg.className = "help-drawer-bg";
  bg.innerHTML = `
    <div class="help-drawer" role="dialog" aria-modal="true" aria-label="Diagnóstico das Integrações">
      <div class="help-drawer-head">
        <div>
          <span class="help-context-tag">Monitoramento em Tempo Real</span>
          <h3>🔌 Saúde das Integrações</h3>
          <p class="help-drawer-sub">Latência IXC, Telegram Bot API, sincronizações e histórico de falhas.</p>
        </div>
        <button type="button" class="help-close-btn" id="btn-status-drawer-close" aria-label="Fechar">&times;</button>
      </div>
      <div class="help-drawer-body" id="status-drawer-body"></div>
      <div class="help-drawer-foot">
        <button type="button" class="act pri" id="btn-status-retest">🔄 Testar agora</button>
        <button type="button" class="act neutral" id="btn-status-close-foot">Fechar</button>
      </div>
    </div>`;
  document.body.appendChild(bg);
  renderStatusDrawerBody(connStatusCache);
  const closeDrawer = () => {
    const dr = bg.querySelector(".help-drawer");
    bg.classList.add("is-closing");
    if (dr) dr.classList.add("is-closing");
    setTimeout(() => bg.remove(), 220);
  };
  $("#btn-status-drawer-close")?.addEventListener("click", closeDrawer);
  $("#btn-status-close-foot")?.addEventListener("click", closeDrawer);
  bg.addEventListener("click", (ev) => { if (ev.target === bg) closeDrawer(); });
  $("#btn-status-retest")?.addEventListener("click", () => checkConexoes(true, "ambos"));
}

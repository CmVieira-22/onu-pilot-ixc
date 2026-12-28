/* ==========================================================
   ONU Pilot IXC · Módulo de Auditoria de Inconformidades (Admin Only)
   100% Somente Leitura no IXC · 100% compatível com CSP
   ========================================================== */
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const QUICK_SETORES = [
    { id: "8", label: "Manutenções", ico: "🔧", tag: "#8" },
    { id: "7", label: "Call Center", ico: "📞", tag: "#7" },
    { id: "4", label: "Instalação", ico: "⚡", tag: "#4" },
    { id: "39", label: "Suporte N3", ico: "🛡️", tag: "#39" },
    { id: "todos", label: "Todos os setores", ico: "🏢", tag: "" },
  ];

  const REGRAS_CATALOGO = [
    {
      cod: "R1",
      curto: "SLA Invertido",
      titulo: "Fechamento Invertido de SLA",
      sev: "ALTA",
      alvo: "Atendimentos (su_ticket)",
      criterio: "Mesmo cliente com 2 ou mais atendimentos paralelos onde o ticket mais antigo é encerrado primeiro enquanto o mais recente permanece aberto ou é fechado depois — mascarando o tempo real de espera.",
      excecao: "Ignora clientes sem vínculo válido (id_cliente = 0) e tickets abertos após o encerramento do anterior.",
    },
    {
      cod: "R2",
      curto: "Fech. Raso",
      titulo: "Fechamento Raso na Aba Mensagens",
      sev: "ALTA",
      alvo: "Aba Mensagens (su_mensagens)",
      criterio: "Atendimento encerrado como Solucionado com 0 interações na aba Mensagens ou apenas 1 frase curta/genérica ('ok', 'resolvido', 'conexão normalizada'), sem observação técnica e sem diagnóstico IXC.",
      excecao: "Exclui auto-resoluções legítimas registradas já na abertura detalhada (≥ 80 caracteres com assunto auto-resolutivo ou encerramento imediato ≤ 3 min).",
    },
    {
      cod: "R3",
      curto: "O.S. Duplicada",
      titulo: "Duplicidade Exclusiva de Ordem de Serviço",
      sev: "ALTA",
      alvo: "Somente O.S. (su_oss_chamado)",
      criterio: "Contabiliza exclusivamente Ordens de Serviço: 2+ O.S. para o mesmo cliente e mesmo assunto dentro da janela configurada (padrão 72h) ou 2+ O.S. abertas no mesmo atendimento.",
      excecao: "Ignora estritamente O.S. internas de infraestrutura (id_cliente = 0) e não mistura tickets comuns na contagem.",
    },
    {
      cod: "R4",
      curto: "Só p/ Abrir",
      titulo: "Abertura de O.S. Sem Triagem ('Só por Abrir')",
      sev: "MEDIA",
      alvo: "O.S. + Ticket vinculado",
      criterio: "Ordem de Serviço encaminhada a campo com descrição mínima/vaga, sem registro prévio de triagem na aba Mensagens do atendimento ou encerrada em poucos minutos sem execução técnica.",
      excecao: "Considera válidas O.S. cujo atendimento de origem possua histórico técnico detalhado antes do encaminhamento.",
    },
    {
      cod: "R5",
      curto: "Inconf./Ocorr.",
      titulo: "Assuntos de Inconformidades e Ocorrências sem resolução",
      sev: "ALTA",
      alvo: "Assuntos de inconformidade e ocorrência",
      criterio: "Atendimentos oficiais de qualidade encerrados com 0 mensagens, promessa vaga sem ação concreta ('iremos alinhar', 'será pontuado') ou texto idêntico colado em lote.",
      excecao: "Aprovado quando há registro individualizado de tratativa, causa raiz ou ação corretiva comprovada.",
    },
    {
      cod: "R6",
      curto: "Fila > 48h",
      titulo: "Fila Parada / SLA Estourado ou Assunto Vazio",
      sev: "MEDIA",
      alvo: "Atendimentos abertos",
      criterio: "Atendimento pendente sem movimentação além do limite configurado (padrão 48h) ou cadastrado sem assunto classificado no IXC.",
      excecao: "Atendimentos já solucionados ou cancelados não entram nesta regra.",
    },
    {
      cod: "R7",
      curto: "Reabertura",
      titulo: "Reabertura Rápida (Reincidência < 48h)",
      sev: "MEDIA",
      alvo: "Atendimentos (su_ticket)",
      criterio: "Novo atendimento aberto para o mesmo cliente e mesmo assunto em menos de 48 horas após o anterior ter sido dado como solucionado.",
      excecao: "Assuntos distintos (ex.: financeiro vs suporte técnico) não geram falso alerta de reincidência.",
    },
  ];

  const REGRAS_MAP = Object.fromEntries(REGRAS_CATALOGO.map((r) => [r.cod, r]));

  let metaCache = null;
  let lastReport = null;
  let subTab = "evidencias";
  let analyzing = false;

  // Estado dos filtros de escopo (consulta ao IXC)
  let escopoSetor = "8";
  let escopoDias = "15";
  let escopoDataIni = "";
  let escopoDataFim = "";
  let escopoIncluir172 = true;
  let lastAnalyzedSig = "";

  // Estado dos filtros locais (refinamento instantâneo das evidências)
  let filtroRegra = ""; // "", "R1".."R7", ou "R1_R2"
  let filtroSev = "";
  let filtroOperador = "";
  let filtroBusca = "";

  function bridge() {
    return window.COP_BRIDGE || {};
  }

  function currentScopeSig() {
    return JSON.stringify({
      setor: escopoSetor,
      dias: escopoDias,
      ini: escopoDias === "custom" ? escopoDataIni : "",
      fim: escopoDias === "custom" ? escopoDataFim : "",
      inc172: escopoIncluir172,
    });
  }

  function sevBadge(sev) {
    const s = String(sev || "MEDIA").toUpperCase();
    const cls = s === "ALTA" ? "ERRO" : (s === "BAIXA" ? "PROCESSANDO" : "PENDENTE");
    return `<span class="st ${cls}">${esc(s)}</span>`;
  }

  function regraBadge(cod) {
    const cls = ["R1", "R2"].includes(cod) ? "ERRO" : (cod === "R3" ? "PENDENTE" : "PROCESSANDO");
    return `<span class="st ${cls}">${esc(cod)}</span>`;
  }

  function nomeSetorAtual() {
    if (escopoSetor === "todos") return "Todos os setores";
    const fromMeta = (metaCache?.setores || []).find((s) => String(s.id) === String(escopoSetor));
    if (fromMeta) return `${fromMeta.nome} (#${fromMeta.id})`;
    const fromQuick = QUICK_SETORES.find((s) => s.id === String(escopoSetor));
    return fromQuick ? `${fromQuick.label} (${fromQuick.tag})` : `Setor #${escopoSetor}`;
  }

  function resumoPeriodoAtual() {
    if (escopoDias === "custom") {
      if (escopoDataIni && escopoDataFim) return `${escopoDataIni} até ${escopoDataFim}`;
      return "Intervalo personalizado";
    }
    return `Últimos ${escopoDias} dias`;
  }

  const PRESETS_KEY = "onupilot_inc_presets_v1";

  function loadIncPresets() {
    try {
      const raw = localStorage.getItem(PRESETS_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr : [];
    } catch (_) {
      return [];
    }
  }

  function saveIncPresets(list) {
    try {
      localStorage.setItem(PRESETS_KEY, JSON.stringify((list || []).slice(0, 8)));
    } catch (_) {}
  }

  function renderIncPresetsBar() {
    const box = $("#inc-presets-row");
    if (!box) return;
    const presets = loadIncPresets();
    const chipsHtml = presets.map((p, idx) => `
      <span class="inc-preset-chip" data-inc-preset-idx="${idx}" title="Aplicar filtro salvo: ${esc(p.nome)}">
        <span>📌 ${esc(p.nome)}</span>
        <button type="button" class="inc-preset-del" data-inc-preset-del="${idx}" title="Remover preset">&times;</button>
      </span>`).join("");
    box.innerHTML = `
      <span class="inc-scope-kicker">PRESETS:</span>
      ${chipsHtml || '<span class="lbl">Nenhum preset salvo</span>'}
      <button type="button" class="btn-mini neutral" id="btn-inc-save-preset">+ Salvar filtro atual</button>`;
  }

  function syncScopeControlsUi() {
    const sec = $("#module-inconformidades");
    if (!sec) return;

    const quickIds = new Set(QUICK_SETORES.map((q) => q.id));
    sec.querySelectorAll("button[data-inc-setor-chip]").forEach((btn) => {
      const active = btn.dataset.incSetorChip === String(escopoSetor);
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    const selOutro = $("#inc-setor-outro");
    if (selOutro) {
      const isOutro = !quickIds.has(String(escopoSetor));
      selOutro.value = isOutro ? String(escopoSetor) : "";
      selOutro.classList.toggle("is-active-select", isOutro);
    }

    sec.querySelectorAll("button[data-inc-dias-pill]").forEach((btn) => {
      const active = btn.dataset.incDiasPill === String(escopoDias);
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    const boxCustom = $("#inc-custom-dates");
    if (boxCustom) boxCustom.hidden = escopoDias !== "custom";

    const btn172 = $("#btn-inc-toggle-172");
    if (btn172) {
      btn172.classList.toggle("active", escopoIncluir172);
      btn172.setAttribute("aria-pressed", escopoIncluir172 ? "true" : "false");
      const stateEl = btn172.querySelector(".inc-toggle-state");
      if (stateEl) stateEl.textContent = escopoIncluir172 ? "ATIVO" : "OFF";
    }

    const scopeBar = $("#inc-scope-summary");
    if (scopeBar) {
      const dirty = Boolean(lastReport && lastAnalyzedSig && lastAnalyzedSig !== currentScopeSig());
      scopeBar.classList.toggle("is-dirty", dirty);
      scopeBar.innerHTML = `
        <div class="inc-scope-tags">
          <span class="inc-scope-kicker">ESCOPO SELECIONADO:</span>
          <span class="inc-scope-pill">🏢 ${esc(nomeSetorAtual())}</span>
          <span class="inc-scope-pill">🗓️ ${esc(resumoPeriodoAtual())}</span>
          <span class="inc-scope-pill ${escopoIncluir172 ? "is-on" : "is-off"}">
            🚩 Inconformidades/Ocorrências: ${escopoIncluir172 ? "Incluídos" : "Ignorados"}
          </span>
        </div>
        <div class="inc-scope-status-msg">
          ${dirty
            ? `<span class="inc-dirty-warn">⚠️ Escopo alterado — clique em <b>Analisar Período no IXC</b> para atualizar os resultados</span>`
            : (lastReport
              ? `<span class="inc-synced-ok">✔ Exibindo dados deste escopo</span>`
              : `<span class="lbl">Pronto para consulta sob demanda (zero escrita no IXC)</span>`)}
        </div>`;
    }
  }

  function populateOutrosSetoresSelect() {
    const selOutro = $("#inc-setor-outro");
    if (!selOutro || !metaCache || !Array.isArray(metaCache.setores)) return;
    const quickIds = new Set(QUICK_SETORES.map((q) => q.id));
    const extras = metaCache.setores.filter((s) => !quickIds.has(String(s.id)));
    if (!extras.length) {
      selOutro.hidden = true;
      return;
    }
    selOutro.hidden = false;
    selOutro.innerHTML =
      `<option value="">Outros setores (${extras.length})…</option>` +
      extras.map((s) => `<option value="${esc(s.id)}">${esc(s.nome)} (#${esc(s.id)})</option>`).join("");
    syncScopeControlsUi();
  }

  function ensureShell() {
    const sec = $("#module-inconformidades");
    if (!sec || sec.querySelector("#inc-filter-card")) return;

    const quickBtnsHtml = QUICK_SETORES.map((q) => `
      <button type="button" class="inc-pill-btn ${q.id === escopoSetor ? "active" : ""}" data-inc-setor-chip="${esc(q.id)}">
        <span>${q.ico}</span>
        <span>${esc(q.label)}</span>
        ${q.tag ? `<small>${esc(q.tag)}</small>` : ""}
      </button>`).join("");

    sec.innerHTML = `
      <div class="module-head">
        <div class="module-head-main">
          <h2>📑 Auditoria de Inconformidades (IXC) <span class="st sem-auto" style="font-size:11px;vertical-align:middle;margin-left:6px">🔒 Somente Leitura IXC</span></h2>
          <p class="module-head-sub">Detecte SLA invertido, fechamentos rasos na aba Mensagens, assuntos de inconformidade/ocorrência sem resolução e O.S. em duplicidade.</p>
        </div>
        <div class="module-head-actions">
          <a id="btn-inc-csv" class="btn-mini ok btn-link" href="/api/inconformidades/csv" download="inconformidades_ixc.csv" hidden>⬇ Exportar Excel (CSV)</a>
          <a id="btn-inc-pdf" class="btn-mini neutral btn-link" href="/api/inconformidades/relatorio" target="_blank" rel="noopener" hidden>🖨️ Relatório PDF</a>
          <button type="button" class="btn-mini inc-help-btn" id="btn-inc-help-modal" title="Ver como funciona a auditoria e os critérios técnicos das regras R1 a R7 (F1)">
            📘 Guia &amp; Regras (R1–R7)
          </button>
        </div>
      </div>

      <div class="card inc-controls-card" id="inc-filter-card">
        <div class="inc-scope-grid">
          <div class="inc-scope-block inc-scope-setor">
            <span class="inc-block-lbl">1. Setor / Departamento</span>
            <div class="inc-pill-group">
              ${quickBtnsHtml}
              <select id="inc-setor-outro" class="sel-tg inc-outro-sel" hidden aria-label="Selecionar outro setor do IXC">
                <option value="">Outros setores…</option>
              </select>
            </div>
          </div>

          <div class="inc-scope-block">
            <span class="inc-block-lbl">2. Janela de Análise</span>
            <div class="inc-period-wrap">
              <div class="inc-seg-group" role="group" aria-label="Período de análise">
                <button type="button" class="inc-seg-btn" data-inc-dias-pill="7">7 dias</button>
                <button type="button" class="inc-seg-btn active" data-inc-dias-pill="15">15 dias</button>
                <button type="button" class="inc-seg-btn" data-inc-dias-pill="30">30 dias</button>
                <button type="button" class="inc-seg-btn" data-inc-dias-pill="custom">📅 Personalizado</button>
              </div>
              <div id="inc-custom-dates" class="inc-custom-dates" hidden>
                <label class="inc-date-inline"><span>De</span><input type="date" id="inc-data-ini"></label>
                <label class="inc-date-inline"><span>Até</span><input type="date" id="inc-data-fim"></label>
              </div>
            </div>
          </div>

          <div class="inc-scope-block">
            <span class="inc-block-lbl">3. Assuntos de Qualidade</span>
            <button type="button" id="btn-inc-toggle-172" class="inc-toggle-pill active" aria-pressed="true" title="Inclui os assuntos configurados de INCONFORMIDADES e OCORRÊNCIAS independentemente do setor">
              <span class="inc-toggle-dot"></span>
              <span>Inconformidades &amp; Ocorrências</span>
              <span class="inc-toggle-state">ATIVO</span>
            </button>
          </div>

          <div class="inc-scope-cta">
            <button type="button" id="btn-inc-analisar" class="act pri inc-run-btn">🔍 Analisar Período no IXC</button>
          </div>
        </div>

        <div class="inc-scope-summary" id="inc-scope-summary"></div>
        <div class="inc-presets-row" id="inc-presets-row"></div>
      </div>

      <div id="inc-subtabs" class="subtabs-bar" hidden role="tablist" aria-label="Visões da Auditoria de Inconformidades">
        <button type="button" class="subtab-btn active" data-inc-sub="evidencias">🧾 Evidências (Excel)</button>
        <button type="button" class="subtab-btn" data-inc-sub="resumo">📊 Pareto &amp; Rankings</button>
        <button type="button" class="subtab-btn" data-inc-sub="foco">🚩 Inconformidades &amp; O.S. Duplicadas</button>
        <button type="button" class="subtab-btn" data-inc-sub="params">⚙️ Parâmetros das Regras</button>
      </div>

      <div id="inc-body-wrap"></div>`;

    renderIncPresetsBar();

    $("#btn-inc-help-modal")?.addEventListener("click", () => abrirModalAjudaInconformidades());

    $("#inc-presets-row")?.addEventListener("click", (e) => {
      const delBtn = e.target.closest("button[data-inc-preset-del]");
      if (delBtn) {
        const idx = Number(delBtn.dataset.incPresetDel);
        const list = loadIncPresets();
        list.splice(idx, 1);
        saveIncPresets(list);
        renderIncPresetsBar();
        return;
      }
      const chip = e.target.closest("[data-inc-preset-idx]");
      if (chip) {
        const p = loadIncPresets()[Number(chip.dataset.incPresetIdx)];
        if (p) {
          escopoSetor = String(p.setor || "8");
          escopoDias = String(p.dias || "15");
          escopoIncluir172 = Boolean(p.incluir_172);
          syncScopeControlsUi();
          if (toast) toast(`📌 Preset "${p.nome}" aplicado.`);
        }
        return;
      }
      if (e.target.closest("#btn-inc-save-preset")) {
        const nome = `${nomeSetorAtual()} · ${resumoPeriodoAtual()}`;
        const list = loadIncPresets().filter((x) => x.nome !== nome);
        list.unshift({ nome, setor: escopoSetor, dias: escopoDias, incluir_172: escopoIncluir172 });
        saveIncPresets(list);
        renderIncPresetsBar();
        if (toast) toast(`📌 Preset salvo: ${nome}`);
      }
    });

    $("#inc-filter-card")?.addEventListener("click", (e) => {
      const setorBtn = e.target.closest("button[data-inc-setor-chip]");
      if (setorBtn) {
        escopoSetor = setorBtn.dataset.incSetorChip || "8";
        syncScopeControlsUi();
        return;
      }
      const diasBtn = e.target.closest("button[data-inc-dias-pill]");
      if (diasBtn) {
        escopoDias = diasBtn.dataset.incDiasPill || "15";
        syncScopeControlsUi();
        return;
      }
      if (e.target.closest("#btn-inc-toggle-172")) {
        escopoIncluir172 = !escopoIncluir172;
        syncScopeControlsUi();
        return;
      }
      if (e.target.closest("#btn-inc-analisar")) {
        executarAnalise();
      }
    });

    $("#inc-setor-outro")?.addEventListener("change", (e) => {
      if (e.target.value) {
        escopoSetor = e.target.value;
      } else {
        escopoSetor = "8";
      }
      syncScopeControlsUi();
    });

    $("#inc-data-ini")?.addEventListener("change", (e) => {
      escopoDataIni = e.target.value || "";
      syncScopeControlsUi();
    });
    $("#inc-data-fim")?.addEventListener("change", (e) => {
      escopoDataFim = e.target.value || "";
      syncScopeControlsUi();
    });

    $("#inc-subtabs")?.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-inc-sub]");
      if (!b) return;
      subTab = b.dataset.incSub || "evidencias";
      sec.querySelectorAll("button[data-inc-sub]").forEach((x) =>
        x.classList.toggle("active", x.dataset.incSub === subTab));
      renderBody();
    });

    $("#inc-body-wrap")?.addEventListener("click", (e) => {
      const msgBtn = e.target.closest("button[data-inc-ver-msgs]");
      if (msgBtn) {
        abrirModalMensagens(msgBtn.dataset.incVerMsgs, msgBtn.dataset.incRegra || "");
        return;
      }
      const kpiBtn = e.target.closest("[data-inc-kpi-filter]");
      if (kpiBtn) {
        const targetRule = kpiBtn.dataset.incKpiFilter || "";
        if (subTab !== "evidencias") {
          subTab = "evidencias";
          sec.querySelectorAll("button[data-inc-sub]").forEach((x) =>
            x.classList.toggle("active", x.dataset.incSub === "evidencias"));
        }
        filtroRegra = (filtroRegra === targetRule && targetRule !== "") ? "" : targetRule;
        renderBody();
        return;
      }
      const ruleChip = e.target.closest("button[data-inc-rule-chip]");
      if (ruleChip) {
        const val = ruleChip.dataset.incRuleChip || "";
        filtroRegra = (val && filtroRegra === val) ? "" : val;
        renderBody();
        return;
      }
      const sevChip = e.target.closest("button[data-inc-sev-chip]");
      if (sevChip) {
        const val = sevChip.dataset.incSevChip || "";
        filtroSev = (val && filtroSev === val) ? "" : val;
        renderBody();
        return;
      }
      const clearTag = e.target.closest("button[data-inc-clear-key]");
      if (clearTag) {
        const k = clearTag.dataset.incClearKey;
        if (k === "regra") filtroRegra = "";
        else if (k === "sev") filtroSev = "";
        else if (k === "op") filtroOperador = "";
        else if (k === "busca") filtroBusca = "";
        else if (k === "all") {
          filtroRegra = "";
          filtroSev = "";
          filtroOperador = "";
          filtroBusca = "";
        }
        renderBody();
        return;
      }
      const ruleHelpBtn = e.target.closest("button[data-inc-open-rules]");
      if (ruleHelpBtn) {
        abrirModalAjudaInconformidades(ruleHelpBtn.dataset.incOpenRules || "");
        return;
      }
      if (e.target.closest("#btn-inc-start-empty")) {
        executarAnalise();
      }
    });

    syncScopeControlsUi();
    renderBody();
  }

  function coletarParamsCustom() {
    const p = {};
    const minC = Number($("#inc-p-min-chars")?.value || 25);
    const dupH = Number($("#inc-p-dup-os")?.value || 72);
    const reabH = Number($("#inc-p-reab")?.value || 48);
    const filaH = Number($("#inc-p-fila")?.value || 48);
    if (minC > 0) p.min_chars_fechamento = minC;
    if (dupH > 0) p.janela_dup_os_horas = dupH;
    if (reabH > 0) p.janela_reabertura_horas = reabH;
    if (filaH > 0) p.limite_fila_parada_horas = filaH;
    const frasesTxt = $("#inc-p-frases")?.value;
    if (typeof frasesTxt === "string" && frasesTxt.trim()) {
      p.frases_fechamento_raso = frasesTxt.split("\n").map((x) => x.trim()).filter(Boolean);
    }
    return p;
  }

  async function refreshMeta() {
    ensureShell();
    const { api } = bridge();
    if (!api) return;
    if (!metaCache) {
      const m = await api("/api/inconformidades/meta");
      if (m && m.ok) {
        metaCache = m;
        if (m.setor_padrao && !lastReport) {
          escopoSetor = String(m.setor_padrao);
        }
        populateOutrosSetoresSelect();
      }
    }
    if (!lastReport) {
      const u = await api("/api/inconformidades/ultimo");
      if (u && u.ok && u.tem_dados) {
        lastReport = u;
        if (u.filtros) {
          if (u.filtros.setor_id) escopoSetor = String(u.filtros.setor_id);
          if (typeof u.filtros.incluir_172_173 === "boolean") escopoIncluir172 = u.filtros.incluir_172_173;
        }
        lastAnalyzedSig = currentScopeSig();
        syncExportButtons(true);
        syncScopeControlsUi();
        renderBody();
      }
    }
  }

  function syncExportButtons(show) {
    const bCsv = $("#btn-inc-csv");
    const bPdf = $("#btn-inc-pdf");
    const subs = $("#inc-subtabs");
    if (bCsv) bCsv.hidden = !show;
    if (bPdf) bPdf.hidden = !show;
    if (subs) subs.hidden = !show;
  }

  async function executarAnalise() {
    if (analyzing) return;
    const { post, toast, activity } = bridge();
    if (!post) return;

    if (escopoDias === "custom" && (!escopoDataIni || !escopoDataFim)) {
      if (toast) toast("⚠️ Preencha as datas inicial e final do intervalo personalizado.");
      return;
    }

    analyzing = true;
    const btn = $("#btn-inc-analisar");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ Consultando IXC…"; }
    if (activity) {
      activity.start("inconf-analise", "Auditando Inconformidades (IXC)", "Lendo atendimentos, aba Mensagens e O.S. em segundo plano…", { module: "inconformidades" });
    }

    const wrap = $("#inc-body-wrap");
    if (wrap) {
      wrap.innerHTML = `
        <div class="card inc-loading-card">
          <div class="inc-loading-title">🔍 Consultando IXC (100% somente leitura)…</div>
          <p class="module-head-sub">Coletando atendimentos (<code>su_ticket</code>), aba Mensagens (<code>su_mensagens</code>) e Ordens de Serviço (<code>su_oss_chamado</code>)…</p>
          <div class="inc-progress-indet"><div class="inc-progress-bar"></div></div>
          <div class="kpi-exec-grid" style="margin-top:12px">
            <div class="skeleton-card"><div class="skeleton-line is-sm"></div><div class="skeleton-line is-lg"></div><div class="skeleton-line is-md"></div></div>
            <div class="skeleton-card"><div class="skeleton-line is-sm"></div><div class="skeleton-line is-lg"></div><div class="skeleton-line is-md"></div></div>
            <div class="skeleton-card"><div class="skeleton-line is-sm"></div><div class="skeleton-line is-lg"></div><div class="skeleton-line is-md"></div></div>
          </div>
        </div>`;
    }

    const payload = {
      dias: escopoDias === "custom" ? 30 : Number(escopoDias),
      data_inicio: escopoDias === "custom" ? escopoDataIni : "",
      data_fim: escopoDias === "custom" ? escopoDataFim : "",
      setor_id: escopoSetor || "8",
      incluir_172_173: Boolean(escopoIncluir172),
      params: coletarParamsCustom(),
    };

    try {
      const res = await post("/api/inconformidades/analisar", payload);
      if (res && res.ok) {
        lastReport = res;
        lastAnalyzedSig = currentScopeSig();
        syncExportButtons(true);
        const tot = res.resumo?.total_inconformidades || 0;
        const dupOs = res.resumo?.duplicidades_os || 0;
        if (typeof window.COP_SYNC_INC_BADGE === "function") {
          window.COP_SYNC_INC_BADGE(tot);
        }
        try {
          sessionStorage.setItem("onupilot_inc_last_summary", JSON.stringify({
            total: tot,
            dup_os: dupOs,
            raso_sla: Number(res.resumo?.fechamento_raso_e_sla || 0),
            sem_res_172: Number(res.resumo?.inconf_172_173_sem_resolucao || 0),
            tickets: Number(res.resumo?.tickets_analisados || 0),
            os: Number(res.resumo?.os_analisadas || 0),
            setor: res.filtros?.setor_nome || "Manutenções",
            dias: payload.dias,
            hora: new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }),
          }));
        } catch (_) {}
        if (toast) toast(`✔ Auditoria concluída: ${tot} inconformidade(s) encontrada(s).`);
        if (activity) activity.finish("inconf-analise", true, "Auditoria IXC concluída", `${tot} inconformidade(s) · ${dupOs} O.S. duplicada(s).`, { module: "inconformidades" });
      } else {
        const errMsg = (res && res.erro) || "Falha na análise.";
        if (toast) toast(`✖ ${errMsg}`);
        if (activity) activity.finish("inconf-analise", false, "Erro na Auditoria IXC", errMsg, { module: "inconformidades" });
      }
    } finally {
      analyzing = false;
      if (btn) { btn.disabled = false; btn.textContent = "🔍 Analisar Período no IXC"; }
      syncScopeControlsUi();
      renderBody();
    }
  }

  function matchRegra(evRegra, filtro) {
    if (!filtro) return true;
    if (filtro === "R1_R2") return evRegra === "R1" || evRegra === "R2";
    return evRegra === filtro;
  }

  function filtrarEvidenciasLista(evAll) {
    const q = (filtroBusca || "").trim().toLowerCase();
    return evAll.filter((e) => {
      if (!matchRegra(e.regra, filtroRegra)) return false;
      if (filtroSev && e.severidade !== filtroSev) return false;
      if (filtroOperador && e.operador !== filtroOperador) return false;
      if (q) {
        const hay = `${e.entidade_id} ${e.relacionado || ""} ${e.cliente} ${e.setor} ${e.assunto} ${e.operador} ${e.evidencia}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderPlacarHtml(res, flt) {
    const selAll = subTab === "evidencias" && filtroRegra === "" && !filtroSev && !filtroOperador && !filtroBusca;
    const selR3 = subTab === "evidencias" && filtroRegra === "R3";
    const selR12 = subTab === "evidencias" && (filtroRegra === "R1_R2" || filtroRegra === "R1" || filtroRegra === "R2");
    const selR5 = subTab === "evidencias" && filtroRegra === "R5";

    return `
      <div class="inc-kpi-grid">
        <button type="button" class="card inc-kpi-card is-bad is-clickable ${selAll ? "is-selected" : ""}" data-inc-kpi-filter="" title="Clique para exibir todas as inconformidades">
          <div class="inc-kpi-head-row">
            <span class="inc-kpi-lbl">Total Inconformidades</span>
            ${selAll ? `<span class="inc-kpi-active-tag">✓ Todas</span>` : `<span class="inc-kpi-hint">Ver todas</span>`}
          </div>
          <div class="inc-kpi-val val">${Number(res.total_inconformidades || 0)}</div>
          <div class="inc-kpi-sub">${Number(res.tickets_analisados || 0)} tickets · ${Number(res.os_analisadas || 0)} O.S. (${esc(flt.setor_nome || "Manutenções")})</div>
        </button>

        <button type="button" class="card inc-kpi-card is-warn is-clickable ${selR3 ? "is-selected" : ""}" data-inc-kpi-filter="R3" title="Clique para filtrar somente O.S. Duplicadas (R3)">
          <div class="inc-kpi-head-row">
            <span class="inc-kpi-lbl">O.S. Duplicadas (Só O.S.)</span>
            ${selR3 ? `<span class="inc-kpi-active-tag">✓ Filtro R3</span>` : `<span class="inc-kpi-hint">Filtrar R3</span>`}
          </div>
          <div class="inc-kpi-val val">${Number(res.duplicidades_os || 0)}</div>
          <div class="inc-kpi-sub">Exclusivo de su_oss_chamado (id_cliente ≠ 0)</div>
        </button>

        <button type="button" class="card inc-kpi-card is-bad is-clickable ${selR12 ? "is-selected" : ""}" data-inc-kpi-filter="R1_R2" title="Clique para filtrar Fechamento Raso (R2) e SLA Invertido (R1)">
          <div class="inc-kpi-head-row">
            <span class="inc-kpi-lbl">Fech. Raso &amp; SLA Invertido</span>
            ${selR12 ? `<span class="inc-kpi-active-tag">✓ Filtro R1+R2</span>` : `<span class="inc-kpi-hint">Filtrar R1+R2</span>`}
          </div>
          <div class="inc-kpi-val val">${Number(res.fechamento_raso_e_sla || 0)}</div>
          <div class="inc-kpi-sub">Provas extraídas da aba Mensagens</div>
        </button>

        <button type="button" class="card inc-kpi-card is-cyan is-clickable ${selR5 ? "is-selected" : ""}" data-inc-kpi-filter="R5" title="Clique para filtrar inconformidades/ocorrências sem resolução (R5)">
          <div class="inc-kpi-head-row">
            <span class="inc-kpi-lbl">Inconf./Ocorr. sem resolução</span>
            ${selR5 ? `<span class="inc-kpi-active-tag">✓ Filtro R5</span>` : `<span class="inc-kpi-hint">Filtrar R5</span>`}
          </div>
          <div class="inc-kpi-val val">${Number(res.inconf_172_173_sem_resolucao || 0)}</div>
          <div class="inc-kpi-sub">0 mensagens, promessa vaga ou texto em lote</div>
        </button>
      </div>`;
  }

  function renderEvidenciasTable(evs) {
    if (!evs.length) {
      return `
        <div class="empty-state-card">
          <div class="empty-state-ico">🔎</div>
          <h3>Nenhuma evidência para a combinação de filtros atual</h3>
          <p>Remova um dos filtros selecionados acima ou limpe a busca para visualizar os demais registros do período.</p>
          <div class="empty-state-actions">
            <button type="button" class="btn-mini neutral" data-inc-clear-key="all">✕ Limpar todos os filtros</button>
          </div>
        </div>`;
    }
    const rows = evs.map((e) => {
      const rInfo = REGRAS_MAP[e.regra];
      const rTitle = rInfo ? `${rInfo.cod} — ${rInfo.titulo}` : e.regra;
      return `
      <tr>
        <td class="val" style="white-space:nowrap"><b>${esc(e.tipo_entidade)} #${esc(e.entidade_id)}</b>${e.relacionado ? `<br><small class="lbl">${esc(e.relacionado)}</small>` : ""}</td>
        <td style="white-space:nowrap">
          <button type="button" class="inc-badge-btn" data-inc-open-rules="${esc(e.regra)}" title="${esc(rTitle)} (clique para ver critério)">
            ${regraBadge(e.regra)}
          </button>
          ${sevBadge(e.severidade)}
        </td>
        <td><b>${esc(e.cliente)}</b><br><small class="lbl">${esc(e.assunto)}</small></td>
        <td>${esc(e.setor)}</td>
        <td><b>${esc(e.operador)}</b></td>
        <td class="val" style="white-space:nowrap">${esc(e.data_evento)}</td>
        <td>${esc(e.evidencia)}</td>
        <td>${e.ticket_id ? `<button type="button" class="btn-mini pri btn-nowrap" data-inc-ver-msgs="${esc(e.ticket_id)}" data-inc-regra="${esc(e.regra)}">💬 Mensagens</button>` : `<span class="lbl">—</span>`}</td>
      </tr>`;
    }).join("");
    return `
      <div class="table-wrap">
        <table>
          <thead><tr><th>ID</th><th>Regra / Sev.</th><th>Cliente &amp; Assunto</th><th>Setor</th><th>Operador</th><th>Data</th><th>Evidência</th><th>Prova</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function renderActiveFilterStatusHtml(filteredCount, totalCount) {
    const tags = [];
    if (filtroRegra) {
      const lbl = filtroRegra === "R1_R2"
        ? "Regras: R1 + R2"
        : `Regra: ${filtroRegra} (${REGRAS_MAP[filtroRegra]?.curto || filtroRegra})`;
      tags.push(`<span class="inc-active-tag">${esc(lbl)} <button type="button" data-inc-clear-key="regra" title="Remover filtro de regra">&times;</button></span>`);
    }
    if (filtroSev) {
      tags.push(`<span class="inc-active-tag">Severidade: ${esc(filtroSev)} <button type="button" data-inc-clear-key="sev" title="Remover filtro de severidade">&times;</button></span>`);
    }
    if (filtroOperador) {
      tags.push(`<span class="inc-active-tag">Operador: ${esc(filtroOperador)} <button type="button" data-inc-clear-key="op" title="Remover filtro de operador">&times;</button></span>`);
    }
    if (filtroBusca) {
      tags.push(`<span class="inc-active-tag">Busca: "${esc(filtroBusca)}" <button type="button" data-inc-clear-key="busca" title="Limpar busca">&times;</button></span>`);
    }

    if (!tags.length) {
      return `
        <div class="inc-results-meta">
          <span>Exibindo <b>${totalCount}</b> evidência(s) do período · <span class="lbl">Clique em qualquer cartão, regra ou severidade para filtrar instantaneamente.</span></span>
        </div>`;
    }

    return `
      <div class="inc-results-meta has-active-filters">
        <div class="inc-active-tags-wrap">
          <span class="inc-results-counter">Exibindo <b>${filteredCount}</b> de <b>${totalCount}</b></span>
          ${tags.join("")}
        </div>
        <button type="button" class="btn-mini neutral btn-nowrap" data-inc-clear-key="all">✕ Limpar filtros</button>
      </div>`;
  }

  function updateEvidenciasResultsOnly() {
    if (!lastReport || subTab !== "evidencias") return;
    const evAll = lastReport.evidencias || [];
    const filtered = filtrarEvidenciasLista(evAll);
    const statusZone = $("#inc-ev-status-zone");
    const tableZone = $("#inc-ev-results-zone");
    if (statusZone) statusZone.innerHTML = renderActiveFilterStatusHtml(filtered.length, evAll.length);
    if (tableZone) tableZone.innerHTML = renderEvidenciasTable(filtered);
  }

  function renderBody() {
    const wrap = $("#inc-body-wrap");
    if (!wrap) return;
    if (!lastReport) {
      wrap.innerHTML = `
        <div class="empty-state-card" style="padding:46px 24px">
          <div class="empty-state-ico">📑</div>
          <h3>Auditoria sob demanda pronta para executar</h3>
          <p>Confira o escopo selecionado acima (padrão: setor de manutenções + assuntos de <b>inconformidade/ocorrência</b>) e clique em <b>🔍 Analisar Período no IXC</b> no topo do filtro. Nenhuma alteração é feita no IXC.</p>
          <div class="empty-state-actions">
            <button type="button" class="act neutral" data-inc-open-rules="">📘 Conhecer as 7 Regras (R1–R7)</button>
          </div>
        </div>`;
      return;
    }

    const res = lastReport.resumo || {};
    const flt = lastReport.filtros || {};
    const evAll = lastReport.evidencias || [];
    const placar = renderPlacarHtml(res, flt);

    if (subTab === "evidencias") {
      // Contadores reais para tornar cada chip informativo antes mesmo do clique
      const countByRule = {};
      const countBySev = { ALTA: 0, MEDIA: 0, BAIXA: 0 };
      const countByOp = {};
      evAll.forEach((e) => {
        countByRule[e.regra] = (countByRule[e.regra] || 0) + 1;
        if (e.severidade) countBySev[e.severidade] = (countBySev[e.severidade] || 0) + 1;
        if (e.operador) countByOp[e.operador] = (countByOp[e.operador] || 0) + 1;
      });

      const opsOrdenados = Object.entries(countByOp).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
      const filtered = filtrarEvidenciasLista(evAll);

      const ruleChipsHtml = [
        `<button type="button" class="inc-rule-chip ${filtroRegra === "" ? "active" : ""}" data-inc-rule-chip="">Todas <span class="inc-chip-cnt">${evAll.length}</span></button>`,
        ...REGRAS_CATALOGO.map((r) => {
          const cnt = countByRule[r.cod] || 0;
          const isAct = filtroRegra === r.cod || (filtroRegra === "R1_R2" && (r.cod === "R1" || r.cod === "R2"));
          return `<button type="button" class="inc-rule-chip ${isAct ? "active" : ""} ${cnt === 0 ? "is-zero" : ""}" data-inc-rule-chip="${r.cod}" title="${esc(r.titulo)}">
            <b>${r.cod}</b> <span>${esc(r.curto)}</span> <span class="inc-chip-cnt">${cnt}</span>
          </button>`;
        }),
      ].join("");

      const sevChipsHtml = [
        { val: "", lbl: "Todas", cnt: evAll.length, cls: "" },
        { val: "ALTA", lbl: "🔴 Alta", cnt: countBySev.ALTA || 0, cls: "sev-alta" },
        { val: "MEDIA", lbl: "🟡 Média", cnt: countBySev.MEDIA || 0, cls: "sev-media" },
        { val: "BAIXA", lbl: "🔵 Baixa", cnt: countBySev.BAIXA || 0, cls: "sev-baixa" },
      ].map((s) => `
        <button type="button" class="inc-sev-chip ${s.cls} ${filtroSev === s.val ? "active" : ""}" data-inc-sev-chip="${s.val}">
          ${s.lbl} <span class="inc-chip-cnt">${s.cnt}</span>
        </button>`).join("");

      wrap.innerHTML = `
        ${placar}
        <div class="card inc-ev-filter-panel">
          <div class="inc-ev-row-rules">
            <span class="inc-filter-lbl">REGRA:</span>
            <div class="inc-rule-chips-wrap">${ruleChipsHtml}</div>
          </div>

          <div class="inc-ev-row-secondary">
            <div class="inc-sev-group">
              <span class="inc-filter-lbl">SEVERIDADE:</span>
              <div class="inc-sev-chips-wrap">${sevChipsHtml}</div>
            </div>

            <div class="inc-op-search-group">
              <label class="inc-op-select-wrap ${filtroOperador ? "is-active" : ""}">
                <span class="inc-op-ico">👤</span>
                <select id="inc-f-op" class="inc-op-select" aria-label="Filtrar por operador">
                  <option value="">Todos os operadores (${opsOrdenados.length})</option>
                  ${opsOrdenados.map(([op, c]) => `<option value="${esc(op)}" ${filtroOperador === op ? "selected" : ""}>${esc(op)} (${c})</option>`).join("")}
                </select>
              </label>

              <div class="inc-search-wrap ${filtroBusca ? "is-active" : ""}">
                <input type="search" id="inc-f-busca" class="filter-search inc-ev-search" value="${esc(filtroBusca)}" placeholder="🔍 Buscar #ID, cliente, operador, assunto ou texto…">
              </div>
            </div>
          </div>

          <div id="inc-ev-status-zone">
            ${renderActiveFilterStatusHtml(filtered.length, evAll.length)}
          </div>
        </div>
        <div id="inc-ev-results-zone">
          ${renderEvidenciasTable(filtered)}
        </div>`;

      $("#inc-f-op")?.addEventListener("change", (e) => {
        filtroOperador = e.target.value;
        renderBody();
      });
      $("#inc-f-busca")?.addEventListener("input", (e) => {
        filtroBusca = e.target.value || "";
        e.target.closest(".inc-search-wrap")?.classList.toggle("is-active", Boolean(filtroBusca.trim()));
        updateEvidenciasResultsOnly();
      });
      return;
    }

    if (subTab === "resumo") {
      const pareto = lastReport.pareto_regras || [];
      const maxQ = Math.max(1, ...pareto.map((p) => Number(p.quantidade || 0)));
      const paretoRows = pareto.map((p) => `
        <tr>
          <td><button type="button" class="inc-badge-btn" data-inc-rule-chip="${esc(p.codigo)}" title="Filtrar ${esc(p.codigo)} nas evidências">${regraBadge(p.codigo)}</button></td>
          <td><b>${esc(p.nome)}</b><br><small class="lbl">${esc(p.descricao)}</small></td>
          <td>${sevBadge(p.severidade)}</td>
          <td class="val"><b>${p.quantidade}</b> <span class="meta">(${p.percentual}%)</span>
            <div class="kpi-pareto-bar" style="margin-top:4px;max-width:160px"><span class="fam-infra" style="width:${((p.quantidade / maxQ) * 100).toFixed(1)}%"></span></div>
          </td>
        </tr>`).join("");

      const opRows = (lastReport.por_operador || []).map((o) => `
        <tr>
          <td><b>${esc(o.operador)}</b></td>
          <td class="val"><b>${o.total}</b></td>
          <td class="val">${o.alta}</td>
          <td class="val">${o.r2_raso}</td>
          <td class="val">${o.r1_sla}</td>
          <td class="val">${o.r3_dup_os}</td>
          <td class="val">${o.r5_172_173}</td>
        </tr>`).join("") || `<tr><td colspan="7" class="empty">Sem dados.</td></tr>`;

      const setRows = (lastReport.por_setor || []).map((s) => `
        <tr>
          <td><b>${esc(s.setor)}</b></td>
          <td class="val"><b>${s.total}</b></td>
          <td class="val">${s.alta}</td>
          <td>${esc(s.principal_regra)}</td>
        </tr>`).join("") || `<tr><td colspan="4" class="empty">Sem dados.</td></tr>`;

      wrap.innerHTML = `
        ${placar}
        <div class="card" style="margin-bottom:14px">
          <h3 style="margin:0 0 10px">📊 Pareto de Inconformidades por Regra</h3>
          <div class="table-wrap"><table><thead><tr><th>Cód.</th><th>Regra</th><th>Sev.</th><th>Ocorrências</th></tr></thead><tbody>${paretoRows}</tbody></table></div>
        </div>
        <div class="kpi-two-col">
          <div class="card">
            <h3 style="margin:0 0 10px">👤 Ranking por Operador (via Aba Mensagens)</h3>
            <div class="table-wrap"><table><thead><tr><th>Operador</th><th>Total</th><th>Alta</th><th>R2 Raso</th><th>R1 SLA</th><th>R3 O.S.</th><th>R5 Inconf.</th></tr></thead><tbody>${opRows}</tbody></table></div>
          </div>
          <div class="card">
            <h3 style="margin:0 0 10px">🏢 Ranking por Setor</h3>
            <div class="table-wrap"><table><thead><tr><th>Setor</th><th>Total</th><th>Alta</th><th>Principal Regra</th></tr></thead><tbody>${setRows}</tbody></table></div>
          </div>
        </div>`;
      return;
    }

    if (subTab === "foco") {
      const ev172 = evAll.filter((e) => e.regra === "R5");
      const evDupOs = evAll.filter((e) => e.regra === "R3");
      wrap.innerHTML = `
        ${placar}
        <div class="card" style="margin-bottom:14px">
          <h3 style="margin:0 0 8px">📋 Duplicidades — SOMENTE Ordens de Serviço (${evDupOs.length})</h3>
          <p class="module-head-sub" style="margin-bottom:10px">O.S. abertas em duplicidade para o mesmo cliente/assunto ou no mesmo ticket (excluindo <code>id_cliente = 0</code>).</p>
          ${renderEvidenciasTable(evDupOs)}
        </div>
        <div class="card">
          <h3 style="margin:0 0 8px">🚩 Assuntos de INCONFORMIDADES e OCORRÊNCIAS sem resolução (${ev172.length})</h3>
          <p class="module-head-sub" style="margin-bottom:10px">Finalizados com 0 mensagens, promessa vaga ou texto copiado em lote.</p>
          ${renderEvidenciasTable(ev172)}
        </div>`;
      return;
    }

    // Parâmetros das Regras
    const pp = metaCache?.params_padrao || {};
    wrap.innerHTML = `
      <div class="card">
        <h3 style="margin:0 0 6px">⚙️ Parâmetros das Regras de Auditoria</h3>
        <p class="module-head-sub" style="margin-bottom:14px">Ajuste os limiares e clique novamente em <b>🔍 Analisar Período no IXC</b> para recalcular.</p>
        <div class="pol-form-grid">
          <label class="pol-field"><span class="lbl">Mínimo de caracteres (Fechamento Raso R2)</span><input type="number" id="inc-p-min-chars" value="${pp.min_chars_fechamento || 25}" min="5" max="200"></label>
          <label class="pol-field"><span class="lbl">Janela de Duplicidade de O.S. (horas — R3)</span><input type="number" id="inc-p-dup-os" value="${pp.janela_dup_os_horas || 72}" min="1" max="720"></label>
          <label class="pol-field"><span class="lbl">Janela de Reabertura Rápida (horas — R7)</span><input type="number" id="inc-p-reab" value="${pp.janela_reabertura_horas || 48}" min="1" max="720"></label>
          <label class="pol-field"><span class="lbl">Limite de Fila Parada (horas — R6)</span><input type="number" id="inc-p-fila" value="${pp.limite_fila_parada_horas || 48}" min="4" max="720"></label>
        </div>
        <label class="pol-field" style="display:flex;flex-direction:column;gap:5px;margin-top:12px">
          <span class="lbl">Frases genéricas de Fechamento Raso (1 por linha)</span>
          <textarea id="inc-p-frases" rows="6">${esc((pp.frases_fechamento_raso || []).join("\n"))}</textarea>
        </label>
      </div>`;
  }

  function abrirModalAjudaInconformidades(focoRegra = "") {
    const container = $("#modal-container");
    if (!container) return;

    let abaModal = focoRegra ? "regras" : "fluxo";

    const renderConteudoModal = () => {
      const hasData = Boolean(lastReport && Array.isArray(lastReport.evidencias));

      const tabFluxoHtml = `
        <div class="inc-guide-steps">
          <div class="inc-guide-step">
            <span class="inc-guide-num">1</span>
            <div>
              <strong>Selecione o escopo visual no topo</strong>
              <p>Escolha o departamento pelos botões rápidos (ex.: <b>Manutenções #8</b> ou <b>Call Center #7</b>), a janela (7, 15, 30 dias ou datas fixas) e mantenha <b>Inconformidades &amp; Ocorrências</b> ativo para auditar desvios de qualidade.</p>
            </div>
          </div>
          <div class="inc-guide-step">
            <span class="inc-guide-num">2</span>
            <div>
              <strong>Execute sob demanda (100% Somente Leitura)</strong>
              <p>Ao clicar em <b>🔍 Analisar Período no IXC</b>, o sistema lê <code>su_ticket</code>, <code>su_mensagens</code> e <code>su_oss_chamado</code> em segundo plano. Você pode navegar por outras telas acompanhando pelo indicador no canto inferior direito.</p>
            </div>
          </div>
          <div class="inc-guide-step">
            <span class="inc-guide-num">3</span>
            <div>
              <strong>Filtre em 1 clique e abra a Prova Documental</strong>
              <p>Clique nos <b>4 cartões de placar</b> ou nos <b>chips R1–R7</b> para isolar desvios por regra, severidade ou operador. Em cada linha, clique em <b>💬 Mensagens</b> para inspecionar o texto literal deixado no IXC.</p>
            </div>
          </div>
        </div>

        <div class="inc-guide-sources">
          <div class="inc-source-box">
            <strong>🔒 Garantia Read-Only</strong>
            <span>Nenhuma requisição POST de alteração, edição ou encerramento é enviada ao IXC.</span>
          </div>
          <div class="inc-source-box">
            <strong>👤 Identificação Real do Operador</strong>
            <span>Como <code>su_ticket.id_usuarios</code> costuma ficar vazio no IXC, o autor é extraído diretamente de <code>su_mensagens.operador</code>.</span>
          </div>
          <div class="inc-source-box">
            <strong>📋 O.S. Duplicadas sem Ruído</strong>
            <span>A regra <b>R3</b> audita exclusivamente Ordens de Serviço de clientes reais (<code>id_cliente ≠ 0</code>), ignorando O.S. internas de rede.</span>
          </div>
        </div>`;

      const tabRegrasHtml = `
        <div class="inc-rules-catalog">
          ${REGRAS_CATALOGO.map((r) => `
            <div class="inc-rule-card ${focoRegra === r.cod ? "is-highlighted" : ""}" data-rule-card="${r.cod}">
              <div class="inc-rule-card-head">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                  ${regraBadge(r.cod)}
                  <strong>${esc(r.titulo)}</strong>
                </div>
                <div style="display:flex;align-items:center;gap:6px">
                  <span class="inc-rule-scope-tag">${esc(r.alvo)}</span>
                  ${sevBadge(r.sev)}
                </div>
              </div>
              <p class="inc-rule-desc"><b>O que detecta:</b> ${esc(r.criterio)}</p>
              <div class="inc-rule-foot">
                <span class="inc-rule-exc">🛡️ <b>Calibração antifalso-positivo:</b> ${esc(r.excecao)}</span>
                ${hasData ? `<button type="button" class="btn-mini pri btn-nowrap" data-guide-apply-rule="${r.cod}">Filtrar ${r.cod} →</button>` : ""}
              </div>
            </div>`).join("")}
        </div>`;

      container.innerHTML = `
        <div class="modal-backdrop" id="modal-inc-help-bg">
          <div class="modal-dialog inc-guide-dialog" role="dialog" aria-modal="true" aria-label="Guia da Auditoria de Inconformidades">
            <div class="modal-header">
              <div>
                <h2 style="margin:0">📘 Guia da Auditoria &amp; Catálogo de Regras (R1–R7)</h2>
                <div class="card-subline" style="margin-top:3px">Entenda como os dados são lidos no IXC e os critérios exatos de cada inconformidade.</div>
              </div>
              <button type="button" class="modal-close" id="btn-ih-close" title="Fechar">&times;</button>
            </div>

            <div class="inc-guide-tabs">
              <button type="button" class="subtab-btn ${abaModal === "fluxo" ? "active" : ""}" data-ih-tab="fluxo">🧭 Como Funciona &amp; Fontes IXC</button>
              <button type="button" class="subtab-btn ${abaModal === "regras" ? "active" : ""}" data-ih-tab="regras">⚖️ As 7 Regras de Auditoria (R1–R7)</button>
            </div>

            <div class="modal-body inc-guide-body">
              ${abaModal === "fluxo" ? tabFluxoHtml : tabRegrasHtml}
            </div>

            <div class="modal-footer" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
              <span class="lbl">Atalho rápido: pressione <code>F1</code> nesta tela sempre que quiser consultar as regras.</span>
              <div style="display:flex;gap:8px">
                ${abaModal === "fluxo"
                  ? `<button type="button" class="act pri" id="btn-ih-goto-rules">Ver Regras R1–R7 →</button>`
                  : `<button type="button" class="act neutral" id="btn-ih-goto-fluxo">← Como Funciona</button>`}
                <button type="button" class="act ok" id="btn-ih-ok">Entendi</button>
              </div>
            </div>
          </div>
        </div>`;

      const fechar = () => (window.COP_FECHAR_MODAL_SUAVE ? window.COP_FECHAR_MODAL_SUAVE(container) : (container.innerHTML = ""));
      $("#btn-ih-close")?.addEventListener("click", fechar);
      $("#btn-ih-ok")?.addEventListener("click", fechar);
      $("#modal-inc-help-bg")?.addEventListener("click", (ev) => {
        if (ev.target.id === "modal-inc-help-bg") fechar();
      });
      $("#btn-ih-goto-rules")?.addEventListener("click", () => {
        abaModal = "regras";
        renderConteudoModal();
      });
      $("#btn-ih-goto-fluxo")?.addEventListener("click", () => {
        abaModal = "fluxo";
        renderConteudoModal();
      });
      container.querySelectorAll("button[data-ih-tab]").forEach((b) => {
        b.addEventListener("click", () => {
          abaModal = b.dataset.ihTab || "fluxo";
          renderConteudoModal();
        });
      });
      container.querySelectorAll("button[data-guide-apply-rule]").forEach((b) => {
        b.addEventListener("click", () => {
          const cod = b.dataset.guideApplyRule || "";
          fechar();
          subTab = "evidencias";
          const sec = $("#module-inconformidades");
          sec?.querySelectorAll("button[data-inc-sub]").forEach((x) =>
            x.classList.toggle("active", x.dataset.incSub === "evidencias"));
          filtroRegra = cod;
          renderBody();
        });
      });

      if (abaModal === "regras" && focoRegra) {
        const cardEl = container.querySelector(`[data-rule-card="${focoRegra}"]`);
        if (cardEl && typeof cardEl.scrollIntoView === "function") {
          requestAnimationFrame(() => cardEl.scrollIntoView({ behavior: "smooth", block: "nearest" }));
        }
      }
    };

    renderConteudoModal();
  }

  async function abrirModalMensagens(ticketId, regraCod = "") {
    const container = $("#modal-container");
    const { api } = bridge();
    if (!container || !api) return;
    const regraInfo = REGRAS_MAP[regraCod] || null;

    container.innerHTML = `
      <div class="modal-backdrop" id="modal-inc-msg-bg">
        <div class="modal-dialog inc-proof-dialog">
          <div class="modal-header">
            <h2>💬 Prova Documental · Atendimento #${esc(ticketId)}</h2>
            <div style="display:flex;align-items:center;gap:8px">
              <button type="button" class="btn-mini inc-help-btn btn-nowrap" id="btn-im-help" title="Entender o critério técnico desta regra">
                📘 ${regraInfo ? `Critério ${esc(regraInfo.cod)}` : "Regras R1–R7"}
              </button>
              <button type="button" class="modal-close" id="btn-im-close">&times;</button>
            </div>
          </div>
          <div class="modal-body"><div class="empty">⏳ Buscando aba Mensagens no IXC…</div></div>
          <div class="modal-footer">
            <button type="button" class="act neutral" id="btn-im-fechar">Fechar</button>
          </div>
        </div>
      </div>`;
    const fechar = () => (window.COP_FECHAR_MODAL_SUAVE ? window.COP_FECHAR_MODAL_SUAVE(container) : (container.innerHTML = ""));
    $("#btn-im-close")?.addEventListener("click", fechar);
    $("#btn-im-fechar")?.addEventListener("click", fechar);
    $("#btn-im-help")?.addEventListener("click", () => abrirModalAjudaInconformidades(regraCod || ""));
    $("#modal-inc-msg-bg")?.addEventListener("click", (ev) => { if (ev.target.id === "modal-inc-msg-bg") fechar(); });

    const res = await api(`/api/inconformidades/ticket/${encodeURIComponent(ticketId)}/mensagens`);
    const body = container.querySelector(".modal-body");
    if (!body) return;
    if (!res || !res.ok) {
      body.innerHTML = `<div class="alert bad-alert">✖ ${esc((res && res.erro) || "Falha ao carregar mensagens.")}</div>`;
      return;
    }
    const tk = res.ticket || {};
    const msgs = res.mensagens || [];
    const msgsHtml = msgs.length
      ? msgs.map((m) => `
          <div class="inc-msg-item">
            <div class="inc-msg-meta">
              <span><b>ID ${esc(m.id)}</b> · ${esc(m.data)} · Visibilidade: ${esc(m.visibilidade || "—")}</span>
              <span class="inc-msg-op">👤 ${esc(m.operador)} ${m.operador_id ? `(#${esc(m.operador_id)})` : ""}</span>
            </div>
            <div class="inc-msg-text">${esc(m.mensagem || "(vazia)")}</div>
            <div class="inc-msg-foot">Observação: ${esc(m.observacao || "(vazio)")} · Diagnóstico IXC: <code>${esc(m.id_su_diagnostico || "0")}</code></div>
          </div>`).join("")
      : `<div class="alert warn">⚠️ Este atendimento foi finalizado com <b>0 interações</b> na aba Mensagens.</div>`;

    const regraExplainHtml = regraInfo
      ? `<div class="inc-rule-why-box">
           <div class="inc-rule-why-head">
             ${regraBadge(regraInfo.cod)}
             <strong>Por que foi sinalizado (${esc(regraInfo.titulo)}):</strong>
           </div>
           <div class="inc-rule-why-txt">${esc(regraInfo.criterio)}</div>
         </div>`
      : "";

    body.innerHTML = `
      <div class="inc-proof-meta">
        <span><b>Setor:</b> ${esc(tk.setor)}</span>
        <span><b>Assunto:</b> ${esc(tk.assunto)}</span>
        <span><b>Status:</b> ${esc(tk.su_status || "—")}</span>
        <span><b>Interações:</b> ${msgs.length}</span>
        ${regraCod ? regraBadge(regraCod) : ""}
      </div>
      ${regraExplainHtml}
      ${tk.mensagem_abertura ? `<div class="inc-open-msg"><span class="lbl">Mensagem de abertura:</span><div>${esc(tk.mensagem_abertura)}</div></div>` : ""}
      <h3 style="margin:12px 0 8px;font-size:14px">💬 Aba Mensagens (IXC)</h3>
      <div class="inc-msg-list">${msgsHtml}</div>`;
  }

  function getLastSummary() {
    if (lastReport && lastReport.resumo) {
      return {
        total: Number(lastReport.resumo.total_inconformidades || 0),
        dup_os: Number(lastReport.resumo.duplicidades_os || 0),
        raso_sla: Number(lastReport.resumo.fechamento_raso_e_sla || 0),
        sem_res_172: Number(lastReport.resumo.inconf_172_173_sem_resolucao || 0),
        tickets: Number(lastReport.resumo.tickets_analisados || 0),
        os: Number(lastReport.resumo.os_analisadas || 0),
        setor: lastReport.filtros?.setor_nome || "Manutenções",
        dias: escopoDias === "custom" ? `${escopoDataIni}..${escopoDataFim}` : `${escopoDias}d`,
        hora: "sessão atual",
      };
    }
    try {
      const raw = sessionStorage.getItem("onupilot_inc_last_summary");
      return raw ? JSON.parse(raw) : null;
    } catch (_) {
      return null;
    }
  }

  async function quickAnalyze(dias = "7", setor = "8") {
    await refreshMeta();
    escopoDias = String(dias || "7");
    escopoSetor = String(setor || "8");
    escopoIncluir172 = true;
    syncScopeControlsUi();
    await executarAnalise();
  }

  window.COP_INCONFORMIDADES = {
    init: refreshMeta,
    abrirModalMensagens,
    abrirModalAjuda: abrirModalAjudaInconformidades,
    getLastSummary,
    quickAnalyze,
  };
})();

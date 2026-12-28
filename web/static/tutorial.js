/* ==========================================================
   ONU Pilot IXC · Sistema de Apresentação, Tour Interativo e Ajuda Contextual
   100% offline e compatível com CSP estrita (script-src 'self')
   ========================================================== */
(() => {
  const escHtml = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const MODULE_HELP = {
    inicio: {
      icon: "🏠",
      title: "Visão Geral",
      subtitle: "Cockpit unificado de boas-vindas, módulos ao vivo, resumo de 7 dias e hotspots.",
      steps: [
        ["Apresentação & Vídeo do Perfil", "No primeiro acesso (ou clicando em 'Vídeo & Guia'), assista à demonstração resumida e confira os recursos liberados para seu perfil."],
        ["Acompanhe os módulos em tempo real", "Veja os contadores vivos da Fila, Radar OLT, Agenda do dia e a última Auditoria de Inconformidades."],
        ["Monitore 7 dias e Hotspots (Admin)", "Inspecione aprovação, Zero-Touch, SLA, CTOs com alerta de sinal e caixas ≥ 80% ocupadas."],
      ],
      legend: [
        ["🧪 Modo Simulação", "Nenhuma gravação vai ao IXC — seguro para testar."],
        ["🔴 Modo Real", "Aprovações gravam no IXC e autorizam ONUs na OLT."],
        ["🟢 Online", "Conexão ativa com IXC e Bot API do Telegram."],
      ],
      shortcut: "Alt+0",
    },
    pendentes: {
      icon: "⚡",
      title: "Fila de Atendimento",
      subtitle: "Conferência, ajuste e autorização em 1 clique das solicitações do Telegram.",
      steps: [
        ["Filtre por prioridade", "Use os chips no topo (Prontas, Revisão Assistida, Manual PPPoE ou Falha) ou busque por nome, técnico ou GPON."],
        ["Confira a coluna esquerda", "Verifique CTO/Porta, GPON, contrato e alertas. Em PPPoE, use a Cola Rápida; em Revisão Assistida, complete os campos e reprocessse."],
        ["Valide o plano e aprove", "Na coluna direita, veja os passos que serão executados, confira o botão 'Ver Mapa CTOs' (quando houver GPS) e clique em '✔ Aprovar e Executar'."],
      ],
      legend: [
        ["🟢 Confiável", "Dados completos e sem ambiguidades — pronto para subir."],
        ["🟡 Revisão", "Possui observação, troca composta ou dado para conferir."],
        ["🔴 Incompleto", "Falta campo obrigatório ou há conflito — corrigir antes."],
        ["✋ Manual (PPPoE)", "Regra de segurança: PPPoE sempre é concluído manualmente."],
      ],
      shortcut: "Alt+2",
    },
    visao_adm: {
      icon: "📡",
      title: "Visão ADM (OLT & Agenda)",
      subtitle: "Cruzamento em tempo real entre ONUs descobertas na OLT e a agenda do dia.",
      steps: [
        ["Escolha a visão nas sub-abas", "Alterne entre 'Equipamentos na OLT', 'Agenda do Dia' ou 'Visão Unificada' para evitar rolagem excessiva."],
        ["Atualize a OLT quando precisar", "Se o técnico acabou de ligar a ONU, clique em '↻ Atualizar OLT' para varrer imediatamente."],
        ["Filtre a agenda por potência", "Localize ativações com sinal em Alerta (-23 a -27 dBm) ou Crítico (< -27 dBm) rapidamente."],
      ],
      legend: [
        ["● Normal", "Sinal óptico entre -15 e -23 dBm."],
        ["▲ Alerta", "Sinal entre -23 e -27 dBm — acompanhar."],
        ["✖ Crítico", "Sinal abaixo de -27 dBm — verificar fibra/conector."],
      ],
      shortcut: "Alt+1",
    },
    grupo: {
      icon: "💬",
      title: "Mensagens do Grupo",
      subtitle: "Acompanhamento em tempo real do grupo do Telegram e saúde das conexões.",
      steps: [
        ["Monitore IXC e Telegram", "As pílulas no topo mostram latência em ms e avisam imediatamente se algum serviço ficar offline."],
        ["Filtre só pedidos de ONU", "Ative o filtro '📡 Solicitações ONU' para esconder conversas paralelas e focar nos atendimentos."],
        ["Busque por técnico ou termo", "Digite o nome do técnico, CTO ou cliente na busca rápida para localizar mensagens recentes."],
      ],
      legend: [
        ["📡 Reconhecida", "Mensagem identificada como solicitação e enviada para a Fila."],
        ["🟢 Online", "Ping respondendo normalmente."],
        ["🔴 Offline", "Falha de conexão registrada automaticamente na auditoria."],
      ],
      shortcut: "Alt+3",
    },
    historico: {
      icon: "📋",
      title: "Histórico de Ativações",
      subtitle: "Consulta de solicitações concluídas, rejeitadas e diagnósticos ópticos.",
      steps: [
        ["Consulte o resultado final", "Cada linha mostra status, operador responsável, data/hora e resultado da operação."],
        ["Abra o diagnóstico óptico", "Clique em '🩺 Diagnóstico' para revisar sinal RX/TX, IP e veredito da ativação."],
        ["Retome falhas parciais", "Se algum passo falhou no meio, use '↻ Retomar execução' sem refazer o que já deu certo."],
      ],
      legend: [
        ["✅ OK", "ONU autorizada com sinal e status saudáveis."],
        ["⚠️ Atenção", "Concluído com aviso óptico ou alerta secundário."],
        ["❌ Verificar", "Sinal fora da faixa ou passo pendente de revisão."],
      ],
      shortcut: "Alt+4",
    },
    auditoria: {
      icon: "🔒",
      title: "Auditoria Imutável SHA-256",
      subtitle: "Registro criptográfico de todas as ações operacionais e administrativas.",
      steps: [
        ["Verifique a cadeia de hashes", "Clique em '🔒 Verificar Integridade' para confirmar que nenhum registro foi alterado."],
        ["Compare Antes → Depois", "Cada mudança relevante registra exatamente o valor anterior e o novo."],
        ["Exporte para CSV", "Baixe a trilha completa em CSV para prestação de contas ou auditoria externa."],
      ],
      legend: [
        ["REAL", "Evento executado em modo de gravação real no IXC."],
        ["SIMULACAO", "Evento executado em ambiente seguro de simulação."],
      ],
      shortcut: "Alt+5",
    },
    colaboradores: {
      icon: "👷",
      title: "Equipe de Campo",
      subtitle: "Sincronização com o IXC, vínculo com Telegram e controle de escopo/validade.",
      steps: [
        ["Sincronize com o IXC", "Clique em '↻ Sincronizar com IXC' para atualizar a lista de colaboradores ativos."],
        ["Vincule o Telegram do técnico", "Use o feed ao vivo do grupo ou busque pelo @username para confirmar foto e identidade."],
        ["Defina escopo e validade", "Clique em '🎯 Escopo' para limitar serviços, POPs ou data de expiração de um técnico."],
      ],
      legend: [
        ["✔ Liberado", "Técnico autorizado a enviar pedidos no grupo."],
        ["🕒 Aguardando", "Telegram vinculado, aguardando liberação de supervisor/admin."],
      ],
      shortcut: "Alt+6",
    },
    templates: {
      icon: "🧩",
      title: "Modelos & Aprendizado",
      subtitle: "Editor de templates de mensagem, teste ao vivo com semáforo e Base de Conhecimento.",
      steps: [
        ["Edite e copie o modelo", "Ajuste variáveis como {cto}, {porta} e {mac4} e copie o modelo pronto para o grupo."],
        ["Teste mensagens reais ao vivo", "Cole uma mensagem fora do padrão no testador e confira o semáforo 🟢/🟡/🔴."],
        ["Aprove novas regras com segurança", "Simule o impacto (Shadow Replay) antes de confirmar regras aprendidas; há rollback em 1 clique."],
      ],
      legend: [
        ["OBSERVADA", "Padrão novo detectado aguardando repetição."],
        ["PROPOSTA", "Pronta para revisão e aprovação humana."],
        ["CONFIRMADA", "Ativa no parser com telemetria de uso."],
      ],
      shortcut: "Alt+7",
    },
    acessos: {
      icon: "🔐",
      title: "Acessos do Painel",
      subtitle: "Gestão de usuários, perfis de permissão (RBAC) e sessões ativas.",
      steps: [
        ["Crie usuários com perfil mínimo", "Atribua Operador para rotina de Fila/Grupo, Supervisor para gestão de equipe e Admin só para configuração."],
        ["Redefina senhas com segurança", "Alterar senha ou desativar um usuário encerra imediatamente todas as sessões abertas."],
        ["Revise sessões ativas", "Use 'Encerrar sessões' se um computador ficar logado indevidamente."],
      ],
      legend: [
        ["Operador", "Acessa Início, Fila e Grupo."],
        ["Supervisor", "Soma Visão ADM, Histórico, Auditoria e Equipe."],
        ["Admin", "Acesso total incluindo Modelos, Acessos, KPIs e Config."],
      ],
      shortcut: "—",
    },
    kpis: {
      icon: "📊",
      title: "KPIs & Inteligência",
      subtitle: "Visão executiva de produtividade, erros mais frequentes e auditoria Geo-CTO.",
      steps: [
        ["Ajuste período e filtros", "Compare Hoje, 7, 30 ou 90 dias, ou filtre por tipo de serviço e técnico."],
        ["Identifique causas-raiz", "Clique nas famílias de erro para abrir diretamente os casos no Histórico."],
        ["Exporte o relatório", "Baixe o CSV executivo completo com todos os indicadores do período selecionado."],
      ],
      legend: [
        ["Permissões Ociosas", "Técnicos sem uso há 30+ dias ou com validade expirada."],
        ["Geo-CTO", "Auditorias de localização e divergências de caixa em campo."],
      ],
      shortcut: "Alt+9",
    },
    config: {
      icon: "⚙️",
      title: "Configurações do Sistema",
      subtitle: "Modo de operação, políticas sem código, mapa Geo-CTO, GitHub e controle do servidor.",
      steps: [
        ["Modo Real protegido", "Ativar Gravação Real exige motivo, senha do admin e permite reversão automática por tempo."],
        ["Políticas sem código", "Ajuste regras de Revisão Assistida, detecção de troca e trigger words do Mapa de CTOs (ex.: 'mapa das CTOs') em tempo real."],
        ["Manutenção segura", "Importe KML/KMZ cifrado, teste conectividade ou reinicie apenas o Worker sem fechar o Supervisor."],
      ],
      legend: [
        ["Air-Gap KB", "Base de conhecimento isolada, sem acesso ao IXC."],
        ["AES-256-GCM", "Malha Geo-CTO cifrada em trânsito e em repouso."],
      ],
      shortcut: "Alt+8",
    },
    inconformidades: {
      icon: "📑",
      title: "Auditoria de Inconformidades (IXC)",
      subtitle: "Módulo independente (somente Admin e 100% somente leitura) para provar desvios de SAC e Manutenções com evidências.",
      steps: [
        ["Escolha setor e período", "Comece em Manutenções (#8) com os assuntos #172 (INCONFORMIDADES) e #173 (OCORRÊNCIAS) marcados."],
        ["Audite sob demanda", "Clique em '🔍 Analisar Período no IXC' para ler atendimentos, aba Mensagens e O.S. sem alterar nada no IXC."],
        ["Abra a prova e exporte", "Clique em '💬 Mensagens' em qualquer linha para ver a prova literal do operador, ou exporte em CSV (Excel) e PDF."],
      ],
      legend: [
        ["R1 / R2", "SLA invertido e fechamento raso na aba Mensagens."],
        ["R3 (Só O.S.)", "Contador exclusivo de Ordens de Serviço abertas em duplicidade."],
        ["R5 (#172/#173)", "Inconformidades e Ocorrências encerradas sem resolução comprovada."],
      ],
      shortcut: "Sidebar",
    },
  };

  let tourState = null;

  function buildTourSteps(ctx) {
    const canTab = ctx.canTab || (() => true);
    const can = ctx.can || (() => false);
    const isMobile = typeof window !== "undefined" && window.innerWidth <= 860;

    if (isMobile) {
      return [
        {
          selector: "#btn-mobile-menu",
          icon: "☰",
          title: "Menu de Navegação por Domínio",
          body: "Toque neste ícone para abrir a gaveta lateral com Visão Geral, Central de ONU (Fila, ADM, Grupo e Histórico), Qualidade e Gestão.",
        },
        {
          selector: "#modo",
          icon: "🛡️",
          title: "Modo Simulação vs Gravação Real",
          body: "Confirme sempre no topo se o painel está em 🧪 Simulação (seguro para testes) ou 🔴 Modo Real (grava no IXC e OLT).",
        },
        {
          selector: "#btn-global-help",
          icon: "❓",
          title: "Ajuda Contextual & Boas-vindas",
          body: "Toque em '❓' em qualquer tela para ver o guia rápido ou reabrir o vídeo demonstrativo do seu perfil.",
        },
      ];
    }

    const steps = [
      {
        selector: '#admin-module-sidebar button[data-nav-view="inicio"]',
        icon: "🏠",
        title: "Visão Geral Unificada",
        body: "Seu ponto de partida: reúne a apresentação em vídeo do seu perfil, contadores vivos dos módulos e indicadores gerenciais.",
      },
      {
        selector: '#admin-module-sidebar button[data-nav-view="onu"]',
        icon: "⚡",
        title: "Central de Autorização de ONU",
        body: "Concentra exclusivamente a operação diária (Fila, Visão ADM/OLT, Grupo Telegram e Histórico), sem misturar telas administrativas.",
      },
    ];

    if (canTab("kpis")) {
      steps.push({
        selector: '#admin-module-sidebar button[data-nav-view="kpis"]',
        icon: "📊",
        title: "KPIs Executivos & Hotspots",
        body: "Acompanhe taxa de aprovação, automação Zero-Touch, SLA, causas-raiz (Pareto) e CTOs críticas.",
      });
    }
    if (can("qualidade.inconformidades")) {
      steps.push({
        selector: '#admin-module-sidebar button[data-nav-view="inconformidades"]',
        icon: "📑",
        title: "Auditoria de Inconformidades IXC",
        body: "Audite sob demanda as regras R1–R7 (SLA invertido, fechamentos rasos, #172/#173 e O.S. duplicadas) em modo 100% leitura.",
      });
    }
    if (canTab("colaboradores")) {
      steps.push({
        selector: '#admin-module-sidebar button[data-nav-view="colaboradores"]',
        icon: "👷",
        title: "Equipe de Campo & Escopo",
        body: "Sincronize técnicos do IXC, vincule contas do Telegram e defina escopo de serviços ou validade temporária.",
      });
    }
    if (canTab("config")) {
      steps.push({
        selector: '#admin-module-sidebar button[data-nav-view="config"]',
        icon: "⚙️",
        title: "Configurações, LAN & Servidor",
        body: "Ajuste políticas sem código, importe o mapa KML cifrado, libere acesso na rede local (LAN) e gerencie o servidor.",
      });
    }

    steps.push(
      {
        selector: "#modo",
        icon: "🛡️",
        title: "Modo Simulação vs Gravação Real",
        body: "Confirme sempre no topo se o painel está em 🧪 Simulação (seguro para testes) ou 🔴 Modo Real (grava no IXC e OLT).",
      },
      {
        selector: "#btn-global-help",
        icon: "❓",
        title: "Central de Ajuda & Atalhos (F1)",
        body: "Clique em '❓ Ajuda' ou pressione F1 em qualquer tela para consultar o guia contextual, todos os atalhos Alt+0..9 ou rever o vídeo de boas-vindas.",
      }
    );

    return steps;
  }

  function closeTour(markDone = false) {
    const root = document.getElementById("tour-root");
    if (root) root.innerHTML = "";
    if (markDone && tourState?.userKey) {
      try { localStorage.setItem(tourState.userKey, "1"); } catch (_) {}
    }
    window.removeEventListener("resize", onTourReposition);
    window.removeEventListener("scroll", onTourReposition, true);
    document.removeEventListener("keydown", onTourKeydown);
    tourState = null;
  }

  function positionTourStep() {
    if (!tourState) return;
    const step = tourState.steps[tourState.idx];
    const spot = document.getElementById("tour-spotlight");
    const pop = document.getElementById("tour-popover");
    if (!step || !spot || !pop) return;

    const target = document.querySelector(step.selector);
    const pad = 6;
    if (target && target.offsetParent !== null) {
      const r = target.getBoundingClientRect();
      spot.style.display = "block";
      spot.style.left = `${Math.max(4, r.left - pad)}px`;
      spot.style.top = `${Math.max(4, r.top - pad)}px`;
      spot.style.width = `${r.width + pad * 2}px`;
      spot.style.height = `${r.height + pad * 2}px`;

      const popRect = pop.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      let top = r.bottom + 14;
      if (top + popRect.height > vh - 16) {
        top = Math.max(14, r.top - popRect.height - 14);
      }
      let left = r.left + r.width / 2 - popRect.width / 2;
      left = Math.max(14, Math.min(vw - popRect.width - 14, left));
      pop.style.top = `${top}px`;
      pop.style.left = `${left}px`;
      pop.style.transform = "none";
    } else {
      spot.style.display = "none";
      pop.style.top = "50%";
      pop.style.left = "50%";
      pop.style.transform = "translate(-50%, -50%)";
    }
  }

  function onTourReposition() {
    if (tourState) positionTourStep();
  }

  function onTourKeydown(e) {
    if (!tourState) return;
    if (e.key === "Escape") { e.preventDefault(); closeTour(true); }
    else if (e.key === "ArrowRight" || e.key === "Enter") {
      e.preventDefault();
      if (tourState.idx + 1 < tourState.steps.length) {
        tourState.idx += 1;
        renderTourStep();
      } else {
        closeTour(true);
      }
    } else if (e.key === "ArrowLeft" && tourState.idx > 0) {
      e.preventDefault();
      tourState.idx -= 1;
      renderTourStep();
    }
  }

  function ensureTourDom() {
    const root = document.getElementById("tour-root");
    if (!root) return null;
    if (!root.querySelector("#tour-popover")) {
      root.innerHTML = `
        <div class="tour-backdrop" id="tour-bg"></div>
        <div class="tour-spotlight" id="tour-spotlight" aria-hidden="true"></div>
        <div class="tour-popover" id="tour-popover" role="dialog" aria-modal="true" aria-label="Tour guiado do painel"></div>`;
      document.getElementById("tour-bg")?.addEventListener("click", () => closeTour(true));
    }
    return root;
  }

  function renderTourStep() {
    const root = ensureTourDom();
    if (!root || !tourState) return;
    const pop = document.getElementById("tour-popover");
    if (!pop) return;
    const step = tourState.steps[tourState.idx];
    const total = tourState.steps.length;
    const isLast = tourState.idx === total - 1;
    const pct = Math.round(((tourState.idx + 1) / total) * 100);
    const numFmt = String(tourState.idx + 1).padStart(2, "0");
    const totFmt = String(total).padStart(2, "0");
    const dotsHtml = tourState.steps.map((stItem, i) =>
      `<button type="button" class="tour-dot ${i === tourState.idx ? "active" : (i < tourState.idx ? "done" : "")}" data-tour-goto="${i}" title="${escHtml(stItem.title)}" aria-label="Ir para passo ${i + 1}"></button>`
    ).join("");

    pop.classList.remove("is-entering");
    pop.innerHTML = `
      <div class="tour-progress-track"><div class="tour-progress-fill" style="width:${pct}%"></div></div>
      <div class="tour-popover-head">
        <span class="tour-step-tag">${step.icon || "🎯"} ${numFmt} / ${totFmt}</span>
        <button type="button" class="modal-close" id="tour-btn-close" title="Fechar tour">&times;</button>
      </div>
      <h3>${escHtml(step.title)}</h3>
      <p>${escHtml(step.body)}</p>
      <div class="tour-popover-foot">
        <div class="tour-dots">${dotsHtml}</div>
        <div class="tour-btn-row">
          ${tourState.idx > 0 ? `<button type="button" class="btn-mini neutral" id="tour-btn-prev">← Anterior</button>` : `<button type="button" class="btn-mini btn-ghost" id="tour-btn-skip">Pular</button>`}
          <button type="button" class="btn-mini ok" id="tour-btn-next">${isLast ? "✔ Concluir" : "Próximo →"}</button>
        </div>
      </div>`;
    void pop.offsetWidth;
    pop.classList.add("is-entering");

    const target = document.querySelector(step.selector);
    if (target && typeof target.scrollIntoView === "function") {
      try { target.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" }); } catch (_) {}
    }

    positionTourStep();
    requestAnimationFrame(positionTourStep);

    document.getElementById("tour-btn-close")?.addEventListener("click", () => closeTour(true));
    document.getElementById("tour-btn-skip")?.addEventListener("click", () => closeTour(true));
    pop.querySelectorAll("button[data-tour-goto]").forEach((dot) => {
      dot.addEventListener("click", () => {
        const nextIdx = Number(dot.dataset.tourGoto);
        if (tourState && !Number.isNaN(nextIdx) && nextIdx >= 0 && nextIdx < tourState.steps.length) {
          tourState.idx = nextIdx;
          renderTourStep();
        }
      });
    });
    document.getElementById("tour-btn-prev")?.addEventListener("click", () => {
      if (tourState && tourState.idx > 0) {
        tourState.idx -= 1;
        renderTourStep();
      }
    });
    document.getElementById("tour-btn-next")?.addEventListener("click", () => {
      if (!tourState) return;
      if (tourState.idx + 1 < tourState.steps.length) {
        tourState.idx += 1;
        renderTourStep();
      } else {
        closeTour(true);
      }
    });
  }

  function startTour(ctx = {}) {
    closeHelpDrawer();
    const modalCont = document.getElementById("modal-container");
    if (modalCont) modalCont.innerHTML = "";
    const steps = buildTourSteps(ctx);
    tourState = {
      steps,
      idx: 0,
      userKey: `onupilot_tour_done_${ctx.operadorNome || "user"}`,
    };
    window.addEventListener("resize", onTourReposition);
    window.addEventListener("scroll", onTourReposition, true);
    document.addEventListener("keydown", onTourKeydown);
    renderTourStep();
  }

  let helpEscHandler = null;

  function _helpReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function closeHelpDrawer(immediate = false) {
    if (helpEscHandler) {
      document.removeEventListener("keydown", helpEscHandler);
      helpEscHandler = null;
    }
    const root = document.getElementById("help-drawer-root");
    if (!root) return;
    const bg = document.getElementById("help-drawer-bg");
    if (immediate || !bg || _helpReducedMotion() || bg.classList.contains("is-closing")) {
      root.innerHTML = "";
      return;
    }
    let done = false;
    const limpar = () => {
      if (done) return;
      done = true;
      root.innerHTML = "";
    };
    bg.classList.add("is-closing");
    bg.addEventListener("animationend", (ev) => {
      if (ev.target === bg) limpar();
    }, { once: true });
    setTimeout(limpar, 330);
  }

  function openHelpDrawer(tabName, ctx = {}) {
    if (tabName === "inconformidades" && window.COP_INCONFORMIDADES?.abrirModalAjuda) {
      window.COP_INCONFORMIDADES.abrirModalAjuda();
      return;
    }
    const root = document.getElementById("help-drawer-root");
    if (!root) return;

    const canTab = ctx.canTab || (() => true);
    const papelNome = { admin: "Administrador", supervisor: "Supervisor", operador: "Operador" }[ctx.papelUsuario] || "Operador";
    let activeHelpTab = MODULE_HELP[tabName] ? tabName : "inicio";
    let searchTerm = "";

    const orderedModules = [
      ["inicio", "Início"],
      ["pendentes", "Fila"],
      ["visao_adm", "Visão ADM"],
      ["grupo", "Grupo"],
      ["historico", "Histórico"],
      ["auditoria", "Auditoria"],
      ["colaboradores", "Equipe"],
      ["templates", "Modelos"],
      ["acessos", "Acessos"],
      ["kpis", "KPIs"],
      ["config", "Config"],
    ].filter(([key]) => canTab(key) && MODULE_HELP[key]);

    const allShortcuts = [
      ["Alt+0", "Visão Geral", "inicio"],
      ["Alt+2", "Fila (ONU)", "pendentes"],
      ["Alt+1", "Visão ADM", "visao_adm"],
      ["Alt+3", "Grupo", "grupo"],
      ["Alt+4", "Histórico", "historico"],
      ["Alt+5", "Auditoria", "auditoria"],
      ["Alt+6", "Equipe", "colaboradores"],
      ["Alt+7", "Modelos & KB", "templates"],
      ["Alt+8", "Configurações", "config"],
      ["Alt+9", "KPIs", "kpis"],
    ].filter(([, , tKey]) => canTab(tKey));

    const matchSearch = (txt) => {
      if (!searchTerm) return true;
      return String(txt || "").toLowerCase().includes(searchTerm);
    };

    const renderBodyContent = () => {
      const info = MODULE_HELP[activeHelpTab] || MODULE_HELP.inicio;
      const headTitle = document.getElementById("help-drawer-title");
      const headSub = document.getElementById("help-drawer-sub");
      if (headTitle) headTitle.textContent = `${info.icon} ${info.title}`;
      if (headSub) headSub.textContent = info.subtitle;

      document.querySelectorAll("#help-mod-pills .help-mod-pill").forEach((pill) => {
        pill.classList.toggle("active", pill.dataset.helpMod === activeHelpTab);
      });

      const stepsFiltered = (info.steps || []).filter(([t, d]) => matchSearch(`${t} ${d}`));
      const legendFiltered = (info.legend || []).filter(([k, v]) => matchSearch(`${k} ${v}`));
      const shortcutsFiltered = allShortcuts.filter(([key, lbl]) => matchSearch(`${key} ${lbl}`));

      const stepsHtml = stepsFiltered.map(([t, d], i) => `
        <div class="help-step-item">
          <span class="help-step-num">${i + 1}</span>
          <div>
            <strong>${escHtml(t)}</strong>
            <p>${escHtml(d)}</p>
          </div>
        </div>`).join("");

      const legendHtml = legendFiltered.map(([k, v]) => `
        <div class="help-legend-item">
          <span class="help-legend-key">${escHtml(k)}</span>
          <span class="help-legend-val">${escHtml(v)}</span>
        </div>`).join("");

      const shortcutsHtml = shortcutsFiltered.map(([key, lbl, tKey]) => `
        <button type="button" class="help-sc-chip ${tKey === activeHelpTab ? "is-current" : ""}" data-help-goto-tab="${escHtml(tKey)}" title="Ir para ${escHtml(lbl)} (${escHtml(key)})">
          <kbd>${escHtml(key)}</kbd>
          <span>${escHtml(lbl)}</span>
        </button>`).join("") + (matchSearch("F1 Ajuda Regras") ? `
        <button type="button" class="help-sc-chip" data-help-action="tour" title="Iniciar tour guiado">
          <kbd>F1</kbd>
          <span>Ajuda / Tour</span>
        </button>` : "");

      const bodyEl = document.getElementById("help-drawer-body");
      if (!bodyEl) return;

      if (!stepsHtml && !legendHtml && !shortcutsHtml) {
        bodyEl.innerHTML = `<div class="help-empty-search">Nenhum tópico encontrado para "${escHtml(searchTerm)}". Tente outro termo ou troque de módulo acima.</div>`;
        return;
      }

      bodyEl.innerHTML = `
        ${stepsHtml ? `
        <div class="help-sec">
          <h3>🧭 O que fazer nesta tela</h3>
          <div class="help-step-list">${stepsHtml}</div>
        </div>` : ""}
        ${legendHtml ? `
        <div class="help-sec">
          <h3>🎨 Significado dos indicadores</h3>
          <div class="help-legend-grid">${legendHtml}</div>
        </div>` : ""}
        ${shortcutsHtml ? `
        <div class="help-sec">
          <h3>⌨️ Atalhos Rápidos (clique para ir)</h3>
          <div class="help-sc-grid">${shortcutsHtml}</div>
        </div>` : ""}`;

      bodyEl.querySelectorAll("button[data-help-goto-tab]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const targetTab = btn.dataset.helpGotoTab;
          closeHelpDrawer();
          if (targetTab && typeof ctx.selectTab === "function") {
            ctx.selectTab(targetTab);
          }
        });
      });
      bodyEl.querySelector("button[data-help-action='tour']")?.addEventListener("click", () => startTour(ctx));
    };

    const infoIni = MODULE_HELP[activeHelpTab] || MODULE_HELP.inicio;
    const modPillsHtml = orderedModules.map(([k, lbl]) => {
      const m = MODULE_HELP[k];
      return `<button type="button" class="help-mod-pill ${k === activeHelpTab ? "active" : ""}" data-help-mod="${escHtml(k)}">${m.icon} ${escHtml(lbl)}</button>`;
    }).join("");

    root.innerHTML = `
      <div class="help-drawer-bg" id="help-drawer-bg">
        <aside class="help-drawer" role="dialog" aria-modal="true" aria-label="Ajuda contextual e atalhos">
          <div class="help-drawer-head">
            <div>
              <span class="help-context-tag">Guia Contextual &amp; Atalhos · Perfil ${escHtml(papelNome)}</span>
              <h2 id="help-drawer-title">${infoIni.icon} ${escHtml(infoIni.title)}</h2>
              <p id="help-drawer-sub">${escHtml(infoIni.subtitle)}</p>
            </div>
            <button type="button" class="modal-close" id="btn-help-close" title="Fechar ajuda (Esc)">&times;</button>
          </div>
          <div class="help-drawer-tools">
            <input type="search" id="help-search-input" class="help-search-input" placeholder="🔍 Filtrar passos, indicadores ou atalhos…" autocomplete="off">
            <div class="help-mod-pills" id="help-mod-pills" role="tablist" aria-label="Módulos de ajuda">${modPillsHtml}</div>
          </div>
          <div class="help-drawer-body" id="help-drawer-body"></div>
          <div class="help-drawer-foot">
            <button type="button" class="act pri" id="btn-help-start-tour">🎯 Tour guiado (30s)</button>
            <button type="button" class="act neutral" id="btn-help-welcome">🎬 Vídeo &amp; Boas-vindas</button>
          </div>
        </aside>
      </div>`;

    renderBodyContent();

    document.getElementById("btn-help-close")?.addEventListener("click", () => closeHelpDrawer());
    document.getElementById("help-drawer-bg")?.addEventListener("click", (ev) => {
      if (ev.target.id === "help-drawer-bg") closeHelpDrawer();
    });
    document.getElementById("help-search-input")?.addEventListener("input", (ev) => {
      searchTerm = (ev.target.value || "").trim().toLowerCase();
      renderBodyContent();
    });
    document.querySelectorAll("#help-mod-pills .help-mod-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        activeHelpTab = pill.dataset.helpMod || "inicio";
        renderBodyContent();
      });
    });
    document.getElementById("btn-help-start-tour")?.addEventListener("click", () => {
      closeHelpDrawer(true);
      startTour(ctx);
    });
    document.getElementById("btn-help-welcome")?.addEventListener("click", () => {
      closeHelpDrawer();
      if (typeof ctx.openWelcome === "function") ctx.openWelcome(true);
    });

    if (helpEscHandler) document.removeEventListener("keydown", helpEscHandler);
    helpEscHandler = (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeHelpDrawer();
      }
    };
    document.addEventListener("keydown", helpEscHandler);
  }

  function renderModuleHead(opts) {
    const title = opts.title || "";
    const subtitle = opts.subtitle || "";
    const tabKey = opts.tab || "inicio";
    const rightHtml = opts.rightHtml || "";
    return `
      <div class="module-head">
        <div class="module-head-main">
          <h2>${title}</h2>
          ${subtitle ? `<p class="module-head-sub">${escHtml(subtitle)}</p>` : ""}
        </div>
        <div class="module-head-actions">
          ${rightHtml}
        </div>
      </div>`;
  }

  let kpiGuideShownSession = false;

  function openKpiQualityModal(ctx = {}, manual = false) {
    const key = `onupilot_kpi_guide_seen_${ctx.operadorNome || "admin"}`;
    const container = document.getElementById("modal-container");
    if (!container) return;
    if (!manual) {
      if (kpiGuideShownSession) return;
      if (container.children.length > 0) return;
      try {
        if (localStorage.getItem(key) === "1") return;
      } catch (_) {}
    }
    kpiGuideShownSession = true;

    const praticas = [
      [
        "📊",
        "Princípio de Pareto (80/20)",
        "Erros & Pareto",
        "80% do retrabalho costuma vir de apenas 20% das causas. Ataque sempre as 2 ou 3 primeiras linhas do ranking antes de gastar energia em exceções raras.",
      ],
      [
        "⚡",
        "First-Time Right (Zero-Touch)",
        "Visão Geral",
        "Conceito Lean: mede o % de ativações que chegam corretas de primeira e sobem em 1 clique. Quanto maior, menor o custo operacional por instalação.",
      ],
      [
        "🔄",
        "Ciclo PDCA & Deltas",
        "Visão Geral",
        "Planejar → Executar → Checar → Agir. Use os deltas (▲/▼) contra o período anterior para comprovar se um ajuste de modelo ou treinamento realmente funcionou.",
      ],
      [
        "🔥",
        "Manutenção Preventiva (Hotspots)",
        "Rede & IXC",
        "CTOs com vários sinais < -25 dBm ou ≥ 80% ocupadas sinalizam problema físico (splitter/fusão) ou necessidade de expansão antes de virar chamado em massa.",
      ],
      [
        "🔁",
        "Causa Raiz (RCA) & Reincidência",
        "Rede & IXC",
        "Cliente com 2+ ativações/trocas no mês é alerta de sintoma não resolvido (conector, lote de ONU ou processo). Investigue a causa raiz em vez de apenas reautorizar.",
      ],
      [
        "🛡️",
        "Qualidade de Software & PoLP",
        "Técnicos & Geo-CTO",
        "Telemetria do parser, auditoria Geo-CTO e revisão de permissões ociosas garantem que a automação evolua sem regressões e com menor privilégio.",
      ],
    ];

    container.innerHTML = `
      <div class="modal-backdrop" id="modal-kpi-guide-bg">
        <div class="modal-dialog kpi-guide-dialog">
          <div class="modal-header">
            <div>
              <h2 style="margin:0">🎓 Gestão da Qualidade — Como ler os KPIs</h2>
              <div class="card-subline" style="margin-top:3px">Práticas de qualidade operacional (FTTH) e de software aplicadas a este painel.</div>
            </div>
            <button type="button" class="modal-close" id="btn-kg-close">&times;</button>
          </div>
          <div class="modal-body">
            <div class="kpi-guide-grid">
              ${praticas.map(([ico, tit, onde, desc]) => `
                <div class="kpi-guide-card">
                  <div class="kpi-guide-card-top">
                    <span class="kpi-guide-ico">${ico}</span>
                    <span class="kpi-guide-where">${escHtml(onde)}</span>
                  </div>
                  <strong>${escHtml(tit)}</strong>
                  <p>${escHtml(desc)}</p>
                </div>`).join("")}
            </div>
          </div>
          <div class="modal-footer" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
            <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--mut);cursor:pointer">
              <input type="checkbox" id="kg-nao-mostrar" checked>
              <span>Não abrir automaticamente ao entrar em KPIs</span>
            </label>
            <button type="button" class="act ok" id="btn-kg-ok">Entendi, abrir KPIs →</button>
          </div>
        </div>
      </div>`;

    const fechar = () => {
      const chk = document.getElementById("kg-nao-mostrar");
      if (chk && chk.checked) {
        try { localStorage.setItem(key, "1"); } catch (_) {}
      }
      if (window.COP_FECHAR_MODAL_SUAVE) {
        window.COP_FECHAR_MODAL_SUAVE(container);
      } else {
        container.innerHTML = "";
      }
    };
    document.getElementById("btn-kg-close")?.addEventListener("click", fechar);
    document.getElementById("btn-kg-ok")?.addEventListener("click", fechar);
    document.getElementById("modal-kpi-guide-bg")?.addEventListener("click", (ev) => {
      if (ev.target.id === "modal-kpi-guide-bg") fechar();
    });
  }

  window.COP_TUTORIAL = {
    MODULE_HELP,
    startTour,
    closeTour,
    openHelpDrawer,
    closeHelpDrawer,
    renderModuleHead,
    openKpiQualityModal,
  };
})();

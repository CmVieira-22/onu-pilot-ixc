# Referência da API HTTP

O servidor web (`web/server.py`, `aiohttp`) expõe a SPA estática e uma API JSON sob `/api/*`.

## Modelo de autenticação e autorização

1. **Sessão por cookie (`onupilot_session`)**:
   - Emitida em `POST /api/auth/login` (com limite de 5 falhas a cada 5 minutos por IP -> `429 Too Many Requests`).
   - Cookie `HttpOnly`, `SameSite=Strict`, assinado com HMAC-SHA256 e registrado em memória no servidor (`_ACTIVE_SESSIONS`), permitindo revogação imediata no logout e expiração por inatividade (2 h).
   - Requisições mutáveis (`POST`, `PUT`, `DELETE`) autenticadas por cookie exigem o cabeçalho `X-CSRF-Token` emitido no login (`403 Forbidden` se ausente ou inválido).
2. **HTTP Basic Auth**: aceito como alternativa programática para automações locais.
3. **Perfis (RBAC)**:
   - **Operador (`DASHBOARD_OPERATORS`)**: opera fila, aprovações, correções, templates, base de conhecimento, Visão ADM e consulta de auditoria.
   - **Administrador (`DASHBOARD_USER` / `DASHBOARD_ADMIN_USERS`)**: acesso completo, incluindo KPIs gerenciais, auditoria de inconformidades, administração de usuários/destinos Telegram, Geo-CTO administrativo e controles de sistema (alternância `IXC_DRY_RUN`, reinício, LAN, upgrade e sincronização Git). Operadores comuns recebem `403 Forbidden` nessas rotas.

---

## Rotas públicas e autenticação

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/`, `/login` | Página de login (`home.html`) ou aplicação autenticada (`index.html`) |
| `GET` | `/api/health`, `/health` | Healthcheck leve usado pelo supervisor e pelo Docker |
| `POST` | `/api/auth/login` | Autentica usuário/senha, cria sessão e retorna `csrf_token` e `is_admin` |
| `POST` | `/api/auth/logout` | Revoga a sessão no servidor e limpa o cookie |
| `GET` | `/api/auth/me` | Retorna usuário autenticado, perfil (`is_admin`) e `csrf_token` |

## Fila e ciclo de vida das solicitações

| Método | Rota | Perfil | Descrição |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/state` | Operador | Estado consolidado da fila (`PENDENTE`, `PLANEJADA`, `FALHA_PARCIAL`), contadores, mensagens recentes e modo `IXC_DRY_RUN` |
| `GET` | `/api/solicitacoes` | Operador | Histórico paginado e filtrado de solicitações |
| `GET` | `/api/solicitacoes/{id}/mapa.png` | Operador | Mapa estático PNG das CTOs próximas ao GPS da solicitação |
| `POST` | `/api/solicitacoes/{id}/aprovar` | Operador | Executa o plano IPoE aprovado (valida confirmações de passos destrutivos) |
| `POST` | `/api/solicitacoes/{id}/retomar` | Operador | Retoma solicitação em `FALHA_PARCIAL` a partir do primeiro passo pendente |
| `POST` | `/api/solicitacoes/{id}/reconsultar` | Operador | Reexecuta resolução no IXC e planejamento em tempo real |
| `POST` | `/api/solicitacoes/{id}/corrigir` | Operador | Corrige campos do card, reprocessa no IXC e registra amostras anonimizadas para a base de conhecimento |
| `POST` | `/api/solicitacoes/{id}/manual` | Operador | Marca a solicitação como concluída manualmente (fluxo PPPoE / exceções) |
| `POST` | `/api/solicitacoes/{id}/rejeitar` | Operador | Rejeita com motivo e notifica o técnico no Telegram |
| `POST` | `/api/solicitacoes/{id}/autenticacao` | Operador | Alterna entre `IPoE` e `PPPoE` recalculando VLAN e plano |
| `POST` | `/api/solicitacoes/{id}/contrato` | Operador | Seleciona o contrato alvo quando o cliente possui múltiplos contratos |
| `POST` | `/api/solicitacoes/{id}/caixa-porta` | Operador | Define ou sobrescreve CTO e porta pelo painel com rechecagem de ocupação |
| `GET` | `/api/ixc/caixas-ftth?q=<termo>` | Operador | Pesquisa caixas FTTH (`rad_caixa_ftth`) no IXC |

## Visão ADM, colaboradores e auditoria

| Método | Rota | Perfil | Descrição |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/adm/equipamentos-a-subir` | Operador | Cruza ONUs não autorizadas na OLT com solicitações recebidas |
| `POST` | `/api/adm/autorizar` | Operador | Inicia autorização a partir da Visão ADM |
| `GET` | `/api/adm/agenda-do-dia` | Operador | Cruza O.S. agendadas no IXC com ativações concluídas |
| `GET` | `/api/adm/auditoria/recibo/{id}` | Operador | Recibo individual com hash SHA-256 da ativação |
| `GET` | `/api/auditoria` | Operador | Lista eventos da trilha de auditoria |
| `GET` | `/api/auditoria/integridade`, `/api/auditoria/verificar-integridade` | Operador | Recalcula e verifica toda a cadeia SHA-256 |
| `GET` | `/api/auditoria/csv` | Operador | Exporta eventos auditados em CSV |
| `GET` | `/api/colaboradores` | Operador | Lista colaboradores sincronizados do IXC e vínculos Telegram |
| `POST` | `/api/colaboradores/sync` | Operador | Dispara sincronização imediata de colaboradores no IXC |
| `POST` | `/api/colaboradores/{id}/permissao`, `/override-elegibilidade`, `/escopo`, `/vincular` | Operador | Gerencia permissão, elegibilidade, escopo e vínculo Telegram de um colaborador |

## Templates e base de conhecimento

| Método | Rota | Perfil | Descrição |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/templates` | Operador | Lista templates de serviços (`services_config.json`) |
| `POST` | `/api/templates/{tipo}` | Operador | Atualiza template e campos de um serviço |
| `POST` | `/api/templates/testar` | Operador | Simula o parser sobre uma mensagem de exemplo |
| `GET` | `/api/aprendizado` | Operador | Lista amostras anonimizadas, propostas e regras ativas |
| `POST` | `/api/aprendizado/simular`, `/simular-decisao` | Operador | Executa *shadow replay* (corpus fixo + últimas mensagens) antes de ativar regra |
| `POST` | `/api/aprendizado/aprender` | Operador | Aprova uma proposta e cria snapshot de versão |
| `POST` | `/api/aprendizado/amostras/{id}/ignorar` | Operador | Descarta amostra pendente |
| `POST` | `/api/aprendizado/regras/{id}/toggle`, `/remover` | Operador | Ativa/desativa ou remove regra aprendida |
| `GET` | `/api/aprendizado/exportar` / `POST` `/importar` | Operador | Exporta ou importa regras e políticas em JSON sem dados pessoais |
| `GET` | `/api/aprendizado/versoes` / `POST` `/rollback/{id}` | Operador | Lista snapshots e restaura versão anterior da base |
| `GET` | `/api/aprendizado/llm/status` / `POST` `/testar`, `/analisar/{id}` | Operador | Status, teste de conectividade e análise sob demanda pelo adaptador LLM opcional |

## Administração, KPIs, inconformidades, Geo-CTO e sistema

| Método | Rota | Perfil | Descrição |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/admin/kpis`, `/kpis/csv`, `/kpis/relatorio` | **Admin** | Métricas operacionais, taxonomia de erros, índice de adaptação e exportação |
| `GET` | `/api/admin/kpis/tecnico-dossie` / `POST` `/tecnico-feedback` | **Admin** | Histórico detalhado por técnico e envio de resumo orientativo |
| `GET`/`POST` | `/api/admin/usuarios`, `/usuarios/{usuario}/{acao}` | **Admin** | Gestão de operadores do painel |
| `GET`/`POST` | `/api/admin/telegram/destinos*` | **Admin** | Homologação, teste e revogação de grupos/canais de alertas |
| `GET`/`POST` | `/api/inconformidades/*` | **Admin** | Auditoria somente-leitura de tickets e O.S. no IXC (regras R1–R7, CSV e relatório HTML) |
| `GET`/`POST` | `/api/admin/geo/*`, `POST /api/v1/kml/sync` | **Admin** / API Key | Importação cifrada de KML/KMZ, vínculo com caixas IXC e auditoria geográfica em lote |
| `GET` | `/api/sistema/ping`, `/status-conexoes`, `/config`, `/politicas`, `/lan`, `/git-status`, `/upgrade-status` | Operador | Diagnóstico de conectividade e leitura de configurações |
| `POST` | `/api/sistema/politicas` | Operador | Atualiza políticas operacionais declarativas (`rules_config.json`) |
| `POST` | `/api/sistema/modo` | **Admin** | Alterna `IXC_DRY_RUN` (`Simulação` ↔ `Gravação Real`) |
| `POST` | `/api/sistema/reiniciar`, `/lan`, `/upgrade`, `/git-enviar`, `/git-receber` | **Admin** | Reinício supervisionado, exposição LAN, upgrade e sincronização Git |

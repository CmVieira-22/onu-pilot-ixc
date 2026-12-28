# ONU Pilot IXC

**Orquestração de provisionamento FTTH, fila operacional e auditoria para provedores que utilizam o IXC Provedor.**

[![CI](https://github.com/CmVieira-22/onu-pilot-ixc/actions/workflows/ci.yml/badge.svg)](https://github.com/CmVieira-22/onu-pilot-ixc/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Telegram Bot](https://img.shields.io/badge/Telegram-aiogram%203-26A5E4?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![Security Policy](https://img.shields.io/badge/OWASP%20Top%2010-RBAC%20%7C%20SHA--256%20%7C%20AES--256--GCM-10B981)](docs/seguranca.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

O **ONU Pilot IXC** integra solicitações enviadas por técnicos de campo no **Telegram** à **API REST do IXC Provedor (`webservice/v1`)** por meio de um **Painel Web** com controle de acesso por perfil (RBAC), pré-validação de regras de rede, localização geográfica de CTOs e trilha de auditoria encadeada em SHA-256.

<details>
<summary><strong>English Summary (for international reviewers)</strong></summary>

<br/>

**ONU Pilot IXC** is an open-source FTTH (Fiber-to-the-Home) provisioning orchestrator and NOC dashboard built for Internet Service Providers running **IXC Provedor** (a widely used Brazilian ISP ERP).

- **Problem solved:** Field technicians request ONT/ONU activations via Telegram chat groups. Manual handling in the NOC causes queue bottlenecks, wrong-customer activations (homonyms / missing work orders), VLAN or OLT profile mistakes, and poor auditability.
- **Architecture:** Single async Python service (`aiogram 3` + `aiohttp` + `aiosqlite`) structured around a 3-stage pipeline:
  1. `resolver.py` (read-only IXC pre-flight checks, work-order validation, port occupancy, homonym disambiguation);
  2. `planner.py` (pure deterministic function generating explicit execution steps from JSON network rules, with zero network I/O);
  3. `executor.py` (resumable transactional runner with `IXC_DRY_RUN=true` safe simulation by default, operator confirmation on destructive steps, post-activation optical RX/TX polling, and append-only SHA-256 hash-chained audit logs).
- **Highlights:** OWASP-aligned web & API hardening (`HttpOnly` + `SameSite=Strict` HMAC sessions, CSRF tokens, RBAC separating operators/supervisors/admins, `CSP script-src 'self'`, SSRF loopback guard on local LLM adapter, CSV formula-injection neutralization, TLS verification by default), encrypted KML/KMZ fiber splitter storage (`AES-256-GCM` + `HKDF-SHA256`), Telegram error mapping (`error_mapper.py`), and an isolated PII-sanitized parser knowledge base checked via shadow replay.
- **Quick local demo (no Telegram or IXC account required):** `python scripts/demo_panel.py` -> `http://127.0.0.1:8080` (`admin` / `demo1234`).

</details>

| Fila de Atendimento (`IXC_DRY_RUN=true`) | KPIs Executivos (Visão Admin) |
| :---: | :---: |
| ![Fila de Atendimento](docs/assets/painel-fila.png) | ![KPIs Executivos](docs/assets/painel-kpis.png) |

---

## Sobre o Projeto

O **ONU Pilot IXC** é uma plataforma open-source de referência para a comunidade de **Telecomunicações e Provedores de Internet (ISPs)** que operam redes **FTTH/GPON** integradas ao **IXC Provedor**. O sistema estrutura e automatiza o ciclo entre o técnico de campo no Telegram e a equipe de NOC/Ativação, combinando produtividade operacional com práticas **Security by Design baseadas no OWASP Top 10 / ASVS** (detalhadas em [`docs/seguranca.md`](docs/seguranca.md)).

Principais decisões de arquitetura (detalhadas em [`docs/adr/`](docs/adr/)):

- **Pipeline em 3 fases (`resolver` -> `planner` -> `executor`)**: separa leitura no ERP, geração pura do plano (testável sem mocks HTTP) e escrita retomável a partir de falhas parciais.
- **`IXC_DRY_RUN=true` por padrão**: nenhuma instalação recém-subida grava no ERP até que um administrador alterne explicitamente o modo.
- **PPPoE assistido sem escrita automática (`PPPOE-ASSISTIDO`)**: preserva CPEs com credenciais PPPoE legadas, entregando ao operador uma *Cola Rápida* com VLAN e perfil calculados.
- **Caminho crítico determinístico**: o parser funciona sem depender de APIs de IA; um adaptador HTTP para LLM local (`ollama` / `openai_compat`) existe apenas como apoio offline opcional, desligado por padrão e verificado por *shadow replay*.

---

## Demo Local em 1 Minuto (sem IXC ou Telegram)

Para explorar o painel, aprovar planos simulados, consultar os KPIs e testar o verificador SHA-256 sem precisar configurar um bot no Telegram nem ter acesso a um servidor IXC:

```bash
git clone https://github.com/CmVieira-22/onu-pilot-ixc.git
cd onu-pilot-ixc
python -m venv .venv
# Linux/macOS: source .venv/bin/activate | Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/demo_panel.py
```

Acesse **`http://127.0.0.1:8080`** com usuário **`admin`** e senha **`demo1234`**.

O script cria um banco isolado (`data/demo_database.db`) com clientes e técnicos fictícios cobrindo:
1. **Instalação IPoE** pronta para aprovação simulada na aba **Fila**;
2. **Troca de Equipamento** exigindo confirmação explícita de desautorização da ONU antiga;
3. **Mudança de Endereço PPPoE** demonstrando a *Cola Rápida* sem escrita automática (`PPPOE-ASSISTIDO`);
4. **Ativação concluída** com diagnóstico óptico (`-18.6 dBm`), métricas na aba **KPIs** e cadeia verificável na aba **Auditoria**.

---

## Arquitetura

```mermaid
flowchart TD
    TG["Técnico em Campo (Telegram)<br/>Grupo Operacional ou Privado de Validação"] --> H["handlers/onu_handler.py & geo_cto_handler.py"]
    H --> P["Parser Determinístico + Templates<br/>(services/templates.py + services/learning.py)"]
    P -->|Campos faltando| REV["Revisão Assistida na Fila"]
    P -->|Completa| RES["Fase 1: resolver.py (Somente Leitura)<br/>Trava de O.S. · Homônimos · Porta CTO"]
    REV --> RES
    RES --> IXC_R["IXC REST API (webservice/v1)"]
    RES --> PLAN["Fase 2: planner.py (Função Pura)<br/>Regras JSON · Checagens Finais"]
    PLAN --> WEB["Painel Web (aiohttp + Vanilla JS)<br/>RBAC · Fila · Visão ADM · KPIs · Inconformidades"]
    WEB -->|PPPoE (PPPOE-ASSISTIDO)| COLA["Cola Rápida Assistida (sem escrita no IXC)"]
    WEB -->|IPoE Aprovado| EXEC["Fase 3: executor.py (Transacional e Retomável)"]
    EXEC --> IXC_W["Provisionamento IXC + Script OLT"]
    IXC_W --> POLL["Diagnóstico Pós-Subida (RX/TX dBm + IP)"]
    POLL --> AUDIT["Auditoria SHA-256 (SQLite Append-Only)"]
    WEB -.->|Correções sem PII| KB["Base de Conhecimento (knowledge_base.db)<br/>Shadow Replay + LLM Local Opcional"]
    H -.->|GPS / KML-KMZ| GEO["Geo-CTO Cifrado (geo_cto.db · AES-256-GCM)"]
```

O armazenamento local utiliza SQLite (`data/`), e o painel web funciona na rede local (assets estáticos servidos localmente, sem CDNs externos). Em operação normal, o serviço se comunica apenas com a **API do Telegram**, com a instância **IXC Provedor** configurada e, opcionalmente, com um servidor **OSRM** para cálculo de rota no Geo-CTO.

---

## Principais Funcionalidades

### 1. Provisionamento FTTH (Instalação, Troca e Mudança de Endereço)
- **Instalação:** confere O.S. aberta (`su_oss_chamado`), verifica ocupação da porta na CTO, ativa pré-contrato mediante confirmação, preenche Cliente Fibra, formata login IPoE (`<SLOT>/<PON>/<MAC>`), aplica script do perfil e aciona gravação na OLT.
- **Troca de equipamento:** mantém o contrato existente, exige confirmação para desautorizar a ONU antiga, preserva o prefixo do login e adiciona lembrete de conferência de comodato.
- **Mudança de endereço:** mantém o contrato, identifica observações que pedem troca conjunta de ONT, permite buscar/definir a nova CTO e porta no painel e atualiza coordenadas.
- **Diagnóstico pós-subida:** consulta potência óptica `RX/TX dBm` e IP atribuído a cada 5 s (até 35 s), sinalizando IP de bloqueio/aviso.
- **Regra `OS-NAO-FECHA`:** chamadas de fechamento de O.S. (`su_oss_chamado_fechar`) são bloqueadas no cliente HTTP — a baixa permanece com o técnico.

### 2. Localização Geo-CTO no Telegram (`AES-256-GCM`)
- Sugestão de CTOs próximas dentro do Telegram a partir da localização GPS enviada pelo técnico, com botões inline assinados por HMAC e priorização de caixas compatíveis com a PON.
- Importação de arquivos `.kml`/`.kmz` armazenados em `data/geo_cto.db` com coordenadas e códigos cifrados em repouso (`AES-256-GCM` + subchaves `HKDF-SHA256` + índices HMAC).
- Fila de auditoria geográfica com classificação por distância (`<= 80 m`, `81–200 m`, `> 200 m`).

### 3. Painel Web, RBAC, KPIs e Auditoria de Inconformidades
- **Controle de acesso (RBAC):** diferencia operadores (`DASHBOARD_OPERATORS`) de administradores (`DASHBOARD_USER` / `DASHBOARD_ADMIN_USERS`), restringindo KPIs, inconformidades, usuários e ações de sistema com `403 Forbidden`.
- **Visão ADM:** cruza ONUs não autorizadas na OLT com solicitações recebidas e com a agenda de O.S. do dia.
- **KPIs e taxonomia de erros (Admin):** SLA médio, índice de ativação sem retrabalho, distribuição óptica RX, classificação de falhas em 4 famílias, índice de adaptação por técnico e exportação CSV.
- **Inconformidades IXC (Admin, somente leitura):** audita atendimentos e O.S. em busca de fechamentos rasos, SLA invertido e chamados duplicados.

### 4. Base de Conhecimento do Parser (`knowledge_base.db`)
- Banco separado do operacional: `services/kb_sanitizer.py` remove CPFs, telefones, coordenadas, seriais, MACs, IDs e nomes antes de gravar amostras.
- Regras sugeridas a partir de correções do operador passam por *shadow replay* contra um corpus fixo e mensagens recentes antes de poderem ser aprovadas, com snapshots e rollback em 1 clique.
- Adaptador HTTP opcional para LLM local (`KB_LLM_PROVIDER=off|ollama|openai_compat`), desligado por padrão e validado com Pydantic.

### 5. Segurança Baseada no OWASP Top 10 & Auditoria
- **Mapeamento OWASP Top 10 / ASVS ([`docs/seguranca.md`](docs/seguranca.md)):** RBAC *deny-by-default* (`A01`), `IXC_VERIFY_SSL=true` + `AES-256-GCM`/`scrypt` (`A02`), queries parametrizadas + proteção contra XXE, Zip Slip e *CSV Formula Injection* (`A03`), `IXC_DRY_RUN=true` por padrão (`A04`), headers `CSP`/`COOP`/`CORP`/`HSTS` e validação de `TRUSTED_PROXY_IPS` (`A05`), rate-limit duplo por IP e por conta (`A07`), upgrades assinados com HMAC + nonce (`A08`), `error_mapper.py` + trilha SHA-256 (`A09`) e guarda anti-SSRF restrita a loopback no adaptador LLM (`A10`).
- **Segredos gerados por instância:** se `HMAC_SECRET` estiver vazio, um segredo aleatório de 256 bits é criado no primeiro boot em `data/.hmac_secret` (fora do Git), com derivação de subchave independente para sessões web.
- **Auditoria encadeada SHA-256:** tabela append-only protegida por triggers SQLite (`BEFORE UPDATE`/`BEFORE DELETE`) com verificador de integridade e recibo por solicitação.

---

## Instalação para Uso com IXC e Telegram

### Pré-requisitos
- **Python 3.11+** (ou **Docker / Docker Compose**)
- Token de bot criado no `@BotFather`
- Credenciais `webservice/v1` de uma instância **IXC Provedor**

### 1. Configurar variáveis de ambiente
```bash
git clone https://github.com/CmVieira-22/onu-pilot-ixc.git
cd onu-pilot-ixc
cp .env.example .env
```

Preencha os campos principais do `.env` (mantenha `IXC_DRY_RUN=true` durante a homologação):
```env
TELEGRAM_BOT_TOKEN=seu_token_botfather
TELEGRAM_GROUP_ID=-100xxxxxxxxxx
IXC_URL=https://seu-ixc.com.br/webservice/v1
IXC_TOKEN=id:hash_do_webservice
IXC_DRY_RUN=true
DASHBOARD_USER=admin
DASHBOARD_PASSWORD=defina_uma_senha_forte
```
> Na primeira execução, `rules_config.json` é criado automaticamente a partir de [`rules_config.example.json`](rules_config.example.json) e `HMAC_SECRET` (se omitido) é gerado em `data/.hmac_secret`.

### 2. Executar localmente

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run_supervisor.py
```

**Windows:**
Execute `iniciar.bat` — ele prepara a `venv`, instala as dependências e inicia o supervisor abrindo `http://127.0.0.1:8080/`.

### 3. Executar com Docker Compose
```bash
docker compose up -d --build
```
O painel responde em `http://localhost:8080/` e os bancos/configurações persistem em `./data`.

---

## Configuração para o seu Ambiente IXC

1. **Topologia de rede e Presets prontos (`rules_config.json`, modelos em [`presets/`](presets/) e [`rules_config.example.json`](rules_config.example.json))**: escolha um preset de referência para o porte da sua rede (*POP único*, *Regional Multi-POP / Option 82* ou *Parque Híbrido Multi-OLT*) para mapear POPs, OLTs, VLANs PPPoE/IPoE, perfis de fibra e políticas operacionais (editáveis também pela aba **Configurações** do painel).
2. **Templates de atendimento ([`services_config.json`](services_config.json))**: palavras-chave, campos obrigatórios e modelo de mensagem por serviço (editáveis pela aba **Templates**).
3. **IDs específicos do IXC (`.env`)**: grupos de funcionários, setores técnicos e IDs de assuntos usados na auditoria de inconformidades variam entre instalações e podem ser ajustados pelas variáveis `IXC_*` documentadas em [`docs/configuracao.md`](docs/configuracao.md).

---

## Testes e Qualidade

A suíte automatizada (`unittest`) roda integralmente em memória e arquivos temporários, sem depender de rede externa, e é verificada a cada push no GitHub Actions (Python 3.11 e 3.12):

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## Estrutura do Repositório

```text
onu-pilot-ixc/
├── bot.py                        # Entrada principal (Bot Telegram + Painel Web aiohttp)
├── run_supervisor.py             # Supervisor com healthcheck e rollback de upgrades
├── config.py                     # Configurações tipadas (.env) e geração de HMAC_SECRET
├── rules_config.example.json     # Modelo declarativo de VLANs, perfis e políticas
├── presets/                      # Topologias FTTH de referência (POP único, Multi-POP, Multi-OLT)
├── services_config.json          # Catálogo e templates de serviços FTTH
├── database/                     # SQLite operacional, base de conhecimento, Geo-CTO e auditoria
├── handlers/                     # Handlers do Telegram (vínculo, solicitações e Geo-CTO)
├── services/                     # Cliente IXC, regras, parser, resolver, planner, executor, KPIs e crypto
├── web/                          # Servidor aiohttp, RBAC, rotas REST e SPA Vanilla JS
├── updater/                      # Validação HMAC e deploy atômico do supervisor
├── scripts/                      # demo_panel.py (demo offline) e upgrade.py (backup + atualização)
├── docs/                         # Documentação temática e ADRs
└── tests/                        # Testes unitários e de integração (unittest)
```

---

## Documentação

- [`docs/arquitetura.md`](docs/arquitetura.md) — Pipeline em 3 fases, módulos e separação dos bancos SQLite.
- [`docs/servicos-ftth.md`](docs/servicos-ftth.md) — Fluxos de Instalação, Troca e Mudança, endpoints IXC e regras de negócio.
- [`docs/configuracao.md`](docs/configuracao.md) — Referência completa do `.env`, `rules_config.json` e `services_config.json`.
- [`docs/api.md`](docs/api.md) — Rotas HTTP do painel, autenticação, CSRF e perfis RBAC.
- [`docs/seguranca.md`](docs/seguranca.md) — Modelo de ameaças, controles implementados e limitações conhecidas.
- [`docs/adr/`](docs/adr/) — Decisões de arquitetura registradas (ADRs 0001–0004).
- [`CHANGELOG.md`](CHANGELOG.md) & [`SECURITY.md`](SECURITY.md) — Histórico de versões e política de segurança.

---

## Licença

Distribuído sob a licença **MIT**. Consulte [`LICENSE`](LICENSE) para mais detalhes. Componentes de terceiros incluídos estaticamente: [Leaflet 1.9.4](web/static/vendor/leaflet/LICENSE) (BSD-2-Clause).

> **Aviso:** *IXC Provedor* é marca registrada da IXC Soft. Este projeto é uma integração independente via API REST, sem vínculo oficial com a fabricante.

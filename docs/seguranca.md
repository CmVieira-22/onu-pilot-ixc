# Segurança e Privacidade

Este documento descreve de forma objetiva o modelo de ameaças considerado no projeto, os controles implementados no código e as limitações que dependem do ambiente onde a aplicação é hospedada.

## Modelo de ameaças e matriz OWASP Top 10 (2021) / ASVS

A arquitetura segue o princípio **Security by Design** mapeado contra as 10 categorias do **OWASP Top 10** e controles equivalentes do **OWASP ASVS v4**:

| Categoria OWASP Top 10 | Risco típico em automação Telecom/ISP | Controles ativos no ONU Pilot IXC |
| :--- | :--- | :--- |
| **A01 — Broken Access Control** | Operador N1 alterar políticas, reiniciar servidor, baixar KPIs gerenciais ou desautorizar ONU ativa sem alçada. | RBAC em 3 níveis (`operador < supervisor < admin`) com *deny-by-default* em escritas (`services/rbac.py`), permissão `fila.destrutivo` para ações de impacto na fibra, guardas `_require_admin` nas rotas de sistema e bloqueio em código de baixa de O.S. (`su_oss_chamado_fechar`). |
| **A02 — Cryptographic Failures** | Exposição de coordenadas KML/KMZ da rede óptica, segredos hardcoded no Git ou interceptação TLS com o ERP. | `IXC_VERIFY_SSL=true` por padrão nas conexões HTTPS ao IXC; `HMAC_SECRET` gerado com 256 bits de entropia (`0600`) sem fallback fixo; derivação separada para sessão web; malha Geo-CTO cifrada em repouso com `AES-256-GCM` + `HKDF-SHA256` e senhas de usuários do banco com `scrypt`. |
| **A03 — Injection (SQLi, XSS, Cmd, XXE, CSV)** | Comandos injetados via mensagens do Telegram, planilhas CSV maliciosas no Excel, KML com XXE ou `shell=True`. | Queries SQLite 100% parametrizadas (`?`); `subprocess_exec` sem shell e sem interpolação; bloqueio de `<!DOCTYPE`/`<!ENTITY` e limites de descompactação contra XXE/Zip Bomb em `.kml`/`.kmz`; sanitização contra *CSV Formula Injection* (`CWE-1236`) nos 3 exportadores CSV; `CSP script-src 'self'; object-src 'none'`. |
| **A04 — Insecure Design** | Gravação acidental em produção, ativação em cliente homônimo ou perda de PPPoE legado. | `IXC_DRY_RUN=true` por padrão (com timer de reversão automática do Modo Real), pipeline em 3 fases (`resolver` -> `planner` puro -> `executor`), trava por O.S. aberta e política `PPPOE-ASSISTIDO` (zero escrita automática em logins PPPoE). |
| **A05 — Security Misconfiguration** | Painel exposto em `0.0.0.0` sem perceber, container rodando como `root` ou cabeçalhos HTTP permissivos. | Bind padrão restrito a `127.0.0.1`, container Docker com usuário não-root (`appuser`), validação de proxies confiáveis (`TRUSTED_PROXY_IPS`) antes de aceitar `X-Forwarded-*`, e headers `CSP`, `HSTS` (em HTTPS), `COOP`, `CORP`, `X-Frame-Options: DENY` e `nosniff`. |
| **A06 — Vulnerable & Outdated Components** | Dependências sem teto de versão ou bibliotecas JS servidas de CDNs terceiros sujeitos a *supply-chain*. | Dependências Python enxutas com limites de versão em `requirements.txt`, assets frontend *self-hosted* (zero dependência de CDN para JS/CSS) e verificação contínua em matriz Python 3.11/3.12 no GitHub Actions. |
| **A07 — Identification & Authentication Failures** | Brute-force distribuído ou por IP no login, fixação/sequestro de sessão ou cookies acessíveis via JS. | Rate-limit duplo no login (por IP **e** por conta de usuário -> `429`), comparação em tempo constante (`hmac.compare_digest`), cookies `HttpOnly` + `SameSite=Strict` + `Secure` (sob HTTPS), timeout de inatividade (2h), CSRF token por sessão e revogação imediata no servidor. |
| **A08 — Software & Data Integrity Failures** | Alteração silenciosa de regras do parser por IA ou pacotes de atualização adulterados. | Upgrades validados por assinatura `HMAC-SHA256`, `SHA-256` do artefato, nonce anti-replay, proteção *Zip Slip* e rollback por healthcheck (`updater/security.py`); propostas da base de conhecimento exigem aprovação no *Shadow Replay* + revisão humana. |
| **A09 — Security Logging & Monitoring Failures** | Falta de rastreabilidade sobre quem aprovou uma ONU ou vazamento de segredos/topologia em erros no chat. | Trilha de auditoria append-only encadeada por `SHA-256` com triggers SQLite anti-edição e verificador `/api/auditoria/verificar-integridade`; `services/error_mapper.py` impede vazamento de `str(e)`, IPs, VLANs ou CLI no Telegram. |
| **A10 — Server-Side Request Forgery (SSRF)** | Uso do adaptador HTTP de LLM configurável para varrer metadados de nuvem (`169.254.169.254`) ou rede interna. | `validar_url_kb_llm()` restringe `KB_LLM_BASE_URL` a `loopback` (`127.0.0.1`/`::1`/`localhost`) por padrão, bloqueia IPs link-local/metadata, desativa redirecionamentos HTTP (`follow_redirects=False`) e exige allowlist explícita (`KB_LLM_ALLOW_REMOTE_HOSTS`). |

## Superfícies operacionais protegidas

Em um provedor, a automação de provisionamento lida com quatro superfícies principais:

1. **Grupo do Telegram**: canal compartilhado com técnicos próprios, terceirizados e aparelhos celulares pessoais. Não deve receber tokens, IPs internos, VLANs, scripts de OLT nem mensagens de exceção cruas.
2. **API do IXC Provedor (`webservice/v1`)**: credencial administrativa capaz de alterar cadastros de fibra, logins RADIUS e contratos. Erros de automação podem derrubar clientes ativos.
3. **Painel Web na rede interna (LAN)**: acessado por operadores de atendimento/NOC e coordenadores, com diferentes níveis de responsabilidade.
4. **Dados em disco**: mensagens de atendimento contêm PII (nomes, CPFs, telefones, endereços) e arquivos KML/KMZ contêm a topologia física da rede óptica (coordenadas e códigos de CTO).

## Controles implementados

### 1. Contenção de erros no Telegram (`services/error_mapper.py`)
- Exceções Python e respostas de erro do IXC/OLT são classificadas em categorias fixas (`TIMEOUT_CONEXAO`, `AUTENTICACAO_API`, `PORTA_OCUPADA`, `ONU_NAO_ENCONTRADA`, `PARAMETRO_REDE`, `ORDEM_SERVICO`, `ERRO_INTERNO`).
- O grupo do Telegram recebe apenas uma mensagem curta pré-definida e escapada em HTML, sem `str(e)`, hostnames, VLANs ou comandos CLI. O detalhe técnico fica restrito ao painel e à auditoria.

### 2. Segredos sem valor fixo no código (`config.py`)
- `HMAC_SECRET` não possui valor padrão hardcoded. Se não for definido no `.env`, o primeiro boot gera 256 bits aleatórios (`secrets.token_hex(32)`) e persiste em `data/.hmac_secret` com permissão restrita (`0600` em sistemas POSIX), reutilizado pelo bot e pelo supervisor.
- Arquivos `.env`, `data/`, bancos `*.db`, `*.kml`/`*.kmz` e exportações de chat estão no `.gitignore`.

### 3. Proteções de escrita no IXC
- **`IXC_DRY_RUN=true` por padrão**: toda instalação inicia em modo de simulação; nenhuma alteração é enviada ao IXC até que um administrador habilite explicitamente a gravação real.
- **Confirmação explícita em passos destrutivos**: desautorizar ONU antiga, liberar porta ocupada por pré-contrato ou ativar contrato pendente exige marcação explícita pelo operador antes da execução.
- **Trava por Ordem de Serviço (`su_oss_chamado`)**: bloqueia execução automática sem O.S. aberta ou vinculada a outro técnico.
- **Bloqueio de fechamento de O.S. (`OS-NAO-FECHA`)**: o cliente IXC bloqueia em código chamadas a `su_oss_chamado_fechar`.

### 4. Autenticação web, RBAC, CSRF e CSP (`web/server.py`)
- Comparação de credenciais em tempo constante (`hmac.compare_digest`) e rate limit por IP no login (`5` tentativas em `300 s` -> `429`).
- Sessões assinadas com HMAC-SHA256, `HttpOnly`, `SameSite=Strict`, timeout de inatividade (2 h) e revogação imediata no servidor.
- Verificação obrigatória de `X-CSRF-Token` em mutações autenticadas por cookie.
- Cabeçalhos `Content-Security-Policy` com `script-src 'self'` (sem JavaScript inline), `X-Frame-Options: DENY` e `X-Content-Type-Options: nosniff`.
- Separação entre operadores (`DASHBOARD_OPERATORS`) e administradores (`DASHBOARD_ADMIN_USERS`), restringindo KPIs, inconformidades, gestão de usuários e ações de sistema (`modo`, `reiniciar`, `lan`, `upgrade`, `git-*`) com `403 Forbidden`.

### 5. Trilha de auditoria encadeada (`database/connection.py`, `database/panel.py`)
- Cada evento relevante grava `hash_atual = SHA-256(hash_anterior | evento | detalhes | timestamp)`.
- Triggers SQLite (`BEFORE UPDATE` e `BEFORE DELETE`) bloqueiam edições ou exclusões acidentais via SQL comum, e a rota `/api/auditoria/verificar-integridade` recalcula toda a cadeia sob demanda.

### 6. Proteção de PII e da malha Geo-CTO
- **Base de conhecimento (`services/kb_sanitizer.py`)**: remove determinísticamente CPFs, telefones, coordenadas, seriais, MACs, IDs e nomes antes de gravar amostras em `knowledge_base.db` ou enviá-las ao adaptador LLM opcional.
- **Malha óptica (`services/geo_crypto.py`, `services/geo_cto.py`)**: arquivos `.kml`/`.kmz` passam por validação contra Zip Bomb e XXE (`defused`/limites estritos de parser XML), e coordenadas/códigos de CTO são armazenados em `data/geo_cto.db` cifrados com `AES-256-GCM` (chaves derivadas por contexto via `HKDF-SHA256`) e índices cegos HMAC. Botões inline do Telegram carregam callbacks curtos assinados por HMAC.

### 7. Supervisor e upgrades assinados (`updater/`)
- Pacotes de upgrade acionados via supervisor validam assinatura HMAC-SHA256, nonce anti-replay, caminhos permitidos e compilação estática (`ast.parse` + `py_compile`) antes da troca atômica, com rollback automático se `/api/health` falhar.

## Limitações conhecidas e recomendações de deploy

- **HTTPS / TLS**: o servidor `aiohttp` escuta em HTTP local (`127.0.0.1:8080` por padrão). Se o painel for exposto na LAN ou fora da máquina local, coloque um proxy reverso com TLS (Caddy, Nginx ou Traefik) na frente e liste o IP do proxy em `TRUSTED_PROXY_IPS` para ativar `Secure` nos cookies e `Strict-Transport-Security` com segurança. Nas chamadas de saída para o IXC, `IXC_VERIFY_SSL=true` valida certificados TLS por padrão (use `false` apenas em bancada/LAN com certificado autoassinado).
- **Escopo da auditoria SQLite**: triggers SQLite e encadeamento SHA-256 detectam adulteração de linhas, mas um invasor com acesso `root`/administrador ao sistema de arquivos pode substituir o arquivo `.db` inteiro e recalcular os hashes. Para retenção forense, replique backups periódicos de `data/` para armazenamento externo somente-anexação.
- **Chave do Geo-CTO no mesmo host**: a cifra `AES-256-GCM` protege cópias frias do arquivo `geo_cto.db` (ex.: vazamento de backup do banco sem o `.env`), mas não protege contra comprometimento completo do processo em execução que detém `GEO_MASTER_KEY`/`HMAC_SECRET` em memória.
- **Credenciais de operadores**: `DASHBOARD_PASSWORD` e `DASHBOARD_OPERATORS` são lidos do `.env`; mantenha permissões restritas de leitura no arquivo `.env` do servidor.

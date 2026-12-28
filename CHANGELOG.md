# Changelog

Todas as mudanças relevantes deste repositório público são documentadas neste arquivo, seguindo [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [1.0.0] - 2026-12-27

Primeira versão pública open-source do **ONU Pilot IXC**, voltada à orquestração de provisionamento FTTH e auditoria operacional para provedores que usam IXC Provedor.

### Adicionado
- **Provisionamento FTTH em três fases (`resolver` -> `planner` -> `executor`)** para Instalação, Troca de Equipamento e Mudança de Endereço via API REST do IXC Provedor (`webservice/v1`), com modo de simulação seguro por padrão (`IXC_DRY_RUN=true`) e retomada de falhas parciais.
- **Separação IPoE vs. PPPoE (`PPPOE-ASSISTIDO`)**, trava por Ordem de Serviço aberta (`su_oss_chamado`), desambiguação de homônimos, verificação de porta ocupada e diagnóstico óptico pós-subida (`RX/TX dBm` e IP).
- **Mapeamento seguro de erros para o Telegram (`services/error_mapper.py`)**, impedindo exposição de exceções cruas, URLs internas ou parâmetros de OLT no grupo operacional.
- **Malha geográfica Geo-CTO no Telegram**, com importação de `.kml`/`.kmz`, armazenamento cifrado (`AES-256-GCM` + `HKDF-SHA256`) em `geo_cto.db`, sugestão de caixas próximas por GPS e auditoria de distância.
- **Painel Web administrativo (`aiohttp` + Vanilla JS)** com RBAC (administradores vs. operadores), sessões assinadas com HMAC-SHA256 (gerado automaticamente no primeiro boot se não definido), CSRF, CSP estrita (`script-src 'self'`), Visão ADM, dashboard de KPIs e auditoria somente-leitura de inconformidades.
- **Base de conhecimento isolada (`knowledge_base.db`)** com sanitização determinística de PII, *shadow replay* anti-regressão, snapshots com rollback e adaptador HTTP opcional para LLM local (`ollama` / `openai_compat`, desligado por padrão).
- **Trilha de auditoria append-only encadeada com SHA-256**, supervisor de processo com healthcheck/rollback (`run_supervisor.py`), suporte a Docker Compose, CI com GitHub Actions e suíte automatizada com 155 testes (`unittest`).

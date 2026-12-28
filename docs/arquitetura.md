# Arquitetura

## Visão geral

Um único processo Python (`bot.py`) executa, no mesmo event loop `asyncio`:

- o **bot do Telegram** (`aiogram 3`), que recebe as mensagens dos técnicos;
- o **painel web** (`aiohttp` + JavaScript puro, sem build), onde o operador revisa e aprova;
- os **jobs agendados** (`APScheduler`): sincronização de colaboradores e alertas de fila.

Opcionalmente, `run_supervisor.py` roda como processo pai: reinicia o bot, monitora `/api/health` e aplica upgrades com rollback.

```mermaid
flowchart LR
    TG["Telegram<br/>(técnicos)"] --> H["handlers/"]
    H --> P["Parser<br/>templates.py"]
    P --> R["Fase 1: resolver.py<br/>somente leitura"]
    R --> IXC[("IXC Provedor<br/>webservice/v1")]
    R --> PL["Fase 2: planner.py<br/>função pura"]
    PL --> WEB["Painel web<br/>operador aprova"]
    WEB --> EX["Fase 3: executor.py<br/>transacional"]
    EX --> IXC
    EX --> AUD[("Auditoria<br/>SHA-256")]
```

## As três fases do provisionamento

| Fase | Módulo | Faz I/O? | Responsabilidade |
| :--- | :--- | :---: | :--- |
| 1. Resolução | `services/resolver.py` | Leitura no IXC | Encontra cliente, contrato, O.S. aberta, CTO/porta e a ONU pendente na OLT. Aplica a trava por O.S. e detecta homônimos. |
| 2. Planejamento | `services/planner.py` | Não | Gera a lista de passos (com flags de "destrutivo" e "requer confirmação") a partir do resultado da fase 1 e das regras em JSON. Por ser pura, é testável sem mocks de rede. |
| 3. Execução | `services/executor.py` | Escrita no IXC | Executa os passos em ordem, grava antes/depois de cada um na auditoria e pode ser **retomada** a partir do passo que falhou. Respeita `IXC_DRY_RUN`. |

`services/provisioning.py` orquestra as fases e expõe as ações do painel (aprovar, retomar, rejeitar, corrigir, definir CTO/porta…).

## Pacotes

| Pasta | Conteúdo |
| :--- | :--- |
| `handlers/` | Handlers do Telegram: vínculo do técnico (`/vincular`, `/meu_id`), captura de solicitações, localização de CTOs por GPS |
| `services/` | Cliente IXC (`ixc_api.py`), regras de rede (`rules.py`), parser (`templates.py`), as três fases, KPIs, inconformidades, Geo-CTO, base de conhecimento, mapeamento de erros (`error_mapper.py`) |
| `database/` | Acesso SQLite (`aiosqlite`), migrações idempotentes, painel/solicitações, auditoria encadeada |
| `web/` | `server.py` (rotas, sessão, CSRF, RBAC) e `static/` (SPA sem framework, compatível com CSP `script-src 'self'`) |
| `updater/` | Supervisor, validação de pacotes assinados (HMAC), deploy atômico com rollback |
| `scripts/` | `upgrade.py`: backup do banco, `git pull --ff-only`, validação de sintaxe e migrações |
| `tests/` | Suíte `unittest` (sem dependência de IXC ou Telegram reais) |

## Bancos de dados

Todos ficam em `data/` (fora do Git):

| Arquivo | Conteúdo | Por que separado |
| :--- | :--- | :--- |
| `bot_database.db` | Colaboradores, solicitações, passos executados, auditoria | Banco operacional |
| `knowledge_base.db` | Amostras anonimizadas e regras aprendidas do parser | Pode ser apagado ou exportado sem afetar a operação; nunca contém dados pessoais |
| `geo_cto.db` | Malha de CTOs importada de KML/KMZ | Coordenadas e códigos ficam cifrados (AES-256-GCM) |

## Visão ADM

A aba "Visão ADM" cruza as ONUs pendentes na OLT (`fh_onu_nao_autorizadas`) com as solicitações recebidas e com a agenda de O.S. do dia, mostrando o que falta subir. Cada ativação gera um recibo verificável a partir da cadeia de auditoria (`/api/adm/auditoria/recibo/{id}`).

## Base de conhecimento do parser

Quando o operador corrige um card, a diferença entre a mensagem original e a correção vira uma **amostra anonimizada** (`services/kb_sanitizer.py` remove nomes, CPF, telefone, GPS, serial, MAC). Amostras repetidas viram **propostas** de regra (sinônimo de rótulo, apelido de CTO etc.). Uma proposta só entra em vigor depois de:

1. passar no *shadow replay* (reprocessa um corpus fixo + as últimas mensagens e exige zero regressões); e
2. ser aprovada por um humano.

Um modelo de linguagem local (Ollama ou API compatível com OpenAI) pode sugerir propostas, mas fica **desligado por padrão** e recebe apenas texto já anonimizado — ver [ADR 0004](adr/0004-llm-opcional-e-isolado.md).

# Configuração

Toda a configuração fica fora do código: variáveis de ambiente (`.env`) e dois arquivos JSON.

## Variáveis de ambiente

Copie [`.env.example`](../.env.example) para `.env`.

### Obrigatórias

| Variável | Descrição |
| :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Token do bot (`@BotFather`) |
| `TELEGRAM_GROUP_ID` | ID do grupo operacional (`-100…`) |
| `IXC_URL` | URL da API, terminando em `/webservice/v1` |
| `IXC_TOKEN` | Token do webservice no formato `id:hash` |
| `DASHBOARD_PASSWORD` | Senha do administrador do painel |

### Painel e modo de operação

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `IXC_DRY_RUN` | `true` | `true` simula todas as escritas no IXC |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8080` | Use `0.0.0.0` apenas em rede interna confiável |
| `DASHBOARD_USER` | `admin` | Login do administrador |
| `DASHBOARD_ADMIN_USERS` | vazio | Lista CSV de logins com perfil administrador |
| `DASHBOARD_OPERATORS` | vazio | `usuario:senha,usuario2:senha2` — operadores sem acesso às rotas administrativas |
| `HMAC_SECRET` | gerado | Vazio = gera um segredo aleatório em `data/.hmac_secret` no primeiro boot |
| `HEALTH_PORT` | `8765` | Porta do healthcheck interno |

### Telegram

| Variável | Descrição |
| :--- | :--- |
| `TELEGRAM_VALIDATION_USERS` | IDs (CSV) que podem testar no privado do bot |
| `TELEGRAM_VALIDATION_GROUP_ID` | Grupo separado para testes |
| `TELEGRAM_IP_FAMILY` | `auto`, `ipv4` ou `ipv6` |
| `AUTH_METHOD` | `cpf` (padrão) ou `email` para o `/vincular` |

### Bancos e sincronização

| Variável | Padrão |
| :--- | :--- |
| `DATABASE_PATH` | `data/bot_database.db` |
| `KB_DATABASE_PATH` | `data/knowledge_base.db` |
| `GEO_DATABASE_PATH` | `data/geo_cto.db` |
| `SYNC_INTERVAL_HOURS` | `12` |

### Geo-CTO

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `GEO_MASTER_KEY` | vazio | Chave mestra para cifrar `geo_cto.db`; se vazia, deriva de `HMAC_SECRET` |
| `GEO_BRIDGE_API_KEY` | vazio | Chave da rota de sincronização externa de KML |
| `GEO_RAIO_PADRAO_METROS` / `GEO_RAIO_EXPANDIDO_METROS` | `250` / `600` | Raio de busca de CTOs |
| `GEO_LIMITE_CAIXAS` | `5` | Máximo de CTOs sugeridas |
| `GEO_AUDITORIA_VERDE_METROS` / `GEO_AUDITORIA_AMARELO_METROS` | `80` / `200` | Faixas do semáforo de distância |
| `GEO_OSRM_URL` | servidor público OSRM | Cálculo de rota |

### Base de conhecimento / LLM (opcional)

| Variável | Padrão |
| :--- | :--- |
| `KB_LLM_PROVIDER` | `off` (`ollama` ou `openai_compat`) |
| `KB_LLM_BASE_URL` | `http://127.0.0.1:11434` |
| `KB_LLM_MODEL` | `qwen2.5:3b` |
| `KB_LLM_API_KEY` | vazio |
| `KB_LLM_TIMEOUT_SECONDS` | `12` |

### IDs da sua instalação IXC

Grupos, setores e assuntos têm IDs diferentes em cada IXC. Os padrões no código são apenas um exemplo.

| Variável | Uso |
| :--- | :--- |
| `IXC_GRUPOS_OPERACIONAIS` | Grupos de funcionários que podem ser vinculados ao bot |
| `IXC_GRUPOS_BLOQUEADOS` | Grupos que nunca são vinculados |
| `IXC_SETORES_TECNICOS` | Setores considerados técnicos |
| `IXC_ASSUNTO_INCONFORMIDADES_ID` / `IXC_ASSUNTO_OCORRENCIAS_ID` | Assuntos usados na auditoria de inconformidades |
| `IXC_ASSUNTO_DUPLICIDADE_ID` / `IXC_SETOR_MANUTENCOES_ID` | Idem |

## `rules_config.json`

Na primeira execução, se o arquivo não existir, ele é criado a partir de [`rules_config.example.json`](../rules_config.example.json). O arquivo real fica fora do Git.

Principais chaves:

| Chave | Descrição |
| :--- | :--- |
| `vlans` | Mapa `POP → OLT → { pppoe, ipoe }` |
| `perfis_por_pop` | Perfil de fibra por POP |
| `retirar_vlan_login` | POPs/OLTs em que o `agent_circuit_id` do login fica vazio |
| `ponto_transmissao_preferido` | Transmissor preferido por POP |
| `politicas_operacionais` | Comportamentos ajustáveis pelo painel (abaixo) |

### Políticas operacionais

| Política | Valores |
| :--- | :--- |
| `onu_antiga_ausente` | `inferir_ixc_confirmar` (padrão), `exigir_escolha_operador`, `exigir_no_telegram` |
| `incompleta_para_fila_assistida` | Envia mensagens incompletas para revisão em vez de rejeitar |
| `detectar_intencao_composta` | Detecta pedido de troca de ONT dentro da observação |
| `usar_id_cliente_topo` | Usa o ID de cadastro na primeira linha da mensagem |
| `limiar_ocorrencias_proposta` | Quantas correções iguais geram uma proposta de regra |
| `gatilhos_troca_ont_observacao` | Frases que indicam troca de ONT |

## `services_config.json`

Define cada serviço aceito: rótulo, palavras-chave para identificar o tipo, campos obrigatórios/recomendados e o modelo de mensagem mostrado ao técnico. Editável pela aba **Templates** do painel, que também tem um simulador do parser.

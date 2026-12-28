# ADR 0001 — Uso de SQLite com três bancos separados

- **Status:** Aceito

## Contexto

A ferramenta foi desenhada para rodar em uma estação ou VM enxuta dentro da rede interna de um provedor (Windows ou Linux/Docker), com volume típico de dezenas a poucas centenas de ativações por dia e necessidade de backup simples.

Ao mesmo tempo, o sistema lida com três conjuntos de dados com requisitos bem distintos de retenção e sensibilidade:
1. fila operacional e trilha de auditoria;
2. amostras de mensagens e regras aprendidas pelo parser;
3. coordenadas e topologia física de CTOs importadas de KML/KMZ.

## Decisão

Adotar **SQLite (`aiosqlite`)** sem servidor externo de banco de dados, dividindo o armazenamento em três arquivos independentes dentro de `data/`:

- `bot_database.db`: operação diária e auditoria encadeada;
- `knowledge_base.db`: amostras já sanitizadas (sem PII) e regras do parser;
- `geo_cto.db`: malha geográfica cifrada com `AES-256-GCM`.

## Consequências

- **Positivas:** zero custo de administração de SGBD; `knowledge_base.db` pode ser exportado, resetado ou copiado entre ambientes sem expor dados pessoais de clientes; `geo_cto.db` pode ser rotacionado ou removido sem parar o atendimento da fila.
- **Negativas / Trade-offs:** escrita concorrente é limitada a um único nó (não suporta múltiplas réplicas horizontais escrevendo no mesmo volume de rede), o que é adequado para a escala de um NOC regional, mas exigiria migração para PostgreSQL caso fosse ofertado como SaaS multi-tenant.

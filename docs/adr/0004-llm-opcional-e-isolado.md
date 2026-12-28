# ADR 0004 — Parser determinístico como base e LLM apenas opcional, isolado e fora do caminho crítico

- **Status:** Aceito

## Contexto

Técnicos em campo enviam solicitações no Telegram com variações frequentes de formatação (`CTO; 12`, `cxa = 12`, observações livres indicando troca de equipamento, apelidos locais de caixas). Usar um LLM em tempo real para interpretar cada mensagem traria três problemas graves para um NOC:
1. latência, custo ou indisponibilidade travando a fila de ativação;
2. envio de dados pessoais de clientes (LGPD) para APIs externas;
3. comportamento não-determinístico decidindo parâmetros de rede.

## Decisão

1. Manter todo o caminho em tempo real **100% determinístico** (`services/templates.py` + aproximação Damerau-Levenshtein restrita a rótulos em `services/learning.py`). Mensagens incompletas entram em **Revisão Assistida** na fila sem bloquear o técnico.
2. Deixar o adaptador LLM (`services/kb_llm.py`) **desligado por padrão (`KB_LLM_PROVIDER=off`)** e restrito à análise offline de amostras já anonimizadas por `services/kb_sanitizer.py`, sem acesso ao banco operacional, tokens ou cliente IXC.
3. Validar toda saída via schema Pydantic fechado (6 tipos de regra) e exigir **zero regressões no *shadow replay*** + aprovação manual de um operador antes que qualquer regra passe a valer.

## Consequências

- **Positivas:** o sistema roda sem GPU, sem bibliotecas pesadas de ML (`httpx` puro) e sem dependência de APIs de IA; mesmo se o LLM sugerir uma regra ruim, o *shadow replay* e a revisão humana impedem regressões no parser.
- **Negativas / Trade-offs:** mensagens muito fora de estrutura continuam indo para revisão assistida na primeira ocorrência até que uma regra seja confirmada pela operação.

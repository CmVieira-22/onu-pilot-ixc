# ADR 0002 — Provisionamento dividido em três fases e `IXC_DRY_RUN=true` por padrão

- **Status:** Aceito

## Contexto

Provisionar uma ONU no IXC Provedor exige múltiplas chamadas sequenciais (`fh_onu_nao_autorizadas`, `radpop_radio_cliente_fibra`, `radusuarios`, gravação na OLT e leitura óptica). Em uma API REST sem transação distribuída nativa, falhas intermediárias (timeout da OLT, porta ocupada, login já existente) deixam o cadastro pela metade se toda a lógica estiver misturada em uma única rotina imperativa.

Além disso, testar automação diretamente contra um ERP de produção oferece risco real de desautorizar clientes ativos.

## Decisão

1. Separar o fluxo em três módulos com fronteiras claras:
   - **`resolver.py` (somente leitura):** consulta IXC, cruza O.S. e identifica ambiguidades sem alterar estado;
   - **`planner.py` (função pura, sem I/O):** transforma o diagnóstico e o `rules_config.json` em um plano explícito de passos, marcando quais exigem confirmação humana;
   - **`executor.py` (transacional e retomável):** executa passo a passo registrando `antes_json`/`depois_json`, permitindo retomar de `FALHA_PARCIAL` sem repetir passos concluídos.
2. Manter `IXC_DRY_RUN=true` como padrão de fábrica, exigindo ação explícita de administrador para habilitar escritas reais.

## Consequências

- **Positivas:** `planner.py` pode ser testado exaustivamente em milissegundos sem mocks HTTP; o operador enxerga exatamente o que será alterado antes de aprovar; novos provedores conseguem homologar templates e regras sem risco operacional.
- **Negativas / Trade-offs:** `planner.py` concentra bastante regra de domínio FTTH (instalação, troca, mudança, múltiplas fibras) e requer disciplina de testes a cada nova variação operacional.

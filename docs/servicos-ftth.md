# Serviços FTTH

## Os três serviços

| | Instalação | Troca de equipamento | Mudança de endereço |
| :--- | :--- | :--- | :--- |
| Contrato | Pré-contrato ou ativo (ativar exige confirmação) | Mesmo contrato | Mesmo contrato |
| ONU antiga | — | Desautorizada (passo destrutivo, exige confirmação) | Desautorizada se mudar MAC ou PON |
| CTO / porta | Vem da mensagem; ocupação verificada | Mantém a atual; operador pode trocar | Pode mudar; operador pode buscar e escolher no painel |
| Login IPoE | `<SLOT>/<PON>/<MAC>` | Preserva o prefixo, troca só o MAC | Novo `<SLOT>/<PON>/<MAC>` e coordenadas |
| PPPoE | Sempre manual (ver PPPOE-ASSISTIDO) | Sempre manual | Sempre manual |
| Pós-execução | Diagnóstico óptico | Diagnóstico + lembrete de comodato | Diagnóstico com nova CTO/porta |

## Exemplo de mensagem do técnico

```text
Instalação

Maria Exemplo

CTO: 12
Porta: 3
Mac: A1B2
Taxa: isento
```

O parser aceita `:`, `;` e `=` como separadores, tolera erros de digitação nos rótulos e permite um ID de cadastro do cliente na primeira linha (que tem prioridade sobre o nome). Mensagens incompletas não são descartadas: vão para a fila com o selo **Revisão assistida** para o operador completar.

Os modelos aceitos ficam em [`services_config.json`](../services_config.json) e podem ser editados pelo painel.

## Sequência de chamadas ao IXC (OLT Huawei, IPoE)

1. `POST /fh_onu_nao_autorizadas_22395` — pede ao IXC uma nova leitura das ONUs pendentes.
2. `POST /fh_onu_nao_autorizadas` — lista as ONUs pendentes (resposta jqGrid).
3. `POST /fh_onu_nao_autorizadas_22396` — cria o registro em `radpop_radio_cliente_fibra`.
4. `PUT /radpop_radio_cliente_fibra/{id}` — grava CTO, porta, contrato, perfil, VLAN e script (`GET → merge → PUT` com verificação).
5. `PUT /radusuarios/{id}` — login IPoE (`autenticacao='D'`).
6. `POST /botao_gravar_dispositivo_22408` — envia o script para a OLT.
7. `POST /botao_rel_22991` + `radusuarios` — consulta a cada 5 s (até 35 s) potência RX/TX e IP para o diagnóstico.

> Os sufixos numéricos (`_22395`, `_22408`…) são os identificadores de botões da interface do IXC e podem variar entre versões.

## Regras de negócio

| Código | Regra |
| :--- | :--- |
| PPPOE-ASSISTIDO | PPPoE nunca gera escrita automática no IXC. O painel mostra uma "cola rápida" (VLAN, perfil, campos) e o operador conclui manualmente. |
| PORTA-OCUPADA | Porta ocupada por contrato ativo de outro cliente bloqueia a execução; ocupante inativo exige confirmação para liberar. |
| RETRY-DESCRICAO | Contrato em pré-contrato é sinalizado; ativá-lo é um passo destrutivo com confirmação. |
| GEO-ATUALIZA | Após gravar na OLT, o diagnóstico verifica sinal óptico e se o IP recebido é o IP de aviso/bloqueio. |
| OS-NAO-FECHA | O sistema **nunca** fecha O.S.: a chamada `su_oss_chamado_fechar` é bloqueada no cliente IXC. |
| Trava por O.S. | Sem O.S. aberta, de outro técnico ou sem ONU detectada na OLT, a execução automática fica bloqueada. |
| ONU antiga | Com 2+ fibras no cliente e sem indicação de qual retirar, o sistema exige escolha explícita. Se o técnico informar o MAC da ONU antiga como nova, a execução é bloqueada. |

## Como testar sem um IXC de produção

1. Mantenha `IXC_DRY_RUN=true` (padrão): nenhuma escrita é enviada ao IXC; os passos aparecem como simulados na auditoria.
2. Para testar pelo Telegram sem atingir o grupo operacional, defina `TELEGRAM_VALIDATION_USERS=<seu id>` (descubra com `/meu_id`) e envie as mensagens no privado do bot. Respostas voltam só para você e o card recebe o selo **Validação**.
3. Para ativar escrita real, troque o modo no topo do painel (somente administrador) ou defina `IXC_DRY_RUN=false`.

# ADR 0003 — PPPoE assistido sem escrita automática (`PPPOE-ASSISTIDO`)

- **Status:** Aceito

## Contexto

No ambiente real que originou o projeto, a base de acessos convivia com dois modelos:
- **IPoE (`autenticacao='D'`)**: login derivado deterministicamente da posição física e do serial (`<SLOT>/<PON>/<MAC>`), sem senha configurada na CPE do cliente;
- **PPPoE (`autenticacao='L'`)**: credenciais configuradas dentro do roteador/ONT do cliente, muitas vezes com particularidades legadas de perfil, senha e VLAN por região.

Automatizar a reescrita de logins PPPoE sem reconfigurar simultaneamente a WAN da CPE derrubaria clientes em troca ou mudança de endereço.

## Decisão

Estabelecer a regra `PPPOE-ASSISTIDO`: solicitações classificadas ou alternadas para **PPPoE** não executam nenhuma escrita automática no IXC. Em vez disso, o painel calcula a VLAN e o perfil corretos segundo `rules_config.json`, exibe uma **Cola Rápida** com botões de cópia para os campos necessários e permite que o operador conclua e audite o atendimento manualmente.

## Consequências

- **Positivas:** elimina quedas por sobrescrita acidental de credenciais PPPoE e ainda reduz erro humano de escolha de VLAN/perfil no NOC.
- **Negativas / Trade-offs:** provedores 100% PPPoE aproveitam a fila organizada, a trava de O.S., o Geo-CTO, os KPIs e a Cola Rápida, mas precisariam estender `planner.py`/`executor.py` caso desejem provisionamento PPPoE totalmente automático (ex.: integrado a TR-069/ACS).

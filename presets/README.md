# Topologias de Referência FTTH (`presets/`)

Estes modelos declarativos prontos cobrem os cenários mais comuns encontrados em provedores de internet (ISPs) que operam com **IXC Provedor**, facilitando a adoção em redes de diferentes portes e arquiteturas L2/L3.

Para usar qualquer preset como ponto de partida:

```bash
cp presets/isp-pequeno-pop-unico.json rules_config.json
# ou defina RULES_CONFIG_PATH=presets/isp-multivendor-cgnat.json no .env
```

| Preset | Cenário de Rede FTTH | Características Principais |
| :--- | :--- | :--- |
| [`isp-pequeno-pop-unico.json`](isp-pequeno-pop-unico.json) | **ISP Compacto / POP Único** (1 OLT, VLAN única ou por protocolo) | Ideal para operações enxutas até ~3.000 assinantes com 1 OLT central e curinga `*` de VLAN IPoE/PPPoE. |
| [`isp-regional-multipop-qinq.json`](isp-regional-multipop-qinq.json) | **ISP Regional Multi-POP** (VLAN por OLT/POP + BNG centralizado) | Separação de VLANs de acesso por POP (`1100`..`1400`), perfis distintos por chassi e suporte opcional a `retirar_vlan_login` para BRAS/BNGs com DHCP Option 82. |
| [`isp-multivendor-hibrido.json`](isp-multivendor-hibrido.json) | **Parque Híbrido Multi-OLT** (Aliases de transmissores + legado PPPoE + IPoE) | Demonstra o uso de `aliases_transmissor` para mapear nomenclaturas livres cadastradas no IXC (`OLT-CENTRO-HUAWEI`, `OLT-NORTE-ZTE`, `OLT-SUL-FIBERHOME`) sem renomear transmissores em produção. |

> **Nota de segurança (OWASP A04):** independentemente do preset escolhido, mantenha `IXC_DRY_RUN=true` no `.env` durante a homologação para inspecionar os planos gerados na aba **Fila** antes de liberar gravações reais no ERP.

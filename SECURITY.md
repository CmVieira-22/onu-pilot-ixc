# Política de Segurança

## Versões suportadas

| Versão | Suportada |
| :--- | :---: |
| `1.0.x` (`main`) | Sim |

## Como reportar uma vulnerabilidade

Se você encontrar uma falha de segurança (autenticação, bypass de RBAC/CSRF, exposição de dados no Telegram, injeção em KML/KMZ ou manipulação do supervisor de upgrade):

1. **Não abra uma issue pública** com o exploit ou detalhes sensíveis.
2. Utilize o recurso [**Report a vulnerability** (GitHub Private Vulnerability Reporting)](https://github.com/CmVieira-22/onu-pilot-ixc/security/advisories/new) do repositório, ou entre em contato diretamente pelo perfil [@CmVieira-22](https://github.com/CmVieira-22).
3. Inclua passos para reprodução, impacto estimado e, se possível, sugestão de correção.

## Boas práticas ao implantar em produção

- Mantenha `IXC_DRY_RUN=true` até concluir a homologação das regras do seu provedor.
- Defina senhas fortes em `DASHBOARD_PASSWORD` / `DASHBOARD_OPERATORS` e um `HMAC_SECRET` exclusivo com pelo menos 32 bytes de entropia.
- Não exponha a porta `8080` diretamente na internet pública; utilize VPN ou proxy reverso interno com HTTPS (TLS).
- Consulte [`docs/seguranca.md`](docs/seguranca.md) para detalhes da arquitetura de segurança e limitações conhecidas.

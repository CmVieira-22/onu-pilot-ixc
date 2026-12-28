"""Tradução de erros técnicos (IXC / OLT) em mensagens seguras para o Telegram.

O grupo do Telegram é um canal de baixa confiança: técnicos de campo, terceiros e
celulares pessoais. Mensagens de erro cruas do IXC ou da OLT podem conter hostnames,
IPs, VLANs, perfis, comandos CLI e URLs internas.

Regra: o Telegram recebe apenas um texto fixo, escolhido por categoria. O erro
original continua disponível para o operador no painel e na trilha de auditoria.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any, List, Pattern


@dataclass(frozen=True)
class CategoriaErro:
    codigo: str
    padrao: Pattern[str]
    mensagem_tecnico: str
    acao_operador: str


_CATEGORIAS: List[CategoriaErro] = [
    CategoriaErro(
        "TIMEOUT_CONEXAO",
        re.compile(r"timeout|timed out|tempo esgotado|connection (refused|reset|error)|"
                   r"connecterror|unreachable|inacess[ií]vel", re.I),
        "O sistema de provisionamento não respondeu a tempo.",
        "Verificar conectividade com o IXC/OLT e retomar a solicitação.",
    ),
    CategoriaErro(
        "AUTENTICACAO_API",
        re.compile(r"\b401\b|\b403\b|unauthori[sz]ed|forbidden|token inv[aá]lido|"
                   r"permiss[aã]o negada|n[aã]o autenticado", re.I),
        "Falha de permissão no sistema de provisionamento.",
        "Conferir o token do webservice IXC e as permissões do usuário da API.",
    ),
    CategoriaErro(
        "PORTA_OCUPADA",
        re.compile(r"porta.{0,30}(ocupada|em uso|j[aá] utilizada)|port.{0,20}in use", re.I),
        "A porta informada na caixa já está em uso.",
        "Confirmar CTO/porta com o técnico e selecionar outra no painel.",
    ),
    CategoriaErro(
        "ONU_NAO_ENCONTRADA",
        re.compile(r"(onu|ont|serial|gpon|mac).{0,40}(n[aã]o encontrad|not found|inexistente|"
                   r"n[aã]o localizad)", re.I),
        "O equipamento ainda não foi detectado na OLT.",
        "Pedir ao técnico para conferir serial e sinal óptico e tentar novamente.",
    ),
    CategoriaErro(
        "PARAMETRO_REDE",
        re.compile(r"vlan|perfil|profile|gemport|service-port|line-profile|srv-profile", re.I),
        "Houve um problema com os parâmetros de rede da ativação.",
        "Revisar VLAN/perfil no rules_config.json e o plano gerado.",
    ),
    CategoriaErro(
        "ORDEM_SERVICO",
        re.compile(r"\bo\.?s\.?\b|ordem de servi[cç]o|chamado|su_oss", re.I),
        "Não foi possível validar a ordem de serviço.",
        "Conferir se a O.S. está aberta e vinculada ao contrato correto.",
    ),
]

_GENERICA = CategoriaErro(
    "ERRO_INTERNO",
    re.compile(r"$^"),
    "Ocorreu um erro inesperado durante o processamento.",
    "Abrir os detalhes técnicos no painel e retomar ou corrigir a solicitação.",
)


def classificar(erro: Any) -> CategoriaErro:
    """Retorna a categoria do erro. Nunca levanta exceção."""
    texto = str(erro or "")
    for cat in _CATEGORIAS:
        if cat.padrao.search(texto):
            return cat
    return _GENERICA


def mensagem_telegram(sid: Any, erro: Any, titulo: str = "Falha ao processar a solicitação") -> str:
    """Mensagem HTML segura para o grupo do Telegram (sem conteúdo do erro original)."""
    cat = classificar(erro)
    return (
        f"⚠️ <b>{html.escape(titulo)} #{html.escape(str(sid))}</b>\n"
        f"{html.escape(cat.mensagem_tecnico)}\n"
        f"<i>A central já recebeu os detalhes técnicos. Código: {cat.codigo}</i>"
    )


def resumo_operador(erro: Any) -> dict:
    """Resumo estruturado para o painel (o erro bruto fica a cargo de quem chama)."""
    cat = classificar(erro)
    return {"categoria": cat.codigo, "acao_sugerida": cat.acao_operador}

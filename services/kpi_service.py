"""Motor analítico de KPIs Executivos, Taxonomia Inteligente de Erros e Adaptação de Técnicos.

Projetado para consulta 100% resiliente (somente leitura) sobre `bot_database.db` e
`knowledge_base.db`, alimentando a aba Admin-Only `📊 KPIs` e a exportação CSV.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from database.connection import get_db
from database.kb_connection import get_kb_db, get_kb_db_path

logger = logging.getLogger(__name__)

_SUCCESS_STATUSES: Set[str] = {
    "EXECUTADA",
    "APROVADA",
    "CONCLUIDO",
    "CONCLUIDO_MANUAL",
    "SUCESSO",
}
_REJECT_STATUSES: Set[str] = {"REJEITADA", "REJEITADO"}
_FAIL_STATUSES: Set[str] = {
    "ERRO",
    "FALHA_PARCIAL",
    "FALHOU",
    "FALHA",
    "FALHA_IXC",
    "EXCECAO",
}
_PENDING_STATUSES: Set[str] = {
    "PENDENTE",
    "PLANEJADA",
    "PROCESSANDO",
    "EM_EXECUCAO",
    "REVISAO_ASSISTIDA",
}

_SERVICOS_CANONICOS: List[Tuple[str, str]] = [
    ("instalacao", "Instalação"),
    ("troca_equipamento", "Troca de Equipamento"),
    ("mudanca_endereco", "Mudança de Endereço"),
]

_FAMILIAS_META: List[Dict[str, str]] = [
    {
        "familia": "envio_tecnico",
        "rotulo": "Envio / Padrão da Mensagem",
        "icone": "📝",
        "descricao": "Campos obrigatórios ausentes, inversão entre MAC antigo e novo ou mensagens fora do modelo do grupo.",
    },
    {
        "familia": "regras_negocio",
        "rotulo": "Travas & Regras de Negócio",
        "icone": "🛡️",
        "descricao": "Bloqueios preventivos de segurança: ausência de O.S. aberta, O.S. de outro técnico, porta ocupada ou permissão.",
    },
    {
        "familia": "infra_ixc_olt",
        "rotulo": "Infraestrutura OLT / IXC / Sinal",
        "icone": "📡",
        "descricao": "ONU não visível na OLT, falha em passos de provisionamento IXC, sinal óptico crítico/LOS, IP de bloqueio ou queda externa.",
    },
    {
        "familia": "rejeicao_operacional",
        "rotulo": "Rejeição Operacional da Central",
        "icone": "⛔",
        "descricao": "Solicitações recusadas manualmente pelo operador da central com justificativa registrada.",
    },
]

_CATALOGO_CAUSAS: Dict[str, Dict[str, str]] = {
    # 1. Envio / Padrão da Mensagem
    "CAMPOS_FALTANDO": {
        "familia": "envio_tecnico",
        "titulo": "Campos obrigatórios faltando na mensagem",
        "explicacao": "O técnico enviou a solicitação no grupo omitindo dados essenciais do serviço (ex.: CTO, Porta, MAC/GPON ou Nome/ID do cliente).",
        "acao_recomendada": "Reforçar o uso do modelo fixado no grupo e preenchimento completo de CTO, Porta e últimos 4 dígitos do GPON antes do envio.",
    },
    "ANTIGA_JA_CADASTRADA": {
        "familia": "envio_tecnico",
        "titulo": "MAC antigo informado no lugar da ONU nova",
        "explicacao": "Em uma troca ou mudança com substituição de ONT, o GPON enviado pelo técnico já consta cadastrado como equipamento antigo do cliente.",
        "acao_recomendada": "Orientar o técnico a informar em 'Mac / Instalado' o final da etiqueta da ONT NOVA e em 'Retirado' o final da ONT antiga.",
    },
    "ONU_ANTIGA_AUSENTE": {
        "familia": "envio_tecnico",
        "titulo": "ONU antiga não identificada / múltiplas fibras",
        "explicacao": "O cliente possui múltiplas fibras ou exigência de confirmação do equipamento retirado sem que o MAC antigo tenha sido informado.",
        "acao_recomendada": "Incluir a linha 'Retirado: <4 dígitos>' na mensagem de troca quando o cliente possuir mais de um equipamento no contrato.",
    },
    "FORA_DO_PADRAO": {
        "familia": "envio_tecnico",
        "titulo": "Mensagem fora do template / baixa confiança",
        "explicacao": "A formatação enviada exigiu revisão ou gerou ambiguidade na leitura automática dos rótulos.",
        "acao_recomendada": "Compartilhar o template oficial copiado da aba Templates ou aprovar sinônimos recorrentes na Base de Conhecimento.",
    },
    # 2. Travas & Regras de Negócio
    "SEM_OS_ABERTA": {
        "familia": "regras_negocio",
        "titulo": "Cliente sem O.S. aberta na agenda",
        "explicacao": "A trava de segurança consultou o IXC e não encontrou Ordem de Serviço aberta/agendada/em execução para o titular informado.",
        "acao_recomendada": "Verificar se a O.S. já foi aberta/encaminhada no IXC ou enviar o ID numérico do cadastro no topo da mensagem para evitar homônimos.",
    },
    "OS_OUTRO_TECNICO": {
        "familia": "regras_negocio",
        "titulo": "O.S. atribuída a outro técnico no IXC",
        "explicacao": "Existe O.S. aberta para o cliente, porém vinculada na agenda a outro colaborador diferente de quem enviou no Telegram.",
        "acao_recomendada": "Atualizar o técnico responsável pelo encaminhamento da O.S. no IXC antes de solicitar o provisionamento (apoio em dupla).",
    },
    "MULTIPLOS_CONTRATOS": {
        "familia": "regras_negocio",
        "titulo": "Múltiplos clientes homônimos ou múltiplos contratos",
        "explicacao": "Foram localizados homônimos ou mais de um contrato ativo/pré-contrato para o mesmo titular, exigindo validação explícita.",
        "acao_recomendada": "Informar o ID do cliente na 1ª linha da mensagem no Telegram e validar no painel qual contrato pertence ao endereço atendido.",
    },
    "PORTA_OCUPADA": {
        "familia": "regras_negocio",
        "titulo": "Porta FTTH ocupada por outro cliente na CTO",
        "explicacao": "A caixa/porta informada já possui vínculo no IXC com login/contrato de outro assinante.",
        "acao_recomendada": "Confirmar fisicamente a porta utilizada na CTO e auditar cadastros antigos/desconectados na caixa de atendimento no IXC.",
    },
    "TECNICO_SEM_PERMISSAO": {
        "familia": "regras_negocio",
        "titulo": "Técnico sem vínculo ou permissão ativa",
        "explicacao": "Mensagem enviada por colaborador ainda não vinculado no bot ou sem permissão liberada na aba Colaboradores.",
        "acao_recomendada": "Vincular o Telegram do técnico e habilitar a permissão na aba Colaboradores do painel.",
    },
    # 3. Infraestrutura OLT / IXC / Sinal
    "ONU_NAO_LOCALIZADA_OLT": {
        "familia": "infra_ixc_olt",
        "titulo": "MAC/GPON não localizado para autorização na OLT",
        "explicacao": "Após atualizar a lista de ONUs não autorizadas no IXC, nenhuma ONT com o final informado apareceu visível nos transmissores.",
        "acao_recomendada": "Conferir cordão óptico/conector APC, aguardar o LED PON piscar e confirmar os 4 últimos caracteres hexadecimais do GPON.",
    },
    "FALHA_PROVISIONAMENTO_OLT": {
        "familia": "infra_ixc_olt",
        "titulo": "Falha na gravação IXC ou autorização na OLT",
        "explicacao": "Um passo transacional do plano RPA (gravação de fibra, desautorização, ativação ou comando na OLT) retornou erro ou timeout.",
        "acao_recomendada": "Inspecionar o detalhe do passo com falha no card, verificar ocupação da OLT ('system is busy') e acionar 'Retomar do ponto de falha'.",
    },
    "SINAL_OPTICO_CRITICO": {
        "familia": "infra_ixc_olt",
        "titulo": "Sinal óptico crítico (RX fora da faixa) ou LOS/Offline",
        "explicacao": "A leitura pós-autorização apontou atenuação excessiva (pior que -27 dBm), saturação ou estado offline/LOS na OLT.",
        "acao_recomendada": "Revisar fusão, limpeza de conectores, curvatura do drop e potência na porta da CTO antes da saída do técnico do local.",
    },
    "IP_BLOQUEIO_CONTRATO": {
        "familia": "infra_ixc_olt",
        "titulo": "Cliente autenticou com IP de bloqueio / pendência contratual",
        "explicacao": "A ONT subiu na OLT, mas o concentrador entregou faixa de bloqueio/aviso ou o contrato encontra-se bloqueado/inativo.",
        "acao_recomendada": "Verificar status financeiro/liberação comercial do contrato e desconectar sessão no RADIUS após regularização.",
    },
    "QUEDA_CONEXAO_EXTERNA": {
        "familia": "infra_ixc_olt",
        "titulo": "Indisponibilidade temporária IXC ou Telegram",
        "explicacao": "Falha de rede, timeout HTTP ou instabilidade na API Webservice do IXC / servidores do Telegram.",
        "acao_recomendada": "Verificar conectividade e latência do link do servidor com o IXC e validar token/permissões da API.",
    },
    # 4. Rejeição Operacional da Central
    "REJEICAO_DUPLICIDADE": {
        "familia": "rejeicao_operacional",
        "titulo": "Solicitação rejeitada por duplicidade / reenvio",
        "explicacao": "O operador recusou o card porque o mesmo atendimento já havia sido enviado ou processado em outra mensagem.",
        "acao_recomendada": "Orientar a equipe de campo a aguardar a resposta da solicitação aberta ou editar/complementar sem abrir pedidos repetidos.",
    },
    "REJEICAO_DIVERGENCIA_CADASTRO": {
        "familia": "rejeicao_operacional",
        "titulo": "Rejeitada por divergência de dados / cadastro",
        "explicacao": "O operador identificou inconsistência entre os dados enviados pelo técnico (cliente, CTO, porta, MAC) e o cenário no IXC.",
        "acao_recomendada": "Alinhar conferência de etiqueta GPON, número da CTO/porta e titular da O.S. antes do disparo no grupo.",
    },
    "REJEICAO_CANCELAMENTO_CLIENTE": {
        "familia": "rejeicao_operacional",
        "titulo": "Atendimento cancelado / reagendado em campo",
        "explicacao": "O atendimento foi suspenso por inviabilidade técnica, ausência do assinante ou reagendamento comercial.",
        "acao_recomendada": "Registrar motivo na O.S. no IXC para reagendamento ou tratamento pela equipe de rede/comercial.",
    },
    "REJEICAO_MANUAL_COP": {
        "familia": "rejeicao_operacional",
        "titulo": "Rejeição manual registrada pelo operador da central",
        "explicacao": "A solicitação foi recusada manualmente durante a conferência operacional no painel.",
        "acao_recomendada": "Revisar o motivo informado pelo operador no histórico e padronizar tratativas recorrentes via Revisão Assistida.",
    },
}


def _parse_json_dict(val: Any) -> Dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _parse_dt(val: Any) -> Optional[datetime]:
    """Converte timestamps SQLite/ISO para `datetime` naive (base UTC/comparável)."""
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is not None:
            return val.astimezone(timezone.utc).replace(tzinfo=None)
        return val
    s = str(val).strip()
    if not s:
        return None
    s_norm = s.replace("T", " ")
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1].strip()
    # Remove sufixo de offset ex: +00:00 ou -03:00 mantendo horário comparável
    m_tz = re.match(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s*([+-]\d{2}):?(\d{2})$", s_norm)
    if m_tz:
        base_str, hh_off, mm_off = m_tz.group(1), int(m_tz.group(2)), int(m_tz.group(3))
        try:
            dt_local = datetime.fromisoformat(base_str)
            sign = 1 if hh_off >= 0 else -1
            offset = timedelta(hours=abs(hh_off), minutes=mm_off) * sign
            return dt_local - offset
        except ValueError:
            pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(s_norm, fmt)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _parse_date_ymd(val: Optional[str]) -> Optional[date]:
    s = (val or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _resolver_janela_periodo(
    periodo: Optional[str],
    data_inicio: Optional[str],
    data_fim: Optional[str],
) -> Tuple[str, Optional[datetime], Optional[datetime], Optional[str], Optional[str]]:
    """Retorna `(periodo_efetivo, dt_inicio, dt_fim, data_inicio_norm, data_fim_norm)`."""
    di_date = _parse_date_ymd(data_inicio)
    df_date = _parse_date_ymd(data_fim)
    if di_date and df_date and di_date > df_date:
        di_date, df_date = df_date, di_date

    p_raw = (periodo or "30d").strip().lower()
    hoje_utc = datetime.now(timezone.utc).date()
    hoje_local = datetime.now().date()
    dia_min_hoje = min(hoje_utc, hoje_local)
    dia_max_hoje = max(hoje_utc, hoje_local)

    if di_date or df_date:
        dt_start = datetime.combine(di_date, time.min) if di_date else None
        dt_end = datetime.combine(df_date, time.max) if df_date else None
        p_out = p_raw if p_raw in ("custom", "personalizado") else "personalizado"
        return (
            p_out,
            dt_start,
            dt_end,
            di_date.isoformat() if di_date else None,
            df_date.isoformat() if df_date else None,
        )

    if p_raw == "hoje":
        return (
            "hoje",
            datetime.combine(dia_min_hoje, time.min),
            datetime.combine(dia_max_hoje, time.max),
            None,
            None,
        )
    if p_raw in ("7d", "7"):
        return (
            "7d",
            datetime.combine(dia_min_hoje - timedelta(days=6), time.min),
            None,
            None,
            None,
        )
    if p_raw in ("90d", "90"):
        return (
            "90d",
            datetime.combine(dia_min_hoje - timedelta(days=89), time.min),
            None,
            None,
            None,
        )
    if p_raw in ("tudo", "all", "todos"):
        return ("tudo", None, None, None, None)

    # Default: 30d
    return (
        "30d",
        datetime.combine(dia_min_hoje - timedelta(days=29), time.min),
        None,
        None,
        None,
    )


def _dentro_da_janela(
    ts_raw: Any,
    dt_start: Optional[datetime],
    dt_end: Optional[datetime],
) -> bool:
    if dt_start is None and dt_end is None:
        return True
    dt = _parse_dt(ts_raw)
    if dt is None:
        return False
    if dt_start is not None and dt < dt_start:
        return False
    if dt_end is not None and dt > dt_end:
        return False
    return True


def _extrair_dbm(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if abs(f) > 0.001 else None
    m = re.search(r"([+-]?\d+(?:[.,]\d+)?)", str(val))
    if not m:
        return None
    try:
        f = float(m.group(1).replace(",", "."))
        return f if abs(f) > 0.001 else None
    except ValueError:
        return None


def _formatar_sla(segundos: Optional[float]) -> str:
    if segundos is None:
        return "—"
    sec_int = max(0, int(round(segundos)))
    if sec_int < 60:
        return f"{sec_int}s"
    if sec_int < 3600:
        m, s = divmod(sec_int, 60)
        return f"{m}m {s}s"
    h, rem = divmod(sec_int, 3600)
    m, _ = divmod(rem, 60)
    return f"{h}h {m}m"


def _normalizar_lista_faltando(val: Any) -> List[str]:
    if not val:
        return []
    if isinstance(val, (list, tuple)):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("[") and s.endswith("]"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                pass
        return [p.strip() for p in s.split(",") if p.strip()]
    return []


def _eh_sucesso_manual(
    sol: Dict[str, Any],
    resolucao: Dict[str, Any],
    plano: Dict[str, Any],
    extras: Dict[str, Any],
    eventos_sid: Set[str],
    modos_sid: Set[str],
) -> bool:
    st = str(sol.get("status") or "").upper()
    if st == "CONCLUIDO_MANUAL":
        return True
    if "MANUAL_CONCLUIDO" in eventos_sid or "MANUAL" in modos_sid:
        return True
    classif = str(plano.get("classificacao") or resolucao.get("classificacao") or sol.get("classificacao") or "").upper()
    if classif == "MANUAL":
        return True
    auth = str(
        extras.get("autenticacao_operador")
        or resolucao.get("autenticacao")
        or plano.get("autenticacao")
        or ""
    ).upper()
    if auth == "PPPOE":
        return True
    res_txt = str(sol.get("resultado") or "").lower()
    if "concluído manualmente" in res_txt or "concluido manualmente" in res_txt:
        return True
    return False


def _extrair_dados_opticos_solicitacao(
    resolucao: Dict[str, Any],
    passos: List[Dict[str, Any]],
) -> Tuple[Optional[float], str, str, bool]:
    """Retorna `(rx_dbm, veredito, nivel_sinal, los_ou_offline)`."""
    diag = resolucao.get("diagnostico") if isinstance(resolucao.get("diagnostico"), dict) else {}
    rx_dbm = _extrair_dbm(diag.get("sinal_rx") or diag.get("rx"))
    veredito = str(diag.get("veredito") or "").strip().upper()
    nivel_sinal = str(diag.get("nivel_sinal") or "").strip()
    run_state = str(diag.get("run_state") or "").strip().lower()
    erro_diag = str(diag.get("erro") or "").lower()

    los_ou_offline = run_state == "offline" or any(
        k in erro_diag for k in ("los", "sem confirmação de sinal", "sem sinal", "offline", "dyinggasp")
    )

    for p in passos:
        cod = str(p.get("codigo") or "").upper()
        dep = _parse_json_dict(p.get("depois_json") or p.get("depois"))
        det = str(p.get("detalhe") or "")
        if rx_dbm is None:
            rx_dbm = _extrair_dbm(dep.get("sinal_rx") or dep.get("rx"))
            if rx_dbm is None and det:
                m_rx = re.search(r"rx\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)", det, re.I)
                if m_rx:
                    rx_dbm = _extrair_dbm(m_rx.group(1))
        if not nivel_sinal and dep.get("nivel_sinal"):
            nivel_sinal = str(dep.get("nivel_sinal"))
        if cod == "VALIDAR_POTENCIA":
            det_low = det.lower()
            if str(dep.get("run_state") or "").strip().lower() == "offline":
                los_ou_offline = True
            if str(p.get("status") or "").upper() == "FALHOU" or any(
                k in det_low for k in ("los", "sem confirmação de sinal", "sem sinal", "offline")
            ):
                los_ou_offline = True

    return rx_dbm, veredito, nivel_sinal, los_ou_offline


def _categorizar_motivo_rejeicao(motivo_bruto: str) -> str:
    m = (motivo_bruto or "").strip().lower()
    if any(k in m for k in ("duplic", "repetid", "reenvi", "já atend", "ja atend", "já feit", "ja feit")):
        return "REJEICAO_DUPLICIDADE"
    if any(k in m for k in ("cancel", "desist", "reagend", "ausent", "inviab", "chuva")):
        return "REJEICAO_CANCELAMENTO_CLIENTE"
    if any(k in m for k in ("diverg", "errad", "incorret", "cadastr", "titular", "cpf", "contrato", "porta", "cto", "mac")):
        return "REJEICAO_DIVERGENCIA_CADASTRO"
    return "REJEICAO_MANUAL_COP"


def _registrar_incidente(
    ocorrencias_lista: List[Dict[str, Any]],
    vistos_sid_cod: Set[Tuple[Optional[int], str]],
    *,
    codigo: str,
    solicitacao_id: Optional[int],
    data_hora: str,
    tecnico: str,
    cliente: str,
    tipo: str,
    status: str,
    detalhe_bruto: str,
) -> None:
    if solicitacao_id is not None:
        chave = (solicitacao_id, codigo)
        if chave in vistos_sid_cod:
            return
        vistos_sid_cod.add(chave)

    meta = _CATALOGO_CAUSAS.get(codigo) or _CATALOGO_CAUSAS["REJEICAO_MANUAL_COP"]
    ocorrencias_lista.append(
        {
            "solicitacao_id": solicitacao_id,
            "data_hora": data_hora or "",
            "tecnico": tecnico or "—",
            "cliente": cliente or "—",
            "tipo": tipo or "—",
            "status": status or "—",
            "familia": meta["familia"],
            "codigo": codigo,
            "titulo_amigavel": meta["titulo"],
            "detalhe_bruto": (detalhe_bruto or meta["titulo"])[:280],
            "causa_raiz": meta["explicacao"],
            "acao_recomendada": meta["acao_recomendada"],
        }
    )


def _diagnosticar_orientacao_tecnico(
    desvios: Dict[str, int],
    campos_omitidos_freq: Dict[str, int],
    nivel: str,
) -> Tuple[str, str]:
    total_desvios = sum(desvios.values())
    if total_desvios == 0:
        return (
            "Nenhum desvio recorrente",
            "Excelente adesão ao padrão operacional e boa qualidade óptica. Manter como referência positiva para a equipe.",
        )

    # Prioriza causas técnicas e de preenchimento acionáveis antes de rejeição genérica
    prioridade = [
        "omissao_campos",
        "inversao_mac",
        "onu_antiga_ausente",
        "sem_os_ou_agenda",
        "porta_ocupada",
        "sinal_alerta",
        "typos_fuzzy",
        "rejeicoes",
    ]
    principal_chave = max(
        prioridade,
        key=lambda k: (desvios.get(k, 0), -prioridade.index(k)),
    )

    if principal_chave == "omissao_campos":
        tem_cto_porta = (campos_omitidos_freq.get("cto", 0) + campos_omitidos_freq.get("porta", 0)) > 0
        tem_mac = campos_omitidos_freq.get("mac4", 0) > 0
        if tem_cto_porta:
            return (
                "Omissão de CTO/Porta",
                "Orientar conferência e envio obrigatório de CTO e Porta FTTH junto ao nome/ID antes de acionar a central.",
            )
        if tem_mac:
            return (
                "Omissão do MAC/GPON",
                "Lembrar de informar os 4 últimos caracteres hexadecimais do GPON da ONT instalada em toda solicitação.",
            )
        return (
            "Campos obrigatórios ausentes",
            "Fixar o template padrão no celular do técnico para evitar envios incompletos ou Revisão Assistida.",
        )

    if principal_chave == "inversao_mac":
        return (
            "Envio de MAC antigo",
            "Reforçar distinção nas trocas: 'Mac/Instalado' deve trazer a ONT nova e 'Retirado' a ONT antiga do cliente.",
        )

    if principal_chave == "onu_antiga_ausente":
        return (
            "ONU retirada não informada",
            "Em clientes com mais de uma fibra ativa, orientar o envio explícito do final GPON do equipamento retirado.",
        )

    if principal_chave == "sem_os_ou_agenda":
        return (
            "Solicitação sem O.S. na agenda",
            "Alinhar com o despacho para que a O.S. esteja encaminhada ao técnico correto e incluir o ID do cliente no topo.",
        )

    if principal_chave == "porta_ocupada":
        return (
            "Porta FTTH divergente/ocupada",
            "Orientar validação visual da etiqueta/porta na CTO antes de conectar o drop para evitar conflito com cliente ativo.",
        )

    if principal_chave == "sinal_alerta":
        return (
            "Sinal RX em alerta/crítico",
            "Acompanhar limpeza de conectores APC, qualidade da conectorização/fusão e acomodação do drop na caixa.",
        )

    if principal_chave == "typos_fuzzy":
        if nivel == "excelente":
            return (
                "Pequenas variações de rótulo (absorvidas)",
                "Boa performance geral; pequenos erros de digitação já foram absorvidos automaticamente pelo parser.",
            )
        return (
            "Typos frequentes em rótulos",
            "Incentivar uso de mensagem-modelo salva (atalho rápido) para padronizar rótulos CTO, Porta, Mac e Taxa.",
        )

    return (
        "Rejeições operacionais da central",
        "Revisar com o técnico os motivos das últimas recusas no histórico para alinhar conferência antes do envio.",
    )


def _carregar_rotulos_servicos() -> Dict[str, str]:
    rotulos = dict(_SERVICOS_CANONICOS)
    try:
        from services.templates import load_config

        cfg = load_config()
        if isinstance(cfg, dict):
            for k, v in cfg.items():
                if isinstance(v, dict) and v.get("rotulo"):
                    rotulos[str(k)] = str(v["rotulo"])
    except Exception:
        pass
    return rotulos


async def _ler_dados_banco_principal() -> Tuple[
    List[Dict[str, Any]],
    Dict[int, List[Dict[str, Any]]],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
]:
    solicitacoes: List[Dict[str, Any]] = []
    passos_por_sid: Dict[int, List[Dict[str, Any]]] = {}
    auditoria: List[Dict[str, Any]] = []
    mensagens: List[Dict[str, Any]] = []
    colaboradores: List[Dict[str, Any]] = []

    try:
        async with get_db() as conn:
            cur_tbl = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tabelas = {str(r["name"]) for r in await cur_tbl.fetchall()}

            if "solicitacoes" in tabelas:
                cur_s = await conn.execute("SELECT * FROM solicitacoes ORDER BY id DESC")
                for r in await cur_s.fetchall():
                    d = dict(r)
                    d["resolucao"] = _parse_json_dict(d.get("resolucao"))
                    d["extras"] = _parse_json_dict(d.get("extras"))
                    d["plano"] = _parse_json_dict(d.get("plano"))
                    solicitacoes.append(d)

            if "solicitacao_passos" in tabelas:
                cur_p = await conn.execute(
                    "SELECT * FROM solicitacao_passos ORDER BY solicitacao_id DESC, ordem ASC, id ASC"
                )
                for r in await cur_p.fetchall():
                    dp = dict(r)
                    sid = int(dp["solicitacao_id"])
                    passos_por_sid.setdefault(sid, []).append(dp)

            if "auditoria" in tabelas:
                cur_a = await conn.execute("SELECT * FROM auditoria ORDER BY id DESC")
                auditoria = [dict(r) for r in await cur_a.fetchall()]

            if "mensagens_grupo" in tabelas:
                cur_m = await conn.execute("SELECT id, criado_em, autor, eh_onu FROM mensagens_grupo")
                mensagens = [dict(r) for r in await cur_m.fetchall()]

            if "colaboradores" in tabelas:
                cur_c = await conn.execute("SELECT * FROM colaboradores")
                colaboradores = [dict(r) for r in await cur_c.fetchall()]
    except Exception:
        logger.exception("Erro ao consultar bot_database.db para cálculo de KPIs")

    return solicitacoes, passos_por_sid, auditoria, mensagens, colaboradores


async def _ler_metricas_kb() -> Tuple[int, int, int, List[Dict[str, Any]]]:
    regras_ativas = 0
    usos_regras = 0
    amostras_pendentes = 0
    top_regras: List[Dict[str, Any]] = []

    try:
        kb_path = get_kb_db_path()
        if not kb_path.exists():
            return 0, 0, 0, []
        async with get_kb_db() as kb_conn:
            cur_tbl = await kb_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tabelas_kb = {str(r["name"]) for r in await cur_tbl.fetchall()}

            if "kb_regras" in tabelas_kb:
                cur_r = await kb_conn.execute(
                    "SELECT COUNT(*) AS qtd, COALESCE(SUM(usos), 0) AS soma_usos FROM kb_regras WHERE ativa = 1"
                )
                row_r = await cur_r.fetchone()
                if row_r:
                    regras_ativas = int(row_r["qtd"] or 0)
                    usos_regras = int(row_r["soma_usos"] or 0)

                cur_top = await kb_conn.execute(
                    """
                    SELECT id, tipo_regra, origem, destino, usos, correcoes_apos_uso
                    FROM kb_regras
                    WHERE ativa = 1
                    ORDER BY usos DESC, id DESC
                    LIMIT 5
                    """
                )
                for tr in await cur_top.fetchall():
                    top_regras.append(
                        {
                            "id": int(tr["id"]),
                            "tipo_regra": str(tr["tipo_regra"] or ""),
                            "origem": str(tr["origem"] or ""),
                            "destino": str(tr["destino"] or ""),
                            "usos": int(tr["usos"] or 0),
                            "correcoes_apos_uso": int(tr["correcoes_apos_uso"] or 0),
                        }
                    )

            if "kb_amostras" in tabelas_kb:
                cur_am = await kb_conn.execute(
                    "SELECT COUNT(*) AS qtd FROM kb_amostras WHERE status = 'PENDENTE'"
                )
                row_am = await cur_am.fetchone()
                if row_am:
                    amostras_pendentes = int(row_am["qtd"] or 0)
    except Exception:
        logger.debug("Base de Conhecimento ausente ou indisponível ao calcular KPIs", exc_info=True)

    return regras_ativas, usos_regras, amostras_pendentes, top_regras


async def calcular_dashboard_kpis(
    periodo: str = "30d",
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    tecnico: Optional[str] = None,
    tipo: Optional[str] = None,
) -> Dict[str, Any]:
    """Calcula todos os indicadores executivos, taxonomia de erros e adaptação de técnicos."""
    gerado_em = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    periodo_efetivo, dt_start, dt_end, di_norm, df_norm = _resolver_janela_periodo(
        periodo, data_inicio, data_fim
    )
    tecnico_clean = (tecnico or "").strip() or None
    tecnico_norm = tecnico_clean.lower() if tecnico_clean else None
    tipo_clean = (tipo or "").strip().lower() or None

    rotulos_servicos = _carregar_rotulos_servicos()
    rotulo_tipo_filtro = rotulos_servicos.get(tipo_clean, "").lower() if tipo_clean else ""

    solicitacoes_all, passos_por_sid, auditoria_all, mensagens_all, colaboradores_all = (
        await _ler_dados_banco_principal()
    )

    # Indexa solicitações por ID e eventos de auditoria por solicitacao_id
    sol_por_id: Dict[int, Dict[str, Any]] = {int(s["id"]): s for s in solicitacoes_all if s.get("id") is not None}
    eventos_por_sid: Dict[int, Set[str]] = {}
    modos_por_sid: Dict[int, Set[str]] = {}
    for a in auditoria_all:
        sid_a = a.get("solicitacao_id")
        if sid_a is not None:
            sid_int = int(sid_a)
            ev = str(a.get("evento") or "").upper()
            if ev:
                eventos_por_sid.setdefault(sid_int, set()).add(ev)
            md = str(a.get("modo") or "").upper()
            if md:
                modos_por_sid.setdefault(sid_int, set()).add(md)

    # 1) Filtra por janela de datas e tipo ANTES do filtro de técnico para compor `tecnicos_disponiveis`
    sols_periodo_tipo: List[Dict[str, Any]] = []
    nomes_tecnicos_map: Dict[str, str] = {}

    for col in colaboradores_all:
        if col.get("permissao") and col.get("nome"):
            nm_c = str(col["nome"]).strip()
            if nm_c:
                nomes_tecnicos_map.setdefault(nm_c.lower(), nm_c)

    for s in solicitacoes_all:
        if not _dentro_da_janela(s.get("criado_em"), dt_start, dt_end):
            continue
        s_tipo = str(s.get("tipo") or "instalacao").strip().lower()
        if tipo_clean and s_tipo != tipo_clean:
            continue
        sols_periodo_tipo.append(s)
        nm_t = str(s.get("tecnico_nome") or "").strip()
        if nm_t:
            nomes_tecnicos_map[nm_t.lower()] = nm_t

    for a in auditoria_all:
        if not _dentro_da_janela(a.get("criado_em"), dt_start, dt_end):
            continue
        if str(a.get("evento") or "").upper() in ("INCOMPLETA", "NEGADO"):
            ator_a = str(a.get("ator") or "").strip()
            if ator_a and ator_a.lower() not in ("sistema", "admin", "operador"):
                nomes_tecnicos_map.setdefault(ator_a.lower(), ator_a)

    tecnicos_disponiveis = sorted(nomes_tecnicos_map.values(), key=lambda x: x.lower())

    # 2) Aplica filtro opcional de técnico
    if tecnico_norm:
        solicitacoes = [
            s
            for s in sols_periodo_tipo
            if str(s.get("tecnico_nome") or "").strip().lower() == tecnico_norm
        ]
    else:
        solicitacoes = sols_periodo_tipo

    sids_filtrados = {int(s["id"]) for s in solicitacoes}

    auditoria_filtrada: List[Dict[str, Any]] = []
    for a in auditoria_all:
        if not _dentro_da_janela(a.get("criado_em"), dt_start, dt_end):
            continue
        sid_a = a.get("solicitacao_id")
        if sid_a is not None:
            if int(sid_a) not in sids_filtrados:
                continue
        else:
            ev_up = str(a.get("evento") or "").upper()
            ator_low = str(a.get("ator") or "").strip().lower()
            det_low = str(a.get("detalhe") or "").lower()
            if tecnico_norm:
                if ev_up in ("INCOMPLETA", "NEGADO"):
                    if ator_low != tecnico_norm:
                        continue
                else:
                    # Eventos globais de infraestrutura (ex.: FALHA_CONEXAO_IXC) sem solicitacao_id
                    if not ev_up.startswith("FALHA_CONEXAO_") and ator_low != tecnico_norm:
                        continue
            if tipo_clean and ev_up in ("INCOMPLETA", "NEGADO"):
                if rotulo_tipo_filtro and rotulo_tipo_filtro not in det_low and tipo_clean not in det_low:
                    continue
        auditoria_filtrada.append(a)

    mensagens_filtradas = [
        m
        for m in mensagens_all
        if _dentro_da_janela(m.get("criado_em"), dt_start, dt_end)
        and (not tecnico_norm or str(m.get("autor") or "").strip().lower() == tecnico_norm)
    ]

    # 3) Resumo Executivo, Funil de Qualidade, Por Serviço, Tendência Diária, Erros e Adaptação
    total_solicitacoes = len(solicitacoes)
    sucessos = 0
    sucessos_automaticos = 0
    sucessos_manuais = 0
    rejeitadas = 0
    falhas = 0
    pendentes = 0
    zero_touch_count = 0
    slas_segundos: List[float] = []

    total_com_diagnostico_optico = 0
    opticos_ok = 0

    perfeitas_primeira = 0
    corrigidas_fuzzy = 0
    revisao_assistida_cnt = 0
    corrigidas_operador_cnt = 0

    por_servico_acc: Dict[str, Dict[str, Any]] = {}
    for cod_srv, rot_srv in _SERVICOS_CANONICOS:
        por_servico_acc[cod_srv] = {
            "tipo": cod_srv,
            "rotulo": rotulos_servicos.get(cod_srv, rot_srv),
            "total": 0,
            "sucessos": 0,
            "rejeitadas": 0,
            "falhas": 0,
            "pendentes": 0,
            "taxa_sucesso_pct": 0.0,
        }

    tendencia_acc: Dict[str, Dict[str, int]] = {}
    ocorrencias_erros: List[Dict[str, Any]] = []
    vistos_sid_cod: Set[Tuple[Optional[int], str]] = set()

    # Acumuladores por técnico
    tec_stats: Dict[str, Dict[str, Any]] = {}

    def _get_tec_bucket(nome_tec: str) -> Dict[str, Any]:
        nome_limpo = (nome_tec or "").strip() or "Não identificado"
        chave = nome_limpo.lower()
        if chave not in tec_stats:
            tec_stats[chave] = {
                "tecnico": nomes_tecnicos_map.get(chave, nome_limpo),
                "total_sols": 0,
                "sucessos": 0,
                "rejeitadas": 0,
                "falhas": 0,
                "envios_perfeitos": 0,
                "com_correcao_fuzzy": 0,
                "em_revisao_assistida": 0,
                "corrigidos_operador": 0,
                "incompletas_grupo": 0,
                "soma_pesos": 0.0,
                "rxs": [],
                "alertas_opticos": 0,
                "desvios": {
                    "omissao_campos": 0,
                    "inversao_mac": 0,
                    "onu_antiga_ausente": 0,
                    "sem_os_ou_agenda": 0,
                    "porta_ocupada": 0,
                    "sinal_alerta": 0,
                    "typos_fuzzy": 0,
                    "rejeicoes": 0,
                },
                "campos_omitidos": {},
            }
        return tec_stats[chave]

    for s in solicitacoes:
        sid = int(s["id"])
        st = str(s.get("status") or "PENDENTE").strip().upper()
        s_tipo = str(s.get("tipo") or "instalacao").strip().lower()
        tec_nome = str(s.get("tecnico_nome") or "Não identificado").strip() or "Não identificado"
        cli_nome = str(s.get("nome_cliente") or "—").strip() or "—"
        ts_str = str(s.get("decidido_em") or s.get("criado_em") or "")
        dt_criado = _parse_dt(s.get("criado_em"))
        dt_decidido = _parse_dt(s.get("decidido_em"))
        dia_chave = (
            dt_criado.strftime("%Y-%m-%d")
            if dt_criado
            else (str(s.get("criado_em") or "")[:10] or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        )

        res = s["resolucao"] if isinstance(s.get("resolucao"), dict) else {}
        plano = (
            res.get("plano")
            if isinstance(res.get("plano"), dict) and res.get("plano")
            else (s["plano"] if isinstance(s.get("plano"), dict) else {})
        )
        extras = s["extras"] if isinstance(s.get("extras"), dict) else {}
        passos_sid = passos_por_sid.get(sid) or (
            plano.get("passos") if isinstance(plano.get("passos"), list) else []
        )
        evs_sid = eventos_por_sid.get(sid, set())
        mds_sid = modos_por_sid.get(sid, set())

        if s_tipo not in por_servico_acc:
            por_servico_acc[s_tipo] = {
                "tipo": s_tipo,
                "rotulo": rotulos_servicos.get(s_tipo, s_tipo),
                "total": 0,
                "sucessos": 0,
                "rejeitadas": 0,
                "falhas": 0,
                "pendentes": 0,
                "taxa_sucesso_pct": 0.0,
            }
        srv_b = por_servico_acc[s_tipo]
        srv_b["total"] += 1

        dia_b = tendencia_acc.setdefault(
            dia_chave,
            {"data": dia_chave, "sucessos": 0, "rejeitadas": 0, "falhas": 0, "pendentes": 0, "total": 0},
        )
        dia_b["total"] += 1

        tb = _get_tec_bucket(tec_nome)
        tb["total_sols"] += 1

        eh_sucesso = st in _SUCCESS_STATUSES
        eh_rejeitada = st in _REJECT_STATUSES
        eh_falha = st in _FAIL_STATUSES

        if eh_sucesso:
            sucessos += 1
            srv_b["sucessos"] += 1
            dia_b["sucessos"] += 1
            tb["sucessos"] += 1
            if _eh_sucesso_manual(s, res, plano, extras, evs_sid, mds_sid):
                sucessos_manuais += 1
            else:
                sucessos_automaticos += 1
        elif eh_rejeitada:
            rejeitadas += 1
            srv_b["rejeitadas"] += 1
            dia_b["rejeitadas"] += 1
            tb["rejeitadas"] += 1
            tb["desvios"]["rejeicoes"] += 1
        elif eh_falha:
            falhas += 1
            srv_b["falhas"] += 1
            dia_b["falhas"] += 1
            tb["falhas"] += 1
        else:
            pendentes += 1
            srv_b["pendentes"] += 1
            dia_b["pendentes"] += 1

        # SLA para solicitações decididas
        if (eh_sucesso or eh_rejeitada or eh_falha) and dt_criado and dt_decidido:
            delta_s = (dt_decidido - dt_criado).total_seconds()
            if delta_s >= 0:
                slas_segundos.append(delta_s)

        # Qualidade da mensagem / Funil / Zero-Touch
        faltando_lista = _normalizar_lista_faltando(extras.get("campos_faltando_msg"))
        teve_revisao = (
            str(extras.get("revisao_assistida") or "").strip().lower() in ("1", "true", "sim")
            or bool(faltando_lista)
            or ("REVISAO_ASSISTIDA" in evs_sid)
        )
        teve_correcao_op = "CORRIGIR_DADOS_SOLICITACAO" in evs_sid
        correcoes_p = extras.get("correcoes_parser")
        conf_p = extras.get("confianca_parser")
        conf_menor_1 = False
        if conf_p is not None:
            try:
                conf_menor_1 = float(conf_p) < 0.999
            except (TypeError, ValueError):
                conf_menor_1 = False
        teve_fuzzy = (isinstance(correcoes_p, list) and len(correcoes_p) > 0) or conf_menor_1

        if teve_revisao:
            revisao_assistida_cnt += 1
            tb["em_revisao_assistida"] += 1
            tb["desvios"]["omissao_campos"] += 1
            for cmp_f in faltando_lista:
                tb["campos_omitidos"][cmp_f.lower()] = tb["campos_omitidos"].get(cmp_f.lower(), 0) + 1
        if teve_correcao_op:
            corrigidas_operador_cnt += 1
            tb["corrigidos_operador"] += 1
        if teve_fuzzy:
            corrigidas_fuzzy += 1
            tb["com_correcao_fuzzy"] += 1
            tb["desvios"]["typos_fuzzy"] += 1
        if not teve_revisao and not teve_correcao_op and not teve_fuzzy:
            perfeitas_primeira += 1

        if eh_sucesso and not teve_revisao and not teve_correcao_op:
            zero_touch_count += 1

        # Diagnóstico óptico
        rx_dbm, veredito_opt, nivel_sinal, los_ou_offline = _extrair_dados_opticos_solicitacao(
            res, passos_sid
        )
        if rx_dbm is not None:
            total_com_diagnostico_optico += 1
            tb["rxs"].append(rx_dbm)
            veredito_ok = (veredito_opt == "OK") if veredito_opt else (not los_ou_offline)
            if (-25.0 < rx_dbm <= -8.0) and veredito_ok and not los_ou_offline:
                opticos_ok += 1
            if rx_dbm < -23.0 or rx_dbm > -8.0 or los_ou_offline:
                tb["alertas_opticos"] += 1
                tb["desvios"]["sinal_alerta"] += 1
        elif los_ou_offline:
            tb["alertas_opticos"] += 1
            tb["desvios"]["sinal_alerta"] += 1

        # Taxonomia Inteligente de Erros nesta solicitação
        alertas_res = [str(a) for a in (res.get("alertas") or []) if a]
        for al_pl in (plano.get("alertas") or []):
            if al_pl and str(al_pl) not in alertas_res:
                alertas_res.append(str(al_pl))
        alertas_joined = " | ".join(alertas_res)
        alertas_low = alertas_joined.lower()

        papel_mac = str(res.get("papel_mac") or plano.get("papel_mac") or "").upper()
        onu_antiga_orig = str(plano.get("onu_antiga_origem") or "").lower()
        val_os = res.get("validacao_os") if isinstance(res.get("validacao_os"), dict) else {}
        status_os = str(val_os.get("status") or "").upper()
        ctx_plano = res.get("contexto_plano") if isinstance(res.get("contexto_plano"), dict) else {}
        ocupante = (
            ctx_plano.get("ocupante")
            if isinstance(ctx_plano.get("ocupante"), dict)
            else (plano.get("ocupante") if isinstance(plano.get("ocupante"), dict) else {})
        )
        diag_obj = res.get("diagnostico") if isinstance(res.get("diagnostico"), dict) else {}

        # (A) Família 1: envio_tecnico
        if teve_revisao:
            det_falt = (
                f"Campos ausentes na mensagem original: {', '.join(faltando_lista)}"
                if faltando_lista
                else "Solicitação encaminhada para Revisão Assistida por campos ausentes."
            )
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="CAMPOS_FALTANDO",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=det_falt,
            )

        teve_inversao_mac = (
            papel_mac == "ANTIGA_JA_CADASTRADA"
            or "antiga_ja_cadastrada" in alertas_low
            or "pertence à onu antiga" in alertas_low
            or "pertence a onu antiga" in alertas_low
            or "inversão de gpon" in alertas_low
            or "possível inversão" in alertas_low
        )
        if teve_inversao_mac:
            tb["desvios"]["inversao_mac"] += 1
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="ANTIGA_JA_CADASTRADA",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=alertas_joined or f"GPON {s.get('mac4') or ''} já cadastrado como ONU antiga do cliente.",
            )

        if onu_antiga_orig in ("multiplas_pendente", "escolha_obrigatoria", "exigida_telegram") or (
            "onu antiga" in alertas_low and ("ausente" in alertas_low or "não localizada" in alertas_low or "múltiplas" in alertas_low)
        ):
            tb["desvios"]["onu_antiga_ausente"] += 1
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="ONU_ANTIGA_AUSENTE",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=alertas_joined or f"Origem ONU antiga: {onu_antiga_orig}",
            )

        # Peso construtivo de adaptação desta solicitação
        if not eh_rejeitada and not teve_inversao_mac and not teve_revisao and not teve_correcao_op and not teve_fuzzy:
            tb["envios_perfeitos"] += 1
            tb["soma_pesos"] += 1.0
        elif eh_rejeitada or teve_inversao_mac:
            tb["soma_pesos"] += 0.0
        elif teve_revisao or teve_correcao_op:
            tb["soma_pesos"] += 0.45
        elif teve_fuzzy:
            tb["soma_pesos"] += 0.85

        # (B) Família 2: regras_negocio
        if (
            status_os == "SEM_OS_ABERTA"
            or "sem_os_aberta" in alertas_low
            or "nenhuma o.s. aberta" in alertas_low
            or "não encontrei cliente/o.s. aberta" in alertas_low
        ):
            tb["desvios"]["sem_os_ou_agenda"] += 1
            mot_os = "; ".join(val_os.get("motivos") or []) or alertas_joined or "Cliente sem O.S. aberta no IXC."
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="SEM_OS_ABERTA",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=mot_os,
            )

        if (
            status_os == "OS_OUTRO_TECNICO"
            or "os_outro_tecnico" in alertas_low
            or "não pertence à agenda do técnico" in alertas_low
        ):
            tb["desvios"]["sem_os_ou_agenda"] += 1
            mot_os = "; ".join(val_os.get("motivos") or []) or alertas_joined or "O.S. vinculada a outro técnico."
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="OS_OUTRO_TECNICO",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=mot_os,
            )

        if (
            status_os == "MULTIPLOS_CLIENTES_AGENDA"
            or "multiplos_clientes_agenda" in alertas_low
            or (plano.get("multiplos_contratos") and not plano.get("contrato_validado"))
            or "mais de um contrato possível" in alertas_low
        ):
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="MULTIPLOS_CONTRATOS",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=alertas_joined or "Múltiplos clientes homônimos ou contratos para desambiguar.",
            )

        porta_ocupada_flag = (
            bool(ocupante.get("ocupada"))
            or "porta_ocupada" in alertas_low
            or "porta ocupada" in alertas_low
            or ("ocupada por outro" in alertas_low)
        )
        if porta_ocupada_flag:
            tb["desvios"]["porta_ocupada"] += 1
            det_p = (
                f"Porta {s.get('porta') or '—'} ocupada (login #{ocupante.get('id_login') or '?'}, contrato #{ocupante.get('id_contrato') or '?'})"
                if ocupante.get("ocupada")
                else (alertas_joined or "Porta FTTH ocupada na CTO.")
            )
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="PORTA_OCUPADA",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=det_p,
            )

        # (C) Família 3: infra_ixc_olt
        if not eh_sucesso and (
            status_os == "MAC_NAO_LOCALIZADO"
            or (papel_mac == "NAO_ENCONTRADO" and bool(s.get("mac4")))
            or "não aparece em provedor" in alertas_low
            or "nenhuma onu com mac" in alertas_low
            or "não localizado para configuração na olt" in alertas_low
        ):
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="ONU_NAO_LOCALIZADA_OLT",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=alertas_joined or f"GPON {s.get('mac4')} não visível em fh_onu_nao_autorizadas.",
            )

        sinal_critico_flag = (
            (rx_dbm is not None and (rx_dbm < -27.0 or rx_dbm > -8.0))
            or nivel_sinal.lower().startswith(("crít", "crit"))
            or los_ou_offline
            or "sinal crítico" in alertas_low
        )
        if sinal_critico_flag:
            det_rx = (
                f"Sinal RX {rx_dbm} dBm ({nivel_sinal or 'Crítico'})"
                if rx_dbm is not None
                else (str(diag_obj.get("erro") or "") or alertas_joined or "ONT offline / LOS na validação óptica.")
            )
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="SINAL_OPTICO_CRITICO",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=det_rx,
            )

        ip_bloq_flag = (
            bool(diag_obj.get("ip_bloqueio"))
            or "ip_bloqueio" in alertas_low
            or "ip de bloqueio" in alertas_low
            or any(
                bool(_parse_json_dict(p.get("depois_json") or p.get("depois")).get("ip_bloqueio"))
                for p in passos_sid
            )
        )
        if ip_bloq_flag:
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="IP_BLOQUEIO_CONTRATO",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=f"IP de bloqueio/aviso detectado ({diag_obj.get('ip_recebido') or 'concentrador'}).",
            )

        if "erro ao consultar o ixc" in alertas_low:
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="QUEDA_CONEXAO_EXTERNA",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=alertas_joined,
            )

        passos_falhos = [
            p
            for p in passos_sid
            if str(p.get("status") or "").upper() in ("FALHOU", "BLOQUEADO", "ERRO")
        ]
        for pf in passos_falhos:
            cod_p = str(pf.get("codigo") or "PASSO_RPA").upper()
            det_p = str(pf.get("detalhe") or pf.get("titulo") or cod_p)
            if cod_p == "VALIDAR_POTENCIA" and sinal_critico_flag:
                continue
            if "porta" in cod_p.lower() and porta_ocupada_flag:
                continue
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="FALHA_PROVISIONAMENTO_OLT",
                solicitacao_id=sid,
                data_hora=str(pf.get("atualizado_em") or ts_str),
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=f"Passo {cod_p}: {det_p}",
            )

        if eh_falha and not passos_falhos and not sinal_critico_flag:
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="FALHA_PROVISIONAMENTO_OLT",
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=str(s.get("resultado") or alertas_joined or f"Solicitação finalizada com status {st}."),
            )

        # (D) Família 4: rejeicao_operacional
        if eh_rejeitada:
            motivo_rej = str(s.get("resultado") or "Sem motivo informado").strip()
            cod_rej = _categorizar_motivo_rejeicao(motivo_rej)
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo=cod_rej,
                solicitacao_id=sid,
                data_hora=ts_str,
                tecnico=tec_nome,
                cliente=cli_nome,
                tipo=s_tipo,
                status=st,
                detalhe_bruto=f"Motivo do operador ({s.get('decidido_por') or 'central'}): {motivo_rej}",
            )

    # 4) Eventos de auditoria de bloqueio pré-fila e infraestrutura (INCOMPLETA, NEGADO, FALHA_CONEXAO_*)
    incompletas_bloqueadas = 0
    for a in auditoria_filtrada:
        ev = str(a.get("evento") or "").strip().upper()
        sid_a = int(a["solicitacao_id"]) if a.get("solicitacao_id") is not None else None
        ator_a = str(a.get("ator") or "sistema").strip() or "sistema"
        det_a = str(a.get("detalhe") or "").strip()
        ts_a = str(a.get("criado_em") or "")
        sol_ref = sol_por_id.get(sid_a) if sid_a is not None else None
        cli_a = str(sol_ref.get("nome_cliente") or "—") if sol_ref else "—"
        tipo_a = str(sol_ref.get("tipo") or (tipo_clean or "—")) if sol_ref else (tipo_clean or "—")
        st_a = str(sol_ref.get("status") or ev) if sol_ref else ev

        if ev == "INCOMPLETA":
            incompletas_bloqueadas += 1
            if sid_a is None:
                tb = _get_tec_bucket(ator_a)
                tb["incompletas_grupo"] += 1
                tb["desvios"]["omissao_campos"] += 1
                for tok_f in ("cto", "porta", "mac4", "nome", "taxa"):
                    if tok_f in det_a.lower():
                        tb["campos_omitidos"][tok_f] = tb["campos_omitidos"].get(tok_f, 0) + 1
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="CAMPOS_FALTANDO",
                solicitacao_id=sid_a,
                data_hora=ts_a,
                tecnico=ator_a,
                cliente=cli_a,
                tipo=tipo_a,
                status=st_a,
                detalhe_bruto=det_a or "Mensagem incompleta bloqueada no grupo.",
            )
        elif ev == "NEGADO":
            incompletas_bloqueadas += 1
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="TECNICO_SEM_PERMISSAO",
                solicitacao_id=sid_a,
                data_hora=ts_a,
                tecnico=ator_a,
                cliente=cli_a,
                tipo=tipo_a,
                status="NEGADO",
                detalhe_bruto=det_a or "Acesso negado no grupo operacional.",
            )
        elif ev in ("FALHA_CONEXAO_IXC", "FALHA_CONEXAO_TELEGRAM") or ev.startswith("FALHA_CONEXAO_"):
            _registrar_incidente(
                ocorrencias_erros,
                vistos_sid_cod,
                codigo="QUEDA_CONEXAO_EXTERNA",
                solicitacao_id=sid_a,
                data_hora=ts_a,
                tecnico=ator_a,
                cliente=cli_a,
                tipo=tipo_a,
                status=ev,
                detalhe_bruto=det_a or f"Evento de infraestrutura: {ev}",
            )

    # 5) Consolidação do Resumo Executivo
    decididas = sucessos + rejeitadas + falhas
    taxa_sucesso_pct = round((sucessos / decididas) * 100.0, 1) if decididas > 0 else 0.0
    taxa_rejeicao_pct = round((rejeitadas / decididas) * 100.0, 1) if decididas > 0 else 0.0
    taxa_zero_touch_pct = (
        round((zero_touch_count / total_solicitacoes) * 100.0, 1) if total_solicitacoes > 0 else 0.0
    )
    sla_medio_val = round(sum(slas_segundos) / len(slas_segundos), 1) if slas_segundos else 0.0
    sla_medio_fmt = _formatar_sla(sla_medio_val if slas_segundos else None)
    tempo_economizado_minutos = int(sucessos_automaticos * 6 + sucessos_manuais * 2)
    qualidade_optica_ok_pct: Optional[float] = (
        round((opticos_ok / total_com_diagnostico_optico) * 100.0, 1)
        if total_com_diagnostico_optico > 0
        else None
    )

    resumo = {
        "total_solicitacoes": total_solicitacoes,
        "sucessos": sucessos,
        "sucessos_automaticos": sucessos_automaticos,
        "sucessos_manuais": sucessos_manuais,
        "rejeitadas": rejeitadas,
        "falhas": falhas,
        "pendentes": pendentes,
        "taxa_sucesso_pct": taxa_sucesso_pct,
        "taxa_rejeicao_pct": taxa_rejeicao_pct,
        "taxa_zero_touch_pct": taxa_zero_touch_pct,
        "sla_medio_segundos": sla_medio_val,
        "sla_medio_formatado": sla_medio_fmt,
        "tempo_economizado_minutos": tempo_economizado_minutos,
        "qualidade_optica_ok_pct": qualidade_optica_ok_pct,
        "total_com_diagnostico_optico": total_com_diagnostico_optico,
    }

    funil_qualidade = {
        "perfeitas_primeira": perfeitas_primeira,
        "corrigidas_fuzzy": corrigidas_fuzzy,
        "revisao_assistida": revisao_assistida_cnt,
        "corrigidas_operador": corrigidas_operador_cnt,
        "incompletas_bloqueadas": incompletas_bloqueadas,
    }

    # 6) Por Serviço
    por_servico: List[Dict[str, Any]] = []
    ordem_servicos = [c for c, _ in _SERVICOS_CANONICOS] + [
        k for k in por_servico_acc.keys() if k not in {c for c, _ in _SERVICOS_CANONICOS}
    ]
    for cod_srv in ordem_servicos:
        item_srv = por_servico_acc[cod_srv]
        dec_srv = item_srv["sucessos"] + item_srv["rejeitadas"] + item_srv["falhas"]
        item_srv["taxa_sucesso_pct"] = (
            round((item_srv["sucessos"] / dec_srv) * 100.0, 1) if dec_srv > 0 else 0.0
        )
        por_servico.append(item_srv)

    # 7) Tendência Diária (ordenada por data YYYY-MM-DD)
    tendencia_diaria = sorted(tendencia_acc.values(), key=lambda x: x["data"])

    # 8) Inteligência de Erros
    total_ocorrencias = len(ocorrencias_erros)
    contagem_familia: Dict[str, int] = {m["familia"]: 0 for m in _FAMILIAS_META}
    contagem_causa: Dict[str, int] = {}

    for oc in ocorrencias_erros:
        fam = oc["familia"]
        cod = oc["codigo"]
        contagem_familia[fam] = contagem_familia.get(fam, 0) + 1
        contagem_causa[cod] = contagem_causa.get(cod, 0) + 1

    por_familia: List[Dict[str, Any]] = []
    for meta_f in _FAMILIAS_META:
        qtd_f = contagem_familia.get(meta_f["familia"], 0)
        pct_f = round((qtd_f / total_ocorrencias) * 100.0, 1) if total_ocorrencias > 0 else 0.0
        por_familia.append(
            {
                "familia": meta_f["familia"],
                "rotulo": meta_f["rotulo"],
                "icone": meta_f["icone"],
                "quantidade": qtd_f,
                "percentual": pct_f,
                "descricao": meta_f["descricao"],
            }
        )

    top_causas: List[Dict[str, Any]] = []
    for cod_c, qtd_c in sorted(contagem_causa.items(), key=lambda kv: (-kv[1], kv[0])):
        meta_c = _CATALOGO_CAUSAS.get(cod_c) or _CATALOGO_CAUSAS["REJEICAO_MANUAL_COP"]
        pct_c = round((qtd_c / total_ocorrencias) * 100.0, 1) if total_ocorrencias > 0 else 0.0
        top_causas.append(
            {
                "codigo": cod_c,
                "titulo": meta_c["titulo"],
                "familia": meta_c["familia"],
                "ocorrencias": qtd_c,
                "percentual": pct_c,
                "explicacao": meta_c["explicacao"],
                "causa_raiz": meta_c["explicacao"],
                "acao_recomendada": meta_c["acao_recomendada"],
            }
        )

    ocorrencias_ordenadas = sorted(
        ocorrencias_erros,
        key=lambda x: (
            _parse_dt(x.get("data_hora")) or datetime.min,
            int(x.get("solicitacao_id") or 0),
        ),
        reverse=True,
    )
    incidentes_recentes = ocorrencias_ordenadas[:40]

    inteligencia_erros = {
        "total_ocorrencias": total_ocorrencias,
        "por_familia": por_familia,
        "top_causas": top_causas,
        "incidentes_recentes": incidentes_recentes,
    }

    # 9) Adaptação dos Técnicos
    try:
        from services.rules import get_politicas_operacionais as _get_pol_kpi
        min_amostra_trein = int(_get_pol_kpi().get("kpi_min_amostra_treinamento", 5))
    except Exception:
        min_amostra_trein = 5

    adaptacao_tecnicos: List[Dict[str, Any]] = []
    for tb in tec_stats.values():
        total_envios_tec = int(tb["total_sols"] + tb["incompletas_grupo"])
        if total_envios_tec <= 0:
            continue
        indice_raw = (tb["soma_pesos"] / total_envios_tec) * 100.0
        indice_adaptacao = round(max(0.0, min(100.0, indice_raw)), 1)

        if indice_adaptacao >= 85.0:
            nivel_adapt = "excelente"
            rotulo_nivel = "Excelente"
        elif indice_adaptacao >= 65.0:
            nivel_adapt = "em_adaptacao"
            rotulo_nivel = "Em Adaptação"
        elif total_envios_tec < min_amostra_trein:
            nivel_adapt = "amostra_insuficiente"
            rotulo_nivel = "Amostra insuficiente"
        else:
            nivel_adapt = "requer_apoio"
            rotulo_nivel = "Requer Treinamento"

        rxs_tec: List[float] = tb["rxs"]
        rx_medio_dbm = round(sum(rxs_tec) / len(rxs_tec), 2) if rxs_tec else None

        principal_erro, orientacao = _diagnosticar_orientacao_tecnico(
            tb["desvios"], tb["campos_omitidos"], nivel_adapt
        )

        adaptacao_tecnicos.append(
            {
                "tecnico": tb["tecnico"],
                "total_envios": total_envios_tec,
                "sucessos": int(tb["sucessos"]),
                "rejeitadas": int(tb["rejeitadas"]),
                "falhas": int(tb["falhas"]),
                "envios_perfeitos": int(tb["envios_perfeitos"]),
                "com_correcao_fuzzy": int(tb["com_correcao_fuzzy"]),
                "em_revisao_assistida": int(tb["em_revisao_assistida"]),
                "corrigidos_operador": int(tb["corrigidos_operador"]),
                "incompletas_grupo": int(tb["incompletas_grupo"]),
                "indice_adaptacao": indice_adaptacao,
                "nivel_adaptacao": nivel_adapt,
                "rotulo_nivel": rotulo_nivel,
                "rx_medio_dbm": rx_medio_dbm,
                "alertas_opticos": int(tb["alertas_opticos"]),
                "principal_erro": principal_erro,
                "orientacao_construtiva": orientacao,
            }
        )

    adaptacao_tecnicos.sort(
        key=lambda x: (-x["total_envios"], -x["indice_adaptacao"], x["tecnico"].lower())
    )

    # 10) Saúde da Automação + Base de Conhecimento + Insights Produtivos
    mensagens_grupo_total = len(mensagens_filtradas)
    mensagens_onu_detectadas = sum(1 for m in mensagens_filtradas if bool(m.get("eh_onu")))
    regras_kb_ativas, usos_regras_kb, amostras_pendentes_kb, top_regras_uteis = await _ler_metricas_kb()

    insights_produtivos: List[Dict[str, str]] = []
    if total_solicitacoes == 0 and total_ocorrencias == 0:
        insights_produtivos.append(
            {
                "tipo": "dica",
                "titulo": "Sem solicitações no filtro selecionado",
                "texto": "Amplie o período (ex.: 30 dias ou Tudo) ou remova filtros de técnico/serviço para visualizar tendências consolidadas.",
            }
        )
    else:
        if decididas > 0 and taxa_sucesso_pct >= 85.0:
            insights_produtivos.append(
                {
                    "tipo": "positivo",
                    "titulo": f"Alta taxa de efetivação ({taxa_sucesso_pct}%)",
                    "texto": f"Foram poupados aproximadamente {tempo_economizado_minutos} min operacionais no período com {sucessos_automaticos} ativações automáticas IPoE.",
                }
            )
        elif decididas > 0 and taxa_rejeicao_pct >= 20.0:
            insights_produtivos.append(
                {
                    "tipo": "atencao",
                    "titulo": f"Taxa de rejeição elevada ({taxa_rejeicao_pct}%)",
                    "texto": "Priorize o uso de Revisão Assistida no card antes de rejeitar solicitações com pequenos desvios de preenchimento.",
                }
            )

        if top_causas:
            top1 = top_causas[0]
            insights_produtivos.append(
                {
                    "tipo": "atencao",
                    "titulo": f"Principal gargalo: {top1['titulo']} ({top1['ocorrencias']}x)",
                    "texto": top1["acao_recomendada"],
                }
            )

        tecs_apoio = [t for t in adaptacao_tecnicos if t["nivel_adaptacao"] == "requer_apoio"]
        if tecs_apoio:
            nomes_ap = ", ".join(t["tecnico"] for t in tecs_apoio[:3])
            insights_produtivos.append(
                {
                    "tipo": "dica",
                    "titulo": f"Apoio direcionado para {len(tecs_apoio)} técnico(s)",
                    "texto": f"Foque orientação rápida com {nomes_ap} sobre {tecs_apoio[0]['principal_erro'].lower()} para elevar o índice Zero-Touch.",
                }
            )
        elif adaptacao_tecnicos:
            insights_produtivos.append(
                {
                    "tipo": "positivo",
                    "titulo": "Equipe de campo bem adaptada ao fluxo",
                    "texto": f"{taxa_zero_touch_pct}% das solicitações fluíram completas de primeira sem necessidade de retrabalho no painel.",
                }
            )

        if amostras_pendentes_kb > 0:
            insights_produtivos.append(
                {
                    "tipo": "dica",
                    "titulo": f"{amostras_pendentes_kb} amostra(s) aguardando curadoria na Base de Conhecimento",
                    "texto": "Revise a aba Templates / Conhecimento para promover sinônimos ou apelidos de CTO recorrentes.",
                }
            )

    saude_automacao = {
        "mensagens_grupo_total": mensagens_grupo_total,
        "mensagens_onu_detectadas": mensagens_onu_detectadas,
        "regras_kb_ativas": regras_kb_ativas,
        "usos_regras_kb": usos_regras_kb,
        "amostras_pendentes_kb": amostras_pendentes_kb,
        "top_regras_uteis": top_regras_uteis,
        "insights_produtivos": insights_produtivos,
    }

    auditoria_geo: Dict[str, Any] = {
        "malha_ativas": 0,
        "total_auditadas": 0,
        "verde": 0,
        "amarelo": 0,
        "vermelho": 0,
        "pendentes_validacao": 0,
        "pendentes_verde": 0,
        "distancia_media_m": None,
        "itens_recentes": [],
    }
    try:
        from services import geo_cto as _geo_cto
        dt_ini_geo = datetime.fromisoformat(f"{di_norm}T00:00:00") if di_norm else None
        dt_fim_geo = datetime.fromisoformat(f"{df_norm}T23:59:59") if df_norm else None
        auditoria_geo = await _geo_cto.obter_resumo_auditoria_geo(dt_ini=dt_ini_geo, dt_fim=dt_fim_geo)
    except Exception as exc_geo:
        logger.debug("Resumo Geo-CTO indisponível no cálculo de KPIs: %s", exc_geo)

    # Relatório PoLP (Fase 4): Permissões ociosas (>= 30 dias sem uso) ou expiradas
    permissoes_ociosas: List[Dict[str, Any]] = []
    try:
        from database.models import permissao_expirada as _perm_expirada
        ultima_por_tg: Dict[int, datetime] = {}
        ultima_por_nome: Dict[str, datetime] = {}
        for s in solicitacoes_all:
            dt_s = _parse_dt(s.get("criado_em"))
            if not dt_s:
                continue
            if dt_s.tzinfo is not None:
                dt_s = dt_s.replace(tzinfo=None)
            tg_s = s.get("telegram_id")
            if tg_s is not None:
                try:
                    tg_int = int(tg_s)
                    if tg_int not in ultima_por_tg or dt_s > ultima_por_tg[tg_int]:
                        ultima_por_tg[tg_int] = dt_s
                except (TypeError, ValueError):
                    pass
            nm_s = str(s.get("tecnico_nome") or "").strip().lower()
            if nm_s and (nm_s not in ultima_por_nome or dt_s > ultima_por_nome[nm_s]):
                ultima_por_nome[nm_s] = dt_s

        agora_ref = datetime.now()
        for c in colaboradores_all:
            if not c.get("ativo_ixc") or not c.get("permissao"):
                continue
            tg_c = c.get("telegram_id")
            ult_dt: Optional[datetime] = None
            if tg_c is not None:
                try:
                    ult_dt = ultima_por_tg.get(int(tg_c))
                except (TypeError, ValueError):
                    pass
            if ult_dt is None:
                ult_dt = ultima_por_nome.get(str(c.get("nome") or "").strip().lower())
            dias_sem_uso = int((agora_ref - ult_dt).days) if ult_dt else None
            expirada = _perm_expirada(c, agora=agora_ref)
            if expirada or dias_sem_uso is None or dias_sem_uso >= 30:
                permissoes_ociosas.append({
                    "ixc_id": c.get("ixc_id"),
                    "nome": c.get("nome") or f"Colaborador #{c.get('ixc_id')}",
                    "telegram_id": tg_c,
                    "ultima_solicitacao": ult_dt.strftime("%Y-%m-%d %H:%M") if ult_dt else None,
                    "dias_sem_uso": dias_sem_uso,
                    "permissao_expira_em": c.get("permissao_expira_em"),
                    "permissao_expirada": expirada,
                })
        permissoes_ociosas.sort(
            key=lambda x: (not x["permissao_expirada"], x["dias_sem_uso"] is not None, -(x["dias_sem_uso"] or 0), x["nome"])
        )
    except Exception as exc_oc:
        logger.debug("Cálculo de permissões ociosas ignorado: %s", exc_oc)

    # --- Hotspots de Fibra (CTOs e OLTs críticas), Reincidência e Deltas ---
    hotspots_rede: Dict[str, Any] = {"top_ctos": [], "top_olts": []}
    reincidencia: List[Dict[str, Any]] = []
    deltas: Dict[str, Any] = {}
    try:
        cto_acc: Dict[str, Dict[str, Any]] = {}
        olt_acc: Dict[str, Dict[str, Any]] = {}
        cli_acc: Dict[str, Dict[str, Any]] = {}

        for s in solicitacoes:
            ex = s.get("extras") or {}
            res_obj = s.get("resolucao") or {}
            plano_obj = res_obj.get("plano") or {}
            diag_obj = res_obj.get("diagnostico") or {}
            st_up = str(s.get("status") or "").upper()
            tipo_s = str(s.get("tipo") or "")
            is_troca = tipo_s == "troca_equipamento"
            is_erro = st_up in ("ERRO", "FALHA_PARCIAL", "REJEITADA")

            rx_val: Optional[float] = None
            rx_raw = diag_obj.get("rx_dbm") if isinstance(diag_obj, dict) else None
            if rx_raw is None and isinstance(diag_obj, dict):
                rx_raw = diag_obj.get("potencia_rx")
            try:
                if rx_raw is not None and str(rx_raw).strip() != "":
                    rx_val = float(str(rx_raw).replace(",", ".").replace("dBm", "").strip())
            except (TypeError, ValueError):
                rx_val = None
            veredito_up = str((diag_obj.get("veredito") if isinstance(diag_obj, dict) else "") or "").upper()
            rx_ruim = (rx_val is not None and rx_val < -25.0) or veredito_up in ("ATENCAO", "CRITICO", "VERIFICAR")

            cto_lbl = str(ex.get("cto_operador") or s.get("cto") or "").strip()
            if cto_lbl and cto_lbl.upper() not in ("SN", "S/N", "-", "—"):
                ck = cto_lbl.upper()
                item = cto_acc.setdefault(ck, {"cto": cto_lbl, "total": 0, "trocas": 0, "rx_ruins": 0, "erros": 0, "_rxs": []})
                item["total"] += 1
                if is_troca:
                    item["trocas"] += 1
                if rx_ruim:
                    item["rx_ruins"] += 1
                if is_erro:
                    item["erros"] += 1
                if rx_val is not None:
                    item["_rxs"].append(rx_val)

            olt_lbl = str(res_obj.get("olt") or plano_obj.get("olt") or "").strip()
            if olt_lbl:
                ok_key = olt_lbl.upper()
                o_item = olt_acc.setdefault(ok_key, {"olt": olt_lbl, "total": 0, "trocas": 0, "rx_ruins": 0, "erros": 0, "_rxs": []})
                o_item["total"] += 1
                if is_troca:
                    o_item["trocas"] += 1
                if rx_ruim:
                    o_item["rx_ruins"] += 1
                if is_erro:
                    o_item["erros"] += 1
                if rx_val is not None:
                    o_item["_rxs"].append(rx_val)

            cli_nome = str(s.get("nome_cliente") or "").strip()
            if cli_nome and len(cli_nome) >= 3:
                cli_k = cli_nome.lower()
                c_it = cli_acc.setdefault(cli_k, {"cliente": cli_nome, "total": 0, "tipos": set(), "tecnicos": set(), "ultimo_envio": "", "ultimo_id": None})
                c_it["total"] += 1
                if tipo_s:
                    c_it["tipos"].add(tipo_s)
                if s.get("tecnico_nome"):
                    c_it["tecnicos"].add(str(s.get("tecnico_nome")))
                criado = str(s.get("criado_em") or "")
                if criado >= c_it["ultimo_envio"]:
                    c_it["ultimo_envio"] = criado
                    c_it["ultimo_id"] = s.get("id")

        def _fmt_hs(acc: Dict[str, Dict[str, Any]], key_name: str, limit: int) -> List[Dict[str, Any]]:
            out = []
            for v in acc.values():
                score = v["rx_ruins"] * 3 + v["trocas"] * 2 + v["erros"]
                if score <= 0 and v["total"] < 2:
                    continue
                rxs = v.pop("_rxs", [])
                v["media_rx_dbm"] = round(sum(rxs) / len(rxs), 2) if rxs else None
                v["score"] = score
                out.append(v)
            out.sort(key=lambda x: (-x["score"], -x["total"], x[key_name]))
            return out[:limit]

        hotspots_rede = {
            "top_ctos": _fmt_hs(cto_acc, "cto", 8),
            "top_olts": _fmt_hs(olt_acc, "olt", 6),
        }

        for v in cli_acc.values():
            if v["total"] >= 2:
                reincidencia.append({
                    "cliente": v["cliente"],
                    "total": v["total"],
                    "tipos": sorted(v["tipos"]),
                    "tecnicos": sorted(v["tecnicos"]),
                    "ultimo_envio": v["ultimo_envio"],
                    "ultimo_id": v["ultimo_id"],
                })
        reincidencia.sort(key=lambda x: (-x["total"], x["ultimo_envio"]), reverse=False)
        reincidencia = reincidencia[:10]

        # Deltas comparando com o período anterior de mesma duração
        if dt_start and dt_end:
            dur = max(timedelta(days=1), dt_end - dt_start)
            prev_fim = dt_start - timedelta(seconds=1)
            prev_ini = prev_fim - dur
            prev_sols = []
            for s in solicitacoes_all:
                dt_s = _parse_dt(s.get("criado_em"))
                if not dt_s:
                    continue
                if dt_s.tzinfo is not None:
                    dt_s = dt_s.replace(tzinfo=None)
                if not (prev_ini <= dt_s <= prev_fim):
                    continue
                if tipo_clean and str(s.get("tipo") or "").strip().lower() != tipo_clean:
                    continue
                if tecnico_clean and str(s.get("tecnico_nome") or "").strip().lower() != tecnico_clean.lower():
                    continue
                prev_sols.append(s)

            p_tot = len(prev_sols)
            p_suc = sum(1 for s in prev_sols if str(s.get("status") or "").upper() in ("SUCESSO", "CONCLUIDO", "CONCLUIDA_MANUAL"))
            p_err = sum(1 for s in prev_sols if str(s.get("status") or "").upper() in ("REJEITADA", "ERRO", "FALHA_PARCIAL"))
            p_dec = p_suc + p_err
            p_taxa = (p_suc / p_dec * 100.0) if p_dec > 0 else None

            cur_tot = int(resumo.get("total_solicitacoes") or 0)
            cur_err = int(resumo.get("rejeitadas") or 0) + int(resumo.get("falhas") or 0)
            cur_taxa = float(resumo.get("taxa_sucesso_pct") or 0.0)

            deltas = {
                "disponivel": p_tot > 0,
                "periodo_anterior_label": f"vs {dur.days}d anteriores",
                "total_anterior": p_tot,
                "total_diff_pct": round(((cur_tot - p_tot) / p_tot) * 100.0, 1) if p_tot > 0 else None,
                "sucesso_diff_pp": round(cur_taxa - p_taxa, 1) if p_taxa is not None else None,
                "erros_anterior": p_err,
                "erros_diff_pct": round(((cur_err - p_err) / p_err) * 100.0, 1) if p_err > 0 else None,
            }
    except Exception as exc_hs:
        logger.debug("Cálculo de hotspots/reincidência/deltas ignorado: %s", exc_hs)

    return {
        "gerado_em": gerado_em,
        "filtros": {
            "periodo": periodo_efetivo,
            "data_inicio": di_norm,
            "data_fim": df_norm,
            "tecnico": tecnico_clean,
            "tipo": tipo_clean,
            "tecnicos_disponiveis": tecnicos_disponiveis,
        },
        "resumo": resumo,
        "deltas": deltas,
        "funil_qualidade": funil_qualidade,
        "por_servico": por_servico,
        "tendencia_diaria": tendencia_diaria,
        "inteligencia_erros": inteligencia_erros,
        "adaptacao_tecnicos": adaptacao_tecnicos,
        "saude_automacao": saude_automacao,
        "auditoria_geo": auditoria_geo,
        "permissoes_ociosas": permissoes_ociosas,
        "hotspots_rede": hotspots_rede,
        "reincidencia": reincidencia,
    }


async def gerar_csv_kpis(
    periodo: str = "30d",
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    tecnico: Optional[str] = None,
    tipo: Optional[str] = None,
) -> str:
    """Gera relatório executivo completo em CSV UTF-8 (com BOM para compatibilidade Excel)."""
    dados = await calcular_dashboard_kpis(
        periodo=periodo,
        data_inicio=data_inicio,
        data_fim=data_fim,
        tecnico=tecnico,
        tipo=tipo,
    )
    buf = io.StringIO()
    buf.write("\ufeff")
    _raw_w = csv.writer(buf, lineterminator="\n")

    def _safe_cell(val: Any) -> Any:
        if val is None:
            return ""
        if isinstance(val, (int, float, bool)):
            return val
        s = str(val)
        if s and s != "-" and (s[0] in ("=", "+", "-", "@", "\t", "\r") or (s.lstrip()[:1] in ("=", "+", "@"))):
            if not re.match(r"^-\d+(?:[.,]\d+)?(?:\s*(?:dBm|%|ms|s|m|km))?$", s.strip(), re.I):
                return "'" + s
        return s

    class _SafeWriter:
        @staticmethod
        def writerow(row: List[Any]) -> Any:
            return _raw_w.writerow([_safe_cell(c) for c in row])

    w = _SafeWriter()

    filtros = dados["filtros"]
    resumo = dados["resumo"]
    funil = dados["funil_qualidade"]
    erros = dados["inteligencia_erros"]

    # Seção 1: Metadados & Resumo Executivo
    w.writerow(["RELATÓRIO EXECUTIVO DE KPIS - ONU PILOT IXC"])
    w.writerow(["Gerado em (UTC)", dados["gerado_em"]])
    w.writerow(["Período", filtros["periodo"]])
    w.writerow(["Data Início", filtros["data_inicio"] or "-"])
    w.writerow(["Data Fim", filtros["data_fim"] or "-"])
    w.writerow(["Filtro Técnico", filtros["tecnico"] or "Todos"])
    w.writerow(["Filtro Serviço", filtros["tipo"] or "Todos"])
    w.writerow([])

    w.writerow(["=== RESUMO EXECUTIVO DE KPIS ==="])
    w.writerow(["Indicador", "Valor"])
    w.writerow(["Total de Solicitações", resumo["total_solicitacoes"]])
    w.writerow(["Sucessos Totais", resumo["sucessos"]])
    w.writerow(["Sucessos Automáticos (IPoE)", resumo["sucessos_automaticos"]])
    w.writerow(["Sucessos Manuais (PPPoE/Central)", resumo["sucessos_manuais"]])
    w.writerow(["Rejeitadas", resumo["rejeitadas"]])
    w.writerow(["Falhas / Parciais", resumo["falhas"]])
    w.writerow(["Pendentes na Fila", resumo["pendentes"]])
    w.writerow(["Taxa de Sucesso (%)", resumo["taxa_sucesso_pct"]])
    w.writerow(["Taxa de Rejeição (%)", resumo["taxa_rejeicao_pct"]])
    w.writerow(["Taxa Zero-Touch (%)", resumo["taxa_zero_touch_pct"]])
    w.writerow(["SLA Médio (s)", resumo["sla_medio_segundos"]])
    w.writerow(["SLA Médio Formatado", resumo["sla_medio_formatado"]])
    w.writerow(["Tempo Economizado (min)", resumo["tempo_economizado_minutos"]])
    w.writerow(["Qualidade Óptica OK (%)", resumo["qualidade_optica_ok_pct"] if resumo["qualidade_optica_ok_pct"] is not None else "-"])
    w.writerow(["Perfeitas de 1ª", funil["perfeitas_primeira"]])
    w.writerow(["Corrigidas via Fuzzy", funil["corrigidas_fuzzy"]])
    w.writerow(["Em Revisão Assistida", funil["revisao_assistida"]])
    w.writerow(["Corrigidas pelo Operador", funil["corrigidas_operador"]])
    w.writerow(["Incompletas/Negadas no Grupo", funil["incompletas_bloqueadas"]])
    w.writerow([])

    # Seção 2: Desempenho por Serviço
    w.writerow(["=== DESEMPENHO POR TIPO DE SERVIÇO ==="])
    w.writerow(["Código", "Serviço", "Total", "Sucessos", "Rejeitadas", "Falhas", "Pendentes", "Taxa Sucesso (%)"])
    for srv in dados["por_servico"]:
        w.writerow(
            [
                srv["tipo"],
                srv["rotulo"],
                srv["total"],
                srv["sucessos"],
                srv["rejeitadas"],
                srv["falhas"],
                srv["pendentes"],
                srv["taxa_sucesso_pct"],
            ]
        )
    w.writerow([])

    # Seção 3: Inteligência e Taxonomia de Erros
    w.writerow(["=== DIAGNÓSTICO INTELIGENTE DE ERROS (FAMÍLIAS) ==="])
    w.writerow(["Família", "Rótulo", "Quantidade", "Percentual (%)", "Descrição"])
    for fam in erros["por_familia"]:
        w.writerow([fam["familia"], fam["rotulo"], fam["quantidade"], fam["percentual"], fam["descricao"]])
    w.writerow([])

    w.writerow(["=== TOP CAUSAS RAIZ DE ERROS ==="])
    w.writerow(["Código", "Família", "Título", "Ocorrências", "Percentual (%)", "Causa Raiz", "Ação Recomendada"])
    for tc in erros["top_causas"]:
        w.writerow(
            [
                tc["codigo"],
                tc["familia"],
                tc["titulo"],
                tc["ocorrencias"],
                tc["percentual"],
                tc["causa_raiz"],
                tc["acao_recomendada"],
            ]
        )
    w.writerow([])

    w.writerow(["=== INCIDENTES RECENTES DETALHADOS ==="])
    w.writerow(
        [
            "Solicitação ID",
            "Data/Hora",
            "Técnico",
            "Cliente",
            "Serviço",
            "Status",
            "Família",
            "Código",
            "Título",
            "Detalhe",
            "Causa Raiz",
            "Ação Recomendada",
        ]
    )
    for inc in erros["incidentes_recentes"]:
        w.writerow(
            [
                inc["solicitacao_id"] if inc["solicitacao_id"] is not None else "-",
                inc["data_hora"],
                inc["tecnico"],
                inc["cliente"],
                inc["tipo"],
                inc["status"],
                inc["familia"],
                inc["codigo"],
                inc["titulo_amigavel"],
                inc["detalhe_bruto"],
                inc["causa_raiz"],
                inc["acao_recomendada"],
            ]
        )
    w.writerow([])

    # Seção 4: Adaptação e Evolução por Técnico
    w.writerow(["=== ADAPTAÇÃO E EVOLUÇÃO POR TÉCNICO ==="])
    w.writerow(
        [
            "Técnico",
            "Total Envios",
            "Sucessos",
            "Rejeitadas",
            "Falhas",
            "Envios Perfeitos",
            "Correção Fuzzy",
            "Revisão Assistida",
            "Corrigidos Operador",
            "Incompletas Grupo",
            "Índice Adaptação (%)",
            "Nível Adaptação",
            "RX Médio (dBm)",
            "Alertas Ópticos",
            "Principal Erro",
            "Orientação Construtiva",
        ]
    )
    for tec in dados["adaptacao_tecnicos"]:
        w.writerow(
            [
                tec["tecnico"],
                tec["total_envios"],
                tec["sucessos"],
                tec["rejeitadas"],
                tec["falhas"],
                tec["envios_perfeitos"],
                tec["com_correcao_fuzzy"],
                tec["em_revisao_assistida"],
                tec["corrigidos_operador"],
                tec["incompletas_grupo"],
                tec["indice_adaptacao"],
                tec["rotulo_nivel"],
                tec["rx_medio_dbm"] if tec["rx_medio_dbm"] is not None else "-",
                tec["alertas_opticos"],
                tec["principal_erro"],
                tec["orientacao_construtiva"],
            ]
        )

    ociosas = dados.get("permissoes_ociosas") or []
    if ociosas:
        w.writerow([])
        w.writerow(["=== PERMISSÕES OCIOSAS (>= 30 DIAS SEM USO) OU EXPIRADAS ==="])
        w.writerow(["IXC ID", "Colaborador", "Telegram ID", "Última Solicitação", "Dias sem Uso", "Expira em", "Expirada"])
        for oc in ociosas:
            w.writerow([
                oc.get("ixc_id"),
                oc.get("nome"),
                oc.get("telegram_id") or "-",
                oc.get("ultima_solicitacao") or "Nunca usou",
                oc.get("dias_sem_uso") if oc.get("dias_sem_uso") is not None else "Nunca",
                oc.get("permissao_expira_em") or "-",
                "Sim" if oc.get("permissao_expirada") else "Não",
            ])

    return buf.getvalue()


async def obter_dossie_tecnico(nome_tecnico: str) -> Dict[str, Any]:
    """Retorna histórico de 30 dias, curva semanal, top 3 erros e vínculo Telegram do técnico."""
    alvo = str(nome_tecnico or "").strip()
    if not alvo:
        return {"ok": False, "erro": "Nome do técnico não informado."}

    dados = await calcular_dashboard_kpis(periodo="30d", tecnico=alvo)
    resumo_tec = None
    for t in dados.get("adaptacao_tecnicos") or []:
        if str(t.get("tecnico") or "").strip().lower() == alvo.lower():
            resumo_tec = t
            break

    top_erros = (dados.get("inteligencia_erros") or {}).get("top_causas") or []
    tendencia = dados.get("tendencia_diaria") or []

    colab_info: Optional[Dict[str, Any]] = None
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT ixc_id, nome, telegram_id, telegram_username, telegram_nome, permissao FROM colaboradores WHERE LOWER(nome) = LOWER(?) OR LOWER(telegram_nome) = LOWER(?) LIMIT 1",
            (alvo, alvo),
        )
        row = await cur.fetchone()
        if row:
            colab_info = dict(row)

    msg_sugerida = (
        f"Olá {alvo}, segue um resumo construtivo dos seus últimos 30 dias na central:\n"
        f"• Envios avaliados: {resumo_tec.get('total_envios', 0) if resumo_tec else 0} "
        f"(Índice: {resumo_tec.get('indice_adaptacao', 0) if resumo_tec else 0}%)\n"
    )
    if resumo_tec and resumo_tec.get("principal_erro") and resumo_tec.get("principal_erro") != "Sem desvios relevantes":
        msg_sugerida += f"• Ponto de atenção: {resumo_tec.get('principal_erro')}\n"
    if resumo_tec and resumo_tec.get("orientacao_construtiva"):
        msg_sugerida += f"• Orientação: {resumo_tec.get('orientacao_construtiva')}"

    return {
        "ok": True,
        "tecnico": alvo,
        "resumo": resumo_tec or {},
        "tendencia_diaria": tendencia[-14:],
        "top_erros": top_erros[:3],
        "colaborador": colab_info,
        "mensagem_sugerida": msg_sugerida,
    }


def gerar_html_relatorio_executivo_kpis(dados: Dict[str, Any]) -> str:
    """Gera documento A4 imprimível (1-2 páginas limpas) para exportação em PDF Executivo."""
    import html as _html

    def e(v: Any) -> str:
        return _html.escape(str(v if v is not None else "—"))

    r = dados.get("resumo") or {}
    hs = (dados.get("hotspots_rede") or {}).get("top_ctos") or []
    tecs = (dados.get("adaptacao_tecnicos") or [])[:12]
    erros = (dados.get("inteligencia_erros") or {}).get("top_causas") or []
    flt = dados.get("filtros") or {}

    hs_rows = "".join(
        f"<tr><td><b>{e(h.get('cto'))}</b></td><td>{e(h.get('alertas_rx') or h.get('total'))}</td><td>{e(h.get('rx_medio_dbm'))} dBm</td></tr>"
        for h in hs[:8]
    ) or "<tr><td colspan='3'>Sem hotspots críticos no período.</td></tr>"

    tec_rows = "".join(
        f"<tr><td>{e(t.get('tecnico'))}</td><td>{e(t.get('total_envios'))}</td><td>{e(t.get('indice_adaptacao'))}%</td><td>{e(t.get('rotulo_nivel'))}</td><td>{e(t.get('principal_erro'))}</td></tr>"
        for t in tecs
    ) or "<tr><td colspan='5'>Sem dados de técnicos.</td></tr>"

    err_rows = "".join(
        f"<tr><td>{e(c.get('titulo') or c.get('codigo'))}</td><td>{e(c.get('familia'))}</td><td>{e(c.get('total'))}</td></tr>"
        for c in erros[:6]
    ) or "<tr><td colspan='3'>Sem ocorrências relevantes.</td></tr>"

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Relatório Executivo — ONU Pilot IXC</title>
<style>
  @page {{ size: A4; margin: 14mm; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; font-size: 12px; }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #1d4ed8; padding-bottom: 8px; margin-bottom: 14px; }}
  .head h1 {{ margin: 0; font-size: 18px; color: #0f172a; }}
  .meta {{ color: #475569; font-size: 11px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 14px; }}
  .kpi {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px 10px; background: #f8fafc; }}
  .kpi .lbl {{ font-size: 10px; text-transform: uppercase; color: #475569; font-weight: 700; }}
  .kpi .val {{ font-size: 18px; font-weight: 800; margin-top: 2px; }}
  h2 {{ font-size: 13px; margin: 14px 0 6px; color: #1e3a8a; border-left: 3px solid #1d4ed8; padding-left: 7px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 10px; font-size: 11px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; }}
  th {{ background: #e2e8f0; font-weight: 700; }}
  .no-print {{ margin-bottom: 10px; text-align: right; }}
  @media print {{ .no-print {{ display: none; }} }}
</style>
</head>
<body>
  <div class="no-print"><button onclick="window.print()" style="padding:7px 14px;background:#1d4ed8;color:#fff;border:0;border-radius:6px;cursor:pointer">🖨️ Imprimir / Salvar PDF</button></div>
  <div class="head">
    <div>
      <h1>ONU Pilot IXC · Relatório Executivo de Provisionamento FTTH</h1>
      <div class="meta">Período: <b>{e(flt.get('periodo', '30d'))}</b> · Gerado em {e(datetime.now().strftime('%d/%m/%Y %H:%M'))}</div>
    </div>
    <div class="meta">Confidencial · Uso Gerencial</div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="lbl">Solicitações</div><div class="val">{e(r.get('total_solicitacoes', 0))}</div></div>
    <div class="kpi"><div class="lbl">Taxa de Sucesso</div><div class="val">{e(r.get('taxa_sucesso_pct', 0))}%</div></div>
    <div class="kpi"><div class="lbl">Zero-Touch &amp; SLA</div><div class="val">{e(r.get('taxa_zero_touch_pct', 0))}% · {e(r.get('sla_medio_formatado', '—'))}</div></div>
    <div class="kpi"><div class="lbl">RX Saudável</div><div class="val">{e(r.get('qualidade_optica_ok_pct', '—'))}%</div></div>
  </div>
  <h2>Principais Causas de Erro</h2>
  <table><thead><tr><th>Ocorrência</th><th>Família</th><th>Qtd.</th></tr></thead><tbody>{err_rows}</tbody></table>
  <h2>Hotspots de CTO (Sinal Degradado)</h2>
  <table><thead><tr><th>CTO</th><th>Alertas RX</th><th>RX Médio</th></tr></thead><tbody>{hs_rows}</tbody></table>
  <h2>Adaptação &amp; Desempenho da Equipe</h2>
  <table><thead><tr><th>Técnico</th><th>Envios</th><th>Índice</th><th>Classificação</th><th>Principal Desvio</th></tr></thead><tbody>{tec_rows}</tbody></table>
</body>
</html>"""

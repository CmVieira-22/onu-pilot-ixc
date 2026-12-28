"""Resolve uma solicitação do grupo contra o IXC (somente leitura), classifica o risco e gera o plano RPA."""
import logging
import re
import unicodedata
from datetime import date
from typing import Any, Dict, List, Optional

from database.models import get_tecnico_by_telegram_id
from services import planner, rules
from services.ixc_api import IXCClient
from services.templates import load_config

logger = logging.getLogger(__name__)
ixc = IXCClient()

STATUS_CONTRATO = {"P": "Pré-contrato", "A": "Ativo", "I": "Inativo", "N": "Negativado", "D": "Desistiu"}

_DEFAULT_POLITICAS_OPERACIONAIS: Dict[str, Any] = {
    "onu_antiga_ausente": "inferir_ixc_confirmar",
    "incompleta_para_fila_assistida": True,
    "detectar_intencao_composta": True,
    "usar_id_cliente_topo": True,
    "limiar_ocorrencias_proposta": 2,
    "gatilhos_troca_ont_observacao": [],
}


def _obter_politicas() -> Dict[str, Any]:
    try:
        pol = getattr(rules, "get_politicas_operacionais", lambda: dict(_DEFAULT_POLITICAS_OPERACIONAIS))()
        if isinstance(pol, dict):
            return {**_DEFAULT_POLITICAS_OPERACIONAIS, **pol}
    except Exception:
        pass
    return dict(_DEFAULT_POLITICAS_OPERACIONAIS)


def _obter_regras_aprendidas() -> Dict[str, Any]:
    try:
        from services import learning as _learning
        fn = getattr(_learning, "load_learned_rules", None)
        if callable(fn):
            res = fn()
            if isinstance(res, dict):
                return res
    except Exception:
        pass
    return {}


def _norm_alias_cto(texto: Any) -> str:
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[*_`.\-:]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _os_eh_de_hoje(os_item: Dict[str, Any], hoje_iso: str) -> bool:
    for campo in ("data_agenda", "data_agenda_final", "data_abertura", "data_inicio"):
        val = str(os_item.get(campo) or "")
        if hoje_iso and val.startswith(hoje_iso):
            return True
    return False


def _avaliar_trava_os(
    sol: Dict[str, Any],
    candidatos_originais: List[Dict[str, Any]],
    onus_nao_aut_match: List[Dict[str, Any]],
    onus_final: List[Dict[str, Any]],
    tecnico_ixc_id: Optional[str],
    os_consulta_disponivel: bool,
    hoje_iso: str,
) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Aplica a trava de segurança por O.S. (su_oss_chamado):
    - Desambigua homônimos ("várias Marias") priorizando quem tem O.S. aberta na agenda de hoje / do técnico.
    - Valida se existe O.S. não finalizada, se pertence ao técnico que enviou no Telegram e se o MAC está na OLT.
    """
    mac4 = (sol.get("mac4") or "").upper()
    tipo = sol.get("tipo") or "instalacao"
    extras_trava = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    troca_ont_na_mudanca = (
        str(extras_trava.get("troca_ont_solicitada") or "") in ("1", "true", "True")
        or bool(extras_trava.get("mac4_antigo"))
    )
    # MAC válido para provisionamento = presente em Provedor -> Autorizar ONUs (fh_onu_nao_autorizadas)
    # Em mudança de endereço SEM troca de ONT solicitada, também aceita se o MAC já pertence à própria fibra do cliente (remanejamento mesma ONT)
    mac_na_olt = bool(onus_nao_aut_match)
    if not mac_na_olt and mac4 and tipo == "mudanca_endereco" and not troca_ont_na_mudanca:
        cands_com_mac = [
            c for c in candidatos_originais
            if any(f.get("mac_confere") for f in (c.get("fibras") or []))
        ]
        if cands_com_mac:
            mac_na_olt = True

    if not os_consulta_disponivel:
        return candidatos_originais, {
            "status": "INDISPONIVEL",
            "aprovada": True,
            "os_encontrada": None,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": None,
            "mac_na_olt": mac_na_olt,
            "os_na_agenda_hoje": False,
            "mensagem_tecnico": "",
            "motivos": [],
        }

    # 1) Desambiguação quando há vários clientes com o mesmo nome ("várias Marias")
    candidatos = list(candidatos_originais)
    desambiguado_por_agenda = False
    if len(candidatos) > 1:
        com_os_tec_hoje = [c for c in candidatos if c.get("tem_os_do_tecnico") and c.get("tem_os_hoje")]
        com_os_tec = [c for c in candidatos if c.get("tem_os_do_tecnico")]
        com_os_hoje = [c for c in candidatos if c.get("tem_os_hoje")]
        com_os = [c for c in candidatos if c.get("tem_os_aberta")]

        if len(com_os_tec_hoje) == 1:
            candidatos = com_os_tec_hoje
            desambiguado_por_agenda = True
        elif len(com_os_tec) == 1:
            candidatos = com_os_tec
            desambiguado_por_agenda = True
        elif len(com_os_hoje) == 1:
            candidatos = com_os_hoje
            desambiguado_por_agenda = True
        elif len(com_os) == 1:
            candidatos = com_os
            desambiguado_por_agenda = True
        elif com_os_hoje:
            candidatos = com_os_hoje
        elif com_os:
            candidatos = com_os

    motivos: List[str] = []
    if not mac_na_olt and mac4:
        motivos.append(f"MAC/GPON {mac4} não aparece para configuração na OLT (fh_onu_nao_autorizadas).")

    if not candidatos:
        motivos.append("Nenhum cliente localizado para validar O.S. aberta na agenda.")
        return candidatos, {
            "status": "SEM_OS_ABERTA",
            "aprovada": False,
            "os_encontrada": None,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": None,
            "mac_na_olt": mac_na_olt,
            "os_na_agenda_hoje": False,
            "mensagem_tecnico": (
                "⚠️ <b>Validação necessária:</b> não encontrei cliente/O.S. aberta para esse nome. "
                "Confirme o cliente — a solicitação foi enviada ao <b>dashboard</b> para validação do operador."
            ),
            "motivos": motivos,
        }

    if len(candidatos) > 1:
        motivos.append(
            f"{len(candidatos)} clientes encontrados com esse nome — confirme qual está na agenda de hoje."
        )
        return candidatos, {
            "status": "MULTIPLOS_CLIENTES_AGENDA",
            "aprovada": False,
            "os_encontrada": None,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": None,
            "mac_na_olt": mac_na_olt,
            "os_na_agenda_hoje": any(c.get("tem_os_hoje") for c in candidatos),
            "mensagem_tecnico": (
                f"⚠️ <b>Confirme o cliente:</b> foram encontrados {len(candidatos)} clientes com nome parecido. "
                "A solicitação foi enviada ao <b>dashboard</b> para o operador validar qual contrato está na agenda de hoje."
            ),
            "motivos": motivos,
        }

    cand = candidatos[0]
    os_abertas = list(cand.get("os_abertas") or [])
    if not os_abertas:
        motivos.append(
            f"Nenhuma O.S. aberta (agendada/encaminhada/execução/deslocamento) encontrada para {cand.get('razao')}."
        )
        return candidatos, {
            "status": "SEM_OS_ABERTA",
            "aprovada": False,
            "os_encontrada": None,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": None,
            "mac_na_olt": mac_na_olt,
            "os_na_agenda_hoje": False,
            "desambiguado_por_agenda": desambiguado_por_agenda,
            "mensagem_tecnico": (
                "⚠️ <b>Nenhuma O.S. aberta encontrada</b> para este cliente na agenda de hoje.\n"
                "• Confirme o nome/razão social do cliente.\n"
                "• A solicitação foi enviada ao <b>dashboard</b> para validação do operador."
            ),
            "motivos": motivos,
        }

    # Seleciona a melhor O.S. aberta (prioriza do técnico + hoje -> do técnico -> hoje -> primeira aberta)
    def _rank_os(o: Dict[str, Any]) -> tuple:
        eh_tec = 1 if (tecnico_ixc_id and str(o.get("id_tecnico") or "") == str(tecnico_ixc_id)) else 0
        eh_hoje = 1 if _os_eh_de_hoje(o, hoje_iso) else 0
        return (eh_tec, eh_hoje)

    os_abertas.sort(key=_rank_os, reverse=True)
    os_sel = os_abertas[0]
    os_tec_id = str(os_sel.get("id_tecnico") or "").strip() or None
    os_hoje = _os_eh_de_hoje(os_sel, hoje_iso)
    tecnico_confere = bool(tecnico_ixc_id and os_tec_id and str(tecnico_ixc_id) == str(os_tec_id))

    os_resumo = {
        "id": os_sel.get("id"),
        "status": os_sel.get("status"),
        "status_label": os_sel.get("status_label") or os_sel.get("status"),
        "id_tecnico": os_tec_id,
        "data_agenda": os_sel.get("data_agenda") or os_sel.get("data_abertura"),
        "id_contrato": os_sel.get("id_contrato") or os_sel.get("id_contrato_kit"),
    }

    if tecnico_ixc_id and not tecnico_confere:
        motivos.append(
            f"A O.S. #{os_sel.get('id')} ({os_resumo['status_label']}) não pertence à agenda do técnico "
            f"(O.S. atribuída ao colaborador ID #{os_tec_id or 'não definido'}; remetente ID #{tecnico_ixc_id})."
        )
        return candidatos, {
            "status": "OS_OUTRO_TECNICO",
            "aprovada": False,
            "os_encontrada": os_resumo,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": os_tec_id,
            "mac_na_olt": mac_na_olt,
            "os_na_agenda_hoje": os_hoje,
            "desambiguado_por_agenda": desambiguado_por_agenda,
            "mensagem_tecnico": (
                f"⚠️ <b>A O.S. #{os_sel.get('id')} não pertence à sua agenda</b> "
                f"(status: {os_resumo['status_label']}).\n"
                "• Confirme o cliente — a solicitação foi enviada ao <b>dashboard</b> para validação do operador."
            ),
            "motivos": motivos,
        }

    if not mac_na_olt and mac4:
        return candidatos, {
            "status": "MAC_NAO_LOCALIZADO",
            "aprovada": False,
            "os_encontrada": os_resumo,
            "tecnico_telegram_ixc_id": tecnico_ixc_id,
            "tecnico_os_id": os_tec_id,
            "mac_na_olt": False,
            "os_na_agenda_hoje": os_hoje,
            "desambiguado_por_agenda": desambiguado_por_agenda,
            "mensagem_tecnico": (
                f"⚠️ <b>MAC/GPON {mac4} não localizado para configuração na OLT</b> "
                f"(O.S. #{os_sel.get('id')} localizada).\n"
                "• Verifique se a ONU está conectada/provisionável — enviado ao <b>dashboard</b> para validação do operador."
            ),
            "motivos": motivos,
        }

    return candidatos, {
        "status": "OK",
        "aprovada": True,
        "os_encontrada": os_resumo,
        "tecnico_telegram_ixc_id": tecnico_ixc_id,
        "tecnico_os_id": os_tec_id,
        "mac_na_olt": mac_na_olt,
        "os_na_agenda_hoje": os_hoje,
        "desambiguado_por_agenda": desambiguado_por_agenda,
        "mensagem_tecnico": "",
        "motivos": [],
    }


def _mac_limpo(m: Any) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", str(m or "")).upper()


async def _safe_call(coro, default):
    try:
        res = await coro
        return res if res is not None else default
    except Exception:
        return default


async def verificar_ocupante_porta(
    ixc_cli: Any,
    id_caixa_alvo: str,
    porta_alvo: str,
    id_cli_sol: str = "",
) -> Dict[str, Any]:
    """Verifica se a caixa/porta FTTH está ocupada por outro cliente (contrato ativo vs pré-contrato/inativo)."""
    ocupante: Dict[str, Any] = {"ocupada": False, "contrato_ativo": False}
    id_cx = str(id_caixa_alvo or "").strip()
    porta = str(porta_alvo or "").strip()
    if not id_cx or id_cx == "0" or not porta or not hasattr(ixc_cli, "logins_da_caixa_porta"):
        return ocupante
    try:
        logins_porta = await ixc_cli.logins_da_caixa_porta(id_cx, porta) or []
        outros_logins = [
            l for l in logins_porta
            if not id_cli_sol or str(l.get("id_cliente") or "") != str(id_cli_sol)
        ]
        if outros_logins:
            log_ocup = outros_logins[0]
            id_ctr_ocup = str(log_ocup.get("id_contrato") or "")
            ctr_ocup = (
                await ixc_cli.buscar_contrato(id_ctr_ocup)
                if (id_ctr_ocup and hasattr(ixc_cli, "buscar_contrato"))
                else None
            )
            status_ctr_ocup = str(
                (ctr_ocup.get("status") if isinstance(ctr_ocup, dict) else log_ocup.get("status_contrato")) or ""
            ).upper()
            ativo = status_ctr_ocup == "A" or (
                str(log_ocup.get("ativo") or "").upper() == "S" and not status_ctr_ocup
            )
            ocupante = {
                "ocupada": True,
                "contrato_ativo": ativo,
                "id_login": str(log_ocup.get("id") or ""),
                "id_contrato": id_ctr_ocup,
                "id_cliente": str(log_ocup.get("id_cliente") or ""),
                "status_contrato": status_ctr_ocup or "P",
            }
    except Exception:
        pass
    return ocupante


async def resolver(
    sol: Dict[str, Any],
    client: Optional[IXCClient] = None,
    *,
    forcar_consulta_olt: bool = False,
) -> Dict[str, Any]:
    ixc_cli = client or ixc
    cfg = load_config().get(sol["tipo"], {})
    alertas: List[str] = []
    candidatos: List[Dict[str, Any]] = []
    mac4 = (sol.get("mac4") or "").upper()
    extras = sol.get("extras") or {}
    if not isinstance(extras, dict):
        extras = {}

    # 1) Provedor -> Autorizar ONUs -> Varredura ao vivo das OLTs (se ausente no cache ou forçada) -> Consultar MAC
    onus_nao_aut: List[Dict[str, Any]] = []
    if hasattr(ixc_cli, "consultar_mac_para_provisionamento"):
        try:
            try:
                onus_nao_aut = await ixc_cli.consultar_mac_para_provisionamento(
                    mac4,
                    atualizar_antes=True,
                    forcar_atualizacao=forcar_consulta_olt,
                ) or []
            except TypeError:
                onus_nao_aut = await ixc_cli.consultar_mac_para_provisionamento(mac4, atualizar_antes=True) or []
        except Exception:
            onus_nao_aut = []
    elif hasattr(ixc_cli, "listar_onus_nao_autorizadas"):
        try:
            if hasattr(ixc_cli, "realizar_nova_consulta_onus"):
                try:
                    await ixc_cli.realizar_nova_consulta_onus(forcar=forcar_consulta_olt)
                except TypeError:
                    await ixc_cli.realizar_nova_consulta_onus()
            raw_nao_aut = await ixc_cli.listar_onus_nao_autorizadas()
            for o in (raw_nao_aut or []):
                copia = dict(o)
                copia["nao_autorizada"] = True
                copia["origem"] = "autorizar_onus"
                copia.setdefault("id_onu_nao_autorizada", o.get("id"))
                onus_nao_aut.append(copia)
        except Exception:
            pass

    # Transmissores (OLTs) para mapear POP/OLT
    transmissores_map: Dict[str, Dict[str, Any]] = {}
    if hasattr(ixc_cli, "listar_transmissores"):
        try:
            for tx in (await ixc_cli.listar_transmissores() or []):
                if tx.get("id") is not None:
                    transmissores_map[str(tx.get("id"))] = tx
        except Exception:
            pass

    # Clientes Fibra (radpop_radio_cliente_fibra) consultado apenas como apoio (ONU antiga em troca / verificação de duplicidade)
    onus_clientes_fibra: List[Dict[str, Any]] = []
    if hasattr(ixc_cli, "todas_onus"):
        try:
            onus_clientes_fibra = await ixc_cli.todas_onus() or []
        except Exception:
            onus_clientes_fibra = []

    politicas = _obter_politicas()
    learned = _obter_regras_aprendidas()
    tipo_sol = sol.get("tipo") or "instalacao"
    troca_ont_solicitada = str(extras.get("troca_ont_solicitada") or "") in ("1", "true", "True")

    # 2) Resolução de Cliente:
    # Prioridade #1 — ID do Cadastro do Cliente (extras["id_cliente_msg"], ex.: "1001") -> O.S. ID -> Razão Social
    clientes: List[Dict[str, Any]] = []
    cliente_origem = "nao_encontrado"
    id_cliente_msg = str(extras.get("id_cliente_msg") or "").strip()
    usar_id_topo = bool(politicas.get("usar_id_cliente_topo", True))

    if usar_id_topo and id_cliente_msg and id_cliente_msg.isdigit():
        if hasattr(ixc_cli, "buscar_cliente_por_id"):
            cli_por_id = await _safe_call(ixc_cli.buscar_cliente_por_id(id_cliente_msg), None)
            if isinstance(cli_por_id, dict) and cli_por_id.get("id"):
                clientes = [cli_por_id]
                cliente_origem = "id_cadastro_msg"
        if not clientes and hasattr(ixc_cli, "buscar_os_por_id"):
            os_por_id = await _safe_call(ixc_cli.buscar_os_por_id(id_cliente_msg), None)
            if isinstance(os_por_id, dict) and os_por_id.get("id_cliente"):
                id_cli_os = str(os_por_id.get("id_cliente")).strip()
                if id_cli_os and hasattr(ixc_cli, "buscar_cliente_por_id"):
                    cli_da_os = await _safe_call(ixc_cli.buscar_cliente_por_id(id_cli_os), None)
                    if isinstance(cli_da_os, dict) and cli_da_os.get("id"):
                        clientes = [cli_da_os]
                        cliente_origem = "id_os_msg"

    if not clientes and sol.get("nome_cliente"):
        clientes = await _safe_call(ixc_cli.buscar_clientes_por_nome(sol["nome_cliente"]), [])
        if clientes:
            cliente_origem = "razao_social"

    if not clientes:
        if sol.get("nome_cliente"):
            alertas.append(f"Nenhum cliente encontrado com a razão social “{sol.get('nome_cliente')}”.")
        elif id_cliente_msg:
            alertas.append(f"Nenhum cliente encontrado para o ID #{id_cliente_msg}.")
        else:
            alertas.append("Nome ou ID do cliente não informado na solicitação.")
    elif len(clientes) > 1:
        alertas.append(f"{len(clientes)} clientes com nome parecido — verificando O.S. na agenda de hoje.")

    hoje_iso = date.today().isoformat()
    tecnico_ixc_id: Optional[str] = str(sol.get("tecnico_ixc_id") or "").strip() or None
    if not tecnico_ixc_id and sol.get("telegram_id"):
        try:
            tec_db = await get_tecnico_by_telegram_id(int(sol["telegram_id"]))
            if tec_db and tec_db.get("ixc_id"):
                tecnico_ixc_id = str(tec_db["ixc_id"])
        except Exception:
            tecnico_ixc_id = None

    os_consulta_disponivel = hasattr(ixc_cli, "os_abertas_do_cliente")

    for c in clientes[:8]:
        cid = str(c.get("id"))
        contratos = [
            {
                "id": k.get("id"),
                "status": k.get("status"),
                "status_label": STATUS_CONTRATO.get(k.get("status"), k.get("status")),
                "status_internet": k.get("status_internet"),
            }
            for k in await ixc_cli.contratos_do_cliente(cid)
        ]
        logins: List[Dict[str, Any]] = []
        if hasattr(ixc_cli, "logins_do_cliente"):
            try:
                logins = await ixc_cli.logins_do_cliente(cid) or []
            except Exception:
                logins = []

        os_abertas: List[Dict[str, Any]] = []
        if os_consulta_disponivel:
            try:
                os_abertas = await ixc_cli.os_abertas_do_cliente(cid) or []
            except Exception:
                os_abertas = []

        fibras = []
        for o in onus_clientes_fibra:
            if str(o.get("id_cliente")) != cid:
                continue
            fibras.append({
                "id": o.get("id"),
                "mac": o.get("mac"),
                "id_contrato": o.get("id_contrato"),
                "id_login": o.get("id_login"),
                "id_transmissor": o.get("id_transmissor"),
                "id_caixa_ftth": o.get("id_caixa_ftth"),
                "ftth_porta": o.get("ftth_porta") or o.get("porta_ftth"),
                "porta_ftth": o.get("porta_ftth") or o.get("ftth_porta"),
                "ponid": o.get("ponid") or o.get("pon_id"),
                "slot": o.get("slot") or o.get("slotno"),
                "porta_pon": o.get("porta_pon") or o.get("ponno"),
                "slotno": o.get("slotno") or o.get("slot"),
                "ponno": o.get("ponno") or o.get("porta_pon"),
                "onu_tipo": o.get("onu_tipo") or o.get("modelo"),
                "id_perfil": o.get("id_perfil"),
                "vlan": o.get("vlan"),
                "nome": o.get("nome"),
                "mac_confere": bool(mac4) and _mac_limpo(o.get("mac")).endswith(mac4),
            })
        candidatos.append({
            "id_cliente": cid,
            "razao": c.get("razao"),
            "origem_resolucao": cliente_origem,
            "contratos": contratos,
            "logins": logins,
            "fibras": fibras,
            "os_abertas": os_abertas,
            "tem_os_aberta": bool(os_abertas),
            "tem_os_hoje": any(_os_eh_de_hoje(x, hoje_iso) for x in os_abertas),
            "tem_os_do_tecnico": bool(
                tecnico_ixc_id and any(str(x.get("id_tecnico") or "") == str(tecnico_ixc_id) for x in os_abertas)
            ),
        })

    # 3) Consulta do MAC estritamente em Provedor -> Autorizar ONUs (fh_onu_nao_autorizadas) com preferência pelo ponto 7
    onus_final: List[Dict[str, Any]] = []
    onus_ponto_preferido: List[Dict[str, Any]] = []
    onus_nao_aut_match: List[Dict[str, Any]] = []
    onus_nao_aut_disponiveis: List[Dict[str, Any]] = []
    papel_mac = "SEM_MAC" if not mac4 else "NAO_ENCONTRADO"
    exige_onu_nova = (
        tipo_sol == "troca_equipamento"
        or (tipo_sol == "mudanca_endereco" and (troca_ont_solicitada or bool(extras.get("mac4_antigo"))))
    )

    if mac4:
        donos = {c["id_cliente"]: c["razao"] for c in candidatos}
        for o in onus_nao_aut:
            mac_val = o.get("mac") or o.get("serial") or o.get("sn") or ""
            if _mac_limpo(mac_val).endswith(mac4):
                item = {
                    **o,
                    "id": o.get("id"),
                    "mac": mac_val,
                    "nao_autorizada": True,
                    "origem": "autorizar_onus",
                    "id_cliente": o.get("id_cliente"),
                    "razao": donos.get(str(o.get("id_cliente"))),
                }
                onus_nao_aut_match.append(item)

        onus_ponto_preferido = rules.selecionar_onu_ponto_preferido(onus_nao_aut_match, mac4)[:10]
        onus_final = onus_ponto_preferido
        if onus_nao_aut_match:
            papel_mac = "NOVA_NA_OLT"
        else:
            # Verifica se bate com uma fibra já cadastrada do próprio cliente em radpop_radio_cliente_fibra
            bate_fibra_cliente = any(
                f.get("mac_confere") for c in candidatos for f in (c.get("fibras") or [])
            )
            if bate_fibra_cliente and exige_onu_nova:
                papel_mac = "ANTIGA_JA_CADASTRADA"
                alertas.append(
                    f"⚠️ Possível inversão: o GPON {mac4} pertence à ONU ANTIGA já cadastrada no cliente "
                    "(e não aparece como nova ONU na OLT). Selecione a ONU nova ou corrija o GPON no painel."
                )
                lista_disp = list(onus_nao_aut)
                if not lista_disp and hasattr(ixc_cli, "listar_onus_nao_autorizadas"):
                    lista_disp = await _safe_call(ixc_cli.listar_onus_nao_autorizadas(), [])
                for o_disp in (lista_disp or [])[:15]:
                    onus_nao_aut_disponiveis.append({
                        "id": o_disp.get("id"),
                        "mac": o_disp.get("mac") or o_disp.get("serial") or o_disp.get("sn") or "",
                        "ponid": o_disp.get("ponid") or o_disp.get("pon_id") or "",
                        "olt_nome": o_disp.get("olt_nome") or "",
                        "id_transmissor": o_disp.get("id_transmissor") or "",
                        "modelo": o_disp.get("modelo") or o_disp.get("onu_tipo") or "",
                        "ponto_transmissao": o_disp.get("ponto_transmissao") or "",
                    })
            elif bate_fibra_cliente:
                papel_mac = "REMANEJAMENTO_ATUAL" if tipo_sol == "mudanca_endereco" else "JA_CADASTRADA_CLIENTE"
            else:
                papel_mac = "NAO_ENCONTRADO"

        if not onus_final and papel_mac != "ANTIGA_JA_CADASTRADA":
            # Verifica se o MAC já existe em Clientes Fibra apenas para avisar claramente o operador
            ja_em_clientes_fibra = [
                o for o in onus_clientes_fibra
                if _mac_limpo(o.get("mac") or o.get("serial") or "").endswith(mac4)
            ]
            if ja_em_clientes_fibra:
                alertas.append(
                    f"MAC {mac4} não aparece em Provedor → Autorizar ONUs (já consta provisionado em Clientes Fibra)."
                )
            else:
                alertas.append(
                    f"Nenhuma ONU com MAC terminado em {mac4} encontrada em Provedor → Autorizar ONUs (após nova consulta)."
                )
        elif len(onus_final) > 1:
            alertas.append(f"{len(onus_final)} ONUs terminam em {mac4} em Provedor → Autorizar ONUs.")

    # 3.5) Trava de Segurança por O.S. (agenda de hoje + vínculo técnico + MAC na OLT)
    candidatos, validacao_os = _avaliar_trava_os(
        sol=sol,
        candidatos_originais=candidatos,
        onus_nao_aut_match=onus_nao_aut_match,
        onus_final=onus_final,
        tecnico_ixc_id=tecnico_ixc_id,
        os_consulta_disponivel=os_consulta_disponivel,
        hoje_iso=hoje_iso,
    )
    for mot in validacao_os.get("motivos") or []:
        if mot not in alertas:
            alertas.append(mot)

    # 4) Enriquecimento de contexto: ONU alvo, Transmissor (POP/OLT), PON ID, CTO e Ocupante da porta
    onu_alvo = onus_ponto_preferido[0] if len(onus_ponto_preferido) == 1 else (
        onus_ponto_preferido[0] if onus_ponto_preferido else None
    )
    # IMPORTANTE: quando papel_mac == "ANTIGA_JA_CADASTRADA" em troca_equipamento ou mudanca_endereco com troca_ont_solicitada,
    # NÃO define a fibra antiga como onu_alvo (nova ONU) para impedir provisionar a ONU queimada!
    bloquear_onu_antiga_como_alvo = (
        papel_mac == "ANTIGA_JA_CADASTRADA"
        and (tipo_sol == "troca_equipamento" or (tipo_sol == "mudanca_endereco" and troca_ont_solicitada))
    )
    if not onu_alvo and not bloquear_onu_antiga_como_alvo and len(candidatos) == 1 and candidatos[0]["fibras"]:
        conf = [f for f in candidatos[0]["fibras"] if f.get("mac_confere")]
        if conf:
            onu_alvo = conf[0]
        elif not exige_onu_nova and not mac4:
            onu_alvo = candidatos[0]["fibras"][0]

    id_tx = str(onu_alvo.get("id_transmissor") or "") if isinstance(onu_alvo, dict) else ""
    if not id_tx and len(candidatos) == 1 and candidatos[0]["fibras"]:
        id_tx = str(candidatos[0]["fibras"][0].get("id_transmissor") or "")
    transmissor = transmissores_map.get(id_tx)
    if not transmissor and id_tx and hasattr(ixc_cli, "buscar_olt"):
        try:
            transmissor = await ixc_cli.buscar_olt(id_tx)
        except Exception:
            transmissor = None

    pon_id = None
    if isinstance(onu_alvo, dict):
        pon_id = onu_alvo.get("ponid") or onu_alvo.get("pon_id")
        if not pon_id and onu_alvo.get("slot") is not None and onu_alvo.get("porta_pon") is not None:
            pon_id = f"{onu_alvo.get('slot')}/{onu_alvo.get('porta_pon')}"

    id_caixa_op = str(extras.get("id_caixa_operador") or "").strip()
    cto_op = str(extras.get("cto_operador") or "").strip()
    porta_op = str(extras.get("porta_operador") or "").strip()

    ctos_candidatas: List[Dict[str, Any]] = []
    cto_escolhida: Optional[Dict[str, Any]] = None
    if id_caixa_op:
        desc_op = cto_op
        if not desc_op and hasattr(ixc_cli, "buscar_caixa_ftth"):
            try:
                cx_op = await ixc_cli.buscar_caixa_ftth(id_caixa_op)
                if isinstance(cx_op, dict):
                    desc_op = str(cx_op.get("descricao") or cx_op.get("nome") or "").strip()
            except Exception:
                pass
        cto_escolhida = {"id": id_caixa_op, "descricao": desc_op or id_caixa_op}
        ctos_candidatas = [cto_escolhida]
    else:
        termo_cto = cto_op or sol.get("cto")
        alias_map = learned.get("alias_caixa_ftth") if isinstance(learned.get("alias_caixa_ftth"), dict) else {}
        termo_cto_norm = _norm_alias_cto(termo_cto)
        id_caixa_aprendido = ""
        chave_alias_usada = ""
        if termo_cto_norm and alias_map:
            if termo_cto_norm in alias_map:
                id_caixa_aprendido = str(alias_map[termo_cto_norm] or "").strip()
                chave_alias_usada = termo_cto_norm
            elif termo_cto_norm.startswith("cto ") and termo_cto_norm[4:].strip() in alias_map:
                chave_sem_cto = termo_cto_norm[4:].strip()
                id_caixa_aprendido = str(alias_map[chave_sem_cto] or "").strip()
                chave_alias_usada = chave_sem_cto

        if id_caixa_aprendido:
            cx_aprendida: Optional[Dict[str, Any]] = None
            if hasattr(ixc_cli, "buscar_caixa_ftth"):
                cx_aprendida = await _safe_call(ixc_cli.buscar_caixa_ftth(id_caixa_aprendido), None)
            if not cx_aprendida and hasattr(ixc_cli, "listar_caixas_ftth"):
                cxs_ap = await _safe_call(ixc_cli.listar_caixas_ftth(id_caixa_aprendido), [])
                for cx_item in (cxs_ap or []):
                    if str(cx_item.get("id") or "") == id_caixa_aprendido:
                        cx_aprendida = cx_item
                        break
            if not isinstance(cx_aprendida, dict) or not cx_aprendida.get("id"):
                cx_aprendida = {"id": id_caixa_aprendido, "descricao": str(termo_cto or id_caixa_aprendido)}
            ctos_candidatas = [cx_aprendida]
            cto_escolhida = cx_aprendida
            if chave_alias_usada:
                try:
                    from database import learning as _learning_db
                    reg_uso = getattr(_learning_db, "registrar_uso_regra", None)
                    if callable(reg_uso):
                        await reg_uso("alias_caixa_ftth", chave_alias_usada)
                except Exception:
                    pass

        if not cto_escolhida and termo_cto:
            try:
                from services import geo_cto as _geo_cto
                cx_geo = await _geo_cto.localizar_caixa_malha_por_termo(
                    str(termo_cto),
                    pon_id_olt=pon_id,
                )
                if isinstance(cx_geo, dict) and cx_geo.get("ixc_caixa_id"):
                    cto_escolhida = {
                        "id": str(cx_geo["ixc_caixa_id"]),
                        "descricao": str(cx_geo.get("codigo_erp") or termo_cto),
                    }
                    ctos_candidatas = [cto_escolhida]
            except Exception:
                pass

        if not cto_escolhida and termo_cto and hasattr(ixc_cli, "listar_caixas_ftth"):
            try:
                caixas_raw = await ixc_cli.listar_caixas_ftth(termo_cto) or []
                ctos_candidatas = rules.validar_cto_por_pon_id(caixas_raw, termo_cto, pon_id)
                if not ctos_candidatas and caixas_raw:
                    ctos_candidatas = caixas_raw
            except Exception:
                ctos_candidatas = []
            cto_escolhida = ctos_candidatas[0] if len(ctos_candidatas) == 1 else None

    if isinstance(cto_escolhida, dict) and cto_escolhida.get("id"):
        id_caixa_alvo = str(cto_escolhida.get("id"))
    elif tipo_sol == "mudanca_endereco":
        # Em mudança de endereço, não herda automaticamente a caixa antiga da ONU
        id_caixa_alvo = ""
    else:
        id_caixa_alvo = str(onu_alvo.get("id_caixa_ftth") or "") if isinstance(onu_alvo, dict) else ""

    porta_alvo = porta_op or str(sol.get("porta") or "")
    id_cli_sol = str(candidatos[0]["id_cliente"]) if len(candidatos) == 1 else ""
    ocupante = await verificar_ocupante_porta(ixc_cli, id_caixa_alvo, porta_alvo, id_cli_sol)

    # 5) Regras legadas por tipo + Geração do Plano RPA
    pronto = False
    if tipo_sol == "instalacao" and cfg.get("valida_contrato"):
        liberados = cfg.get("status_contrato_liberados", ["P", "A"])
        if len(candidatos) != 1:
            alertas.append("Instalação exige exatamente 1 cliente identificado.")
        else:
            cand = candidatos[0]
            match = [f for f in cand["fibras"] if f["mac_confere"]] or onus_ponto_preferido
            if not match:
                alertas.append(f"O GPON {mac4} não confere com o final do MAC das ONUs do cliente.")
            else:
                ctr = [
                    k for k in cand["contratos"]
                    if str(k["id"]) == str(match[0].get("id_contrato"))
                ] or cand["contratos"]
                if len(ctr) != 1:
                    alertas.append("Mais de um contrato possível — confirme qual.")
                elif ctr[0]["status"] not in liberados:
                    alertas.append(
                        f"Contrato {ctr[0]['id']} está “{ctr[0]['status_label']}” "
                        f"(liberado só para: {', '.join(STATUS_CONTRATO.get(s, s) for s in liberados)})."
                    )
                else:
                    pronto = True
    elif tipo_sol not in ("instalacao", "troca_equipamento", "mudanca_endereco"):
        alertas.append("Este tipo de serviço sempre exige validação manual do operador.")

    for campo in cfg.get("campos_recomendados", []):
        if campo == "cto" and (id_caixa_op or cto_op or sol.get("cto")):
            continue
        if not sol.get(campo):
            alertas.append(f"Campo recomendado não informado: {campo.upper()}.")

    extras_sol = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    auth_operador = extras_sol.get("autenticacao_operador")
    id_contrato_operador = extras_sol.get("id_contrato_operador")

    contexto_plano = {
        "candidatos": candidatos,
        "cliente_origem": cliente_origem,
        "onus_candidatas": onus_ponto_preferido,
        "onu": onu_alvo,
        "papel_mac": papel_mac,
        "onus_nao_aut_disponiveis": onus_nao_aut_disponiveis,
        "ctos_candidatas": ctos_candidatas,
        "cto": cto_escolhida,
        "transmissor": transmissor,
        "pon_id": pon_id,
        "ocupante": ocupante,
        "validacao_os": validacao_os,
    }
    if auth_operador:
        contexto_plano["autenticacao"] = auth_operador
    if id_contrato_operador:
        contexto_plano["id_contrato_operador"] = str(id_contrato_operador)
    if id_caixa_op:
        contexto_plano["id_caixa_operador"] = id_caixa_op
    if cto_op:
        contexto_plano["cto_operador"] = cto_op
    if porta_op:
        contexto_plano["porta_operador"] = porta_op

    plano = planner.gerar_plano(sol, contexto_plano)
    for al in plano.get("alertas", []):
        if al not in alertas:
            alertas.append(al)

    if plano.get("classificacao") in ("MANUAL", "BLOQUEADO", "REQUER_ESCOLHA") or not validacao_os.get("aprovada", True):
        nivel = "validar"
    else:
        nivel = "pronto" if pronto or plano.get("classificacao") == "AUTOMATICO_COM_CONFIRMACAO" else "validar"

    return {
        "candidatos": candidatos,
        "cliente_origem": cliente_origem,
        "onus_final": onus_final,
        "papel_mac": papel_mac,
        "onus_nao_aut_disponiveis": onus_nao_aut_disponiveis,
        "alertas": alertas,
        "nivel": nivel,
        "classificacao": plano.get("classificacao"),
        "autenticacao": plano.get("autenticacao"),
        "autenticacao_origem": "operador" if auth_operador else "ixc",
        "pop": plano.get("pop"),
        "olt": plano.get("olt"),
        "validacao_os": validacao_os,
        "plano": plano,
        "contexto_plano": contexto_plano,
    }

import base64
import logging
import re
from typing import Optional, Dict, Any, List
import httpx
from config import settings

logger = logging.getLogger(__name__)

class IXCClient:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, verify_ssl: Optional[bool] = None):
        self.base_url = (base_url or settings.IXC_URL).rstrip("/")
        self.token = token or settings.IXC_TOKEN
        self.verify_ssl = bool(getattr(settings, "IXC_VERIFY_SSL", True) if verify_ssl is None else verify_ssl)
        self._auth_header = self._build_auth_header()

    def _build_auth_header(self) -> str:
        """Gera o cabeçalho Authorization em Base64 conforme especificação da API IXC."""
        raw_token = self.token.strip()
        encoded = base64.b64encode(raw_token.encode("utf-8")).decode("utf-8")
        return f"Basic {encoded}"

    def _get_headers(self, is_list: bool = False) -> Dict[str, str]:
        headers = {
            "Authorization": self._auth_header,
            "Content-Type": "application/json",
        }
        if is_list:
            headers["ixcsoft"] = "listar"
        return headers

    @staticmethod
    def _check_rn_a13(endpoint: str) -> None:
        if "su_oss_chamado_fechar" in (endpoint or "").lower():
            raise PermissionError(
                "OS-NAO-FECHA: Baixa de OS e exclusiva do instalador; bloqueado por seguranca."
            )

    @staticmethod
    def _safe_parse_response(response: httpx.Response) -> Dict[str, Any]:
        """Decodifica respostas do IXC tolerando bytes Latin-1/ANSI da OLT e relatórios HTML."""
        import json as _json
        raw_bytes = response.content or b""
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1", errors="replace")

        text_strip = text.strip()
        if not text_strip:
            return {"type": "success", "message": ""}
        try:
            parsed = _json.loads(text_strip)
            if isinstance(parsed, dict):
                return parsed
            return {"type": "success", "data": parsed, "message": str(parsed)[:500]}
        except Exception:
            # Resposta em HTML ou texto puro da OLT (ex.: modal 'Relatório - ONU autorizada com sucesso!' ou potência)
            limpo = re.sub(r"<[^>]+>", " ", text_strip)
            limpo = re.sub(r"\s+", " ", limpo).strip()
            up = limpo.upper()
            eh_erro = (
                ("ERRO" in up or "FALHA" in up or "SYSTEM IS BUSY" in up)
                and "SUCESSO" not in up
                and "AUTORIZADA COM SUCESSO" not in up
            )
            return {
                "type": "error" if eh_erro else "success",
                "message": limpo[:800],
                "raw_text": limpo[:2000],
            }

    _RETRYABLE_HTTP_CODES = {429, 502, 503, 504}

    async def _post(self, endpoint: str, payload: Dict[str, Any], is_list: bool = False) -> Dict[str, Any]:
        import asyncio as _asyncio
        self._check_rn_a13(endpoint)
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        headers = self._get_headers(is_list=is_list)
        async with httpx.AsyncClient(timeout=30.0, verify=self.verify_ssl) as client:
            for tentativa in range(1, 3):
                try:
                    response = await client.post(url, json=payload, headers=headers)
                    if response.status_code in self._RETRYABLE_HTTP_CODES and tentativa == 1:
                        logger.warning("HTTP %s em POST %s; tentando novamente em 1s...", response.status_code, url)
                        await _asyncio.sleep(1.0)
                        continue
                    response.raise_for_status()
                    return self._safe_parse_response(response)
                except httpx.HTTPStatusError as e:
                    logger.error(f"Erro HTTP {e.response.status_code} em {url}: {e.response.text}")
                    return {"type": "error", "message": f"Erro HTTP {e.response.status_code}: {e.response.text}"}
                except httpx.TimeoutException as e:
                    if tentativa == 1:
                        logger.warning("Timeout em POST %s; tentando novamente em 1s...", url)
                        await _asyncio.sleep(1.0)
                        continue
                    logger.error(f"Timeout ao chamar {url}: {str(e)}")
                    return {"type": "error", "message": f"Timeout: {e}"}
                except Exception as e:
                    logger.error(f"Exceção ao chamar {url}: {str(e)}")
                    return {"type": "error", "message": str(e)}
        return {"type": "error", "message": f"Falha após retentativas em POST {url}"}

    async def _put(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        import asyncio as _asyncio
        self._check_rn_a13(endpoint)
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        headers = self._get_headers(is_list=False)
        async with httpx.AsyncClient(timeout=30.0, verify=self.verify_ssl) as client:
            for tentativa in range(1, 3):
                try:
                    response = await client.put(url, json=payload, headers=headers)
                    if response.status_code in self._RETRYABLE_HTTP_CODES and tentativa == 1:
                        logger.warning("HTTP %s em PUT %s; tentando novamente em 1s...", response.status_code, url)
                        await _asyncio.sleep(1.0)
                        continue
                    response.raise_for_status()
                    return self._safe_parse_response(response)
                except httpx.HTTPStatusError as e:
                    logger.error(f"Erro PUT {e.response.status_code} em {url}: {e.response.text}")
                    return {"type": "error", "message": f"Erro HTTP {e.response.status_code}: {e.response.text}"}
                except httpx.TimeoutException as e:
                    if tentativa == 1:
                        logger.warning("Timeout em PUT %s; tentando novamente em 1s...", url)
                        await _asyncio.sleep(1.0)
                        continue
                    logger.error(f"Timeout ao chamar PUT {url}: {str(e)}")
                    return {"type": "error", "message": f"Timeout: {e}"}
                except Exception as e:
                    logger.error(f"Exceção ao chamar PUT {url}: {str(e)}")
                    return {"type": "error", "message": str(e)}
        return {"type": "error", "message": f"Falha após retentativas em PUT {url}"}

    async def _delete(self, endpoint: str) -> Dict[str, Any]:
        self._check_rn_a13(endpoint)
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        headers = self._get_headers(is_list=False)
        async with httpx.AsyncClient(timeout=30.0, verify=self.verify_ssl) as client:
            try:
                response = await client.delete(url, headers=headers)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                logger.error(f"Erro DELETE {e.response.status_code} em {url}: {e.response.text}")
                return {"type": "error", "message": f"Erro HTTP {e.response.status_code}: {e.response.text}"}
            except Exception as e:
                logger.error(f"Exceção ao chamar DELETE {url}: {str(e)}")
                return {"type": "error", "message": str(e)}

    @staticmethod
    def _decode_php_serialized_dict(b64_str: str) -> Dict[str, str]:
        """Decodifica o 'id' base64 PHP-serialized retornado pelo grid fh_onu_nao_autorizadas."""
        out: Dict[str, str] = {}
        if not b64_str or not isinstance(b64_str, str):
            return out
        try:
            raw = base64.b64decode(b64_str).decode("utf-8", errors="ignore")
        except Exception:
            return out
        # Padrão PHP array: s:<len>:"KEY";(s:<len>:"VAL"|i:<num>|N);
        for m in re.finditer(r's:\d+:"([^"]+)";(?:s:\d+:"([^"]*)"|i:(-?\d+))', raw):
            k = m.group(1)
            v = m.group(2) if m.group(2) is not None else (m.group(3) or "")
            out[k] = v
        return out

    @classmethod
    def _normalizar_jqgrid_rows(cls, tabela: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normaliza linhas no formato jqGrid ({id, cell: [...]}) usado por fh_onu_nao_autorizadas."""
        out: List[Dict[str, Any]] = []
        for row in (rows or []):
            if not isinstance(row, dict):
                continue
            if "cell" not in row:
                out.append(row)
                continue
            cell = row.get("cell") or []
            row_id = str(row.get("id") or "")
            dec = cls._decode_php_serialized_dict(row_id)
            olt_nome = str(cell[0]) if len(cell) > 0 else ""
            ponto = str(cell[1]) if len(cell) > 1 else ""
            chassi = dec.get("CHASSI") or (str(cell[2]) if len(cell) > 2 else "")
            slot = dec.get("SLOT") or (str(cell[3]) if len(cell) > 3 else "")
            pon = dec.get("PON") or (str(cell[4]) if len(cell) > 4 else "")
            modelo = dec.get("MODELO") or (str(cell[5]) if len(cell) > 5 else "")
            mac = dec.get("MAC") or (str(cell[6]) if len(cell) > 6 else "")
            ponid = dec.get("PONID") or (f"{chassi}/{slot}/{pon}" if slot and pon else "")
            out.append({
                "id": row_id,
                "id_onu_nao_autorizada": row_id,
                "id_transmissor": dec.get("ID") or "",
                "olt_nome": olt_nome,
                "ponto_transmissao": ponto,
                "chassi": chassi,
                "frame": dec.get("FRAME") or chassi,
                "slot": slot,
                "porta_pon": pon,
                "ponid": ponid,
                "modelo": modelo,
                "eqid": dec.get("EQID") or "",
                "mac": mac,
                "nao_autorizada": True,
                "origem": "autorizar_onus" if "nao_autorizadas" in tabela else tabela,
            })
        return out

    async def listar(
        self,
        tabela: str,
        qtype: str,
        query: str,
        oper: str = "=",
        page: int = 1,
        rp: int = 20
    ) -> List[Dict[str, Any]]:
        """Realiza busca na tabela informada da API do IXC (suporta 'registros' e jqGrid 'rows')."""
        if "." not in qtype:
            qtype = f"{tabela}.{qtype}"
        if oper.upper() == "LIKE":
            oper = "L"
        payload = {
            "qtype": qtype,
            "query": query,
            "oper": oper,
            "page": str(page),
            "rp": str(rp),
            "sortname": f"{tabela}.id",
            "sortorder": "desc"
        }
        res = await self._post(tabela, payload, is_list=True)
        if isinstance(res, dict):
            if "registros" in res:
                return res.get("registros", [])
            if "rows" in res and isinstance(res.get("rows"), list):
                return self._normalizar_jqgrid_rows(tabela, res["rows"])
        return []

    async def listar_todos(self, tabela: str, qtype: str = "id", query: str = "0",
                           oper: str = ">", rp: int = 500, max_paginas: int = 200) -> List[Dict[str, Any]]:
        """Pagina a tabela inteira (suporta 'registros' e jqGrid 'rows')."""
        if "." not in qtype:
            qtype = f"{tabela}.{qtype}"
        todos: List[Dict[str, Any]] = []
        for page in range(1, max_paginas + 1):
            payload = {"qtype": qtype, "query": query, "oper": oper, "page": str(page),
                       "rp": str(rp), "sortname": f"{tabela}.id", "sortorder": "asc"}
            res = await self._post(tabela, payload, is_list=True)
            if not isinstance(res, dict):
                break
            if "registros" in res:
                regs = res.get("registros", [])
                eh_jqgrid = False
            elif "rows" in res and isinstance(res.get("rows"), list):
                regs = self._normalizar_jqgrid_rows(tabela, res["rows"])
                eh_jqgrid = True
            else:
                regs = []
                eh_jqgrid = False
            if not regs:
                break
            todos.extend(regs)
            if eh_jqgrid and "total" not in res and len(regs) < rp:
                break
            try:
                total = int(res.get("total", 0))
                if total and len(todos) >= total:
                    break
                if eh_jqgrid and not total and len(regs) < rp:
                    break
            except (TypeError, ValueError):
                if eh_jqgrid and len(regs) < rp:
                    break
        return todos

    # ==========================================================
    # Consultas usadas na validação das solicitações do grupo
    # ==========================================================
    _onus_cache: Dict[str, Any] = {"ts": 0.0, "data": []}

    async def todas_onus(self, max_idade_s: int = 120) -> List[Dict[str, Any]]:
        """Consulta TODAS as ONUs (radpop_radio_cliente_fibra), com cache curto."""
        import time
        if time.time() - self._onus_cache["ts"] > max_idade_s:
            self._onus_cache["data"] = await self.listar_todos("radpop_radio_cliente_fibra")
            self._onus_cache["ts"] = time.time()
        return self._onus_cache["data"]

    async def buscar_cliente_por_id(self, id_cliente: str) -> Optional[Dict[str, Any]]:
        """Busca cadastro do cliente diretamente pelo ID exato (`cliente.id = id_cliente`)."""
        cid = str(id_cliente or "").strip()
        if not cid:
            return None
        regs = await self.listar("cliente", qtype="cliente.id", query=cid, oper="=", rp=1)
        return regs[0] if regs else None

    async def buscar_os_por_id(self, id_os: str) -> Optional[Dict[str, Any]]:
        """Busca Ordem de Serviço diretamente pelo ID exato (`su_oss_chamado.id = id_os`)."""
        oid = str(id_os or "").strip()
        if not oid:
            return None
        regs = await self.listar("su_oss_chamado", qtype="su_oss_chamado.id", query=oid, oper="=", rp=1)
        if not regs:
            return None
        item = dict(regs[0])
        st = str(item.get("status") or "").strip().upper()
        item["status_label"] = self.STATUS_OS_LABELS.get(st, st or "Aberta")
        return item

    async def buscar_clientes_por_nome(self, nome: str) -> List[Dict[str, Any]]:
        """Cadastro > Razão social (tabela 'cliente')."""
        res = await self.listar("cliente", "razao", nome, oper="L", rp=10)
        if not res and len(nome.split()) > 2:  # tenta primeiro + último nome
            partes = nome.split()
            res = await self.listar("cliente", "razao", f"{partes[0]} {partes[-1]}", oper="L", rp=10)
        return res

    async def contratos_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return await self.listar("cliente_contrato", "id_cliente", str(id_cliente), rp=20)

    _transmissores_cache: Dict[str, Any] = {"ts": 0.0, "data": []}
    _onus_vivas_cache: Dict[str, Any] = {"ts": 0.0, "data": []}
    _ultima_nova_consulta_ts: float = 0.0
    _locks_por_loop: Dict[int, Any] = {}

    async def listar_transmissores(self, usar_cache: bool = False, ttl_s: float = 300.0) -> List[Dict[str, Any]]:
        """Lista transmissores/OLTs da tabela 'radpop_radio'."""
        import time as _time
        agora = _time.monotonic()
        if usar_cache and IXCClient._transmissores_cache["data"] and (agora - IXCClient._transmissores_cache["ts"]) < ttl_s:
            return list(IXCClient._transmissores_cache["data"])
        dados = await self.listar_todos("radpop_radio")
        if dados:
            IXCClient._transmissores_cache = {"ts": agora, "data": list(dados)}
        return dados

    @classmethod
    def _mesclar_listas_onus(
        cls,
        prioritarias: List[Dict[str, Any]],
        secundarias: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Mescla listas de ONUs não autorizadas preservando a versão ao vivo da OLT sem duplicar."""
        vistos: set[str] = set()
        combinadas: List[Dict[str, Any]] = []
        for origem_lista in (prioritarias or [], secundarias or []):
            for item in origem_lista:
                if not isinstance(item, dict):
                    continue
                mac_raw = item.get("mac") or item.get("serial") or item.get("sn") or ""
                mac_clean = re.sub(r"[^0-9A-Fa-f]", "", str(mac_raw)).upper()
                id_tx = str(item.get("id_transmissor") or item.get("id_olt") or "")
                pon_id = str(item.get("ponid") or item.get("pon_id") or "")
                chave = f"{id_tx}|{mac_clean}|{pon_id}" if mac_clean else str(item.get("id") or "")
                if chave and chave in vistos:
                    continue
                if chave:
                    vistos.add(chave)
                copia = dict(item)
                copia["nao_autorizada"] = True
                copia.setdefault("origem", "autorizar_onus")
                copia.setdefault("id_onu_nao_autorizada", item.get("id"))
                combinadas.append(copia)
        return combinadas

    async def listar_onus_por_olt_ao_vivo(self, id_olt: str) -> List[Dict[str, Any]]:
        """
        Executa a consulta ao vivo de ONUs não autorizadas diretamente na OLT via IXC
        (`Fluxos > Autorizar ONU > 3. ONU não autorizada por OLT`, `grid_param` com `id_olt`).
        """
        import json as _json
        oid = str(id_olt or "").strip()
        if not oid:
            return []
        gp = _json.dumps([{"TB": "id_olt", "OP": "=", "P": oid}])
        res = await self._post(
            "fh_onu_nao_autorizadas",
            {"grid_param": gp, "page": "1", "rp": "200"},
            is_list=True,
        )
        if not isinstance(res, dict):
            return []
        if "rows" in res and isinstance(res.get("rows"), list):
            itens = self._normalizar_jqgrid_rows("fh_onu_nao_autorizadas", res["rows"])
        elif "registros" in res and isinstance(res.get("registros"), list):
            itens = list(res["registros"])
        else:
            itens = []
        for it in itens:
            if not it.get("id_transmissor"):
                it["id_transmissor"] = oid
        return itens

    async def realizar_nova_consulta_onus(
        self,
        id_transmissor: Optional[str] = None,
        forcar: bool = False,
    ) -> Dict[str, Any]:
        """
        Varre ao vivo todas as OLTs ativas em paralelo (`fh_onu_nao_autorizadas` + `grid_param` `id_olt`),
        replicando via API o efeito exato de 'Provedor > Clientes Fibra > Consultar ONUs' no ERP IXC
        (já que `fh_onu_nao_autorizadas` sem `grid_param` lê apenas cache antigo e `_22395` não existe na API).
        """
        import asyncio as _asyncio
        import time as _time
        from services import rules as _rules

        cfg = _rules.load_rules()
        cooldown = float(cfg.get("cooldown_nova_consulta_segundos", 30) or 0)
        agora = _time.monotonic()
        if (
            not forcar
            and not id_transmissor
            and cooldown > 0
            and IXCClient._ultima_nova_consulta_ts > 0
            and (agora - IXCClient._ultima_nova_consulta_ts) < cooldown
        ):
            return {
                "type": "skipped",
                "motivo": "cooldown",
                "total_vivas": len(IXCClient._onus_vivas_cache.get("data") or []),
            }

        loop = _asyncio.get_running_loop()
        loop_id = id(loop)
        lock = IXCClient._locks_por_loop.get(loop_id)
        if lock is None:
            if len(IXCClient._locks_por_loop) > 16:
                IXCClient._locks_por_loop.clear()
            lock = _asyncio.Lock()
            IXCClient._locks_por_loop[loop_id] = lock

        async with lock:
            agora_inner = _time.monotonic()
            if (
                not forcar
                and not id_transmissor
                and cooldown > 0
                and IXCClient._ultima_nova_consulta_ts > 0
                and (agora_inner - IXCClient._ultima_nova_consulta_ts) < 2.5
            ):
                return {
                    "type": "coalesced",
                    "total_vivas": len(IXCClient._onus_vivas_cache.get("data") or []),
                }

            try:
                if id_transmissor:
                    ids_olt = [str(id_transmissor)]
                else:
                    txs = await self.listar_transmissores(usar_cache=True) or []
                    ids_olt = [
                        str(t["id"])
                        for t in txs
                        if t.get("id") is not None and str(t.get("ativo", "S")).strip().upper() != "N"
                    ]

                vivas: List[Dict[str, Any]] = []
                if ids_olt:
                    resultados_olts = await _asyncio.gather(
                        *(self.listar_onus_por_olt_ao_vivo(oid) for oid in ids_olt),
                        return_exceptions=True,
                    )
                    for oid, r_olt in zip(ids_olt, resultados_olts):
                        if isinstance(r_olt, Exception):
                            logger.warning("Aviso ao varrer OLT #%s em fh_onu_nao_autorizadas: %s", oid, r_olt)
                        elif isinstance(r_olt, list):
                            vivas.extend(r_olt)

                # Mescla com a tabela global do IXC (que acabou de ser atualizada pelas chamadas grid_param)
                tabela_global = (
                    await self.listar_todos("fh_onu_nao_autorizadas")
                    if not id_transmissor
                    else list(IXCClient._onus_vivas_cache.get("data") or [])
                )
                consolidada = self._mesclar_listas_onus(vivas, tabela_global)
                ts_fim = _time.monotonic()
                IXCClient._onus_vivas_cache = {"ts": ts_fim, "data": consolidada}
                if not id_transmissor:
                    IXCClient._ultima_nova_consulta_ts = ts_fim

                logger.info(
                    "Varredura ao vivo de ONUs concluída em %d OLT(s): %d viva(s) nas OLTs, %d total consolidado.",
                    len(ids_olt),
                    len(vivas),
                    len(consolidada),
                )
                return {
                    "type": "success",
                    "endpoint": "fh_onu_nao_autorizadas(grid_param:id_olt)",
                    "olts_consultadas": len(ids_olt),
                    "onus_vivas": len(vivas),
                    "total_consolidado": len(consolidada),
                }
            except Exception as e:
                logger.warning("Falha na varredura ao vivo de ONUs nas OLTs: %s", e)
                return {"type": "error", "endpoint": "fh_onu_nao_autorizadas", "message": str(e)}

    async def listar_onus_nao_autorizadas(self, id_olt: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lista ONUs em Provedor -> Autorizar ONUs ('fh_onu_nao_autorizadas'), mesclando cache vivo das OLTs."""
        import time as _time
        if id_olt:
            return await self.listar_onus_por_olt_ao_vivo(str(id_olt))
        tabela_regs = await self.listar_todos("fh_onu_nao_autorizadas")
        cache_vivo = IXCClient._onus_vivas_cache.get("data") or []
        cache_fresco = (_time.monotonic() - float(IXCClient._onus_vivas_cache.get("ts") or 0.0)) < 90.0
        if cache_fresco and cache_vivo:
            return self._mesclar_listas_onus(cache_vivo, tabela_regs)
        return self._mesclar_listas_onus(tabela_regs, [])

    async def consultar_mac_para_provisionamento(
        self,
        mac4: str,
        id_olt: Optional[str] = None,
        atualizar_antes: bool = True,
        forcar_atualizacao: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Localiza o MAC/Serial para provisionamento garantindo descoberta na 1ª tentativa:
        1) Se não for forçado, verifica primeiro a lista consolidada rápida (~0.2s).
        2) Se o MAC ainda não constar (ONU recém-conectada em campo!) ou `forcar_atualizacao=True`,
           dispara imediatamente a varredura ao vivo em paralelo em todas as OLTs ativas (`grid_param: id_olt`),
           eliminando a necessidade de ir manualmente em 'Provedor > Clientes Fibra > Consultar ONUs'.
        """
        import asyncio as _asyncio
        mac_alvo = re.sub(r"[^0-9A-Fa-f]", "", str(mac4 or "")).upper()

        def _filtrar(regs_in: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            achados: List[Dict[str, Any]] = []
            for o in (regs_in or []):
                mac_val = o.get("mac") or o.get("serial") or o.get("sn") or ""
                mac_limpo = re.sub(r"[^0-9A-Fa-f]", "", str(mac_val)).upper()
                if not mac_alvo or mac_limpo.endswith(mac_alvo) or mac_alvo in mac_limpo:
                    copia = dict(o)
                    copia["mac"] = mac_val
                    copia["nao_autorizada"] = True
                    copia["origem"] = "autorizar_onus"
                    copia.setdefault("id_onu_nao_autorizada", o.get("id"))
                    achados.append(copia)
            return achados

        # Passo 1: Consulta rápida na tabela/cache vivo se não foi pedido refresh forçado
        if not forcar_atualizacao:
            regs_iniciais = await self.listar_onus_nao_autorizadas(id_olt=id_olt)
            achados_iniciais = _filtrar(regs_iniciais)
            if achados_iniciais or not atualizar_antes:
                return achados_iniciais

        # Passo 2: Cache miss (ONU acabou de subir na OLT!) ou atualização forçada -> varre OLTs ao vivo!
        scan_res = await self.realizar_nova_consulta_onus(id_transmissor=id_olt, forcar=True)
        regs_vivos = await self.listar_onus_nao_autorizadas(id_olt=id_olt)
        achados_vivos = _filtrar(regs_vivos)
        if achados_vivos:
            return achados_vivos

        # Passo 3: Se o técnico enviou a mensagem no exato segundo em que plugou a fibra (ranging GPON ~2s),
        # faz 1 nova checagem curta nas OLTs quando há OLTs reais cadastradas.
        if atualizar_antes and mac_alvo and int(scan_res.get("olts_consultadas") or 0) > 0:
            await _asyncio.sleep(2.0)
            await self.realizar_nova_consulta_onus(id_transmissor=id_olt, forcar=True)
            regs_retry = await self.listar_onus_nao_autorizadas(id_olt=id_olt)
            return _filtrar(regs_retry)

        return []

    async def listar_caixas_ftth(self, termo: Optional[str] = None, limit: int = 0) -> List[Dict[str, Any]]:
        """Lista caixas de atendimento/CTOs da tabela 'rad_caixa_ftth' (suporta busca por descrição e ID exato)."""
        termo_limpo = str(termo or "").strip()
        if termo_limpo:
            rp = limit if limit and limit > 0 else 200
            por_desc = await self.listar("rad_caixa_ftth", "descricao", termo_limpo, oper="L", rp=rp)
            if not termo_limpo.isdigit():
                return por_desc
            por_id = await self.listar("rad_caixa_ftth", "id", termo_limpo, oper="=", rp=5)
            if not por_id:
                return por_desc
            vistos = set()
            combinado: List[Dict[str, Any]] = []
            for item in [*por_id, *por_desc]:
                cid = str(item.get("id") or "")
                if cid and cid in vistos:
                    continue
                if cid:
                    vistos.add(cid)
                combinado.append(item)
            return combinado[:rp] if limit and limit > 0 else combinado
        if limit and limit > 0:
            return await self.listar("rad_caixa_ftth", "id", "0", oper=">", rp=limit)
        return await self.listar_todos("rad_caixa_ftth")

    async def buscar_caixa_ftth(self, id_caixa: str) -> Optional[Dict[str, Any]]:
        """Busca uma caixa FTTH específica por ID em 'rad_caixa_ftth'."""
        cid = str(id_caixa or "").strip()
        if not cid:
            return None
        regs = await self.listar("rad_caixa_ftth", "id", cid, oper="=", rp=1)
        return regs[0] if regs else None

    async def logins_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        """Lista logins do cliente na tabela 'radusuarios'."""
        return await self.listar("radusuarios", "id_cliente", str(id_cliente), rp=50)

    @staticmethod
    def _porta_equivale(p1: Any, p2: Any) -> bool:
        s1 = str(p1 or "").strip()
        s2 = str(p2 or "").strip()
        if not s1 or not s2:
            return False
        if s1.isdigit() and s2.isdigit():
            return int(s1) == int(s2)
        return s1 == s2

    async def logins_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        """Busca logins na tabela 'radusuarios' ocupando a caixa e porta FTTH informadas."""
        regs = await self.listar("radusuarios", "id_caixa_ftth", str(id_caixa_ftth), rp=100)
        return [
            r for r in regs
            if str(r.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and (
                self._porta_equivale(r.get("ftth_porta"), porta)
                or self._porta_equivale(r.get("porta_ftth"), porta)
            )
        ]

    async def fibras_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        """Busca registros em 'radpop_radio_cliente_fibra' ocupando a caixa e porta FTTH informadas."""
        regs = await self.listar("radpop_radio_cliente_fibra", "id_caixa_ftth", str(id_caixa_ftth), rp=100)
        return [
            r for r in regs
            if str(r.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and (
                self._porta_equivale(r.get("porta_ftth"), porta)
                or self._porta_equivale(r.get("ftth_porta"), porta)
            )
        ]

    async def _resolver_id_fibra_por_mac(self, id_fibra: str, campos: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Quando id_fibra é o token base64 de fh_onu_nao_autorizadas, localiza o registro numérico em radpop_radio_cliente_fibra pelo MAC."""
        dec = self._decode_php_serialized_dict(str(id_fibra or ""))
        mac = (dec.get("MAC") or (campos or {}).get("mac") or "").strip()
        if not mac:
            return None
        regs = await self.listar("radpop_radio_cliente_fibra", "mac", mac, oper="L", rp=5)
        if regs:
            return regs[0]
        return None

    _perfil_cache: Dict[str, str] = {}

    async def buscar_comando_perfil_fibra(self, id_perfil: str) -> str:
        """Busca o script ('comando') de um perfil em 'radpop_radio_cliente_fibra_perfil'."""
        pid = str(id_perfil or "").strip()
        if not pid:
            return ""
        if pid in self._perfil_cache:
            return self._perfil_cache[pid]
        try:
            regs = await self.listar("radpop_radio_cliente_fibra_perfil", "id", pid, rp=1)
            if regs:
                cmd = str(regs[0].get("comando") or regs[0].get("comandos") or regs[0].get("script") or "").strip()
                if cmd:
                    self._perfil_cache[pid] = cmd
                    return cmd
        except Exception as e:
            logger.debug("Falha ao buscar comando do perfil %s: %s", pid, e)
        return ""

    async def atualizar_fibra(self, id_fibra: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        """Atualiza o registro da ONU (GET -> merge -> PUT). Respeita IXC_DRY_RUN e resolve token base64 de ONU nova."""
        id_alvo = str(id_fibra or "").strip()
        atual = (
            await self.listar("radpop_radio_cliente_fibra", "id", id_alvo, rp=1)
            if id_alvo.isdigit()
            else []
        )
        if not atual and not id_alvo.isdigit():
            reg_por_mac = await self._resolver_id_fibra_por_mac(id_alvo, campos)
            if reg_por_mac:
                atual = [reg_por_mac]
                id_alvo = str(reg_por_mac.get("id") or id_alvo)

        campos_norm: Dict[str, str] = {k: str(v) for k, v in campos.items() if v is not None}

        # Preenche automaticamente 'comandos' (script OLT) a partir do perfil se estiver em branco
        perfil_alvo = str(campos_norm.get("id_perfil") or (atual[0].get("id_perfil") if atual else "") or "").strip()
        comandos_atual = str(campos_norm.get("comandos") or (atual[0].get("comandos") if atual else "") or "").strip()
        if perfil_alvo and not comandos_atual and not settings.IXC_DRY_RUN:
            cmd_perfil = await self.buscar_comando_perfil_fibra(perfil_alvo)
            if cmd_perfil:
                campos_norm["comandos"] = cmd_perfil

        if not atual:
            if settings.IXC_DRY_RUN:
                dec = self._decode_php_serialized_dict(id_alvo)
                registro_antes = {
                    "id": id_alvo,
                    "mac": dec.get("MAC", ""),
                    "id_transmissor": dec.get("ID", ""),
                    "ponid": dec.get("PONID", ""),
                    "origem": "fh_onu_nao_autorizadas",
                }
                registro_depois = {**registro_antes, **campos_norm}
                logger.warning("[SIMULAÇÃO] PUT radpop_radio_cliente_fibra (ONU nova %s) %s", dec.get("MAC") or id_alvo[:16], campos_norm)
                return {
                    "type": "success",
                    "dry_run": True,
                    "id_fibra": id_alvo,
                    "antes": registro_antes,
                    "depois": registro_depois,
                    "message": f"SIMULAÇÃO (ONU nova): {campos_norm}",
                }
            # Em gravação real com ONU não autorizada (token base64):
            # 1) POST /fh_onu_nao_autorizadas_22396 {"get_id": token} -> cria registro em radpop_radio_cliente_fibra
            # 2) Localiza o id_cliente_fibra numérico e segue para o PUT completo (GET -> merge -> PUT)
            if not id_alvo.isdigit() and id_alvo:
                aut_res = await self.executar_autorizar_onu(id_alvo)
                if aut_res.get("type") == "error":
                    return aut_res
                novo_id = str(aut_res.get("id_fibra") or aut_res.get("id") or "").strip()
                if novo_id.isdigit():
                    atual = await self.listar("radpop_radio_cliente_fibra", "id", novo_id, rp=1)
                    id_alvo = novo_id
                if not atual:
                    reg_por_mac = await self._resolver_id_fibra_por_mac(id_alvo, campos_norm)
                    if reg_por_mac:
                        atual = [reg_por_mac]
                        id_alvo = str(reg_por_mac.get("id") or id_alvo)

        if not atual:
            return {"type": "error", "message": f"Registro de fibra {id_alvo[:32]} não encontrado."}

        registro_antes = dict(atual[0])
        # Nota sobre campo de porta da fibra: definir porta_ftth e manter ftth_porta se presente no registro
        val_porta = campos_norm.get("porta_ftth") or campos_norm.get("ftth_porta")
        if val_porta is not None:
            campos_norm["porta_ftth"] = str(val_porta)
            if "ftth_porta" in registro_antes or "ftth_porta" in campos_norm:
                campos_norm["ftth_porta"] = str(val_porta)
        registro_depois = {**registro_antes, **campos_norm}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] PUT radpop_radio_cliente_fibra/%s %s", id_alvo, campos_norm)
            return {
                "type": "success",
                "dry_run": True,
                "id_fibra": id_alvo,
                "antes": registro_antes,
                "depois": registro_depois,
                "message": f"SIMULAÇÃO: {campos_norm}",
            }
        res = await self._put(f"radpop_radio_cliente_fibra/{id_alvo}", registro_depois)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "id_fibra": id_alvo, "antes": registro_antes, "depois": registro_depois}
        # Passo 4 (Verificação pós-PUT): re-lê o registro no IXC para confirmar gravação real
        confirmado = await self.listar("radpop_radio_cliente_fibra", "id", id_alvo, rp=1)
        estado_pos = dict(confirmado[0]) if confirmado else registro_depois
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "id_fibra": id_alvo,
            "antes": registro_antes,
            "depois": estado_pos,
            "verificado_get": bool(confirmado),
        }

    async def criar_login(self, campos: Dict[str, Any]) -> Dict[str, Any]:
        """Cria um novo login na tabela 'radusuarios' (POST /webservice/v1/radusuarios). Respeita IXC_DRY_RUN."""
        payload = {
            "ativo": "S",
            "autenticacao_por_mac": "P",
            "relacionar_concentrador_ao_login": "H",
            "auto_preencher_ip": "H",
            "auto_preencher_mac": "H",
            "relacionar_ip_ao_login": "H",
            "relacionar_mac_ao_login": "H",
            "auto_preencher_ipv6": "H",
            "fixar_ipv6": "H",
            "relacionar_ipv6_ao_login": "H",
            "fixar_ip": "H",
            "login_simultaneo": "1",
            "senha_md5": "N",
            "mtu": "1500",
            "endereco_padrao_cliente": "S",
            "tipo_vinculo_plano": "D",
            "id_filial": "1",
            **{k: str(v) for k, v in campos.items() if v is not None},
        }
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST radusuarios %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "id": "SIM_LOGIN",
                "antes": {},
                "depois": payload,
                "message": f"SIMULAÇÃO: criar login {payload.get('login')}",
            }
        res = await self._post("radusuarios", payload)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "antes": {}, "depois": payload}
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": {},
            "depois": payload,
        }

    async def atualizar_login(self, id_login: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        """Atualiza o login em 'radusuarios' (GET -> merge -> PUT). Respeita IXC_DRY_RUN."""
        atual = await self.listar("radusuarios", "id", str(id_login), rp=1)
        if not atual:
            return {"type": "error", "message": f"Login {id_login} não encontrado."}
        registro_antes = dict(atual[0])
        campos_norm = {k: str(v) for k, v in campos.items() if v is not None}
        # Garante preservação do id_contrato original do login se não for explicitamente sobrescrito
        if registro_antes.get("id_contrato") and not campos_norm.get("id_contrato"):
            campos_norm["id_contrato"] = str(registro_antes["id_contrato"])
        registro_depois = {**registro_antes, **campos_norm}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] PUT radusuarios/%s %s", id_login, campos_norm)
            return {
                "type": "success",
                "dry_run": True,
                "antes": registro_antes,
                "depois": registro_depois,
                "message": f"SIMULAÇÃO: {campos_norm}",
            }
        res = await self._put(f"radusuarios/{id_login}", registro_depois)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "antes": registro_antes, "depois": registro_depois}
        # Passo 4 (Verificação pós-PUT): re-lê o login no IXC para confirmar id_contrato, login e autenticação
        confirmado = await self.listar("radusuarios", "id", str(id_login), rp=1)
        estado_pos = dict(confirmado[0]) if confirmado else registro_depois
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": registro_antes,
            "depois": estado_pos,
            "verificado_get": bool(confirmado),
        }

    async def limpar_caixa_porta_login(self, id_login: str) -> Dict[str, Any]:
        """Limpa caixa e porta FTTH ocupadas por um login."""
        return await self.atualizar_login(id_login, {"id_caixa_ftth": "0", "ftth_porta": "0"})

    async def atualizar_cliente(self, id_cliente: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        """Atualiza campos do cadastro do cliente em 'cliente' (GET -> merge -> PUT). Respeita IXC_DRY_RUN."""
        atual = await self.listar("cliente", "id", str(id_cliente), rp=1)
        if not atual:
            return {"type": "error", "message": f"Cliente {id_cliente} não encontrado."}
        registro_antes = dict(atual[0])
        campos_norm = {k: str(v) for k, v in campos.items() if v is not None}
        registro_depois = {**registro_antes, **campos_norm}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] PUT cliente/%s %s", id_cliente, campos_norm)
            return {
                "type": "success",
                "dry_run": True,
                "antes": registro_antes,
                "depois": registro_depois,
                "message": f"SIMULAÇÃO: {campos_norm}",
            }
        res = await self._put(f"cliente/{id_cliente}", registro_depois)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "antes": registro_antes, "depois": registro_depois}
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": registro_antes,
            "depois": registro_depois,
        }

    async def atualizar_contrato(self, id_contrato: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        """Atualiza campos do contrato em 'cliente_contrato' (GET -> merge -> PUT). Respeita IXC_DRY_RUN."""
        atual = await self.listar("cliente_contrato", "id", str(id_contrato), rp=1)
        if not atual:
            return {"type": "error", "message": f"Contrato {id_contrato} não encontrado."}
        registro_antes = dict(atual[0])
        campos_norm = {k: str(v) for k, v in campos.items() if v is not None}
        registro_depois = {**registro_antes, **campos_norm}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] PUT cliente_contrato/%s %s", id_contrato, campos_norm)
            return {
                "type": "success",
                "dry_run": True,
                "antes": registro_antes,
                "depois": registro_depois,
                "message": f"SIMULAÇÃO: {campos_norm}",
            }
        res = await self._put(f"cliente_contrato/{id_contrato}", registro_depois)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "antes": registro_antes, "depois": registro_depois}
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": registro_antes,
            "depois": registro_depois,
        }

    async def ativar_contrato(self, id_contrato: str) -> Dict[str, Any]:
        """Ativa um pré-contrato no IXC (POST /cliente_contrato_ativar_cliente)."""
        atual = await self.buscar_contrato(str(id_contrato))
        registro_antes = dict(atual) if atual else {"id": str(id_contrato), "status": "P"}
        registro_depois = {**registro_antes, "status": "A"}
        payload = {"id_contrato": str(id_contrato)}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST cliente_contrato_ativar_cliente %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "antes": registro_antes,
                "depois": registro_depois,
                "message": f"SIMULAÇÃO: ativar contrato {id_contrato}",
            }
        res = await self._post("cliente_contrato_ativar_cliente", payload)
        if isinstance(res, dict) and res.get("type") == "error":
            return {**res, "dry_run": False, "antes": registro_antes, "depois": registro_depois}
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": registro_antes,
            "depois": registro_depois,
        }

    async def executar_autorizar_onu(self, id_onu_nao_autorizada: str) -> Dict[str, Any]:
        """Dispara autorização de ONU não autorizada (POST /fh_onu_nao_autorizadas_22396)."""
        payload = {"get_id": str(id_onu_nao_autorizada)}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST fh_onu_nao_autorizadas_22396 %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "id_fibra": str(id_onu_nao_autorizada),
                "antes": {"id_onu_nao_autorizada": str(id_onu_nao_autorizada), "autorizada": False},
                "depois": {"id_fibra": str(id_onu_nao_autorizada), "autorizada": True},
                "message": f"SIMULAÇÃO: autorizar ONU {id_onu_nao_autorizada}",
            }
        res = await self._post("fh_onu_nao_autorizadas_22396", payload)
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
        }

    async def desautorizar_onu(self, id_fibra: str) -> Dict[str, Any]:
        """Desautoriza dispositivo na OLT (POST /botao_excluir_dispositivo_22434)."""
        payload = {"id": str(id_fibra)}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST botao_excluir_dispositivo_22434 %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "antes": {"id_fibra": str(id_fibra), "autorizada_olt": True},
                "depois": {"id_fibra": str(id_fibra), "autorizada_olt": False},
                "message": f"SIMULAÇÃO: desautorizar ONU {id_fibra}",
            }
        res = await self._post("botao_excluir_dispositivo_22434", payload)
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
        }

    async def deletar_fibra(self, id_fibra: str) -> Dict[str, Any]:
        """Remove registro da tabela radpop_radio_cliente_fibra."""
        atual = await self.listar("radpop_radio_cliente_fibra", "id", str(id_fibra), rp=1)
        registro_antes = dict(atual[0]) if atual else {"id": str(id_fibra)}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] DELETE radpop_radio_cliente_fibra/%s", id_fibra)
            return {
                "type": "success",
                "dry_run": True,
                "antes": registro_antes,
                "depois": None,
                "message": f"SIMULAÇÃO: deletar fibra {id_fibra}",
            }
        res = await self._delete(f"radpop_radio_cliente_fibra/{id_fibra}")
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
            "antes": registro_antes,
            "depois": None,
        }

    async def gravar_dispositivo_olt(self, id_fibra: str) -> Dict[str, Any]:
        """Grava e autoriza dispositivo na OLT (POST /botao_gravar_dispositivo_22408), aguardando retorno da OLT."""
        id_alvo = str(id_fibra or "").strip()
        if id_alvo and not id_alvo.isdigit() and not settings.IXC_DRY_RUN:
            reg = await self._resolver_id_fibra_por_mac(id_alvo)
            if reg and str(reg.get("id") or "").isdigit():
                id_alvo = str(reg["id"])
        payload = {"id": id_alvo}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST botao_gravar_dispositivo_22408 %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "antes": {"id_fibra": id_alvo, "gravado_olt": False},
                "depois": {"id_fibra": id_alvo, "gravado_olt": True},
                "message": f"SIMULAÇÃO: ONU autorizada com sucesso na OLT (fibra #{id_alvo})",
            }

        # Garante que 'comandos' (script OLT) não esteja em branco mesmo em retomadas (quando passos 1-3 foram pulados)
        if id_alvo.isdigit():
            try:
                fib_atual = await self.listar("radpop_radio_cliente_fibra", "id", id_alvo, rp=1)
                if fib_atual:
                    f0 = fib_atual[0]
                    if not str(f0.get("comandos") or "").strip():
                        pid = str(f0.get("id_perfil") or "").strip()
                        if pid:
                            cmd_perfil = await self.buscar_comando_perfil_fibra(pid)
                            if cmd_perfil:
                                logger.info("Preenchendo 'comandos' do perfil #%s na fibra #%s antes de autorizar na OLT.", pid, id_alvo)
                                reg_put = {**f0, "comandos": cmd_perfil}
                                await self._put(f"radpop_radio_cliente_fibra/{id_alvo}", reg_put)
            except Exception as e:
                logger.warning("Aviso ao conferir script da fibra #%s antes de autorizar: %s", id_alvo, e)

        self._check_rn_a13("botao_gravar_dispositivo_22408")
        url = f"{self.base_url}/botao_gravar_dispositivo_22408"
        headers = self._get_headers(is_list=False)
        async with httpx.AsyncClient(timeout=60.0, verify=self.verify_ssl) as client:
            try:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                res = self._safe_parse_response(response)
            except Exception as e:
                logger.error("Erro ao autorizar ONU na OLT (%s): %s", id_alvo, e)
                return {"type": "error", "dry_run": False, "message": str(e)}
        msg_low = str(res.get("message") or "").lower() if isinstance(res, dict) else ""
        tipo_ret = res.get("type", "success") if isinstance(res, dict) else "success"
        if tipo_ret == "warning" or "falha" in msg_low or "não encontrado" in msg_low or "nao encontrado" in msg_low:
            tipo_ret = "error"
        return {
            **(res if isinstance(res, dict) else {}),
            "type": tipo_ret,
            "id_fibra": id_alvo,
            "dry_run": False,
        }

    async def consultar_potencia_onu(self, id_fibra: str) -> Dict[str, Any]:
        """Consulta resumo/potência da ONU via endpoint botao_rel_22991."""
        id_alvo = str(id_fibra or "").strip()
        if id_alvo and not id_alvo.isdigit() and not settings.IXC_DRY_RUN:
            reg = await self._resolver_id_fibra_por_mac(id_alvo)
            if reg and str(reg.get("id") or "").isdigit():
                id_alvo = str(reg["id"])
        payload = {"id": id_alvo}
        if settings.IXC_DRY_RUN:
            logger.warning("[SIMULAÇÃO] POST botao_rel_22991 %s", payload)
            return {
                "type": "success",
                "dry_run": True,
                "rotulo": "Regular",
                "sinal_rx": "-19.50 dBm",
                "sinal_tx": "2.10 dBm",
                "message": "Potência Regular (-19.50 dBm)",
            }
        res = await self._post("botao_rel_22991", payload)
        return {
            **(res if isinstance(res, dict) else {}),
            "type": (res.get("type", "success") if isinstance(res, dict) else "success"),
            "dry_run": False,
        }

    # ==========================================================
    # 1. Colaboradores / Funcionários
    # ==========================================================
    @staticmethod
    def colaborador_esta_ativo(reg: Dict[str, Any]) -> bool:
        """Verifica se o colaborador está ativo no IXC (suporta campo 'ativo'='S'/'N' ou 'status'='A'/'I')."""
        ativo = str(reg.get("ativo") or "").strip().upper()
        status = str(reg.get("status") or "").strip().upper()
        if ativo in ("N", "0", "FALSE", "I") or status in ("I", "N", "0", "FALSE"):
            return False
        return True

    async def listar_colaboradores_ixc(self) -> List[Dict[str, Any]]:
        """Lista colaboradores da tabela 'funcionarios' enriquecidos com grupo/setores para SbD."""
        import asyncio as _asyncio

        async def _safe_listar_todos(tab: str) -> List[Dict[str, Any]]:
            try:
                res = await self.listar_todos(tab)
                return res if isinstance(res, list) else []
            except Exception:
                return []

        todos, usuarios, func_setores, emp_setores = await _asyncio.gather(
            self.listar_todos("funcionarios"),
            _safe_listar_todos("usuarios"),
            _safe_listar_todos("funcionario_setores"),
            _safe_listar_todos("empresa_setor"),
        )

        setor_nome_by_id: Dict[str, str] = {}
        for s in emp_setores:
            sid = str(s.get("id") or "").strip()
            if sid:
                setor_nome_by_id[sid] = str(s.get("setor") or f"Setor #{sid}").strip()

        user_by_func: Dict[str, Dict[str, str]] = {}
        for u in usuarios:
            fid = str(u.get("funcionario") or "").strip()
            if not fid or fid == "0":
                continue
            st_u = str(u.get("status") or "A").strip().upper()
            prev = user_by_func.get(fid)
            if prev is None or (prev.get("status") != "A" and st_u == "A"):
                user_by_func[fid] = {
                    "id_grupo": str(u.get("id_grupo") or "").strip(),
                    "status": st_u,
                }

        setores_by_func: Dict[str, List[Dict[str, str]]] = {}
        for fs in func_setores:
            if str(fs.get("ativo") or "S").strip().upper() != "S":
                continue
            fid = str(fs.get("usuario") or "").strip()
            sid = str(fs.get("setor") or "").strip()
            if not fid or not sid:
                continue
            setores_by_func.setdefault(fid, []).append(
                {"id": sid, "nome": setor_nome_by_id.get(sid, f"Setor #{sid}")}
            )

        for r in todos:
            fid = str(r.get("id") or "").strip()
            r["_ativo_ixc"] = self.colaborador_esta_ativo(r)
            u_info = user_by_func.get(fid, {})
            r["_ixc_grupo_id"] = u_info.get("id_grupo") or ""
            r["_ixc_usuario_status"] = u_info.get("status") or ""
            r["_ixc_setores"] = setores_by_func.get(fid, [])
            r["_inmap_ativo"] = str(r.get("exibir_colaborador_inmap") or "").strip().upper() == "S"
        return todos

    async def buscar_funcionario(
        self,
        cpf: Optional[str] = None,
        matricula: Optional[str] = None,
        somente_ativo: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Busca colaborador pelo CPF ou Matrícula na tabela 'funcionarios'."""
        qtype = "cpf" if cpf else "id"
        query = (cpf or matricula or "").strip()

        if qtype == "cpf":
            query = query.replace(".", "").replace("-", "").replace(" ", "")
            if len(query) != 11 or not query.isdigit():
                return None

        registros = await self.listar("funcionarios", qtype=qtype, query=query)
        if not registros and qtype == "cpf" and len(query) == 11:
            cpf_formatado = f"{query[:3]}.{query[3:6]}.{query[6:9]}-{query[9:]}"
            registros = await self.listar("funcionarios", qtype="cpf", query=cpf_formatado)

        for reg in registros:
            if somente_ativo and not self.colaborador_esta_ativo(reg):
                continue
            return reg
        return None

    async def verificar_funcionario_ativo(self, ixc_id: int) -> bool:
        """Verifica se o funcionário com id especificado continua ativo."""
        registros = await self.listar("funcionarios", qtype="id", query=str(ixc_id))
        if registros:
            return self.colaborador_esta_ativo(registros[0])
        return False

    # ==========================================================
    # 2. Clientes, Contratos e Ordens de Serviço (su_oss_chamado)
    # ==========================================================
    STATUS_OS_FECHADOS = {"F", "C"}
    STATUS_OS_LABELS = {
        "A": "Aberta",
        "AN": "Análise",
        "EN": "Encaminhada",
        "AS": "Assumida",
        "AG": "Agendada",
        "DS": "Deslocamento",
        "EX": "Execução",
        "RAG": "Reagendamento",
        "F": "Finalizada",
        "C": "Cancelada",
    }

    async def os_abertas_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        """Consulta O.S. do cliente em 'su_oss_chamado' com status diferente de Finalizada ('F') / Cancelada ('C')."""
        regs = await self.listar("su_oss_chamado", qtype="id_cliente", query=str(id_cliente), rp=50)
        abertas: List[Dict[str, Any]] = []
        for r in (regs or []):
            st = str(r.get("status") or "").strip().upper()
            if st in self.STATUS_OS_FECHADOS:
                continue
            item = dict(r)
            item["status_label"] = self.STATUS_OS_LABELS.get(st, st or "Aberta")
            abertas.append(item)
        return abertas

    async def buscar_contrato(self, id_contrato: str) -> Optional[Dict[str, Any]]:
        """Consulta contrato por ID na tabela 'cliente_contrato'."""
        registros = await self.listar("cliente_contrato", qtype="id", query=str(id_contrato))
        if registros:
            return registros[0]
        return None

    async def buscar_login_contrato(self, id_contrato: str) -> Optional[Dict[str, Any]]:
        """Busca o login PPPoE / IP associado ao contrato na tabela 'radusuarios'."""
        registros = await self.listar("radusuarios", qtype="id_contrato", query=str(id_contrato))
        if registros:
            return registros[0]
        return None

    # ==========================================================
    # 3. OLTs / Transmissores
    # ==========================================================
    async def buscar_olt(self, termo: str) -> Optional[Dict[str, Any]]:
        """Busca OLT pelo nome ou ID na tabela 'radpop_radio'."""
        # Se for numérico, tenta buscar por ID
        if termo.isdigit():
            res = await self.listar("radpop_radio", qtype="id", query=termo)
            if res:
                return res[0]
        # Busca por nome/descrição
        res = await self.listar("radpop_radio", qtype="descricao", query=termo, oper="LIKE")
        if res:
            return res[0]
        return None

    # ==========================================================
    # 4. Autorização de ONU (Módulo Fibra)
    # ==========================================================
    async def autorizar_onu(
        self,
        id_cliente: str,
        id_contrato: str,
        id_login: str,
        id_olt: str,
        slot: str,
        pon: str,
        serial: str,
        mac: Optional[str] = None,
        perfil: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Cadastra e dispara a autorização da ONU na tabela 'radpop_radio_cliente_fibra' do IXC.
        """
        payload = {
            "id_cliente": str(id_cliente),
            "id_contrato": str(id_contrato),
            "id_login": str(id_login),
            "id_transmissor": str(id_olt),
            "slot": str(slot),
            "porta_pon": str(pon),
            "mac": (serial or mac or "").upper(),
            "status": "A"
        }
        if perfil:
            payload["id_perfil"] = str(perfil)

        logger.info(f"Enviando provisionamento de ONU ao IXC: {payload}")
        resultado = await self._post("radpop_radio_cliente_fibra", payload)
        return resultado

    async def consultar_sinal_potencia(self, id_fibra_cliente: str) -> Dict[str, Any]:
        """Consulta potência RX/TX na OLT via módulo de fibra do IXC se disponível."""
        url = f"{self.base_url}/radpop_radio_cliente_fibra_potencia/{id_fibra_cliente}"
        headers = self._get_headers(is_list=False)
        async with httpx.AsyncClient(timeout=20.0, verify=self.verify_ssl) as client:
            try:
                res = await client.get(url, headers=headers)
                if res.status_code == 200:
                    return res.json()
            except Exception as e:
                logger.warning(f"Não foi possível consultar potência óptica: {e}")
        return {}

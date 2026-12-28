"""Serviço Integrado Geo-CTO (Ingestão KML/KMZ, Busca Espacial Cifrada e Auditoria GPS).

Opera 100% dentro do ecossistema do Bot Telegram e Painel Web:
- Dados em repouso 100% cifrados em `data/geo_cto.db` (`AES-256-GCM`).
- Parser seguro para `.kml` e `.kmz` (ZIP) com proteção contra XML Bomb / Zip Bomb.
- Busca geodésica exata (Haversine WGS-84) sobre cache decifrado apenas em RAM,
  com expansão automática de raio (`250m` -> `600m`) e priorização pela `PON` da OLT.
- Semáforo automático de Auditoria de Fim do Dia (`VERDE <= 80m`, `AMARELO <= 200m`, `VERMELHO > 200m`).
"""
from __future__ import annotations

import html
import io
import logging
import math
import re
import secrets
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from config import settings
from database.geo_connection import get_geo_db, get_geo_db_path, init_geo_db
from services import geo_crypto, geo_map, rules

logger = logging.getLogger(__name__)

MAX_KML_UPLOAD_BYTES = 15 * 1024 * 1024     # 15 MB comprimido/bruto
MAX_KML_UNCOMPRESSED_BYTES = 35 * 1024 * 1024  # 35 MB XML expandido
EARTH_RADIUS_METERS = 6_371_008.8

# Cache espacial em RAM (inválido automaticamente se o caminho do DB ou o lote mudar)
_RAM_CACHE: Dict[str, Any] = {
    "db_path": "",
    "loaded": False,
    "lote_sync_id": "",
    "atualizado_em": "",
    "caixas": [],  # lista de dicts decifrados apenas em memória
}


def invalidar_cache_espacial() -> None:
    _RAM_CACHE["loaded"] = False
    _RAM_CACHE["caixas"] = []


def _norm_codigo_cto(texto: Any) -> str:
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[\s\-_./]+", " ", s.upper()).strip()
    return s


def _strip_html(raw: Optional[str]) -> str:
    if not raw:
        return ""
    txt = html.unescape(str(raw))
    txt = re.sub(r"<br\s*/?>", " | ", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def extrair_xml_de_kml_ou_kmz(raw_bytes: bytes) -> bytes:
    """Aceita `.kml` (XML) ou `.kmz` (ZIP contendo `.kml`), com travas contra Zip Bomb e XXE."""
    if not raw_bytes:
        raise ValueError("Arquivo KML/KMZ vazio.")
    if len(raw_bytes) > MAX_KML_UPLOAD_BYTES:
        raise ValueError(f"Arquivo excede o limite de {MAX_KML_UPLOAD_BYTES // (1024 * 1024)} MB.")

    xml_bytes = raw_bytes
    if raw_bytes[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                kml_infos = [
                    info for info in zf.infolist()
                    if not info.is_dir() and info.filename.lower().endswith(".kml")
                ]
                if not kml_infos:
                    raise ValueError("Arquivo .kmz não contém nenhum documento .kml interno.")
                alvo = kml_infos[0]
                if alvo.file_size > MAX_KML_UNCOMPRESSED_BYTES:
                    raise ValueError("KML descompactado excede o limite de segurança (35 MB).")
                xml_bytes = zf.read(alvo)
        except zipfile.BadZipFile as exc:
            raise ValueError("Arquivo .kmz inválido ou corrompido.") from exc

    if len(xml_bytes) > MAX_KML_UNCOMPRESSED_BYTES:
        raise ValueError("Conteúdo XML excede o limite máximo permitido.")

    # Bloqueio preventivo contra DTD / Entity Expansion (Billion Laughs / XXE)
    head_sample = xml_bytes[:4096].upper()
    if b"<!ENTITY" in head_sample or b"<!DOCTYPE" in head_sample:
        raise ValueError("Declarações DTD/ENTITY não são permitidas no arquivo KML por segurança.")

    return xml_bytes


def parse_kml(raw_bytes: bytes) -> List[Dict[str, Any]]:
    """Extrai CTOs (`codigo_erp`, `descricao_campo`, `lat`, `lon`, `pon_hint`) de `.kml` ou `.kmz`."""
    xml_bytes = extrair_xml_de_kml_ou_kmz(raw_bytes)
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"XML/KML malformado: {exc}") from exc

    caixas_por_codigo: Dict[str, Dict[str, Any]] = {}

    for elem in root.iter():
        if _local_tag(elem.tag) != "placemark":
            continue

        nome = ""
        desc = ""
        coord_text = ""
        ext_attrs: Dict[str, str] = {}

        for sub in elem.iter():
            ltag = _local_tag(sub.tag)
            if ltag == "name" and sub is not elem and not nome and sub.text:
                nome = sub.text.strip()
            elif ltag == "description" and not desc and sub.text:
                desc = _strip_html(sub.text)
            elif ltag == "point":
                for pchild in sub.iter():
                    if _local_tag(pchild.tag) == "coordinates" and pchild.text:
                        coord_text = pchild.text.strip()
                        break
            elif ltag in ("simpledata", "data"):
                attr_name = (sub.attrib.get("name") or "").strip().lower()
                val_txt = (sub.text or "").strip()
                if not val_txt:
                    for dchild in sub:
                        if _local_tag(dchild.tag) == "value" and dchild.text:
                            val_txt = dchild.text.strip()
                            break
                if attr_name and val_txt:
                    ext_attrs[attr_name] = val_txt

        if not nome:
            for cand_key in ("codigo", "codigo_erp", "cto", "caixa", "name", "identificacao"):
                if ext_attrs.get(cand_key):
                    nome = ext_attrs[cand_key].strip()
                    break

        if not nome or not coord_text:
            continue

        # Em KML (OGC), Point/coordinates é sempre "longitude,latitude[,altitude]"
        token_coord = coord_text.split()[0]
        partes = [p.strip() for p in token_coord.split(",")]
        if len(partes) < 2:
            continue
        try:
            lon = float(partes[0])
            lat = float(partes[1])
        except ValueError:
            continue

        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        if abs(lat) < 0.00001 and abs(lon) < 0.00001:
            continue

        descricao_final = desc or nome
        pon_hint = rules.extrair_slot_pon(f"{nome} {descricao_final}") or ""
        chave_unica = " ".join(nome.upper().split())
        caixas_por_codigo[chave_unica] = {
            "codigo_erp": nome.strip(),
            "descricao_campo": descricao_final[:255],
            "lat": round(lat, 7),
            "lon": round(lon, 7),
            "pon_hint": pon_hint,
        }

    return list(caixas_por_codigo.values())


def calcular_distancia_metros(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Fórmula geodésica Haversine sobre esfera média WGS-84 (precisão submétrica em raios curtos)."""
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlon = math.radians(float(lon2) - float(lon1))
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * (math.sin(dlon / 2.0) ** 2)
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(EARTH_RADIUS_METERS * c, 1)


def classificar_nivel_alerta_gps(distancia_metros: float) -> str:
    lim_verde = float(getattr(settings, "GEO_AUDITORIA_VERDE_METROS", 80.0) or 80.0)
    lim_amarelo = float(getattr(settings, "GEO_AUDITORIA_AMARELO_METROS", 200.0) or 200.0)
    d = float(distancia_metros)
    if d <= lim_verde:
        return "VERDE"
    if d <= lim_amarelo:
        return "AMARELO"
    return "VERMELHO"


def _casar_codigo_erp_com_ixc(
    codigo_erp: str,
    descricao_campo: str,
    pon_hint: str,
    caixas_ixc: List[Dict[str, Any]],
    mapa_exato_ixc: Dict[str, str],
) -> Optional[str]:
    norm = _norm_codigo_cto(codigo_erp)
    if norm in mapa_exato_ixc:
        return mapa_exato_ixc[norm]
    # Remove prefixo CTO/CAIXA para match tolerante quando único
    sem_pref = re.sub(r"^(?:CTO|CAIXA|CX)\s*", "", norm).strip()
    if sem_pref and f"CTO {sem_pref}" in mapa_exato_ixc:
        return mapa_exato_ixc[f"CTO {sem_pref}"]
    candidatas = rules.validar_cto_por_pon_id(caixas_ixc, codigo_erp, pon_hint or None)
    if len(candidatas) == 1 and candidatas[0].get("id"):
        return str(candidatas[0]["id"])
    return None


async def sincronizar_kml(
    raw_bytes: bytes,
    *,
    ixc_client: Any = None,
    vincular_ixc: bool = True,
) -> Dict[str, Any]:
    """Faz ingestão segura de `.kml`/`.kmz`, cifra tudo em repouso, aplica soft-delete e vincula IXC."""
    caixas = parse_kml(raw_bytes)
    if not caixas:
        raise ValueError("Nenhuma caixa de atendimento (Placemark com Point) válida encontrada no arquivo.")

    await init_geo_db()

    caixas_ixc: List[Dict[str, Any]] = []
    mapa_exato_ixc: Dict[str, str] = {}
    if vincular_ixc and ixc_client is not None and hasattr(ixc_client, "listar_caixas_ftth"):
        try:
            caixas_ixc = await ixc_client.listar_caixas_ftth() or []
            for cx in caixas_ixc:
                cid = str(cx.get("id") or "").strip()
                desc_ixc = _norm_codigo_cto(cx.get("descricao") or cx.get("nome") or "")
                if cid and desc_ixc and desc_ixc not in mapa_exato_ixc:
                    mapa_exato_ixc[desc_ixc] = cid
        except Exception as exc:
            logger.warning("Geo-CTO: não foi possível consultar rad_caixa_ftth durante sync KML: %s", exc)

    lote_id = str(uuid.uuid4())
    vinculadas_ixc = 0

    async with get_geo_db() as conn:
        # Preserva vínculos ixc_caixa_id já conhecidos caso a consulta IXC esteja offline neste momento
        cur_prev = await conn.execute("SELECT codigo_blind_hash, ixc_caixa_id FROM caixas_atendimento")
        prev_map = {
            row["codigo_blind_hash"]: str(row["ixc_caixa_id"] or "").strip()
            for row in await cur_prev.fetchall()
        }

        for c in caixas:
            bhash = geo_crypto.blind_index_codigo_erp(c["codigo_erp"])
            ixc_id = _casar_codigo_erp_com_ixc(
                c["codigo_erp"],
                c["descricao_campo"],
                c.get("pon_hint") or "",
                caixas_ixc,
                mapa_exato_ixc,
            ) or prev_map.get(bhash) or None

            if ixc_id:
                vinculadas_ixc += 1

            cifrado = geo_crypto.encrypt_at_rest(
                {
                    "codigo_erp": c["codigo_erp"],
                    "descricao_campo": c["descricao_campo"],
                    "latitude": c["lat"],
                    "longitude": c["lon"],
                    "pon_hint": c.get("pon_hint") or "",
                },
                table_ctx="caixas_atendimento",
            )
            await conn.execute(
                """
                INSERT INTO caixas_atendimento
                    (codigo_blind_hash, ixc_caixa_id, payload_cifrado, ativo, lote_sync_id, atualizado_em)
                VALUES (?, ?, ?, 1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(codigo_blind_hash) DO UPDATE SET
                    ixc_caixa_id = COALESCE(excluded.ixc_caixa_id, caixas_atendimento.ixc_caixa_id),
                    payload_cifrado = excluded.payload_cifrado,
                    ativo = 1,
                    lote_sync_id = excluded.lote_sync_id,
                    atualizado_em = CURRENT_TIMESTAMP
                """,
                (bhash, ixc_id, cifrado, lote_id),
            )

        cur_soft = await conn.execute(
            "UPDATE caixas_atendimento SET ativo = 0, atualizado_em = CURRENT_TIMESTAMP "
            "WHERE lote_sync_id <> ? AND ativo = 1",
            (lote_id,),
        )
        inativadas = cur_soft.rowcount if cur_soft.rowcount is not None and cur_soft.rowcount >= 0 else 0
        await conn.commit()

    invalidar_cache_espacial()
    await _carregar_cache_espacial()

    return {
        "ok": True,
        "lote_sync_id": lote_id,
        "processadas": len(caixas),
        "vinculadas_ixc": vinculadas_ixc,
        "inativadas": inativadas,
    }


async def revincular_caixas_com_ixc(ixc_client: Any) -> Dict[str, Any]:
    """Reconsulta `rad_caixa_ftth` no IXC e atualiza `ixc_caixa_id` das CTOs ativas no `geo_cto.db`."""
    if ixc_client is None or not hasattr(ixc_client, "listar_caixas_ftth"):
        return {"ok": False, "erro": "Cliente IXC indisponível."}
    caixas_ixc = await ixc_client.listar_caixas_ftth() or []
    if not caixas_ixc:
        return {"ok": False, "erro": "Nenhuma caixa retornada por rad_caixa_ftth no IXC."}

    mapa_exato_ixc: Dict[str, str] = {}
    for cx in caixas_ixc:
        cid = str(cx.get("id") or "").strip()
        desc_ixc = _norm_codigo_cto(cx.get("descricao") or cx.get("nome") or "")
        if cid and desc_ixc and desc_ixc not in mapa_exato_ixc:
            mapa_exato_ixc[desc_ixc] = cid

    atualizadas = 0
    total_ativas = 0
    async with get_geo_db() as conn:
        cur = await conn.execute(
            "SELECT id, ixc_caixa_id, payload_cifrado FROM caixas_atendimento WHERE ativo = 1"
        )
        rows = await cur.fetchall()
        total_ativas = len(rows)
        for r in rows:
            dec = geo_crypto.decrypt_at_rest(r["payload_cifrado"], table_ctx="caixas_atendimento")
            novo_id = _casar_codigo_erp_com_ixc(
                dec.get("codigo_erp") or "",
                dec.get("descricao_campo") or "",
                dec.get("pon_hint") or "",
                caixas_ixc,
                mapa_exato_ixc,
            )
            if novo_id and novo_id != str(r["ixc_caixa_id"] or ""):
                await conn.execute(
                    "UPDATE caixas_atendimento SET ixc_caixa_id = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?",
                    (novo_id, r["id"]),
                )
                atualizadas += 1
        await conn.commit()

    invalidar_cache_espacial()
    await _carregar_cache_espacial()
    return {"ok": True, "total_ativas": total_ativas, "novos_vinculos": atualizadas}


async def _carregar_cache_espacial() -> List[Dict[str, Any]]:
    db_str = str(get_geo_db_path().resolve())
    if _RAM_CACHE["loaded"] and _RAM_CACHE["db_path"] == db_str:
        return _RAM_CACHE["caixas"]

    caixas_ram: List[Dict[str, Any]] = []
    ultimo_lote = ""
    ultimo_ts = ""
    async with get_geo_db() as conn:
        cur = await conn.execute(
            "SELECT id, ixc_caixa_id, payload_cifrado, lote_sync_id, atualizado_em "
            "FROM caixas_atendimento WHERE ativo = 1"
        )
        rows = await cur.fetchall()
        for r in rows:
            try:
                dec = geo_crypto.decrypt_at_rest(r["payload_cifrado"], table_ctx="caixas_atendimento")
                caixas_ram.append({
                    "id": int(r["id"]),
                    "ixc_caixa_id": str(r["ixc_caixa_id"] or ""),
                    "codigo_erp": str(dec.get("codigo_erp") or ""),
                    "descricao_campo": str(dec.get("descricao_campo") or ""),
                    "latitude": float(dec["latitude"]),
                    "longitude": float(dec["longitude"]),
                    "pon_hint": str(dec.get("pon_hint") or ""),
                })
                if str(r["atualizado_em"] or "") >= ultimo_ts:
                    ultimo_ts = str(r["atualizado_em"] or "")
                    ultimo_lote = str(r["lote_sync_id"] or "")
            except Exception as exc:
                logger.warning("Geo-CTO: falha ao decifrar caixa id=%s em repouso: %s", r["id"], exc)

    _RAM_CACHE["db_path"] = db_str
    _RAM_CACHE["loaded"] = True
    _RAM_CACHE["lote_sync_id"] = ultimo_lote
    _RAM_CACHE["atualizado_em"] = ultimo_ts
    _RAM_CACHE["caixas"] = caixas_ram
    return caixas_ram


async def listar_ctos_para_mapa_interativo() -> List[Dict[str, Any]]:
    """Retorna coordenadas decifradas em RAM das CTOs ativas para plotagem no painel admin."""
    caixas_ram = await _carregar_cache_espacial()
    return [
        {
            "id": c.get("id"),
            "codigo_erp": c.get("codigo_erp"),
            "nome": c.get("nome") or c.get("codigo_erp"),
            "latitude": c.get("latitude"),
            "longitude": c.get("longitude"),
            "ixc_caixa_id": c.get("ixc_caixa_id"),
            "pon_id": c.get("pon_id"),
        }
        for c in caixas_ram
        if c.get("latitude") is not None and c.get("longitude") is not None
    ]


async def obter_status_malha() -> Dict[str, Any]:
    caixas_ram = await _carregar_cache_espacial()
    inativas = 0
    pendentes_aud = 0
    async with get_geo_db() as conn:
        c1 = await conn.execute("SELECT COUNT(*) FROM caixas_atendimento WHERE ativo = 0")
        inativas = int((await c1.fetchone())[0])
        c2 = await conn.execute("SELECT COUNT(*) FROM auditoria_ativacoes WHERE status_validacao = 'PENDENTE'")
        pendentes_aud = int((await c2.fetchone())[0])

    vinculadas = sum(1 for c in caixas_ram if c.get("ixc_caixa_id"))
    return {
        "ok": True,
        "geo_db_path": str(get_geo_db_path().name),
        "ativas": len(caixas_ram),
        "vinculadas_ixc": vinculadas,
        "inativas": inativas,
        "lote_sync_id": _RAM_CACHE["lote_sync_id"],
        "atualizado_em": _RAM_CACHE["atualizado_em"],
        "auditorias_pendentes": pendentes_aud,
        "raio_padrao_m": int(getattr(settings, "GEO_RAIO_PADRAO_METROS", 250) or 250),
        "raio_expandido_m": int(getattr(settings, "GEO_RAIO_EXPANDIDO_METROS", 600) or 600),
        "criptografia": geo_crypto.obter_status_criptografia(),
    }


async def buscar_caixas_proximas(
    lat: float,
    lon: float,
    *,
    raio_metros: Optional[int] = None,
    pon_id_olt: Optional[str] = None,
    limite: Optional[int] = None,
    incluir_contexto: bool = True,
) -> Dict[str, Any]:
    """Busca espacial com bounding-box rápido + Haversine exato, expansão automática e afinidade PON."""
    caixas_ram = await _carregar_cache_espacial()
    if not caixas_ram:
        return {
            "tem_malha": False,
            "raio_expandido": False,
            "raio_usado": 0,
            "caixas": [],
            "caixas_contexto": [],
        }

    raio_padrao = int(raio_metros or getattr(settings, "GEO_RAIO_PADRAO_METROS", 250) or 250)
    raio_exp = int(getattr(settings, "GEO_RAIO_EXPANDIDO_METROS", 600) or 600)
    lim = int(limite or getattr(settings, "GEO_LIMITE_CAIXAS", 5) or 5)
    slot_pon_alvo = rules.extrair_slot_pon(pon_id_olt) if pon_id_olt else None

    def _filtrar_ordenadas(raio_alvo: int) -> List[Dict[str, Any]]:
        delta_lat = (raio_alvo / 111_000.0) * 1.15
        cos_lat = max(0.15, abs(math.cos(math.radians(lat))))
        delta_lon = (raio_alvo / (111_000.0 * cos_lat)) * 1.15

        achadas: List[Dict[str, Any]] = []
        for c in caixas_ram:
            if abs(c["latitude"] - lat) > delta_lat or abs(c["longitude"] - lon) > delta_lon:
                continue
            dist = calcular_distancia_metros(lat, lon, c["latitude"], c["longitude"])
            if dist <= raio_alvo:
                mesma_pon = bool(slot_pon_alvo and c.get("pon_hint") and c["pon_hint"] == slot_pon_alvo)
                achadas.append({
                    **c,
                    "distancia_metros": dist,
                    "compativel_pon": mesma_pon,
                })
        achadas.sort(key=lambda item: (0 if item["compativel_pon"] else 1, item["distancia_metros"]))
        return achadas

    ordenadas = _filtrar_ordenadas(raio_padrao)
    expandido = False
    raio_usado = raio_padrao
    if not ordenadas and raio_padrao < raio_exp:
        ordenadas = _filtrar_ordenadas(raio_exp)
        if ordenadas:
            expandido = True
            raio_usado = raio_exp

    resultados = ordenadas[:lim]
    caixas_contexto: List[Dict[str, Any]] = []
    if incluir_contexto and resultados:
        ids_principais = {c["id"] for c in resultados}
        extras_ctx = [c for c in ordenadas if c["id"] not in ids_principais]
        if not expandido and len(resultados) < lim and raio_padrao < 350:
            extras_350 = _filtrar_ordenadas(350)
            extras_ctx = [c for c in extras_350 if c["id"] not in ids_principais]
        caixas_contexto = extras_ctx[:25]

    return {
        "tem_malha": True,
        "raio_expandido": expandido,
        "raio_usado": raio_usado,
        "caixas": resultados,
        "caixas_contexto": caixas_contexto,
    }


async def localizar_caixa_malha_por_termo(
    termo_cto: str,
    *,
    ixc_caixa_id: Optional[str] = None,
    pon_id_olt: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Localiza uma CTO na malha KML pelo `ixc_caixa_id` ou pelo código/número informado pelo técnico."""
    caixas_ram = await _carregar_cache_espacial()
    if not caixas_ram:
        return None

    if ixc_caixa_id:
        for c in caixas_ram:
            if str(c.get("ixc_caixa_id") or "") == str(ixc_caixa_id):
                return c

    termo_limpo = str(termo_cto or "").strip()
    if not termo_limpo:
        return None

    norm = _norm_codigo_cto(termo_limpo)
    exatas = [c for c in caixas_ram if _norm_codigo_cto(c["codigo_erp"]) == norm]
    if len(exatas) == 1:
        return exatas[0]

    # Tenta filtro estruturado com PON da OLT (reaproveitando `rules.validar_cto_por_pon_id`)
    adaptadas = [
        {**c, "descricao": f"{c['codigo_erp']} {c['descricao_campo']}"}
        for c in caixas_ram
    ]
    filtradas = rules.validar_cto_por_pon_id(adaptadas, termo_limpo, pon_id_olt)
    if len(filtradas) == 1:
        alvo_id = filtradas[0]["id"]
        return next((c for c in caixas_ram if c["id"] == alvo_id), None)
    return None


# =====================================================================
# Sessões de Seleção Nativa no Telegram & Auditoria Geográfica Cifrada
# =====================================================================
async def registrar_auditoria_gps(
    *,
    solicitacao_id: Optional[int],
    os_externa_id: str,
    telegram_user_id: int,
    tecnico_nome: str,
    caixa: Dict[str, Any],
    lat_tecnico: float,
    lon_tecnico: float,
    precisao_gps_metros: Optional[float] = None,
    origem_selecao: str = "BOTAO_TELEGRAM",
) -> Dict[str, Any]:
    dist = calcular_distancia_metros(
        lat_tecnico, lon_tecnico, float(caixa["latitude"]), float(caixa["longitude"])
    )
    nivel = classificar_nivel_alerta_gps(dist)
    payload = {
        "codigo_erp_selecionado": str(caixa.get("codigo_erp") or ""),
        "descricao_campo": str(caixa.get("descricao_campo") or ""),
        "ixc_caixa_id": str(caixa.get("ixc_caixa_id") or ""),
        "lat_tecnico": round(float(lat_tecnico), 7),
        "lon_tecnico": round(float(lon_tecnico), 7),
        "lat_caixa": round(float(caixa["latitude"]), 7),
        "lon_caixa": round(float(caixa["longitude"]), 7),
        "distancia_metros": dist,
        "precisao_gps_metros": round(float(precisao_gps_metros), 1) if precisao_gps_metros is not None else None,
        "observacao_validacao": "",
    }
    cifrado = geo_crypto.encrypt_at_rest(payload, table_ctx="auditoria_ativacoes")

    async with get_geo_db() as conn:
        cur = await conn.execute(
            """
            INSERT INTO auditoria_ativacoes
                (solicitacao_id, os_externa_id, telegram_user_id, tecnico_nome,
                 nivel_alerta, origem_selecao, status_validacao, payload_cifrado)
            VALUES (?, ?, ?, ?, ?, ?, 'PENDENTE', ?)
            """,
            (
                solicitacao_id,
                str(os_externa_id or f"SOL-{solicitacao_id or 0}"),
                int(telegram_user_id),
                str(tecnico_nome or ""),
                nivel,
                origem_selecao,
                cifrado,
            ),
        )
        aud_id = int(cur.lastrowid)
        await conn.commit()

    return {
        "auditoria_id": aud_id,
        "distancia_metros": dist,
        "nivel_alerta": nivel,
        "codigo_erp": str(caixa.get("codigo_erp") or ""),
        "ixc_caixa_id": str(caixa.get("ixc_caixa_id") or ""),
    }


_PIN_DIGITS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣")


def _formatar_label_botao_cto(
    idx: int,
    caixa: Dict[str, Any],
    lat_tec: Optional[float],
    lon_tec: Optional[float],
) -> str:
    pin_ico = _PIN_DIGITS[idx] if idx < len(_PIN_DIGITS) else f"[{idx + 1}]"
    pon_ico = "⭐ " if caixa.get("compativel_pon") else ""
    dist_str = f"{float(caixa.get('distancia_metros') or 0):.0f}m"
    rumo_str = ""
    if lat_tec is not None and lon_tec is not None:
        seta, sigla, _ = geo_map.calcular_rumo_cardeal(
            float(lat_tec), float(lon_tec), float(caixa["latitude"]), float(caixa["longitude"])
        )
        if sigla != "LOCAL":
            rumo_str = f" {seta}{sigla}"
    cod = str(caixa.get("codigo_erp") or "").strip()
    lbl = f"{pin_ico} {pon_ico}{dist_str}{rumo_str} · {cod}"
    return lbl[:62]


async def criar_ou_atualizar_sessao_telegram(
    *,
    solicitacao_id: int,
    os_externa_id: str,
    telegram_user_id: int,
    chat_id: int | str,
    lat_tecnico: Optional[float] = None,
    lon_tecnico: Optional[float] = None,
    precisao_gps_metros: Optional[float] = None,
    pon_id_olt: Optional[str] = None,
) -> Dict[str, Any]:
    """Cria sessão de seleção Geo-CTO para uma solicitação e, se já houver GPS, calcula as opções inline."""
    await init_geo_db()
    sessao_id = secrets.token_urlsafe(9)  # 12 caracteres URL-safe

    opcoes: List[Dict[str, Any]] = []
    caixas_contexto: List[Dict[str, Any]] = []
    raio_expandido = False
    tem_malha = bool(await _carregar_cache_espacial())

    if lat_tecnico is not None and lon_tecnico is not None and tem_malha:
        busca = await buscar_caixas_proximas(
            float(lat_tecnico),
            float(lon_tecnico),
            pon_id_olt=pon_id_olt,
            limite=5,
            incluir_contexto=True,
        )
        opcoes = busca["caixas"]
        caixas_contexto = busca.get("caixas_contexto") or []
        raio_expandido = busca["raio_expandido"]

    status = "AGUARDANDO_ESCOLHA" if opcoes else "AGUARDANDO_LOCALIZACAO"
    payload = {
        "lat_tecnico": float(lat_tecnico) if lat_tecnico is not None else None,
        "lon_tecnico": float(lon_tecnico) if lon_tecnico is not None else None,
        "precisao_gps_metros": float(precisao_gps_metros) if precisao_gps_metros is not None else None,
        "pon_id_olt": str(pon_id_olt or ""),
        "opcoes_geradas": [
            {
                "caixa_id": c["id"],
                "ixc_caixa_id": c.get("ixc_caixa_id") or "",
                "codigo_erp": c["codigo_erp"],
                "descricao_campo": c["descricao_campo"],
                "latitude": c["latitude"],
                "longitude": c["longitude"],
                "distancia_metros": c["distancia_metros"],
                "compativel_pon": bool(c.get("compativel_pon")),
            }
            for c in opcoes
        ],
    }
    cifrado = geo_crypto.encrypt_at_rest(payload, table_ctx="sessoes_selecao")

    async with get_geo_db() as conn:
        # Expira sessões abertas anteriores da mesma solicitação para evitar ambiguidade
        await conn.execute(
            "UPDATE sessoes_selecao SET status = 'EXPIRADA', atualizado_em = CURRENT_TIMESTAMP "
            "WHERE solicitacao_id = ? AND status IN ('AGUARDANDO_LOCALIZACAO', 'AGUARDANDO_ESCOLHA')",
            (int(solicitacao_id),),
        )
        await conn.execute(
            """
            INSERT INTO sessoes_selecao
                (id, solicitacao_id, os_externa_id, telegram_user_id, chat_id, payload_cifrado, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sessao_id,
                int(solicitacao_id),
                str(os_externa_id or f"SOL-{solicitacao_id}"),
                int(telegram_user_id),
                str(chat_id),
                cifrado,
                status,
            ),
        )
        await conn.commit()

    botoes = [
        {
            "slot_idx": idx,
            "numero_pino": idx + 1,
            "label": _formatar_label_botao_cto(idx, c, lat_tecnico, lon_tecnico),
            "callback_data": geo_crypto.sign_telegram_callback(sessao_id, idx, int(telegram_user_id)),
            "codigo_erp": c["codigo_erp"],
            "distancia_metros": c["distancia_metros"],
        }
        for idx, c in enumerate(opcoes)
    ]

    return {
        "sessao_id": sessao_id,
        "solicitacao_id": solicitacao_id,
        "status": status,
        "tem_malha": tem_malha,
        "raio_expandido": raio_expandido,
        "lat_tecnico": float(lat_tecnico) if lat_tecnico is not None else None,
        "lon_tecnico": float(lon_tecnico) if lon_tecnico is not None else None,
        "precisao_gps_metros": float(precisao_gps_metros) if precisao_gps_metros is not None else None,
        "caixas_proximas": opcoes,
        "caixas_contexto": caixas_contexto,
        "opcoes": botoes,
    }


async def anexar_localizacao_sessao_aberta(
    telegram_user_id: int,
    lat: float,
    lon: float,
    precisao_gps_metros: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Se o técnico possui sessão `AGUARDANDO_LOCALIZACAO`, grava o GPS cifrado e devolve botões inline."""
    caixas_ram = await _carregar_cache_espacial()
    if not caixas_ram:
        return None

    async with get_geo_db() as conn:
        cur = await conn.execute(
            """
            SELECT id, solicitacao_id, os_externa_id, telegram_user_id, chat_id, payload_cifrado
            FROM sessoes_selecao
            WHERE telegram_user_id = ? AND status = 'AGUARDANDO_LOCALIZACAO'
            ORDER BY id DESC LIMIT 1
            """,
            (int(telegram_user_id),),
        )
        row = await cur.fetchone()
        if not row:
            return None

        dec = geo_crypto.decrypt_at_rest(row["payload_cifrado"], table_ctx="sessoes_selecao")
        pon_id_olt = str(dec.get("pon_id_olt") or "")
        busca = await buscar_caixas_proximas(lat, lon, pon_id_olt=pon_id_olt, limite=5)
        opcoes = busca["caixas"]

        novo_payload = {
            **dec,
            "lat_tecnico": float(lat),
            "lon_tecnico": float(lon),
            "precisao_gps_metros": float(precisao_gps_metros) if precisao_gps_metros is not None else None,
            "opcoes_geradas": [
                {
                    "caixa_id": c["id"],
                    "ixc_caixa_id": c.get("ixc_caixa_id") or "",
                    "codigo_erp": c["codigo_erp"],
                    "descricao_campo": c["descricao_campo"],
                    "latitude": c["latitude"],
                    "longitude": c["longitude"],
                    "distancia_metros": c["distancia_metros"],
                    "compativel_pon": bool(c.get("compativel_pon")),
                }
                for c in opcoes
            ],
        }
        novo_status = "AGUARDANDO_ESCOLHA" if opcoes else "AGUARDANDO_LOCALIZACAO"
        cifrado = geo_crypto.encrypt_at_rest(novo_payload, table_ctx="sessoes_selecao")
        await conn.execute(
            "UPDATE sessoes_selecao SET payload_cifrado = ?, status = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?",
            (cifrado, novo_status, row["id"]),
        )
        await conn.commit()

    sessao_id = str(row["id"])
    botoes = [
        {
            "slot_idx": idx,
            "numero_pino": idx + 1,
            "label": _formatar_label_botao_cto(idx, c, lat, lon),
            "callback_data": geo_crypto.sign_telegram_callback(sessao_id, idx, int(telegram_user_id)),
            "codigo_erp": c["codigo_erp"],
            "distancia_metros": c["distancia_metros"],
        }
        for idx, c in enumerate(opcoes)
    ]
    return {
        "sessao_id": sessao_id,
        "solicitacao_id": row["solicitacao_id"],
        "os_externa_id": row["os_externa_id"],
        "raio_expandido": busca["raio_expandido"],
        "lat_tecnico": float(lat),
        "lon_tecnico": float(lon),
        "precisao_gps_metros": float(precisao_gps_metros) if precisao_gps_metros is not None else None,
        "caixas_proximas": opcoes,
        "caixas_contexto": busca.get("caixas_contexto") or [],
        "opcoes": botoes,
    }


async def confirmar_selecao_telegram(
    callback_data: str,
    clicking_user_id: int,
    tecnico_nome: str = "",
) -> Dict[str, Any]:
    """Valida assinatura HMAC do técnico, confirma sessão de forma atômica e grava auditoria cifrada."""
    sessao_id, slot_idx = geo_crypto.verify_telegram_callback(callback_data, clicking_user_id)

    async with get_geo_db() as conn:
        cur = await conn.execute("SELECT * FROM sessoes_selecao WHERE id = ?", (sessao_id,))
        row = await cur.fetchone()
        if not row:
            return {"ok": False, "erro": "Sessão de seleção não encontrada ou expirada."}
        if row["status"] == "SELECIONADA":
            return {"ok": False, "ja_selecionada": True, "erro": "Esta caixa já foi confirmada anteriormente."}
        if row["status"] not in ("AGUARDANDO_ESCOLHA", "AGUARDANDO_LOCALIZACAO"):
            return {"ok": False, "erro": f"Sessão não está mais ativa ({row['status']})."}

        dec = geo_crypto.decrypt_at_rest(row["payload_cifrado"], table_ctx="sessoes_selecao")
        opcoes = dec.get("opcoes_geradas") or []
        if slot_idx < 0 or slot_idx >= len(opcoes):
            return {"ok": False, "erro": "Opção de caixa inválida nesta sessão."}

        escolhida = opcoes[slot_idx]
        cur_upd = await conn.execute(
            "UPDATE sessoes_selecao SET status = 'SELECIONADA', atualizado_em = CURRENT_TIMESTAMP "
            "WHERE id = ? AND status IN ('AGUARDANDO_ESCOLHA', 'AGUARDANDO_LOCALIZACAO')",
            (sessao_id,),
        )
        if cur_upd.rowcount == 0:
            return {"ok": False, "ja_selecionada": True, "erro": "Esta caixa já foi confirmada."}
        await conn.commit()

    aud = await registrar_auditoria_gps(
        solicitacao_id=row["solicitacao_id"],
        os_externa_id=row["os_externa_id"],
        telegram_user_id=int(row["telegram_user_id"]),
        tecnico_nome=tecnico_nome,
        caixa=escolhida,
        lat_tecnico=float(dec["lat_tecnico"]),
        lon_tecnico=float(dec["lon_tecnico"]),
        precisao_gps_metros=dec.get("precisao_gps_metros"),
        origem_selecao="BOTAO_TELEGRAM",
    )

    return {
        "ok": True,
        "sessao_id": sessao_id,
        "numero_pino": int(slot_idx) + 1,
        "solicitacao_id": row["solicitacao_id"],
        "os_externa_id": row["os_externa_id"],
        "codigo_erp": escolhida["codigo_erp"],
        "descricao_campo": escolhida.get("descricao_campo") or "",
        "ixc_caixa_id": escolhida.get("ixc_caixa_id") or "",
        "latitude": escolhida.get("latitude"),
        "longitude": escolhida.get("longitude"),
        "distancia_metros": aud["distancia_metros"],
        "nivel_alerta": aud["nivel_alerta"],
        "auditoria_id": aud["auditoria_id"],
    }


def gerar_url_google_maps(lat: float, lon: float) -> str:
    """Gera a URL padrão do Google Maps para uma coordenada latitude/longitude."""
    return f"https://www.google.com/maps?q={float(lat):.6f},{float(lon):.6f}"


def formatar_link_maps_cto_html(
    codigo_cto: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
) -> str:
    """Retorna o código da CTO como hyperlink HTML clicável para o Google Maps quando há coordenadas."""
    codigo_esc = html.escape(str(codigo_cto or "").strip() or "CTO")
    if lat is not None and lon is not None:
        try:
            url = gerar_url_google_maps(float(lat), float(lon))
            return f'<a href="{url}">{codigo_esc}</a>'
        except (TypeError, ValueError):
            pass
    return f"<b>{codigo_esc}</b>"


def formatar_lista_ctos_maps_html(caixas: List[Dict[str, Any]], limite: int = 5) -> str:
    """Formata lista numerada de CTOs com hyperlink do Google Maps e distância."""
    linhas: List[str] = []
    for idx, c in enumerate((caixas or [])[: max(1, int(limite))], start=1):
        cod = str(c.get("codigo_erp") or c.get("codigo") or f"CTO #{idx}")
        lat = c.get("latitude") if c.get("latitude") is not None else c.get("lat")
        lon = c.get("longitude") if c.get("longitude") is not None else c.get("lon")
        link = formatar_link_maps_cto_html(cod, lat, lon)
        dist = c.get("distancia_metros")
        dist_txt = f" — {int(round(float(dist)))}m" if dist is not None else ""
        linhas.append(f"{idx}. {link}{dist_txt}")
    return "\n".join(linhas)


async def buscar_link_maps_cto_html(codigo_cto: str) -> str:
    """Localiza a CTO na malha KML em RAM e devolve seu hyperlink HTML para o Google Maps."""
    caixa = await localizar_caixa_malha_por_termo(codigo_cto)
    if caixa and caixa.get("latitude") is not None and caixa.get("longitude") is not None:
        return formatar_link_maps_cto_html(
            str(caixa.get("codigo_erp") or codigo_cto),
            caixa["latitude"],
            caixa["longitude"],
        )
    return formatar_link_maps_cto_html(codigo_cto)


# =====================================================================
# Fila de Auditoria de Fim do Dia & Indicadores para KPIs Admin
# =====================================================================
async def listar_auditoria_geo(
    *,
    data: Optional[str] = None,
    nivel: Optional[str] = None,
    status: str = "TODOS",
    limit: int = 150,
) -> List[Dict[str, Any]]:
    await init_geo_db()
    clauses: List[str] = []
    params: List[Any] = []

    if data and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data.strip()):
        clauses.append("DATE(criado_em) = ?")
        params.append(data.strip())

    st_up = (status or "TODOS").strip().upper()
    if st_up and st_up != "TODOS":
        clauses.append("status_validacao = ?")
        params.append(st_up)

    if nivel:
        niveis = [n.strip().upper() for n in nivel.split(",") if n.strip().upper() in ("VERDE", "AMARELO", "VERMELHO")]
        if niveis:
            placeholders = ",".join("?" for _ in niveis)
            clauses.append(f"nivel_alerta IN ({placeholders})")
            params.extend(niveis)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM auditoria_ativacoes {where_sql} ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(500, int(limit))))

    saida: List[Dict[str, Any]] = []
    async with get_geo_db() as conn:
        cur = await conn.execute(sql, tuple(params))
        rows = await cur.fetchall()
        for r in rows:
            try:
                dec = geo_crypto.decrypt_at_rest(r["payload_cifrado"], table_ctx="auditoria_ativacoes")
            except Exception:
                dec = {}
            saida.append({
                "id": r["id"],
                "solicitacao_id": r["solicitacao_id"],
                "os_externa_id": r["os_externa_id"],
                "telegram_user_id": r["telegram_user_id"],
                "tecnico_nome": r["tecnico_nome"] or "",
                "nivel_alerta": r["nivel_alerta"],
                "origem_selecao": r["origem_selecao"],
                "status_validacao": r["status_validacao"],
                "codigo_erp_selecionado": dec.get("codigo_erp_selecionado") or "—",
                "ixc_caixa_id": dec.get("ixc_caixa_id") or "",
                "distancia_metros": dec.get("distancia_metros"),
                "precisao_gps_metros": dec.get("precisao_gps_metros"),
                "observacao_validacao": dec.get("observacao_validacao") or "",
                "validado_por": r["validado_por"] or "",
                "validado_em": r["validado_em"] or "",
                "criado_em": r["criado_em"] or "",
            })
    return saida


async def aprovar_lote_verde(operador: str, data: Optional[str] = None) -> Dict[str, Any]:
    """Aprova em lote todos os registros `VERDE` (`<= 80m`) pendentes (da data ou todos se omitida)."""
    await init_geo_db()
    params: List[Any] = [str(operador or "admin")]
    filtro_data = ""
    if data and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data.strip()):
        filtro_data = " AND DATE(criado_em) = ?"
        params.append(data.strip())

    async with get_geo_db() as conn:
        cur = await conn.execute(
            f"""
            UPDATE auditoria_ativacoes
            SET status_validacao = 'APROVADO',
                validado_por = ?,
                validado_em = CURRENT_TIMESTAMP
            WHERE nivel_alerta = 'VERDE'
              AND status_validacao = 'PENDENTE'
              {filtro_data}
            """,
            tuple(params),
        )
        aprovados = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
        await conn.commit()

    return {"ok": True, "aprovados_em_lote": aprovados}


async def validar_item_auditoria(
    auditoria_id: int,
    status_validacao: str,
    operador: str,
    observacao: str = "",
) -> Dict[str, Any]:
    st_up = str(status_validacao or "").strip().upper()
    if st_up not in ("APROVADO", "CORRIGIDO", "PENDENTE"):
        return {"ok": False, "erro": f"Status de validação inválido: {st_up!r}."}

    async with get_geo_db() as conn:
        cur = await conn.execute("SELECT * FROM auditoria_ativacoes WHERE id = ?", (int(auditoria_id),))
        row = await cur.fetchone()
        if not row:
            return {"ok": False, "erro": "Registro de auditoria geográfica não encontrado."}

        dec = geo_crypto.decrypt_at_rest(row["payload_cifrado"], table_ctx="auditoria_ativacoes")
        if observacao is not None:
            dec["observacao_validacao"] = str(observacao).strip()[:300]
        novo_cifrado = geo_crypto.encrypt_at_rest(dec, table_ctx="auditoria_ativacoes")

        await conn.execute(
            """
            UPDATE auditoria_ativacoes
            SET status_validacao = ?,
                payload_cifrado = ?,
                validado_por = ?,
                validado_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (st_up, novo_cifrado, str(operador or "admin"), int(auditoria_id)),
        )
        await conn.commit()

    return {"ok": True, "id": int(auditoria_id), "status_validacao": st_up}


async def obter_resumo_auditoria_geo(
    dt_ini: Optional[datetime] = None,
    dt_fim: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Resumo consolidado da auditoria geográfica para a Dashboard Executiva de KPIs."""
    try:
        await init_geo_db()
        caixas_ram = await _carregar_cache_espacial()
    except Exception:
        return {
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

    verde = amarelo = vermelho = pendentes = pendentes_verde = 0
    distancias: List[float] = []
    itens_recentes: List[Dict[str, Any]] = []

    async with get_geo_db() as conn:
        cur = await conn.execute("SELECT * FROM auditoria_ativacoes ORDER BY id DESC LIMIT 300")
        rows = await cur.fetchall()
        for r in rows:
            criado_str = str(r["criado_em"] or "")
            if (dt_ini or dt_fim) and criado_str:
                try:
                    dt_item = datetime.fromisoformat(criado_str.replace("Z", ""))
                    if dt_ini and dt_item < dt_ini:
                        continue
                    if dt_fim and dt_item > dt_fim:
                        continue
                except Exception:
                    pass

            niv = str(r["nivel_alerta"] or "VERDE").upper()
            st_val = str(r["status_validacao"] or "PENDENTE").upper()
            if niv == "VERDE":
                verde += 1
                if st_val == "PENDENTE":
                    pendentes_verde += 1
            elif niv == "AMARELO":
                amarelo += 1
            else:
                vermelho += 1

            if st_val == "PENDENTE":
                pendentes += 1

            try:
                dec = geo_crypto.decrypt_at_rest(r["payload_cifrado"], table_ctx="auditoria_ativacoes")
            except Exception:
                dec = {}

            dist_val = dec.get("distancia_metros")
            if isinstance(dist_val, (int, float)):
                distancias.append(float(dist_val))

            if len(itens_recentes) < 25:
                itens_recentes.append({
                    "id": r["id"],
                    "solicitacao_id": r["solicitacao_id"],
                    "os_externa_id": r["os_externa_id"],
                    "tecnico_nome": r["tecnico_nome"] or "—",
                    "codigo_erp_selecionado": dec.get("codigo_erp_selecionado") or "—",
                    "ixc_caixa_id": dec.get("ixc_caixa_id") or "",
                    "distancia_metros": dist_val,
                    "nivel_alerta": niv,
                    "origem_selecao": r["origem_selecao"],
                    "status_validacao": st_val,
                    "validado_por": r["validado_por"] or "",
                    "criado_em": criado_str,
                })

    media_m = round(sum(distancias) / len(distancias), 1) if distancias else None
    return {
        "malha_ativas": len(caixas_ram),
        "total_auditadas": verde + amarelo + vermelho,
        "verde": verde,
        "amarelo": amarelo,
        "vermelho": vermelho,
        "pendentes_validacao": pendentes,
        "pendentes_verde": pendentes_verde,
        "distancia_media_m": media_m,
        "itens_recentes": itens_recentes,
    }


async def gerar_dados_mapa_auditoria(auditoria_id: int) -> Optional[Dict[str, Any]]:
    """Decifra um registro de auditoria GPS em RAM e monta o recorte cartográfico para preview PNG."""
    await init_geo_db()
    async with get_geo_db() as conn:
        cur = await conn.execute("SELECT * FROM auditoria_ativacoes WHERE id = ?", (int(auditoria_id),))
        row = await cur.fetchone()
    if not row:
        return None

    dec = geo_crypto.decrypt_at_rest(row["payload_cifrado"], table_ctx="auditoria_ativacoes")
    lat_tec = dec.get("lat_tecnico")
    lon_tec = dec.get("lon_tecnico")
    if lat_tec is None or lon_tec is None:
        return None

    lat_f = float(lat_tec)
    lon_f = float(lon_tec)
    cod_sel = str(dec.get("codigo_erp_selecionado") or "").strip()
    busca = await buscar_caixas_proximas(lat_f, lon_f, limite=5, incluir_contexto=True)
    caixas = list(busca.get("caixas") or [])
    contexto = list(busca.get("caixas_contexto") or [])

    if dec.get("lat_caixa") is not None and dec.get("lon_caixa") is not None:
        ja_na_lista = any(
            str(c.get("codigo_erp") or "").strip().lower() == cod_sel.lower()
            for c in caixas
        )
        if not ja_na_lista and cod_sel:
            caixa_sel = {
                "id": -int(auditoria_id),
                "ixc_caixa_id": str(dec.get("ixc_caixa_id") or ""),
                "codigo_erp": cod_sel,
                "descricao_campo": str(dec.get("descricao_campo") or cod_sel),
                "latitude": float(dec["lat_caixa"]),
                "longitude": float(dec["lon_caixa"]),
                "distancia_metros": float(dec.get("distancia_metros") or calcular_distancia_metros(
                    lat_f, lon_f, float(dec["lat_caixa"]), float(dec["lon_caixa"])
                )),
                "compativel_pon": False,
            }
            caixas = [caixa_sel] + caixas[:4]

    return {
        "auditoria_id": int(row["id"]),
        "solicitacao_id": row["solicitacao_id"],
        "os_externa_id": row["os_externa_id"],
        "tecnico_nome": row["tecnico_nome"] or "",
        "nivel_alerta": row["nivel_alerta"],
        "codigo_erp_selecionado": cod_sel,
        "lat_tecnico": lat_f,
        "lon_tecnico": lon_f,
        "precisao_gps_metros": dec.get("precisao_gps_metros"),
        "raio_expandido": bool(busca.get("raio_expandido")),
        "caixas": caixas,
        "caixas_contexto": contexto,
    }

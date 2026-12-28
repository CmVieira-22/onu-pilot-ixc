"""Renderizador de Mapa Estático OpenStreetMap em PNG para Seleção de CTO em Campo (Geo-CTO).

Gera em memória (`bytes` PNG, zero coordenadas gravadas em disco) uma imagem nítida do entorno
do técnico sobre blocos do OpenStreetMap (`tile.openstreetmap.org` com cache local de tiles públicos
e fallback vetorial automático caso sem internet), destacando:
- Pino azul da posição exata enviada pelo técnico (`SUA POSIÇÃO`) + halo de precisão GPS;
- Pinos numerados (`1` a `5`) das CTOs candidatas ao redor, linhas tracejadas de visada,
  distância em metros e rumo cardeal (`N`, `NE`, `L`, `SE`, `S`, `SO`, `O`, `NO`);
- Rosa dos ventos (`▲ N`), escala métrica real e legenda inferior escura de alto contraste
  espelhando exatamente os botões inline `1️⃣`..`5️⃣` do Telegram.
"""
from __future__ import annotations

import asyncio
import io
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont
    _PIL_OK = True
except ImportError:  # pragma: no cover
    Image = ImageDraw = ImageEnhance = ImageFont = None  # type: ignore[assignment]
    _PIL_OK = False

from config import settings

logger = logging.getLogger(__name__)

TILE_SIZE = 256
MAP_W = 760
MAP_H = 520
HEADER_H = 50
ROW_H = 38
FOOTER_PAD = 36
MAX_CACHED_TILES = 2500
OSM_USER_AGENT = "ONU-Pilot-IXC/2.8 (+https://github.com/CmVieira-22/onu-pilot-ixc)"

_CARDEAIS: Tuple[Tuple[str, str, str], ...] = (
    ("↑", "N", "Norte"),
    ("↗", "NE", "Nordeste"),
    ("→", "L", "Leste"),
    ("↘", "SE", "Sudeste"),
    ("↓", "S", "Sul"),
    ("↙", "SO", "Sudoeste"),
    ("←", "O", "Oeste"),
    ("↖", "NO", "Noroeste"),
)


def calcular_rumo_cardeal(lat1: float, lon1: float, lat2: float, lon2: float) -> Tuple[str, str, str]:
    """Retorna `(seta, sigla, nome_extenso)` do rumo geográfico do ponto 1 (técnico) para o ponto 2 (CTO)."""
    if abs(lat1 - lat2) < 1e-7 and abs(lon1 - lon2) < 1e-7:
        return ("•", "LOCAL", "No local")
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dlon = math.radians(float(lon2) - float(lon1))
    y = math.sin(dlon) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    brng = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    idx = int((brng + 22.5) // 45.0) % 8
    return _CARDEAIS[idx]


def _latlon_to_world_px(lat: float, lon: float, zoom: int) -> Tuple[float, float]:
    lat_clamped = max(-85.05112878, min(85.05112878, float(lat)))
    scale = float(TILE_SIZE * (1 << int(zoom)))
    x = ((float(lon) + 180.0) / 360.0) * scale
    sin_lat = math.sin(math.radians(lat_clamped))
    y = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * scale
    return x, y


def _metros_por_pixel(lat: float, zoom: int) -> float:
    return 156543.03392 * math.cos(math.radians(float(lat))) / float(1 << int(zoom))


def _escolher_zoom_e_centro(
    lat_tec: float,
    lon_tec: float,
    caixas: List[Dict[str, Any]],
) -> Tuple[int, float, float, float]:
    pontos = [(float(lat_tec), float(lon_tec))]
    for c in caixas:
        pontos.append((float(c["latitude"]), float(c["longitude"])))

    margem_x = 110.0
    margem_y = 95.0
    util_w = max(240.0, MAP_W - 2.0 * margem_x)
    util_h = max(200.0, MAP_H - 2.0 * margem_y)

    # Zoom 18 como padrão de quadra/bairro (estilo IXC), descendo até 14 se mais distante
    melhor_z = 16
    for z in (18, 17, 16, 15, 14):
        xs = []
        ys = []
        for la, lo in pontos:
            px, py = _latlon_to_world_px(la, lo, z)
            xs.append(px)
            ys.append(py)
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        if span_x <= util_w and span_y <= util_h:
            melhor_z = z
            break

    xs_f = []
    ys_f = []
    for la, lo in pontos:
        px, py = _latlon_to_world_px(la, lo, melhor_z)
        xs_f.append(px)
        ys_f.append(py)
    tx, ty = xs_f[0], ys_f[0]
    cx = (min(xs_f) + max(xs_f)) / 2.0
    cy = (min(ys_f) + max(ys_f)) / 2.0
    cx = 0.72 * cx + 0.28 * tx
    cy = 0.72 * cy + 0.28 * ty

    return melhor_z, cx, cy, 1.0


def _get_tile_cache_dir() -> Path:
    base = Path(settings.DATABASE_PATH).resolve().parent / "osm_tiles_cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _prune_tile_cache(cache_dir: Path) -> None:
    try:
        arquivos = list(cache_dir.glob("*.png"))
        if len(arquivos) <= MAX_CACHED_TILES:
            return
        arquivos.sort(key=lambda p: p.stat().st_mtime)
        for p in arquivos[: len(arquivos) - MAX_CACHED_TILES]:
            p.unlink(missing_ok=True)
    except Exception:
        pass


async def _baixar_tile_osm(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    z: int,
    tx: int,
    ty: int,
    cache_dir: Path,
) -> Optional[Image.Image]:
    n_tiles = 1 << z
    tx_wrap = tx % n_tiles
    if ty < 0 or ty >= n_tiles:
        return None

    cache_file = cache_dir / f"z{z}_x{tx_wrap}_y{ty}.png"
    if cache_file.exists() and cache_file.stat().st_size > 200:
        try:
            with Image.open(cache_file) as im:
                return im.convert("RGB")
        except Exception:
            cache_file.unlink(missing_ok=True)

    url = f"https://tile.openstreetmap.org/{z}/{tx_wrap}/{ty}.png"
    async with sem:
        try:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.content and len(resp.content) > 200:
                try:
                    cache_file.write_bytes(resp.content)
                except Exception:
                    pass
                with Image.open(io.BytesIO(resp.content)) as im:
                    return im.convert("RGB")
        except Exception as exc:
            logger.debug("Tile OSM indisponível (%s): %s", url, exc)
    return None


def gerar_tile_contingencia_png(z: int, tx: int, ty: int) -> bytes:
    """Gera tile PNG 256x256 de grade tática quando o OSM estiver inacessível (fallback offline)."""
    if not _PIL_OK:
        return b""
    im = Image.new("RGB", (TILE_SIZE, TILE_SIZE), (235, 240, 246))
    draw = ImageDraw.Draw(im)
    for step in range(0, TILE_SIZE, 64):
        draw.line([(step, 0), (step, TILE_SIZE)], fill=(218, 226, 236), width=1)
        draw.line([(0, step), (TILE_SIZE, step)], fill=(218, 226, 236), width=1)
    draw.rectangle([0, 0, TILE_SIZE - 1, TILE_SIZE - 1], outline=(203, 213, 225), width=1)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


async def obter_tile_osm_bytes(z: int, tx: int, ty: int) -> Tuple[bytes, bool]:
    """Retorna `(png_bytes, is_fallback)` do cache em disco, OSM remoto ou grade tática offline."""
    z_i = max(0, min(20, int(z)))
    n_tiles = 1 << z_i
    tx_wrap = int(tx) % n_tiles
    ty_i = int(ty)
    if ty_i < 0 or ty_i >= n_tiles:
        return gerar_tile_contingencia_png(z_i, tx_wrap, ty_i), True

    cache_dir = _get_tile_cache_dir()
    cache_file = cache_dir / f"z{z_i}_x{tx_wrap}_y{ty_i}.png"
    if cache_file.exists() and cache_file.stat().st_size > 200:
        try:
            return cache_file.read_bytes(), False
        except Exception:
            pass

    url = f"https://tile.openstreetmap.org/{z_i}/{tx_wrap}/{ty_i}.png"
    try:
        async with httpx.AsyncClient(
            timeout=4.0,
            headers={"User-Agent": OSM_USER_AGENT},
            follow_redirects=True,
        ) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.content and len(resp.content) > 200:
                try:
                    cache_file.write_bytes(resp.content)
                    _prune_tile_cache(cache_dir)
                except Exception:
                    pass
                return resp.content, False
    except Exception as exc:
        logger.debug("Fallback tile tático (%s): %s", url, exc)

    return gerar_tile_contingencia_png(z_i, tx_wrap, ty_i), True


async def _buscar_rota_rua_osrm(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> Tuple[List[Tuple[float, float]], Optional[float]]:
    """Consulta rota real pelas ruas via OSRM (`foot`); em falha, retorna linha direta."""
    fallback = ([(float(lat1), float(lon1)), (float(lat2), float(lon2))], None)
    base_url = str(getattr(settings, "GEO_OSRM_URL", "") or "").strip().rstrip("/")
    if not base_url or base_url.lower() in ("off", "none", "0", "false"):
        return fallback

    url = (
        f"{base_url}/route/v1/foot/"
        f"{float(lon1):.6f},{float(lat1):.6f};{float(lon2):.6f},{float(lat2):.6f}"
        "?overview=full&geometries=geojson"
    )
    async with sem:
        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                return fallback
            data = resp.json()
            routes = data.get("routes") or []
            if not routes:
                return fallback
            coords_raw = (routes[0].get("geometry") or {}).get("coordinates") or []
            if len(coords_raw) < 2:
                return fallback
            pts: List[Tuple[float, float]] = [(float(lat1), float(lon1))]
            for pt in coords_raw:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    pts.append((float(pt[1]), float(pt[0])))
            pts.append((float(lat2), float(lon2)))
            dist_rua = routes[0].get("distance")
            return pts, (float(dist_rua) if dist_rua is not None else None)
        except Exception as exc:
            logger.debug("Rota OSRM indisponível (%s): %s", url, exc)
            return fallback


def _desenhar_rota_rua(
    draw: ImageDraw.ImageDraw,
    pontos_px: List[Tuple[float, float]],
    cor: Tuple[int, int, int, int],
    largura: int = 3,
    destaque: bool = False,
) -> None:
    """Desenha trajeto fino e discreto pelas ruas sem poluir o mapa."""
    if len(pontos_px) < 2:
        return
    draw.line(pontos_px, fill=(255, 255, 255, 210 if destaque else 160), width=largura + 2, joint="curve")
    draw.line(pontos_px, fill=cor, width=largura, joint="curve")


def _desenhar_texto_halo(
    draw: ImageDraw.ImageDraw,
    centro_xy: Tuple[float, float],
    texto: str,
    fonte: Any,
    fill_fg: Tuple[int, int, int, int],
    halo_rgba: Tuple[int, int, int, int] = (255, 255, 255, 245),
) -> Tuple[int, int, int, int]:
    """Desenha texto nítido com contorno branco (estilo rótulos de CTO do IXC)."""
    tw, th = _medir_texto(draw, texto, fonte)
    cx, cy = centro_xy
    x0 = max(6, min(MAP_W - tw - 6, int(round(cx - tw / 2.0))))
    y0 = max(6, min(MAP_H - th - 6, int(round(cy - th / 2.0))))
    bbox = draw.textbbox((0, 0), texto, font=fonte)
    tx = x0 - bbox[0]
    ty = y0 - bbox[1]
    for ox in (-1.5, 0.0, 1.5):
        for oy in (-1.5, 0.0, 1.5):
            if ox != 0.0 or oy != 0.0:
                draw.text((tx + ox, ty + oy), texto, fill=halo_rgba, font=fonte)
    draw.text((tx, ty), texto, fill=fill_fg, font=fonte)
    return (x0 - 2, y0 - 2, x0 + tw + 2, y0 + th + 2)


def _desenhar_icone_cto_ixc(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    cor_corpo: Tuple[int, int, int, int],
    numero: Optional[int] = None,
    fonte_num: Any = None,
) -> None:
    """Desenha ícone compacto de caixa CTO (estilo IXC) centrado em `(x, y)`."""
    w_box, h_box = (9, 11) if numero is not None else (6, 8)
    # Sombra discreta
    draw.rounded_rectangle(
        [x - w_box + 1, y - h_box + 2, x + w_box + 1, y + h_box + 2],
        radius=3,
        fill=(15, 23, 42, 95),
    )
    # Corpo da caixa com borda branca
    draw.rounded_rectangle(
        [x - w_box, y - h_box, x + w_box, y + h_box],
        radius=3,
        fill=cor_corpo,
        outline=(255, 255, 255, 245),
        width=2,
    )
    # Detalhe central simulando bandeja/splitter
    draw.line([(x - w_box + 3, y), (x + w_box - 3, y)], fill=(255, 255, 255, 190), width=1)
    if numero is not None and fonte_num is not None:
        bx, by = x + w_box - 1, y - h_box + 1
        r_b = 8
        draw.ellipse([bx - r_b, by - r_b, bx + r_b, by + r_b], fill=cor_corpo, outline=(255, 255, 255, 255), width=2)
        nb = draw.textbbox((0, 0), str(numero), font=fonte_num)
        draw.text(
            (bx - (nb[2] - nb[0]) / 2.0 - nb[0], by - (nb[3] - nb[1]) / 2.0 - nb[1]),
            str(numero),
            fill=(255, 255, 255, 255),
            font=fonte_num,
        )


def _carregar_fonte(tamanho: int, bold: bool = False) -> Any:
    candidatos = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidatos:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, tamanho)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=tamanho)
    except TypeError:
        return ImageFont.load_default()


def _desenhar_fundo_vetorial_contingencia(
    mapa_img: Image.Image,
    tec_xy: Tuple[float, float],
    m_por_px: float,
) -> None:
    """Fundo tático limpo com grade métrica e anéis de distância caso o servidor OSM esteja inacessível."""
    draw = ImageDraw.Draw(mapa_img)
    w, h = mapa_img.size
    draw.rectangle([0, 0, w, h], fill=(238, 242, 246))

    passo_grade = max(40, int(round(50.0 / max(m_por_px, 0.05))))
    for gx in range(0, w, passo_grade):
        draw.line([(gx, 0), (gx, h)], fill=(221, 228, 236), width=1)
    for gy in range(0, h, passo_grade):
        draw.line([(0, gy), (w, gy)], fill=(221, 228, 236), width=1)

    tx, ty = tec_xy
    f_ring = _carregar_fonte(11, bold=True)
    for metros in (50, 100, 250, 500):
        r_px = metros / max(m_por_px, 0.05)
        if 24 <= r_px <= max(w, h) * 0.85:
            bbox = [tx - r_px, ty - r_px, tx + r_px, ty + r_px]
            draw.ellipse(bbox, outline=(180, 194, 210), width=2)
            draw.text((tx + 4, max(4, ty - r_px + 2)), f"{metros}m", fill=(100, 116, 139), font=f_ring)


def _desenhar_linha_tracejada(
    draw: ImageDraw.ImageDraw,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    cor: Tuple[int, int, int, int],
    largura: int = 3,
    traco: int = 9,
    espaco: int = 6,
) -> None:
    x1, y1 = p1
    x2, y2 = p2
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist < 4.0:
        return
    ux = (x2 - x1) / dist
    uy = (y2 - y1) / dist
    pos = 0.0
    while pos < dist:
        fim = min(dist, pos + traco)
        ax, ay = x1 + ux * pos, y1 + uy * pos
        bx, by = x1 + ux * fim, y1 + uy * fim
        draw.line([(ax, ay), (bx, by)], fill=(15, 23, 42, 150), width=largura + 2)
        draw.line([(ax, ay), (bx, by)], fill=cor, width=largura)
        pos += traco + espaco


def _medir_texto(draw: ImageDraw.ImageDraw, texto: str, fonte: Any) -> Tuple[int, int]:
    bbox = draw.textbbox((0, 0), texto, font=fonte)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _desenhar_pilula_texto(
    draw: ImageDraw.ImageDraw,
    centro_xy: Tuple[float, float],
    texto: str,
    fonte: Any,
    fill_bg: Tuple[int, int, int, int],
    fill_fg: Tuple[int, int, int, int] = (255, 255, 255, 255),
    border_rgba: Tuple[int, int, int, int] = (255, 255, 255, 220),
    pad_x: int = 8,
    pad_y: int = 4,
) -> Tuple[int, int, int, int]:
    tw, th = _medir_texto(draw, texto, fonte)
    cx, cy = centro_xy
    x0 = int(round(cx - tw / 2 - pad_x))
    y0 = int(round(cy - th / 2 - pad_y))
    x1 = int(round(cx + tw / 2 + pad_x))
    y1 = int(round(cy + th / 2 + pad_y))
    # Mantém dentro dos limites horizontais/verticais do mapa
    if x0 < 6:
        dx = 6 - x0
        x0 += dx
        x1 += dx
    if x1 > MAP_W - 6:
        dx = x1 - (MAP_W - 6)
        x0 -= dx
        x1 -= dx
    if y0 < 6:
        dy = 6 - y0
        y0 += dy
        y1 += dy
    if y1 > MAP_H - 6:
        dy = y1 - (MAP_H - 6)
        y0 -= dy
        y1 -= dy
    draw.rounded_rectangle([x0 + 1, y0 + 2, x1 + 1, y1 + 2], radius=9, fill=(15, 23, 42, 110))
    draw.rounded_rectangle([x0, y0, x1, y1], radius=9, fill=fill_bg, outline=border_rgba, width=2)
    bbox = draw.textbbox((0, 0), texto, font=fonte)
    tx = x0 + ((x1 - x0) - (bbox[2] - bbox[0])) / 2 - bbox[0]
    ty = y0 + ((y1 - y0) - (bbox[3] - bbox[1])) / 2 - bbox[1]
    draw.text((tx, ty), texto, fill=fill_fg, font=fonte)
    return (x0, y0, x1, y1)


def _desenhar_pino_gota(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    cor_principal: Tuple[int, int, int, int],
    texto_interno: str,
    fonte_num: Any,
    raio: int = 15,
) -> None:
    """Desenha um marcador estilo pino de mapa apontando exatamente para `(x, y)`."""
    cy = y - raio - 9
    # Sombra no chão
    draw.ellipse([x - 7, y - 3, x + 7, y + 4], fill=(15, 23, 42, 115))
    # Borda branca externa (triângulo + círculo)
    draw.polygon(
        [(x - raio * 0.68, cy + raio * 0.48), (x + raio * 0.68, cy + raio * 0.48), (x, y + 1)],
        fill=(255, 255, 255, 255),
    )
    draw.ellipse(
        [x - raio - 2.5, cy - raio - 2.5, x + raio + 2.5, cy + raio + 2.5],
        fill=(255, 255, 255, 255),
    )
    # Corpo colorido do pino
    draw.polygon(
        [(x - raio * 0.54, cy + raio * 0.45), (x + raio * 0.54, cy + raio * 0.45), (x, y - 1.5)],
        fill=cor_principal,
    )
    draw.ellipse(
        [x - raio, cy - raio, x + raio, cy + raio],
        fill=cor_principal,
    )
    # Ponto exato de ancoragem no solo
    draw.ellipse([x - 2.5, y - 2.5, x + 2.5, y + 2.5], fill=(255, 255, 255, 255), outline=(15, 23, 42, 220), width=1)

    bbox = draw.textbbox((0, 0), texto_interno, font=fonte_num)
    tx = x - (bbox[2] - bbox[0]) / 2 - bbox[0]
    ty = cy - (bbox[3] - bbox[1]) / 2 - bbox[1]
    draw.text((tx, ty), texto_interno, fill=(255, 255, 255, 255), font=fonte_num)


def _desenhar_escala_e_bussola(draw: ImageDraw.ImageDraw, m_por_px: float, usou_osm: bool) -> None:
    f_small = _carregar_fonte(11, bold=True)
    f_tiny = _carregar_fonte(10, bold=False)

    # Rosa dos ventos (canto superior direito)
    bx, by = MAP_W - 34, 34
    draw.ellipse([bx - 20, by - 20, bx + 20, by + 20], fill=(15, 23, 42, 215), outline=(255, 255, 255, 210), width=2)
    draw.polygon([(bx, by - 14), (bx - 6, by + 2), (bx + 6, by + 2)], fill=(239, 68, 68, 255))
    draw.polygon([(bx, by + 13), (bx - 5, by + 2), (bx + 5, by + 2)], fill=(148, 163, 184, 230))
    tw, _ = _medir_texto(draw, "N", f_small)
    draw.text((bx - tw / 2, by + 2), "N", fill=(255, 255, 255, 255), font=f_small)

    # Escala métrica (canto inferior esquerdo)
    alvo_m = 50
    for cand in (20, 50, 100, 200, 500):
        px = cand / max(m_por_px, 0.05)
        if 55 <= px <= 150:
            alvo_m = cand
            break
    bar_px = int(round(alvo_m / max(m_por_px, 0.05)))
    bar_px = max(45, min(160, bar_px))
    sx0, sy0 = 14, MAP_H - 34
    draw.rounded_rectangle([sx0 - 6, sy0 - 6, sx0 + bar_px + 54, sy0 + 22], radius=7, fill=(15, 23, 42, 210))
    draw.line([(sx0, sy0 + 12), (sx0 + bar_px, sy0 + 12)], fill=(255, 255, 255, 255), width=3)
    draw.line([(sx0, sy0 + 6), (sx0, sy0 + 15)], fill=(255, 255, 255, 255), width=2)
    draw.line([(sx0 + bar_px, sy0 + 6), (sx0 + bar_px, sy0 + 15)], fill=(255, 255, 255, 255), width=2)
    draw.text((sx0 + bar_px + 7, sy0 + 2), f"{alvo_m} m", fill=(241, 245, 249, 255), font=f_small)

    # Atribuição OpenStreetMap (canto inferior direito)
    atrib = "© OpenStreetMap contributors" if usou_osm else "Modo Vetorial Local (Escala Real)"
    aw, ah = _medir_texto(draw, atrib, f_tiny)
    draw.rounded_rectangle(
        [MAP_W - aw - 16, MAP_H - ah - 12, MAP_W - 6, MAP_H - 4],
        radius=5,
        fill=(255, 255, 255, 215),
    )
    draw.text((MAP_W - aw - 11, MAP_H - ah - 9), atrib, fill=(30, 41, 59, 245), font=f_tiny)


async def gerar_mapa_ctos_png(
    *,
    lat_tecnico: float,
    lon_tecnico: float,
    caixas: List[Dict[str, Any]],
    caixas_contexto: Optional[List[Dict[str, Any]]] = None,
    solicitacao_id: Optional[int] = None,
    precisao_gps_metros: Optional[float] = None,
    raio_expandido: bool = False,
    modo_interativo: bool = True,
    titulo_custom: Optional[str] = None,
    caixa_destacada_codigo: Optional[str] = None,
    permitir_rede: bool = True,
) -> Optional[bytes]:
    """
    Gera em memória os bytes PNG do mapa de ruas OpenStreetMap com o pino do técnico
    e as CTOs numeradas (`1..5`) ao redor. Retorna `None` apenas se `caixas` estiver vazia.
    """
    if not caixas:
        return None

    opcoes = list(caixas[:5])
    zoom, center_wx, center_wy, crop_scale = _escolher_zoom_e_centro(lat_tecnico, lon_tecnico, opcoes)

    # Se zoom 19 falhar no servidor de tiles, permite cair suavemente para zoom 18
    tentativas_zoom = [zoom, 18] if zoom == 19 else [zoom]
    mapa_base: Optional[Image.Image] = None
    usou_osm = False
    rotas_latlon: List[Tuple[List[Tuple[float, float]], Optional[float]]] = [
        ([(float(lat_tecnico), float(lon_tecnico)), (float(c["latitude"]), float(c["longitude"]))], None)
        for c in opcoes
    ]

    for z_try in tentativas_zoom:
        if z_try != zoom:
            zoom = z_try
            _, center_wx, center_wy, crop_scale = _escolher_zoom_e_centro(lat_tecnico, lon_tecnico, opcoes)

        src_w = MAP_W / crop_scale
        src_h = MAP_H / crop_scale
        vp_left = center_wx - src_w / 2.0
        vp_top = center_wy - src_h / 2.0
        tx_min = int(math.floor(vp_left / TILE_SIZE))
        tx_max = int(math.floor((vp_left + src_w - 1) / TILE_SIZE))
        ty_min = int(math.floor(vp_top / TILE_SIZE))
        ty_max = int(math.floor((vp_top + src_h - 1) / TILE_SIZE))

        coords_tiles = [
            (tx_i, ty_i)
            for ty_i in range(ty_min, ty_max + 1)
            for tx_i in range(tx_min, tx_max + 1)
        ]

        tiles_obtidos: Dict[Tuple[int, int], Image.Image] = {}
        if permitir_rede:
            cache_dir = _get_tile_cache_dir()
            sem = asyncio.Semaphore(4)
            async with httpx.AsyncClient(
                timeout=4.5,
                headers={"User-Agent": OSM_USER_AGENT},
                follow_redirects=True,
            ) as client:
                tile_tasks = [
                    _baixar_tile_osm(client, sem, zoom, tx_i, ty_i, cache_dir)
                    for tx_i, ty_i in coords_tiles
                ]
                if z_try == tentativas_zoom[0]:
                    sem_osrm = asyncio.Semaphore(4)
                    route_tasks = [
                        _buscar_rota_rua_osrm(
                            client,
                            sem_osrm,
                            lat_tecnico,
                            lon_tecnico,
                            float(c["latitude"]),
                            float(c["longitude"]),
                        )
                        for c in opcoes
                    ]
                    tudo_res = await asyncio.gather(*(tile_tasks + route_tasks), return_exceptions=True)
                    resultados = tudo_res[: len(tile_tasks)]
                    rotas_raw = tudo_res[len(tile_tasks) :]
                    for idx_r, r_res in enumerate(rotas_raw):
                        if isinstance(r_res, tuple) and len(r_res) == 2:
                            rotas_latlon[idx_r] = r_res
                else:
                    resultados = await asyncio.gather(*tile_tasks, return_exceptions=True)
            for (tx_i, ty_i), im_res in zip(coords_tiles, resultados):
                if isinstance(im_res, Image.Image):
                    tiles_obtidos[(tx_i, ty_i)] = im_res
            _prune_tile_cache(cache_dir)

        if tiles_obtidos:
            src_w_i = max(1, int(round(src_w)))
            src_h_i = max(1, int(round(src_h)))
            canvas_m = Image.new("RGB", (src_w_i, src_h_i), (236, 240, 245))
            for (tx_i, ty_i), tile_im in tiles_obtidos.items():
                dx = int(round(tx_i * TILE_SIZE - vp_left))
                dy = int(round(ty_i * TILE_SIZE - vp_top))
                canvas_m.paste(tile_im, (dx, dy))
            if src_w_i != MAP_W or src_h_i != MAP_H:
                resample_lanczos = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
                canvas_m = canvas_m.resize((MAP_W, MAP_H), resample_lanczos)
            # Suaviza levemente a saturação do fundo para os pinos e rotas saltarem aos olhos sob sol forte
            canvas_m = ImageEnhance.Color(canvas_m).enhance(0.88)
            canvas_m = ImageEnhance.Contrast(canvas_m).enhance(1.05)
            mapa_base = canvas_m
            usou_osm = True
            if len(tiles_obtidos) >= max(1, len(coords_tiles) // 2):
                break

    m_por_px = _metros_por_pixel(lat_tecnico, zoom) / crop_scale

    def _to_canvas(la: float, lo: float) -> Tuple[float, float]:
        wx, wy = _latlon_to_world_px(la, lo, zoom)
        return ((wx - center_wx) * crop_scale + MAP_W / 2.0, (wy - center_wy) * crop_scale + MAP_H / 2.0)

    tec_x, tec_y = _to_canvas(lat_tecnico, lon_tecnico)
    if mapa_base is None:
        mapa_base = Image.new("RGB", (MAP_W, MAP_H), (238, 242, 246))
        _desenhar_fundo_vetorial_contingencia(mapa_base, (tec_x, tec_y), m_por_px)

    overlay = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # 1. Halo de precisão do GPS do celular do técnico (quando disponível)
    if precisao_gps_metros and float(precisao_gps_metros) > 3.0:
        r_acc = min(140.0, max(12.0, float(precisao_gps_metros) / max(m_por_px, 0.05)))
        odraw.ellipse(
            [tec_x - r_acc, tec_y - r_acc, tec_x + r_acc, tec_y + r_acc],
            fill=(37, 99, 235, 36),
            outline=(37, 99, 235, 135),
            width=2,
        )

    # 1b. Pinos secundários de contexto (ícone CTO estilo IXC + código discreto)
    f_ctx_lbl = _carregar_fonte(10, bold=True)
    ctx_desenhadas: List[Tuple[float, float, str]] = []
    if caixas_contexto:
        ids_op = {str(c.get("id") or c.get("codigo_erp") or "") for c in opcoes}
        for cx_ctx in caixas_contexto[:25]:
            chave_ctx = str(cx_ctx.get("id") or cx_ctx.get("codigo_erp") or "")
            if chave_ctx and chave_ctx in ids_op:
                continue
            try:
                px_c, py_c = _to_canvas(float(cx_ctx["latitude"]), float(cx_ctx["longitude"]))
            except (KeyError, TypeError, ValueError):
                continue
            if 14.0 <= px_c <= (MAP_W - 14.0) and 14.0 <= py_c <= (MAP_H - 14.0):
                _desenhar_icone_cto_ixc(odraw, px_c, py_c, (15, 38, 78, 235))
                ctx_desenhadas.append((px_c, py_c, str(cx_ctx.get("codigo_erp") or "").strip()))
    qtd_contexto_plotadas = len(ctx_desenhadas)

    # 2. Trajeto discreto pelas ruas (somente quando a rota OSRM não dá volta longa/desvio exagerado)
    coords_ctos: List[Tuple[float, float]] = [
        _to_canvas(float(c["latitude"]), float(c["longitude"])) for c in opcoes
    ]
    for idx in range(len(opcoes) - 1, -1, -1):
        c = opcoes[idx]
        dist_reta = float(c.get("distancia_metros") or 0.0)
        pts_geo, dist_rua = rotas_latlon[idx]
        eh_principal = (idx == 0)
        if dist_rua is not None and dist_rua <= max(dist_reta * 1.75, dist_reta + 40.0):
            pts_px = [_to_canvas(la, lo) for la, lo in pts_geo]
            if eh_principal:
                cor_rota = (16, 185, 129, 235) if c.get("compativel_pon") else (14, 165, 233, 235)
                _desenhar_rota_rua(odraw, pts_px, cor_rota, largura=3, destaque=True)
            else:
                cor_sec = (16, 185, 129, 150) if c.get("compativel_pon") else (234, 88, 12, 145)
                _desenhar_rota_rua(odraw, pts_px, cor_sec, largura=2, destaque=False)
        elif eh_principal:
            cor_linha = (16, 185, 129, 200) if c.get("compativel_pon") else (14, 165, 233, 200)
            _desenhar_linha_tracejada(odraw, (tec_x, tec_y), coords_ctos[idx], cor_linha, largura=2, traco=7, espaco=6)

    # 3. Marcadores das CTOs principais (#1..#5) estilo IXC com badge numérico
    f_num = _carregar_fonte(11, bold=True)
    f_tag = _carregar_fonte(12, bold=True)
    caixas_ocupadas: List[Tuple[int, int, int, int]] = []

    alvo_destaque_norm = str(caixa_destacada_codigo or "").strip().lower()
    ordem_desenho = list(reversed(list(enumerate(opcoes))))
    for idx, c in ordem_desenho:
        num = idx + 1
        cx, cy = coords_ctos[idx]
        pon_ok = bool(c.get("compativel_pon"))
        cor_cto = (5, 150, 105, 255) if pon_ok else ((14, 165, 233, 255) if idx == 0 else (234, 88, 12, 255))
        cod_item = str(c.get("codigo_erp") or "").strip().lower()
        if alvo_destaque_norm and cod_item == alvo_destaque_norm:
            odraw.ellipse(
                [cx - 20, cy - 20, cx + 20, cy + 20],
                fill=(56, 189, 248, 50),
                outline=(56, 189, 248, 240),
                width=3,
            )
        _desenhar_icone_cto_ixc(odraw, cx, cy, cor_cto, numero=num, fonte_num=f_num)

    # Rótulos limpos com halo branco (distância + código curto), sem caixas pesadas cobrindo o mapa
    offsets_candidatos = [(0, 22), (0, -24), (56, 0), (-56, 0), (48, 18), (-48, 18)]
    for idx, c in enumerate(opcoes):
        num = idx + 1
        cx, cy = coords_ctos[idx]
        dist_m = int(round(float(c.get("distancia_metros") or 0.0)))
        pon_ok = bool(c.get("compativel_pon"))
        lbl_curto = f"#{num} · {dist_m}m" + (" PON" if pon_ok else "")
        cor_txt = (6, 95, 70, 255) if pon_ok else ((3, 105, 161, 255) if idx == 0 else (154, 52, 18, 255))

        escolhido_xy = (cx + offsets_candidatos[0][0], cy + offsets_candidatos[0][1])
        for ox, oy in offsets_candidatos:
            cand_x, cand_y = cx + ox, cy + oy
            if math.hypot(cand_x - tec_x, cand_y - tec_y) < 34:
                continue
            bate_pino = any(
                i_other != idx and math.hypot(cand_x - ox_p, cand_y - oy_p) < 28
                for i_other, (ox_p, oy_p) in enumerate(coords_ctos)
            )
            if bate_pino:
                continue
            colide = False
            for bx0, by0, bx1, by1 in caixas_ocupadas:
                if abs(cand_x - (bx0 + bx1) / 2) < 72 and abs(cand_y - (by0 + by1) / 2) < 20:
                    colide = True
                    break
            if not colide:
                escolhido_xy = (cand_x, cand_y)
                break
        rect_usado = _desenhar_texto_halo(odraw, escolhido_xy, lbl_curto, f_tag, cor_txt)
        caixas_ocupadas.append(rect_usado)

    # Rótulos das CTOs de contexto (código ERP em azul IXC abaixo do ícone, quando não colide)
    for px_c, py_c, cod_ctx in ctx_desenhadas:
        if not cod_ctx:
            continue
        cod_short = cod_ctx if len(cod_ctx) <= 18 else (cod_ctx[:17] + "…")
        cand_x, cand_y = px_c, py_c + 16
        if math.hypot(cand_x - tec_x, cand_y - tec_y) < 40:
            continue
        colide = any(
            abs(cand_x - (bx0 + bx1) / 2) < 76 and abs(cand_y - (by0 + by1) / 2) < 18
            for bx0, by0, bx1, by1 in caixas_ocupadas
        )
        if not colide:
            rect_ctx = _desenhar_texto_halo(odraw, (cand_x, cand_y), cod_short, f_ctx_lbl, (12, 74, 110, 255))
            caixas_ocupadas.append(rect_ctx)

    # 4. Pino principal do Técnico (compacto e sempre no topo)
    f_tec_lbl = _carregar_fonte(12, bold=True)
    odraw.ellipse([tec_x - 13, tec_y - 13, tec_x + 13, tec_y + 13], fill=(37, 99, 235, 85))
    odraw.ellipse([tec_x - 9, tec_y - 9, tec_x + 9, tec_y + 9], fill=(37, 99, 235, 255), outline=(255, 255, 255, 255), width=3)
    odraw.ellipse([tec_x - 3, tec_y - 3, tec_x + 3, tec_y + 3], fill=(255, 255, 255, 255))
    pos_lbl_tec_y = tec_y + 19 if tec_y < MAP_H - 45 else tec_y - 22
    _desenhar_texto_halo(odraw, (tec_x, pos_lbl_tec_y), "VOCÊ", f_tec_lbl, (30, 64, 175, 255))

    # 5. Rosa dos ventos, escala em metros e atribuição
    _desenhar_escala_e_bussola(odraw, m_por_px, usou_osm)

    mapa_composto = Image.alpha_composite(mapa_base.convert("RGBA"), overlay).convert("RGB")

    # 6. Monta quadro completo: Cabeçalho + Mapa OSM + Legenda Escura Numerada
    legenda_h = 18 + len(opcoes) * ROW_H + FOOTER_PAD
    total_h = HEADER_H + MAP_H + legenda_h
    final_img = Image.new("RGB", (MAP_W, total_h), (15, 23, 42))
    final_img.paste(mapa_composto, (0, HEADER_H))

    fdraw = ImageDraw.Draw(final_img)
    f_head_title = _carregar_fonte(16, bold=True)
    f_head_sub = _carregar_fonte(12, bold=False)
    f_leg_num = _carregar_fonte(15, bold=True)
    f_leg_main = _carregar_fonte(15, bold=True)
    f_leg_sub = _carregar_fonte(14, bold=True)
    f_foot = _carregar_fonte(12, bold=False)

    # Cabeçalho superior
    if titulo_custom:
        titulo_hdr = str(titulo_custom).strip()
        if solicitacao_id and f"#{solicitacao_id}" not in titulo_hdr:
            titulo_hdr += f" (SOL. #{solicitacao_id})"
    else:
        titulo_hdr = "MAPA DE CTOs PRÓXIMAS" + (f" (SOL. #{solicitacao_id})" if solicitacao_id else "")
    if raio_expandido:
        titulo_hdr += " · RAIO 600m"
    fdraw.text((16, 15), titulo_hdr, fill=(248, 250, 252), font=f_head_title)

    sub_hdr = "Pino Azul = Você · Rota destacada = #1"
    sw, _ = _medir_texto(fdraw, sub_hdr, f_head_sub)
    fdraw.text((MAP_W - sw - 16, 17), sub_hdr, fill=(148, 163, 184), font=f_head_sub)
    fdraw.line([(0, HEADER_H - 1), (MAP_W, HEADER_H - 1)], fill=(51, 65, 85), width=1)

    # Linhas da legenda inferior (mais direta e legível no celular)
    y_cursor = HEADER_H + MAP_H + 12
    fdraw.line([(0, HEADER_H + MAP_H), (MAP_W, HEADER_H + MAP_H)], fill=(51, 65, 85), width=2)

    for idx, c in enumerate(opcoes):
        num = idx + 1
        pon_ok = bool(c.get("compativel_pon"))
        _, _, dir_nome = calcular_rumo_cardeal(
            lat_tecnico, lon_tecnico, float(c["latitude"]), float(c["longitude"])
        )
        dist_val = float(c.get("distancia_metros") or 0.0)
        dist_rua = rotas_latlon[idx][1]
        cor_badge = (5, 150, 105) if pon_ok else ((14, 165, 233) if idx == 0 else (234, 88, 12))

        if idx == 0:
            fdraw.rounded_rectangle([10, y_cursor - 2, MAP_W - 10, y_cursor + ROW_H - 4], radius=7, fill=(23, 37, 64))
        elif idx % 2 == 1:
            fdraw.rounded_rectangle([10, y_cursor - 2, MAP_W - 10, y_cursor + ROW_H - 4], radius=7, fill=(30, 41, 59))

        bx0, by0 = 18, y_cursor + 3
        fdraw.rounded_rectangle([bx0, by0, bx0 + 30, by0 + 26], radius=7, fill=cor_badge)
        nb = fdraw.textbbox((0, 0), str(num), font=f_leg_num)
        fdraw.text(
            (bx0 + (30 - (nb[2] - nb[0])) / 2 - nb[0], by0 + (26 - (nb[3] - nb[1])) / 2 - nb[1]),
            str(num),
            fill=(255, 255, 255),
            font=f_leg_num,
        )

        dist_dir_txt = f"{dist_val:.0f}m ({dir_nome})"
        fdraw.text((58, y_cursor + 6), dist_dir_txt, fill=(56, 189, 248), font=f_leg_main)

        cod_erp = str(c.get("codigo_erp") or "")
        if len(cod_erp) > 34:
            cod_erp = cod_erp[:33] + "…"
        fdraw.text((242, y_cursor + 6), cod_erp, fill=(241, 245, 249), font=f_leg_sub)

        if pon_ok:
            pon_txt = "Mesma PON da ONU"
            pw, _ = _medir_texto(fdraw, pon_txt, f_leg_sub)
            fdraw.rounded_rectangle(
                [MAP_W - pw - 28, y_cursor + 3, MAP_W - 14, y_cursor + 23],
                radius=5,
                fill=(6, 78, 59),
                outline=(16, 185, 129),
                width=1,
            )
            fdraw.text((MAP_W - pw - 21, y_cursor + 4), pon_txt, fill=(167, 243, 208), font=f_leg_sub)

        y_cursor += ROW_H

    if modo_interativo:
        dica_rodape = "Compare as esquinas/ruas ao redor do pino SUA POSIÇÃO e toque no botão 1–5 correspondente abaixo."
    else:
        dica_rodape = "Consulta visual de campo — utilize o código ERP (1–5) da caixa escolhida ao enviar a solicitação."
    if qtd_contexto_plotadas > 0:
        dica_rodape += " · Pontos cinzas = outras CTOs no entorno"
    fdraw.text((18, y_cursor + 6), dica_rodape, fill=(148, 163, 184), font=f_foot)

    out_buf = io.BytesIO()
    final_img.save(out_buf, format="PNG", optimize=True)
    return out_buf.getvalue()

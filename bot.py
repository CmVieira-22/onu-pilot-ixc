import asyncio
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.fsm.storage.memory import MemoryStorage

from config import settings
from database.connection import init_db
from handlers import auth_router, onu_router, geo_cto_router
from services.ixc_api import IXCClient
from services.sync_service import SyncService
from web.server import start_dashboard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("ixc_telegram_bot")


async def _aguardar_ou_parar(stop_event: asyncio.Event, delay: float) -> bool:
    """Aguarda `delay` segundos ou retorna True imediatamente se `stop_event` for acionado."""
    if stop_event.is_set():
        return True
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay)
        return True
    except asyncio.TimeoutError:
        return stop_event.is_set()


async def _executar_polling_resiliente(
    dp: Any,
    bot: Any,
    stop_event: asyncio.Event,
    *,
    allowed_updates: Sequence[str] = ("message", "callback_query"),
    retry_delays: Sequence[float] = (3.0, 5.0, 10.0, 15.0, 30.0),
) -> int:
    """
    Mantém o polling do Telegram resiliente a quedas/timeouts de rede (ex.: `bot.me()` em
    `api.telegram.org:443` expirando no boot). O Painel Web continua ativo durante todo o tempo.
    Retorna 0 quando encerrado por `stop_event`, ou != 0 em erro fatal irrecuperável.
    """
    tentativa = 0
    while not stop_event.is_set():
        polling_task = asyncio.create_task(
            dp.start_polling(bot, allowed_updates=list(allowed_updates))
        )
        stop_wait_task = asyncio.create_task(stop_event.wait())
        done, _ = await asyncio.wait(
            {polling_task, stop_wait_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        stop_wait_task.cancel()
        try:
            await stop_wait_task
        except (asyncio.CancelledError, Exception):
            pass

        if stop_event.is_set():
            if not polling_task.done():
                try:
                    await asyncio.wait_for(polling_task, timeout=3.0)
                except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                    polling_task.cancel()
                    try:
                        await polling_task
                    except (asyncio.CancelledError, Exception):
                        pass
            elif not polling_task.cancelled():
                polling_task.exception()
            return 0

        # polling_task terminou sem stop_event -> recupera exceção (evita Task exception was never retrieved)
        exc: BaseException | None = None
        if not polling_task.cancelled():
            exc = polling_task.exception()

        if exc is not None:
            nome_exc = type(exc).__name__
            if "Unauthorized" in nome_exc:
                logger.error("Token do Telegram rejeitado (%s: %s). Corrija TELEGRAM_BOT_TOKEN no .env.", nome_exc, exc)
                return 2
            idx = min(tentativa, len(retry_delays) - 1)
            delay = float(retry_delays[idx]) if retry_delays else 5.0
            tentativa += 1
            logger.warning(
                "Conexão com Telegram interrompida (%s: %s). Painel web segue ativo; reconectando em %.0fs...",
                nome_exc, exc, delay,
            )
            if await _aguardar_ou_parar(stop_event, delay):
                return 0
        else:
            # Polling retornou sem exceção e sem stop_event (ex.: encerramento interno do dispatcher)
            delay = float(retry_delays[0]) if retry_delays else 3.0
            logger.warning("Polling do Telegram parou sem solicitação explícita; retomando em %.0fs...", delay)
            tentativa = 0
            if await _aguardar_ou_parar(stop_event, delay):
                return 0

    return 0


async def _detectar_familia_ip_telegram() -> Optional[int]:
    """
    Detecta na subida a família IP mais rápida/funcional para `api.telegram.org:443`.
    Evita o travamento clássico do Windows (`O tempo limite do semáforo expirou` ~21s)
    quando a rota IPv4 está filtrada/lenta e o IPv6 está livre (~200ms), ou vice-versa.
    """
    pref = (getattr(settings, "TELEGRAM_IP_FAMILY", "auto") or "auto").strip().lower()
    if pref == "ipv4":
        return socket.AF_INET
    if pref == "ipv6":
        return socket.AF_INET6

    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo("api.telegram.org", 443, type=socket.SOCK_STREAM),
            timeout=3.0,
        )
    except Exception:
        return None

    alvos: dict[int, str] = {}
    for fam, _, _, _, sockaddr in infos:
        if fam in (socket.AF_INET, socket.AF_INET6) and fam not in alvos:
            alvos[fam] = sockaddr[0]

    if len(alvos) < 2:
        return next(iter(alvos.keys()), None)

    async def _probe(fam: int, ip: str) -> tuple[int, float]:
        t0 = time.perf_counter()
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, 443, family=fam), timeout=2.5)
        ms = (time.perf_counter() - t0) * 1000.0
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return fam, ms

    tasks = [asyncio.create_task(_probe(f, ip)) for f, ip in alvos.items()]
    vencedor: Optional[int] = None
    vencedor_ms: float = 0.0
    try:
        for coro in asyncio.as_completed(tasks, timeout=2.8):
            try:
                fam_ok, ms_ok = await coro
                vencedor = fam_ok
                vencedor_ms = ms_ok
                break
            except Exception:
                continue
    except asyncio.TimeoutError:
        pass
    finally:
        for tk in tasks:
            if not tk.done():
                tk.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    if vencedor is not None:
        nome_fam = "IPv6" if vencedor == socket.AF_INET6 else "IPv4"
        logger.info("Rota ótima para api.telegram.org selecionada automaticamente: %s (%.0f ms).", nome_fam, vencedor_ms)
    return vencedor


class AutoFailoverAiohttpSession(AiohttpSession):
    """Sessão aiohttp com failover automático IPv4 ↔ IPv6 em caso de queda de rota."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._falhas_rede: int = 0
        self._ultimo_failover: float = 0.0

    async def make_request(self, bot: Any, method: Any, timeout: Optional[int] = None) -> Any:
        try:
            res = await super().make_request(bot, method, timeout=timeout)
            self._falhas_rede = 0
            return res
        except TelegramNetworkError:
            self._falhas_rede += 1
            pref = (getattr(settings, "TELEGRAM_IP_FAMILY", "auto") or "auto").strip().lower()
            now = time.monotonic()
            if pref == "auto" and self._falhas_rede >= 2 and (now - self._ultimo_failover) >= 15.0:
                self._ultimo_failover = now
                atual = self._connector_init.get("family", 0)
                nova = await _detectar_familia_ip_telegram()
                if nova is None:
                    nova = socket.AF_INET if atual == socket.AF_INET6 else (socket.AF_INET6 if atual == socket.AF_INET else 0)
                if nova != atual:
                    nomes = {socket.AF_INET: "IPv4", socket.AF_INET6: "IPv6", 0: "Dual-Stack"}
                    logger.warning(
                        "[AUTO-FAILOVER] Rota do Telegram falhou (%s). Alternando para %s automaticamente.",
                        nomes.get(atual, str(atual)),
                        nomes.get(nova, str(nova)),
                    )
                    self._connector_init["family"] = nova
                    self._falhas_rede = 0
                    try:
                        await self.close()
                    except Exception:
                        pass
            raise


async def main() -> int:
    if not settings.TELEGRAM_BOT_TOKEN:
        logger.error("ERRO: TELEGRAM_BOT_TOKEN não foi configurado no arquivo .env!")
        return 2

    logger.info("Inicializando banco de dados local SQLite...")
    await init_db()

    # Inicializa cliente IXC e scheduler de sincronização diária
    ixc_client = IXCClient()
    sync_service = SyncService(ixc_client)
    sync_service.start()

    # Inicializa bot e dispatcher do Telegram com seleção automática e failover IPv4 ↔ IPv6
    tg_session = AutoFailoverAiohttpSession()
    fam_ip = await _detectar_familia_ip_telegram()
    if fam_ip is not None:
        tg_session._connector_init["family"] = fam_ip
    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN, session=tg_session)
    dp = Dispatcher(storage=MemoryStorage())

    # Registra os roteadores de eventos
    dp.include_router(auth_router)
    dp.include_router(geo_cto_router)
    dp.include_router(onu_router)

    logger.info("Bot Telegram iniciado com sucesso! Aguardando mensagens...")
    dashboard = None
    exit_code_solicitado = 0
    stop_event = asyncio.Event()

    async def _encerrar_polling_seguro() -> None:
        stop_event.set()
        try:
            await asyncio.wait_for(dp.stop_polling(), timeout=3.0)
        except Exception:
            pass

    def solicitar_reinicio(codigo: int = 42) -> None:
        nonlocal exit_code_solicitado
        exit_code_solicitado = int(codigo)
        acao = "Upgrade completo" if exit_code_solicitado == 43 else "Reinício limpo"
        logger.info("%s solicitado pelo painel web (exit=%d)...", acao, exit_code_solicitado)
        asyncio.create_task(_encerrar_polling_seguro())

    async def _loop_alertas_proativos() -> None:
        from services import alerts_service
        while not stop_event.is_set():
            try:
                await alerts_service.verificar_e_disparar_alertas(bot)
                await alerts_service.enviar_resumo_turno_se_horario(bot)
            except Exception as exc_al:
                logger.debug("Loop alertas proativos: %s", exc_al)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=300.0)
            except asyncio.TimeoutError:
                pass

    alerts_task = None
    try:
        dashboard = await start_dashboard(bot, on_restart=solicitar_reinicio)
        alerts_task = asyncio.create_task(_loop_alertas_proativos())
        rc_polling = await _executar_polling_resiliente(dp, bot, stop_event)
        if not stop_event.is_set() and exit_code_solicitado == 0 and rc_polling != 0:
            exit_code_solicitado = rc_polling
    except Exception:
        logger.exception("Erro inesperado no loop principal do Worker.")
        if exit_code_solicitado == 0:
            exit_code_solicitado = 1
    finally:
        if alerts_task and not alerts_task.done():
            alerts_task.cancel()
        if dashboard:
            await dashboard.cleanup()
        sync_service.stop()
        await bot.session.close()
        logger.info("Bot finalizado (código de saída=%d).", exit_code_solicitado)

    return exit_code_solicitado


def _run_self_supervised_loop() -> int:
    """
    Fallback seguro quando o operador executa `python bot.py` direto no terminal
    sem `iniciar.bat` / `run_supervisor.py`: mantém o processo pai vivo (não fecha o CMD!)
    e gerencia o reinício (42) e upgrade (43) em subprocesso filho isolado.
    """
    root = Path(__file__).resolve().parent
    bot_script = str(Path(__file__).resolve())
    upgrade_script = str(root / "scripts" / "upgrade.py")
    first_boot = True

    logger.info("Iniciando guardião local de processo (modo direto — janela protegida contra fechamento)...")
    while True:
        env = os.environ.copy()
        env["COP_SUPERVISED"] = "1"
        if not first_boot:
            env["OPEN_BROWSER"] = "0"
        first_boot = False

        try:
            proc = subprocess.Popen([sys.executable, bot_script], cwd=str(root), env=env)
            rc = proc.wait()
        except KeyboardInterrupt:
            logger.info("Encerrando servidor a pedido do operador (Ctrl+C)...")
            try:
                proc.terminate()
                proc.wait(timeout=8)
            except Exception:
                pass
            return 0

        if rc == 42:
            logger.info("[GUARDIÃO] Reinício rápido solicitado pelo painel (42). Subindo novamente em 1s...")
            time.sleep(1.0)
            continue

        if rc == 43:
            logger.info("[GUARDIÃO] Upgrade solicitado pelo painel (43). Executando rotina segura à parte...")
            up = subprocess.run([sys.executable, upgrade_script], cwd=str(root), env=env)
            if up.returncode != 0:
                logger.warning("[GUARDIÃO] Upgrade retornou aviso (rc=%d). Subindo servidor em 2s...", up.returncode)
                time.sleep(2.0)
            else:
                logger.info("[GUARDIÃO] Upgrade concluído! Subindo nova versão em 1s...")
                time.sleep(1.0)
            continue

        if rc == 2:
            return rc

        logger.warning("[GUARDIÃO] Worker encerrou sem Ctrl+C (rc=%d). Reiniciando automaticamente em 3s...", rc)
        time.sleep(3.0)


if __name__ == "__main__":
    if os.environ.get("COP_SUPERVISED") == "1":
        try:
            code = asyncio.run(main())
        except KeyboardInterrupt:
            logger.info("Execução interrompida pelo usuário.")
            code = 0
        except Exception:
            logger.exception("Falha fatal na inicialização do Worker.")
            code = 1
        sys.exit(code)
    else:
        sys.exit(_run_self_supervised_loop())

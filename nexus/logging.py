"""日志体系：loguru 统一装配、格式化与标准库日志接管。"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Optional

from nexus.config import NexusConfig, get_settings
from nexus.context import get_request_id, get_user_id

_NEXUS_HANDLER_ATTR: str = "_nexus_handler"


def _in_pytest() -> bool:
    """pytest 进程识别（PYTEST_VERSION 自 pytest 8 起进程启动即设）。"""
    return bool(os.environ.get("PYTEST_VERSION") or os.environ.get("PYTEST_XDIST_WORKER"))


def _mark_handler(handler: logging.Handler) -> logging.Handler:
    setattr(handler, _NEXUS_HANDLER_ATTR, True)
    return handler


class NexusFormatter(logging.Formatter):
    default_format: str = "%(asctime)s [%(levelname)s] %(name)s [req_id=%(request_id)s]: %(message)s"
    detail_format: str = (
        "%(asctime)s [%(levelname)s] %(name)s "
        "[req_id=%(request_id)s] [%(filename)s:%(lineno)d]: %(message)s"
    )

    def __init__(self, detail: bool = False) -> None:
        super().__init__(detail and self.detail_format or self.default_format)

    def format(self, record: logging.LogRecord) -> str:
        record.request_id = get_request_id() or "-"
        return super().format(record)


def setup_logging(
    config: Optional[NexusConfig] = None,
    app_name: Optional[str] = None,
) -> logging.Logger:
    cfg: NexusConfig = config or get_settings()
    log_cfg = cfg.logging

    root_logger: logging.Logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))

    for handler in list(root_logger.handlers):
        if getattr(handler, _NEXUS_HANDLER_ATTR, False):
            root_logger.removeHandler(handler)

    bridged: bool = any(
        isinstance(handler, _StdlibToLoguruHandler) for handler in root_logger.handlers
    )

    formatter: NexusFormatter = NexusFormatter(detail=cfg.debug)

    log_dir: Path = Path(log_cfg.dir)
    file_sink_ok: bool = True
    if bridged or _in_pytest():
        file_sink_ok = False
    else:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"[nexus] log dir not writable, fallback to ./logs: {exc!r}", file=sys.stderr)
            try:
                log_dir = Path("logs")
                log_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc2:
                print(f"[nexus] fallback log dir not writable either, file sinks disabled: {exc2!r}", file=sys.stderr)
                file_sink_ok = False

    if log_cfg.console and not bridged:
        console_handler: logging.StreamHandler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        console_handler.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))
        _mark_handler(console_handler)
        root_logger.addHandler(console_handler)

    app_log_path: Path = log_dir / f"{app_name or cfg.app_name}.log"
    if file_sink_ok:
        file_handler: TimedRotatingFileHandler = TimedRotatingFileHandler(
            app_log_path,
            when="midnight",
            interval=1,
            backupCount=log_cfg.retention_days,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.DEBUG)
        _mark_handler(file_handler)
        root_logger.addHandler(file_handler)

        error_log_path: Path = log_dir / f"{app_name or cfg.app_name}_error.log"
        error_handler: TimedRotatingFileHandler = TimedRotatingFileHandler(
            error_log_path,
            when="midnight",
            interval=1,
            backupCount=log_cfg.retention_days,
            encoding="utf-8",
        )
        error_handler.setFormatter(formatter)
        error_handler.setLevel(logging.ERROR)
        _mark_handler(error_handler)
        root_logger.addHandler(error_handler)

    for noisy_logger in ("uvicorn", "uvicorn.access", "sqlalchemy.engine"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    app_logger: logging.Logger = logging.getLogger(app_name or cfg.app_name)
    app_logger.info(
        "Logging initialized: level=%s, dir=%s", log_cfg.level, log_dir
    )
    return app_logger


def get_logger(name: str = "app") -> logging.Logger:
    return logging.getLogger(name)


class _StdlibToLoguruHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            from loguru import logger as _loguru_logger
            level: str = record.levelname
            try:
                level = _loguru_logger.level(record.levelname).name
            except (ValueError, TypeError):
                pass
            frame, depth = logging.currentframe(), 2
            while frame and frame.f_code.co_filename == logging.__file__:
                frame = frame.f_back
                depth += 1
            _loguru_logger.opt(depth=depth, exception=record.exc_info).bind(
                req_id=get_request_id() or "-",
                uid=get_user_id() or "-",
            ).log(level, record.getMessage())
        except ImportError:
            pass


def _context_patcher(record: object) -> None:
    """把请求上下文注入每条 loguru 记录（含 stdlib 桥接记录）。"""
    record["extra"]["req_id"] = get_request_id() or "-"
    record["extra"]["uid"] = get_user_id() or "-"


def setup_loguru(
    app_name: str = "app",
    log_level: str = "INFO",
    log_dir: str = "logs",
    retention_days: int = 3,
    bridge_stdlib: bool = True,
    extra_bridge_loggers: tuple[str, ...] = (),
    console_stream: object = None,
    console_level: str | None = None,
) -> None:
    """console_stream 缺省 stdout；resumeAI 等需避开 uvicorn stdout 的仓传 sys.stderr。

    console_level 缺省 None 回落 log_level；stdout→journald→rsyslog 链的应用
    传 "WARNING" 断 INFO 进 /var/log/messages 的风暴（文件 sink 不受影响）。
    env LOGGING__CONSOLE_LEVEL 可覆写。

    每条日志（含 stdlib 桥接）自带 [req_id=…]/[uid=…]，来自 nexus.context
    的请求上下文——宿主中间件 set_request_context 后即可全程关联。
    """
    try:
        from loguru import logger
    except ImportError:
        setup_logging()
        return

    import os as _os
    from pathlib import Path as _Path

    env_dir = _os.environ.get("LOGGING__DIR")
    if env_dir:
        log_dir = env_dir
    env_retention = _os.environ.get("LOGGING__RETENTION_DAYS")
    if env_retention:
        try:
            retention_days = int(env_retention)
        except ValueError:
            pass
    env_console_level = _os.environ.get("LOGGING__CONSOLE_LEVEL")
    if env_console_level:
        console_level = env_console_level

    file_sink_ok = True
    if _in_pytest():
        # pytest 进程禁写共享日志（12-14 舰队错误日志判例：测试假异常混入
        # 生产 *_error-*.log 污染排障面）；console sink 保留，pytest -s 可见
        file_sink_ok = False
    try:
        _Path(log_dir).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"[nexus] log dir not writable, fallback to ./logs: {exc!r}", file=_os.sys.stderr)
        try:
            log_dir = "logs"
            _Path(log_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc2:
            print(f"[nexus] fallback log dir not writable either, file sinks disabled: {exc2!r}", file=_os.sys.stderr)
            file_sink_ok = False

    logger.remove()
    logger.configure(patcher=_context_patcher)

    logger.add(
        console_stream if console_stream is not None else _os.sys.stdout,
        colorize=True,
        format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level> <dim>[req_id={extra[req_id]} uid={extra[uid]}]</dim>",
        level=console_level or log_level,
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )

    _path_format = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line}"
        " - {message} [req_id={extra[req_id]} uid={extra[uid]}]"
    )

    if file_sink_ok:
        logger.add(
            f"{log_dir}/{app_name}-{{time:YYYY-MM-DD}}.log",
            rotation="00:00",
            retention=f"{retention_days} days",
            compression="gz",
            encoding="utf-8",
            level=log_level,
            enqueue=True,
            backtrace=True,
            diagnose=False,
            filter=lambda record: record["level"].no < 40,
            format=_path_format,
        )

        logger.add(
            f"{log_dir}/{app_name}-error-{{time:YYYY-MM-DD}}.log",
            rotation="00:00",
            retention=f"{retention_days} days",
            compression="gz",
            encoding="utf-8",
            level="ERROR",
            enqueue=True,
            backtrace=True,
            diagnose=False,
            format=_path_format,
        )

    if bridge_stdlib:
        logging.basicConfig(handlers=[_StdlibToLoguruHandler()], level=logging.INFO, force=True)
        for _name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi", "sqlalchemy", "ironman", *extra_bridge_loggers):
            _log = logging.getLogger(_name)
            _log.handlers = [_StdlibToLoguruHandler()]
            _log.propagate = False

    logger.info(f"Loguru logging initialized: app={app_name}, level={log_level}, dir={log_dir}")

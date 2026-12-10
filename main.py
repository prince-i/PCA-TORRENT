from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from pca_torrent import APP_NAME, APP_VERSION
from pca_torrent.bridge import ApiBridge
from pca_torrent.config import ConfigManager
from pca_torrent.dialogs import TkinterFallbackApp, show_error_dialog
from pca_torrent.engine import TorrentEngine
from pca_torrent.paths import PortablePaths


def _configure_logging(log_file: Path) -> None:
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if root_logger.handlers:
        return
    handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    handler.setFormatter(formatter)
    root_logger.addHandler(handler)


def _install_exception_hook() -> None:
    logger = logging.getLogger("pca_torrent.fatal")

    def _handle_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        try:
            show_error_dialog(
                f"{APP_NAME} - Unexpected Error",
                f"An unexpected error occurred ({exc_type.__name__}).\nCheck Data/logs/pca-torrent.log for details.",
            )
        except Exception:
            pass

    sys.excepthook = _handle_exception


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument(
        "--tkinter",
        action="store_true",
        help="Launch the Tkinter fallback interface instead of pywebview.",
    )
    args = parser.parse_args(argv)

    paths = PortablePaths.create()
    _configure_logging(paths.log_file)
    _install_exception_hook()

    config = ConfigManager(paths)
    engine = TorrentEngine(paths, config)

    if args.tkinter:
        TkinterFallbackApp(engine).run()
        return 0

    ui_entry = paths.ui_dir / "index.html"
    if not ui_entry.exists():
        logging.getLogger("pca_torrent.main").warning("UI entry missing at %s; launching Tkinter fallback.", ui_entry)
        TkinterFallbackApp(engine).run()
        return 0

    try:
        import webview

        bridge = ApiBridge(engine)
        win_w, win_h = 1280, 820
        pos_x, pos_y = None, None
        try:
            if webview.screens:
                primary = webview.screens[0]
                pos_x = max(0, int((primary.width - win_w) / 2))
                pos_y = max(0, int((primary.height - win_h) / 2))
        except Exception:
            pos_x, pos_y = None, None

        window = webview.create_window(
            title=f"{APP_NAME} {APP_VERSION}",
            url=ui_entry.resolve().as_uri(),
            js_api=bridge,
            width=win_w,
            height=win_h,
            x=pos_x,
            y=pos_y,
            min_size=(900, 600),
            maximized=True,
            background_color="#0f1419",
            text_select=False,
        )
        window.events.closed += engine.shutdown
        icon_arg = str(paths.icon_file) if paths.icon_file.exists() else None
        webview.start(debug=False, icon=icon_arg)
        return 0
    except Exception as exc:
        logging.getLogger("pca_torrent.main").exception("pywebview failed to start; falling back to Tkinter: %s", exc)
        TkinterFallbackApp(engine).run()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

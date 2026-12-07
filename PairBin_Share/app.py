# PairBin_Share - LAN temporary file relay
# Copyright (C) 2025 ShiXiang_Ring
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)

try:
    from . import ssl_utils
except ImportError:
    import ssl_utils

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pairbin_share")

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = BASE_DIR / "data" / "rooms"
DEFAULT_CERT_DIR = BASE_DIR / "certs"

ROOM_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
NUMERIC_REDIRECT_PATTERN = re.compile(r"^[0-9]{1,64}$")

_WINDOWS_FORBIDDEN_CHARS = re.compile(r'[<>:"/\\|?*]')
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_MAX_FILENAME_LEN = 200


def _is_subpath(child: Path, parent: Path) -> bool:
    """兼容 Python 3.8 的子路径安全检查。"""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def validate_room_id(room_id: str) -> str:
    """校验配对号（房间号）是否符合安全白名单。"""
    if not room_id or not ROOM_ID_PATTERN.fullmatch(room_id):
        raise ValueError("房间号只允许 1~64 位字母、数字、下划线或连字符")
    return room_id


def sanitize_filename(raw_name: str) -> str:
    """清洗上传文件名：防路径穿越、保留 Unicode/中文并过滤非法字符。"""
    if not raw_name:
        raise ValueError("文件名不能为空")

    # 统一分隔符后仅取末段文件名，防止夹带目录路径
    name = raw_name.replace("\\", "/").split("/")[-1]
    # 剔除空字节及 ASCII 控制字符
    name = "".join(ch for ch in name if ord(ch) >= 32 and ch != "\x7f")
    name = _WINDOWS_FORBIDDEN_CHARS.sub("_", name).strip()

    if not name or name in {".", ".."}:
        raise ValueError("文件名不合法")

    stem_upper = name.split(".", 1)[0].rstrip(" .").upper()
    if stem_upper in _WINDOWS_RESERVED_NAMES:
        raise ValueError("文件名使用了系统保留名称")

    # 避免文件名以点或空格结尾在 Windows 上引发异常
    name = name.rstrip(" .")
    if not name or name in {".", ".."}:
        raise ValueError("文件名不合法")

    if len(name) > _MAX_FILENAME_LEN:
        suffix = Path(name).suffix
        stem = name[: len(name) - len(suffix)]
        keep_stem_len = max(1, _MAX_FILENAME_LEN - len(suffix))
        name = f"{stem[:keep_stem_len]}{suffix}"[:_MAX_FILENAME_LEN]

    return name


def resolve_unique_path(room_dir: Path, filename: str) -> Path:
    """在房间目录内生成不覆盖已有文件的目标路径。"""
    candidate = room_dir / filename
    if not candidate.exists():
        if not _is_subpath(candidate, room_dir):
            raise ValueError("目标文件路径超出房间目录范围")
        return candidate

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    index = 1
    while True:
        numbered_name = f"{stem} ({index}){suffix}"
        candidate = room_dir / numbered_name
        if not candidate.exists():
            if not _is_subpath(candidate, room_dir):
                raise ValueError("目标文件路径超出房间目录范围")
            return candidate
        index += 1


class RoomManager:
    """管理房间目录隔离、并发活跃时间刷新及过期自动清理。"""

    def __init__(self, data_dir: Path | str, room_ttl: float = 600.0) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.room_ttl = float(room_ttl)
        self._lock = threading.Lock()
        self._last_active: dict[str, float] = {}

    def get_room_dir(self, room_id: str, create: bool = False) -> Path:
        validate_room_id(room_id)
        room_dir = (self.data_dir / room_id).resolve()
        if not _is_subpath(room_dir, self.data_dir) or room_dir == self.data_dir:
            raise ValueError("非法的房间路径")
        if create:
            room_dir.mkdir(parents=True, exist_ok=True)
        return room_dir

    def exists(self, room_id: str) -> bool:
        try:
            room_dir = self.get_room_dir(room_id, create=False)
        except ValueError:
            return False
        return room_dir.is_dir() and not room_dir.is_symlink()

    def touch(self, room_id: str) -> None:
        validate_room_id(room_id)
        now = time.monotonic()
        with self._lock:
            self._last_active[room_id] = now

    def scan_existing_rooms(self) -> None:
        """启动时扫描数据目录中遗留的房间目录，纳入 TTL 回收周期。"""
        now = time.monotonic()
        if not self.data_dir.is_dir():
            return
        with self._lock:
            for entry in self.data_dir.iterdir():
                if entry.is_symlink() or not entry.is_dir():
                    continue
                if ROOM_ID_PATTERN.fullmatch(entry.name):
                    self._last_active.setdefault(entry.name, now)

    def list_files(self, room_id: str) -> list[str]:
        room_dir = self.get_room_dir(room_id, create=False)
        if not room_dir.is_dir() or room_dir.is_symlink():
            return []
        files = [
            entry.name
            for entry in room_dir.iterdir()
            if entry.is_file() and not entry.is_symlink()
        ]
        files.sort()
        return files

    def cleanup_expired(self) -> list[str]:
        """清理超过 TTL 未活跃的房间及其文件，返回被删除的房间号列表。"""
        now = time.monotonic()
        expired: list[str] = []
        with self._lock:
            for room_id, last_ts in list(self._last_active.items()):
                if now - last_ts >= self.room_ttl:
                    expired.append(room_id)
                    self._last_active.pop(room_id, None)

        removed: list[str] = []
        for room_id in expired:
            try:
                room_dir = self.get_room_dir(room_id, create=False)
            except ValueError:
                continue
            if not room_dir.exists() or room_dir.is_symlink():
                continue
            if not _is_subpath(room_dir, self.data_dir) or room_dir == self.data_dir:
                continue
            try:
                shutil.rmtree(room_dir)
                removed.append(room_id)
                logger.info("已清理超时房间: %s", room_id)
            except OSError as exc:
                logger.warning("清理房间 %s 失败: %s", room_id, exc)
        return removed

    def start_cleanup_thread(self, interval: float = 30.0) -> threading.Thread:
        """启动后台守护线程定期回收过期房间。"""
        sleep_interval = max(1.0, float(interval))

        def _worker() -> None:
            while True:
                time.sleep(sleep_interval)
                try:
                    self.cleanup_expired()
                except Exception:
                    logger.exception("房间清理线程执行异常")

        thread = threading.Thread(target=_worker, name="room-cleanup", daemon=True)
        thread.start()
        return thread


def create_app(
    data_dir: Path | str | None = None,
    room_ttl: float = 600.0,
    max_upload_mb: int = 500,
    start_cleanup: bool = False,
    cleanup_interval: float = 30.0,
) -> Flask:
    """创建并配置 PairBin_Share Flask 应用实例。"""
    flask_app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
    )
    if max_upload_mb > 0:
        flask_app.config["MAX_CONTENT_LENGTH"] = int(max_upload_mb) * 1024 * 1024

    resolved_data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    manager = RoomManager(data_dir=resolved_data_dir, room_ttl=room_ttl)
    manager.scan_existing_rooms()
    flask_app.extensions["room_manager"] = manager

    if start_cleanup:
        manager.start_cleanup_thread(interval=cleanup_interval)

    @flask_app.route("/")
    def index():
        return render_template("index.html")

    @flask_app.route("/favicon.ico")
    def favicon():
        return "", 204

    @flask_app.route("/room/<room_id>")
    def sharemain(room_id: str):
        try:
            validate_room_id(room_id)
        except ValueError:
            abort(404)

        manager.get_room_dir(room_id, create=True)
        manager.touch(room_id)
        files = manager.list_files(room_id)
        return render_template("ShareHost.html", room_id=room_id, files=files)

    @flask_app.route("/<room_id>")
    def legacy_room_redirect(room_id: str):
        # 仅保留纯数字旧链接跳转，防止 /templates 或 /app.py 误触发房间创建
        if NUMERIC_REDIRECT_PATTERN.fullmatch(room_id):
            return redirect(url_for("sharemain", room_id=room_id), code=302)
        abort(404)

    @flask_app.route("/see/<room_id>/<path:filename>")
    def downld(room_id: str, filename: str):
        try:
            room_dir = manager.get_room_dir(room_id, create=False)
        except ValueError:
            abort(404)

        if not room_dir.is_dir() or room_dir.is_symlink():
            abort(404)

        if not filename or filename in {".", ".."} or "/" in filename or "\\" in filename:
            abort(404)

        raw_candidate = room_dir / filename
        if raw_candidate.is_symlink():
            abort(404)

        target = raw_candidate.resolve()
        if not _is_subpath(target, room_dir) or not target.is_file() or target.is_symlink():
            abort(404)

        manager.touch(room_id)
        return send_from_directory(str(room_dir), target.name, as_attachment=True)

    @flask_app.route("/post/<room_id>", methods=["POST"])
    def postfile(room_id: str):
        try:
            validate_room_id(room_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            return jsonify({"ok": False, "error": "请先选择要上传的文件"}), 400

        try:
            safe_name = sanitize_filename(uploaded.filename)
            room_dir = manager.get_room_dir(room_id, create=True)
            dest = resolve_unique_path(room_dir, safe_name)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

        # 上传前后均刷新活跃时间，避免大文件传输期间房间被提前清理
        manager.touch(room_id)
        uploaded.save(str(dest))
        manager.touch(room_id)
        return jsonify({"ok": True, "filename": dest.name}), 200

    @flask_app.route("/life/<room_id>", methods=["POST"])
    def life(room_id: str):
        try:
            validate_room_id(room_id)
        except ValueError:
            return "", 400

        if manager.exists(room_id):
            manager.touch(room_id)
        return "", 204

    @flask_app.errorhandler(413)
    def handle_file_too_large(_error):
        return jsonify({"ok": False, "error": "文件过大，超出服务器限制"}), 413

    return flask_app


app = create_app()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PairBin_Share - 局域网临时文件中转站（支持本地 HTTPS）"
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("PAIRBIN_HOST", "0.0.0.0"),
        help="监听地址（默认 0.0.0.0）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ["PAIRBIN_PORT"]) if "PAIRBIN_PORT" in os.environ else None,
        help="监听端口（HTTPS 默认 443，--no-https 默认 80）",
    )
    parser.add_argument(
        "--ttl",
        type=float,
        default=float(os.environ.get("PAIRBIN_ROOM_TTL", "600")),
        help="空闲房间保留秒数（默认 600 秒）",
    )
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("PAIRBIN_DATA_DIR", str(DEFAULT_DATA_DIR)),
        help="房间文件存储目录（默认 ./data/rooms）",
    )
    parser.add_argument(
        "--max-mb",
        type=int,
        default=int(os.environ.get("PAIRBIN_MAX_UPLOAD_MB", "500")),
        help="单次上传最大体积（MB，默认 500，0 表示不限制）",
    )
    parser.add_argument(
        "--cert",
        default=os.environ.get("PAIRBIN_SSL_CERT"),
        help="自定义 HTTPS 证书路径（需与 --key 同时指定）",
    )
    parser.add_argument(
        "--key",
        default=os.environ.get("PAIRBIN_SSL_KEY"),
        help="自定义 HTTPS 私钥路径（需与 --cert 同时指定）",
    )
    parser.add_argument(
        "--cert-dir",
        default=os.environ.get("PAIRBIN_CERT_DIR", str(DEFAULT_CERT_DIR)),
        help="自动生成本地证书的存放目录（默认 ./certs）",
    )
    parser.add_argument(
        "--no-https",
        action="store_true",
        default=not _env_flag("PAIRBIN_HTTPS", True),
        help="禁用本地 HTTPS，改用明文 HTTP",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    use_https = not args.no_https
    port = args.port if args.port is not None else (443 if use_https else 80)

    ssl_context = None
    cert_path: Path | None = None
    if use_https:
        if bool(args.cert) ^ bool(args.key):
            logger.error("必须同时指定 --cert 和 --key 参数")
            sys.exit(2)
        if args.cert and args.key:
            cert_path = Path(args.cert).resolve()
            key_path = Path(args.key).resolve()
            if not cert_path.is_file() or not key_path.is_file():
                logger.error("指定的证书或私钥文件不存在: %s / %s", cert_path, key_path)
                sys.exit(2)
        else:
            cert_dir = Path(args.cert_dir)
            cert_path, key_path = ssl_utils.ensure_self_signed_cert(
                cert_dir / "server.crt",
                cert_dir / "server.key",
            )
        ssl_context = ssl_utils.build_ssl_context(cert_path, key_path)

    flask_app = create_app(
        data_dir=args.data_dir,
        room_ttl=args.ttl,
        max_upload_mb=args.max_mb,
        start_cleanup=True,
    )

    scheme = "https" if use_https else "http"
    default_port = 443 if use_https else 80
    port_suffix = "" if port == default_port else f":{port}"
    lan_ips = ssl_utils.get_local_lan_ips()

    print("ShiXiang_Ring创作")
    logger.info("PairBin_Share 正在启动 (%s)", scheme.upper())
    logger.info("数据目录: %s | 房间过期时间: %.0fs", Path(args.data_dir).resolve(), args.ttl)
    if cert_path is not None:
        logger.info("HTTPS 证书: %s（局域网设备首次访问提示自签名证书，确认继续即可）", cert_path)
    for ip_str in lan_ips:
        if ":" in ip_str:
            continue
        logger.info("访问地址: %s://%s%s/", scheme, ip_str, port_suffix)

    try:
        flask_app.run(
            host=args.host,
            port=port,
            debug=False,
            ssl_context=ssl_context,
            threaded=True,
        )
    except PermissionError:
        logger.error(
            "无权监听端口 %s（Linux/macOS 监听 443/80 通常需要管理员权限，或改用 --port 8443）",
            port,
        )
        sys.exit(1)
    except OSError as exc:
        logger.error("服务启动失败（端口 %s 可能被占用）: %s", port, exc)
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Command line: serve, create-admin, list-users, reset-password, backup, restore, version.

Passwords are typed at a hidden prompt (getpass); they are never echoed,
printed, logged, or accepted as command-line arguments.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import subprocess  # nosec B404  # only its error type
import sys
import threading
from pathlib import Path

from ember import __version__, auth, backups, device, packs, shelf, webget
from ember.config import load_settings
from ember.db import audit, connect, init_db
from ember.vault import VaultError

MAX_PROMPT_TRIES = 3


def _ask_password() -> str:
    for _ in range(MAX_PROMPT_TRIES):
        first = getpass.getpass("New password (10+ characters): ")
        second = getpass.getpass("Type it again: ")
        if first != second:
            print("Passwords did not match.", file=sys.stderr)
            continue
        try:
            return auth.check_password_rules(first)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
    raise SystemExit("Giving up after 3 tries.")


def cmd_create_admin(username: str) -> int:
    settings = load_settings()
    init_db(settings.db_path)
    name = auth.clean_username(username)
    password = _ask_password()
    with connect(settings.db_path) as conn:
        user_id = auth.create_user(conn, name, password, is_admin=True)
        audit(conn, user_id, "admin_created_cli")
    print(f"Admin '{name}' created. Sign in at the Ember page.")
    return 0


def cmd_reset_password(username: str) -> int:
    settings = load_settings()
    init_db(settings.db_path)
    name = auth.clean_username(username)
    with connect(settings.db_path) as conn:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()
        if row is None:
            print(f"No user '{name}'.", file=sys.stderr)
            return 1
        auth.set_password(conn, int(row["id"]), _ask_password())
        audit(conn, int(row["id"]), "password_reset_cli")
    print(f"Password for '{name}' changed; their old sessions were signed out.")
    return 0


def cmd_list_users() -> int:
    settings = load_settings()
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        rows = conn.execute("SELECT username, is_admin, is_active FROM users ORDER BY username LIMIT 100").fetchall()
    if not rows:
        print("No users yet. Run: ember create-admin <name>")
    for r in rows:
        flags = ("admin " if r["is_admin"] else "") + ("" if r["is_active"] else "disabled")
        print(f"{r['username']:<32} {flags}".rstrip())
    return 0


def cmd_serve() -> int:
    import uvicorn

    from ember.app import create_app

    settings = load_settings()
    cert = os.environ.get("EMBER_TLS_CERT", "").strip()
    key = os.environ.get("EMBER_TLS_KEY", "").strip()
    if bool(cert) != bool(key):
        raise SystemExit("Set both EMBER_TLS_CERT and EMBER_TLS_KEY, or neither.")
    if not cert and settings.secure_cookies:
        raise SystemExit("No TLS configured: set EMBER_SECURE_COOKIES=0 for plain HTTP (localhost only).")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = create_app(settings)
    stop = threading.Event()
    threading.Thread(target=backups.run_nightly, args=(settings, stop), name="ember-nightly", daemon=True).start()
    threading.Thread(target=packs.keep_fresh, args=(settings.kiwix_url, settings.data_dir, stop),
                     name="ember-packs", daemon=True).start()
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        ssl_certfile=cert or None,
        ssl_keyfile=key or None,
        proxy_headers=False,
        server_header=False,
        access_log=False,  # app middleware logs method/path/status/ip only
        timeout_keep_alive=10,
        limit_concurrency=32,
    )
    stop.set()
    return 0


def cmd_backup() -> int:
    made = backups.make(load_settings())
    print(f"Backed up and checked: {made} ({made.stat().st_size:,} bytes)")
    return 0


def cmd_restore(name: str) -> int:
    settings = load_settings()
    packed = Path(name) if "/" in name else backups.folder(settings.data_dir) / name
    users, chats, messages = backups.restore(settings, packed)
    print(f"Restored {packed.name}: {users} users, {chats} chats, {messages} messages. Everyone must sign in again.")
    print("What was there before is saved as the newest backup. Start Ember: systemctl --user start ember")
    return 0


def cmd_index_packs() -> int:
    settings = load_settings()
    for line in packs.build(settings.kiwix_url, settings.data_dir):
        print(line)
    return 0


def cmd_library(args: argparse.Namespace) -> int:
    settings = load_settings()
    try:
        if args.what == "find":
            said = shelf.find(settings, " ".join(args.words))
        elif args.what == "add":
            said = shelf.add(settings, args.source, args.name, args.topic, args.whole, args.wait)
        elif args.what == "add-folder":
            said = shelf.add_folder(settings, args.folder)
        else:
            said = shelf.status(settings)
    except (shelf.ShelfError, webget.WebError, subprocess.SubprocessError, RuntimeError, OSError, ValueError) as exc:
        print(f"Not done: {exc}")
        return 1
    print("\n".join(said))
    return 0


def _library_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    what = sub.add_parser("library", help="find, check and add manuals").add_subparsers(dest="what", required=True)
    p = what.add_parser("find", help="look in the library, on USB sticks and on the internet")
    p.add_argument("words", nargs="+")
    p = what.add_parser("add", help="add one PDF, web page or text file, from its address or path")
    p.add_argument("source")
    p.add_argument("--name", default="", help="what to call it, with maker and model")
    p.add_argument("--topic", default="", help="the folder it goes in, such as radio or power")
    p.add_argument("--whole", action="store_true", help="a manual spread over several web pages: take them all")
    p.add_argument("--wait", type=int, default=shelf.WAIT_SEC, help="seconds to wait for the index")
    p = what.add_parser("add-folder", help="add everything in a folder, such as a USB stick")
    p.add_argument("folder", nargs="?", default="", help="left out: the USB stick that is plugged in")
    what.add_parser("status", help="what is being indexed, and what failed")


def cmd_device(args: argparse.Namespace) -> int:
    settings = load_settings()
    try:
        if args.what == "ports":
            said = device.show_ports(device.box(settings, args.on))
        elif args.what == "commands":
            said = device.commands(settings, args.device, " ".join(args.words))
        elif args.what == "find":
            said = device.find(settings, args.device, args.on, args.port, args.any_port)
        elif args.what == "ask":
            said = device.ask(settings, args.device, args.words, args.on, args.port)
        else:
            said = device.send(settings, args.device, args.words, args.on, args.port)
    except VaultError as exc:
        print(f"Not done: the stored login for that computer could not be read: {exc}")
        return 1
    except (subprocess.SubprocessError, RuntimeError, OSError, ValueError) as exc:
        print(f"Not done: {exc}")
        return 1
    print("\n".join(said))
    return 0


def _device_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    what = sub.add_parser("device", help="talk to a radio, scanner or meter on a serial port").add_subparsers(
        dest="what", required=True)
    helps = {"ports": "list the USB serial ports of a computer", "find": "find a device and the speed it talks at",
             "commands": "the commands in the device's manual", "ask": "ask it something; only commands that read",
             "send": "send a command that may change something"}
    for name, about in helps.items():
        p = what.add_parser(name, help=about, allow_abbrev=False)
        if name != "ports":
            p.add_argument("device", help="maker and model, such as 'Uniden BCD996XT'")
        if name in ("commands", "ask", "send"):
            p.add_argument("words", nargs="*" if name == "commands" else "+")
        p.add_argument("--on", default="local", help="the computer it is plugged into")
        if name in ("find", "ask", "send"):
            p.add_argument("--port", default="", help="only this port, such as COM17")
        if name == "find":
            p.add_argument("--any-port", action="store_true", help="try every cable that does not say what it is")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ember", description="Ember offline chat")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the web app (systemd uses this)")
    p = sub.add_parser("create-admin", help="create an admin account (asks for the password)")
    p.add_argument("username")
    p = sub.add_parser("reset-password", help="set a new password for a user (asks for it)")
    p.add_argument("username")
    sub.add_parser("list-users", help="list accounts")
    sub.add_parser("version", help="print the version")
    sub.add_parser("backup", help="back up now, and check the copy")
    sub.add_parser("index-packs", help="index the PDF books in Nomad's packs now (Ember also does this itself)")
    p = sub.add_parser("restore", help="put a backup back (stop Ember first)")
    p.add_argument("file", help="a name from the backups folder, or a path")
    _library_parser(sub)
    _device_parser(sub)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "library":
            return cmd_library(args)
        if args.cmd == "device":
            return cmd_device(args)
        if args.cmd == "serve":
            return cmd_serve()
        if args.cmd == "create-admin":
            return cmd_create_admin(args.username)
        if args.cmd == "reset-password":
            return cmd_reset_password(args.username)
        if args.cmd == "list-users":
            return cmd_list_users()
        if args.cmd == "index-packs":
            return cmd_index_packs()
        if args.cmd == "backup":
            return cmd_backup()
        if args.cmd == "restore":
            return cmd_restore(args.file)
        print(__version__)
        return 0
    except backups.FAILURES as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

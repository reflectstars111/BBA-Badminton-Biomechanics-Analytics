"""Run from badmintondataprocess with the same environment in both processes."""

import argparse
from getpass import getpass

from .store import Problem, Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("upgrade-reports", help="Add metadata to previously completed reports")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8788)
    serve.add_argument("--host", default="127.0.0.1")
    commands.add_parser("upload-worker", help="Verify and normalize completed multipart uploads")
    worker = commands.add_parser("worker")
    worker.add_argument("--once", action="store_true")
    account = commands.add_parser("create-user")
    account.add_argument("username")
    args = parser.parse_args()
    store = Store.env().init()
    if args.command == "upgrade-reports":
        from .metadata import upgrade

        print("Updated reports:", upgrade(store))
    elif args.command == "serve":
        import uvicorn
        from .api import create_app

        uvicorn.run(create_app(store), host=args.host, port=args.port, log_level="info")
    elif args.command == "upload-worker":
        from .transfers import work

        work(store)
    elif args.command == "worker":
        from .worker import work

        work(store, once=args.once)
    else:
        from pydantic import ValidationError
        from .api import Credentials

        password = getpass("Password (12-128 characters): ")
        if getpass("Repeat password: ") != password:
            parser.error("Passwords do not match")
        try:
            form = Credentials(username=args.username, password=password)
            store.create_account(form.username.lower(), password)
        except ValidationError:
            parser.error(
                "Use 3-48 letters, digits, dot, underscore or dash and 12-128 password characters"
            )
        except Problem as exc:
            parser.error(exc.message)
        print("Created", form.username.lower())


if __name__ == "__main__":
    main()

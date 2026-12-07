"""Explicit local human approval and appeal response; no automatic public dispatch."""

import argparse
import fcntl
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .intake import Inbox

LOGGER = logging.getLogger(__name__)


def execute(inbox, identifier, client):
    operation = "delivery_" + identifier
    path = inbox.claim(identifier)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.listen, path, operation)
        try:
            while not future.done():
                if not inbox.active(identifier):
                    try:
                        client.cancel(operation)
                    except (
                        Exception
                    ) as exc:  # Local withdrawal fences results even if the owner is offline.
                        LOGGER.debug(
                            "delivery: cancelling a withdrawn operation failed (%s)",
                            type(exc).__name__,
                        )
                try:
                    future.result(timeout=0.2)
                except TimeoutError:
                    continue
            result = future.result()
            inbox.finish(
                identifier,
                "complete" if result.get("outcome") == "complete" else "refused",
                result,
            )
        except Exception as exc:
            # A connection loss does not establish whether a provider executed.
            LOGGER.warning("delivery: an operation ended uncertain (%s)", type(exc).__name__)
            try:
                client.cancel(operation)
            except Exception as cancel_exc:
                LOGGER.debug(
                    "delivery: cancelling an uncertain operation failed (%s)",
                    type(cancel_exc).__name__,
                )
            inbox.finish(identifier, "uncertain")
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--contact", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("approve")
    run.add_argument("receipt")
    run.add_argument("--oida", required=True)
    sub.add_parser("recover")
    sub.add_parser("list")
    reply = sub.add_parser("answer")
    reply.add_argument("receipt")
    reply.add_argument("--response-file", type=Path, required=True)
    args = parser.parse_args()
    inbox = Inbox(args.root, operator=args.operator, contact=args.contact)
    with (inbox.root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.command == "approve":
            from oida.delivery_client import DeliveryClient

            execute(inbox, args.receipt, DeliveryClient(args.oida))
        elif args.command == "recover":
            inbox.recover()
        elif args.command == "answer":
            if args.response_file.stat().st_size > 8192:
                raise ValueError("Response exceeds 8 KiB")
            inbox.answer(args.receipt, args.operator, args.response_file.read_text())
        else:
            with inbox.db() as db:
                rows = [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,kind,status,created,content_expires,text FROM receipts ORDER BY created LIMIT 1000"
                    )
                ]
            print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()

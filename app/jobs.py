"""Background jobs, run from cron or by hand:

python -m app.jobs expire-reservations
"""

import argparse
import sys

from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.services.reservations import expire_due


def _batch_size(raw: str) -> int:
    value = int(raw)
    if not 1 <= value <= 10_000:
        raise argparse.ArgumentTypeError("must be between 1 and 10000")
    return value


def expire_reservations(session: Session, batch_size: int = 1000) -> int:
    return expire_due(session, batch_size=batch_size)


def main(argv: list[str] | None = None, session: Session | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs")
    sub = parser.add_subparsers(dest="job", required=True)
    exp = sub.add_parser("expire-reservations", help="mark lapsed reservations as expired")
    exp.add_argument("--batch-size", type=_batch_size, default=1000)
    args = parser.parse_args(argv)

    def run(s: Session) -> int:
        n = expire_reservations(s, batch_size=args.batch_size)
        print(f"expired {n} reservation(s)")
        return 0

    if session is not None:
        return run(session)
    with get_sessionmaker()() as s:
        return run(s)


if __name__ == "__main__":
    sys.exit(main())

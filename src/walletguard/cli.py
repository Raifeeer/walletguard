"""walletguard audit <spans.json> | walletguard audit --sentry-org ORG | walletguard trace-to-test"""

from __future__ import annotations

import argparse
import json
import sys

from . import audit as A
from . import trace_to_test as T


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="walletguard")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="find green traces that burn money")
    a.add_argument("spans", nargs="?", help="local spans JSON or a saved Explore API page")
    a.add_argument("--sentry-org")
    a.add_argument("--sentry-project")
    a.add_argument("--period", default="24h")
    a.add_argument("--json", action="store_true")
    t = sub.add_parser("trace-to-test", help="write regression tests from flagged traces")
    t.add_argument("spans")
    t.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)

    if args.cmd == "audit":
        if args.sentry_org:
            turns = A.turns_from_sentry_rows(A.fetch_sentry_rows(
                args.sentry_org, project=args.sentry_project, stats_period=args.period))
        elif args.spans:
            turns = A.load_turns(args.spans)
        else:
            ap.error("give a spans file or --sentry-org")
        report = A.audit(turns)
        sys.stdout.write(json.dumps(report, indent=2) if args.json else A.render_markdown(report))
        return 0
    n = T.generate(args.spans, args.out)
    print(f"wrote {n} regression case(s) to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

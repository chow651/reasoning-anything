"""`ra` command line: probe / run / check / diagnose / enrich / explore / game / bayes / causal / audit / bench.

Sibling modules (explorer, game, prob, causal, benchmarks) are imported
lazily so the core commands work before those modules land.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _emit(payload: dict, as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"verdict: {payload.get('verdict', '')}")
        print(f"claim_type: {payload.get('claim_type', '')}")
        print(f"engine: {payload.get('engine', '')}  primitive: {payload.get('primitive', '')}")
        print(f"witness_check: {payload.get('witness_check', '')}")
        if payload.get("bound_or_gap") is not None:
            print(f"bound_or_gap: {payload['bound_or_gap']}")
        if payload.get("summary"):
            print(f"summary: {payload['summary']}")
        audit = payload.get("audit_checks")
        if audit:
            print(f"audit_ok: {audit[0].get('ok') if audit else ''}")
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    v = str(payload.get("verdict") or "").upper()
    if v in {"ERROR", "WITNESS_MISMATCH"}:
        return 1
    # bench payload carries failed count
    if isinstance(payload.get("failed"), int) and payload.get("failed", 0) > 0:
        return 1
    return 0


def cmd_probe(args) -> int:
    from .engines import probe_environment
    env = probe_environment()
    if args.json:
        print(json.dumps(env, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"python: {env.get('python_version')}  platform: {env.get('platform')}")
        for name, info in (env.get("engines") or {}).items():
            mark = "ok " if info.get("available") else "MISSING"
            print(f"[{mark}] {name}: version={info.get('version')} import_ms={info.get('import_ms')}"
                  + (f" error={info.get('error')}" if info.get("error") else ""))
    return 0


def cmd_run(args) -> int:
    from .runner import run_model_file
    timeout_s = float(args.timeout) if args.timeout is not None else None
    result = run_model_file(args.model, timeout_s=timeout_s, run_enrich=bool(args.enrich))
    return _emit(result, args.json)


def cmd_check(args) -> int:
    from .runner import check_model_file
    witness = json.loads(Path(args.witness).read_text(encoding="utf-8"))
    result = check_model_file(args.model, witness)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"witness_check: {result.get('witness_check')}")
        print(f"non_vacuity_ok: {(result.get('non_vacuity') or {}).get('ok')}")
        print(f"ok: {result.get('ok')}")
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 1


def cmd_diagnose(args) -> int:
    from .diagnose import diagnose_model_file
    timeout_ms = int(args.timeout * 1000) if args.timeout is not None else 15000
    result = diagnose_model_file(args.model, timeout_ms=timeout_ms)
    return _emit(result, args.json)


def cmd_enrich(args) -> int:
    from .enrich import enrich_model_file
    timeout_ms = int(args.timeout * 1000) if args.timeout is not None else 15000
    result = enrich_model_file(args.model, timeout_ms=timeout_ms)
    return _emit(result, args.json)


def cmd_explore(args) -> int:
    from ra_lib.explorer import explore_file
    md = args.max_depth if getattr(args, "max_depth", None) is not None else 50
    ms = args.max_states if getattr(args, "max_states", None) is not None else 100000
    result = explore_file(args.system, max_depth=md, max_states=ms)
    return _emit(result if isinstance(result, dict) else {"result": result}, args.json)


def cmd_game(args) -> int:
    from ra_lib.game import run_game_file
    result = run_game_file(args.spec)
    return _emit(result if isinstance(result, dict) else {"result": result}, args.json)


def cmd_bayes(args) -> int:
    from ra_lib.prob import run_prob_file
    result = run_prob_file(args.spec)
    return _emit(result if isinstance(result, dict) else {"result": result}, args.json)


def cmd_causal(args) -> int:
    from ra_lib.causal import run_causal_file
    result = run_causal_file(args.spec)
    return _emit(result if isinstance(result, dict) else {"result": result}, args.json)


def cmd_audit(args) -> int:
    from .contract import validate_certificate
    cert = json.loads(Path(args.result).read_text(encoding="utf-8"))
    verdict_obj = validate_certificate(cert)
    payload = {"ok": verdict_obj["ok"], "errors": verdict_obj["errors"],
               "warnings": verdict_obj["warnings"],
               "verdict": cert.get("verdict"), "claim_type": cert.get("claim_type")}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"ok: {verdict_obj['ok']}")
        for e in verdict_obj["errors"]:
            print(f"ERROR: {e}")
        for w in verdict_obj["warnings"]:
            print(f"WARN: {w}")
    return 0 if verdict_obj["ok"] else 1


def cmd_bench(args) -> int:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from benchmarks.suite import run_benchmarks
    except Exception as exc:  # noqa: BLE001
        payload = {"verdict": "ERROR", "claim_type": "UNKNOWN", "engine": "benchmarks",
                   "primitive": "BENCH", "witness": None, "witness_check": "FAIL",
                   "bound_or_gap": None, "summary": f"benchmarks unavailable: {type(exc).__name__}: {exc}",
                   "error": f"{type(exc).__name__}: {exc}"}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        else:
            print(f"verdict: ERROR\nsummary: {payload['summary']}")
            print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        return 1
    result = run_benchmarks()
    code = _emit(result if isinstance(result, dict) else {"result": result}, args.json)
    if isinstance(result, dict) and result.get("failed", 0) > 0:
        return 1
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ra", description="reasoning-anything core engine")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("probe", help="probe engine availability and versions")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_probe)

    sp = sub.add_parser("run", help="run a model file and audit its certificate")
    sp.add_argument("model")
    sp.add_argument("--timeout", type=float, default=None, help="seconds (default: model's META timeout_s)")
    sp.add_argument("--enrich", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("check", help="independently check a witness against a model")
    sp.add_argument("model")
    sp.add_argument("--witness", required=True, help="path to witness JSON")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("diagnose", help="MUS + MCS diagnosis for a model file")
    sp.add_argument("model")
    sp.add_argument("--timeout", type=float, default=None, help="seconds")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_diagnose)

    sp = sub.add_parser("enrich", help="uniqueness / C_imp flip matrix / sensitivity / Pareto for a model")
    sp.add_argument("model")
    sp.add_argument("--timeout", type=float, default=None, help="seconds")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_enrich)

    sp = sub.add_parser("explore", help="bounded exploration (ra_lib.explorer)")
    sp.add_argument("system")
    sp.add_argument("--max-depth", type=int, default=50)
    sp.add_argument("--max-states", type=int, default=100000)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_explore)

    for name, fn, help_text in (
        ("game", cmd_game, "game/spec analysis (ra_lib.game)"),
        ("bayes", cmd_bayes, "probabilistic spec analysis (ra_lib.prob)"),
        ("causal", cmd_causal, "causal spec analysis (ra_lib.causal)"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("spec")
        sp.add_argument("--json", action="store_true")
        sp.set_defaults(func=fn)

    sp = sub.add_parser("audit", help="validate a certificate JSON file")
    sp.add_argument("result")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_audit)

    sp = sub.add_parser("bench", help="run benchmarks.suite")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_bench)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 2
    try:
        return func(args)
    except ModuleNotFoundError as exc:
        print(f"error: module not available yet: {exc}", file=sys.stderr)
        return 3
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

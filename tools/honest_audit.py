#!/usr/bin/env python3
"""
honest_audit.py — Zero-dependency automated code auditor enforcing AGENTS.md rules.

Checks a repository for:
  - Hardcoded fake status/connection strings (AGENTS.md §2)
  - Auth tokens/secrets stored in localStorage/sessionStorage (AGENTS.md §4)
  - Hardcoded demo logins like admin/admin (AGENTS.md §4)
  - Committed API keys / private keys (AGENTS.md §4)
  - Banned overclaim phrases in code/reports (AGENTS.md §7)
  - FastAPI mutation routes lacking server-side Depends(...) auth checks (AGENTS.md §4)
"""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Iterable, List, Sequence, Set

CODE_EXTENSIONS: Set[str] = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".vue", ".svelte",
    ".go", ".rs", ".java", ".rb", ".php", ".sh", ".yaml", ".yml",
}

DEFAULT_EXCLUDED_DIRS: Set[str] = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build",
    ".pytest_cache", ".mypy_cache", ".next", "coverage",
}

DEFAULT_EXCLUDED_FILES: Set[str] = {
    "AGENTS.md", "PLAYBOOK.md", "honest-audit.md", "independent-verify.md",
    "honest_audit.py", "test_honest_audit.py",
}


@dataclass
class Finding:
    rule_id: str
    severity: str  # CRITICAL or WARNING
    section: str
    file: str
    line: int
    message: str
    snippet: str


LINE_RULES: Sequence[tuple] = (
    (
        "FAKE-STATUS-001",
        "CRITICAL",
        "AGENTS.md §2",
        re.compile(
            r"""["'](?:status|state|connection)["']\s*:\s*["'](?:OPERATIONAL|CONNECTED|PUBLISHED|100%\s*operational|ALL\s+SYSTEMS\s+OPERATIONAL)["']""",
            re.IGNORECASE,
        ),
        "Hardcoded fake status/connection string detected; status must come from a real check or API response.",
    ),
    (
        "CLIENT-AUTH-003",
        "CRITICAL",
        "AGENTS.md §4",
        re.compile(
            r"""(?:localStorage|sessionStorage)\.setItem\s*\(\s*["'][^"']*(?:token|auth|jwt|key|secret|password|session|role|admin)[^"']*["']""",
            re.IGNORECASE,
        ),
        "Auth or secret material written to browser localStorage/sessionStorage.",
    ),
    (
        "DEMO-CREDS-004",
        "CRITICAL",
        "AGENTS.md §4",
        re.compile(
            r"""(?:["']admin["']\s*[,:=]\s*["']admin["']|password\s*===?\s*["'](?:admin|123456|password123|demo)["']|one-click\s+unlock)""",
            re.IGNORECASE,
        ),
        "Hardcoded demo login credential or one-click unlock detected.",
    ),
    (
        "SECRET-LEAK-005",
        "CRITICAL",
        "AGENTS.md §4",
        re.compile(
            r"""(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY-----)"""
        ),
        "Potential hardcoded secret, API key, or private key detected in source.",
    ),
    (
        "BANNED-CLAIM-002",
        "WARNING",
        "AGENTS.md §7",
        re.compile(
            r"""\b(?:100%\s+operational|all\s+systems\s+operational|fully\s+integrated|enterprise-grade)\b""",
            re.IGNORECASE,
        ),
        "Banned overclaim phrase detected; replace with concrete verifiable evidence.",
    ),
)

FASTAPI_MUTATION_ROUTE = re.compile(r"""^\s*@(?:app|router)\.(?:post|put|patch|delete)\s*\(""")


def iter_target_files(root: Path, extra_excludes: Set[str]) -> Iterable[Path]:
    excluded_dirs = DEFAULT_EXCLUDED_DIRS | extra_excludes
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in excluded_dirs)
        for fname in sorted(filenames):
            if fname in DEFAULT_EXCLUDED_FILES or fname in extra_excludes:
                continue
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in CODE_EXTENSIONS:
                yield fpath


def _check_fastapi_mutation_auth(rel_path: str, lines: List[str]) -> List[Finding]:
    findings: List[Finding] = []
    if not rel_path.endswith(".py"):
        return findings

    for idx, line in enumerate(lines):
        if not FASTAPI_MUTATION_ROUTE.match(line):
            continue
        window = "\n".join(lines[idx : min(idx + 12, len(lines))])
        if "Depends(" not in window and "Security(" not in window:
            findings.append(
                Finding(
                    rule_id="UNPROTECTED-API-006",
                    severity="WARNING",
                    section="AGENTS.md §4",
                    file=rel_path,
                    line=idx + 1,
                    message="FastAPI mutation route has no Depends()/Security() auth dependency in decorator or signature.",
                    snippet=line.strip()[:120],
                )
            )
    return findings


def scan_repository(root: Path, extra_excludes: Set[str] | None = None) -> List[Finding]:
    excludes = extra_excludes or set()
    findings: List[Finding] = []

    for fpath in iter_target_files(root, excludes):
        rel_path = fpath.relative_to(root).as_posix()
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        lines = text.splitlines()
        for line_no, raw_line in enumerate(lines, start=1):
            if "honest-audit: ignore" in raw_line:
                continue
            for rule_id, severity, section, pattern, message in LINE_RULES:
                if pattern.search(raw_line):
                    snippet = raw_line.strip()[:120]
                    if rule_id == "SECRET-LEAK-005":
                        snippet = "[REDACTED POTENTIAL SECRET]"
                    findings.append(
                        Finding(
                            rule_id=rule_id,
                            severity=severity,
                            section=section,
                            file=rel_path,
                            line=line_no,
                            message=message,
                            snippet=snippet,
                        )
                    )

        findings.extend(_check_fastapi_mutation_auth(rel_path, lines))

    return findings


def render_markdown(root: Path, findings: List[Finding]) -> str:
    critical = sum(1 for f in findings if f.severity == "CRITICAL")
    warning = sum(1 for f in findings if f.severity == "WARNING")
    lines = [
        "# Honest Audit Report",
        "",
        f"- **Target:** `{root}`",
        f"- **Critical findings:** {critical}",
        f"- **Warning findings:** {warning}",
        "",
    ]
    if not findings:
        lines.append("PASS: 0 findings across scanned source files.")
        return "\n".join(lines) + "\n"

    lines.extend([
        "| Rule | Severity | Contract | Location | Evidence |",
        "|---|---|---|---|---|",
    ])
    for f in findings:
        safe_snip = f.snippet.replace("|", "\\|").replace("`", "'")
        lines.append(f"| `{f.rule_id}` | **{f.severity}** | {f.section} | `{f.file}:{f.line}` | `{safe_snip}` |")
    return "\n".join(lines) + "\n"


def render_text(findings: List[Finding]) -> str:
    if not findings:
        return "PASS: 0 findings.\n"
    out = []
    for f in findings:
        out.append(f"[{f.severity}] {f.rule_id} ({f.section}) {f.file}:{f.line} — {f.message}\n    {f.snippet}")
    return "\n".join(out) + "\n"


def init_contract(target_dir: Path) -> int:
    source = Path(__file__).resolve().parent.parent / "AGENTS.md"
    if not source.exists():
        print(f"ERROR: Source contract not found at {source}", file=sys.stderr)
        return 2
    dest = target_dir / "AGENTS.md"
    if dest.exists():
        print(f"SKIP: {dest} already exists.")
        return 0
    shutil.copy2(source, dest)
    print(f"CREATED: {dest}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automated AGENTS.md honest codebase auditor.")
    parser.add_argument("path", nargs="?", default=".", help="Target repository directory to scan (default: .)")
    parser.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    parser.add_argument("--fail-on", choices=("critical", "warning", "none"), default="critical")
    parser.add_argument("--exclude", action="append", default=[], help="Additional directory or filename to exclude")
    parser.add_argument("--output", help="Optional path to write the report (e.g. STATUS.md)")
    parser.add_argument("--init", action="store_true", help="Copy AGENTS.md into the target directory and exit")

    args = parser.parse_args(argv)
    target = Path(args.path).resolve()

    if not target.is_dir():
        print(f"ERROR: Target directory does not exist: {target}", file=sys.stderr)
        return 2

    if args.init:
        return init_contract(target)

    findings = scan_repository(target, extra_excludes=set(args.exclude))

    if args.format == "json":
        rendered = json.dumps(
            {
                "target": str(target),
                "total": len(findings),
                "critical": sum(1 for f in findings if f.severity == "CRITICAL"),
                "warning": sum(1 for f in findings if f.severity == "WARNING"),
                "findings": [asdict(f) for f in findings],
            },
            indent=2,
        ) + "\n"
    elif args.format == "markdown":
        rendered = render_markdown(target, findings)
    else:
        rendered = render_text(findings)

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    has_critical = any(f.severity == "CRITICAL" for f in findings)
    has_warning = any(f.severity == "WARNING" for f in findings)

    if args.fail_on == "critical" and has_critical:
        return 1
    if args.fail_on == "warning" and (has_critical or has_warning):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

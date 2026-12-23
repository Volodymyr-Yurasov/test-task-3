"""Trigger eval: does each DeskAPI skill fire on the prompts it should, and only on those?

For one iteration (a set of skill descriptions in iterations/<name>.json), builds a throwaway
copy of the repo at a git ref, replaces every DeskAPI skill's body with a one-line stub (the
model sees only name + description until it calls the skill, so the body cannot change the
decision), and runs `claude -p` on every prompt in prompts.json, N times.

The session gets read-only tools (Read, Grep, Glob) and Skill, so the agent can look around
first as it would in real work, but can't change anything. Signal: the Skill tool calls in
the stream-json output.

Raw output: results/raw/<iteration>/<model>/<prompt id>__<n>.jsonl, sanitized. Finished runs
are skipped, so an interrupted batch continues where it stopped.

Needs `claude` on PATH and logged in, git, Python 3.10+. Uses real usage (subscription limits
or API credit): about $0.03-0.06 per run at API prices with Sonnet.

Usage:
    python3 run.py --iteration it1 --model sonnet --runs 3 [--jobs 4] [--prompts id1,id2]
    python3 run.py --iteration it1 --init-from HEAD    # write iterations/it1.json from a ref
    python3 summarize.py
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from sanitize import TEMP_PREFIX, redact_base, sanitize_stream  # noqa: E402

REPO = HERE.parents[2]
RAW = HERE / "results" / "raw"
ITERATIONS = HERE / "iterations"
PROMPTS = HERE / "prompts.json"
SKILLS_DIR = ".claude/skills"

STUB = (
    "This skill is a stub used by a trigger test. Reply with exactly this one line and "
    "nothing else, and do not call any other tool:\n\nSKILL-CALLED {name}\n"
)


def load_prompts(path: Path = PROMPTS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}
    out = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            out[key.strip()] = value.strip()
    return out


def descriptions_at(ref: str) -> dict[str, str]:
    """{skill name: description} of the DeskAPI skills at a git ref of the repo."""
    names = subprocess.run(
        ["git", "ls-tree", "--name-only", f"{ref}:{SKILLS_DIR}"],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    out = {}
    for name in names:
        text = subprocess.run(
            ["git", "show", f"{ref}:{SKILLS_DIR}/{name}/SKILL.md"],
            cwd=REPO, check=True, capture_output=True, text=True,
        ).stdout  # fmt: skip
        meta = frontmatter(text)
        out[meta.get("name", name)] = meta["description"]
    return out


def skill_file(name: str, description: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{STUB.format(name=name)}"


def build_project(dest: Path, ref: str, descriptions: dict[str, str]) -> None:
    """The repo at `ref` (tracked files only), its skills replaced by stubs, as a git repo."""
    dest.mkdir(parents=True)
    archive = subprocess.run(
        # Not the evals (labels, graders) nor research notes about the skills.
        ["git", "archive", "--format=tar", ref, "--", ".", ":!evals", ":!research"],
        cwd=REPO,
        check=True,
        capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive, check=True)
    skills = dest / SKILLS_DIR
    if skills.exists():
        shutil.rmtree(skills)
    for name, description in descriptions.items():
        (skills / name).mkdir(parents=True)
        (skills / name / "SKILL.md").write_text(skill_file(name, description), encoding="utf-8")
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=dest, check=True)
    subprocess.run([*git, "add", "-A"], cwd=dest, check=True)
    subprocess.run([*git, "commit", "-qm", "eval snapshot"], cwd=dest, check=True)


def finished_ok(out: Path) -> bool:
    if not out.exists():
        return False
    lines = [line for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    try:
        last = json.loads(lines[-1]) if lines else {}
    except json.JSONDecodeError:
        return False
    # A run that hit --max-turns or the budget also ends with a result event (is_error true);
    # it still shows which skills were called, so it counts as done. An API error (usage
    # limit, overload) does not: the model never answered, so the run is retried.
    return last.get("type") == "result" and not last.get("api_error_status")


def command(prompt: str, model: str) -> list[str]:
    tools = "Read,Grep,Glob,Skill"
    return [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",  # the user's own settings files are not read
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',  # no MCP servers
        "--tools", tools, "--allowedTools", tools,  # read-only, no permission prompts
        "--max-turns", "8",
        "--no-session-persistence",
        "--max-budget-usd", "0.40",
    ]  # fmt: skip


def run_one(base: Path, project: Path, out: Path, prompt: str, model: str) -> str:
    if finished_ok(out):
        return "skip"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            command(prompt, model),
            cwd=project,
            capture_output=True,
            text=True,
            timeout=420,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(sanitize_stream(redact_base(result.stdout, base)), encoding="utf-8")
    tmp.replace(out)
    return "ok" if finished_ok(out) else f"exit {result.returncode}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--iteration", required=True, help="name of iterations/<name>.json")
    p.add_argument("--init-from", metavar="REF", help="write the iteration file from a git ref")
    p.add_argument("--ref", default="HEAD", help="repo files to copy into the project")
    p.add_argument("--model", default="sonnet")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--prompts", help="comma-separated prompt ids (default: all)")
    p.add_argument(
        "--prompt-file",
        default=str(PROMPTS),
        help="prompt set (default prompts.json; heldout.json is the held-out check of it2)",
    )
    p.add_argument("--out", help="raw folder name (default: the iteration name)")
    args = p.parse_args()

    it_file = ITERATIONS / f"{args.iteration}.json"
    if args.init_from:
        ITERATIONS.mkdir(exist_ok=True)
        sha = subprocess.run(
            ["git", "rev-parse", "--short", args.init_from],
            cwd=REPO, check=True, capture_output=True, text=True,
        ).stdout.strip()  # fmt: skip
        data = {"ref": sha, "descriptions": descriptions_at(sha)}
        it_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        print(f"wrote {it_file.relative_to(HERE)}")
        return 0
    if not it_file.exists():
        p.error(f"{it_file} not found (create it with --init-from REF)")
    descriptions = json.loads(it_file.read_text(encoding="utf-8"))["descriptions"]

    prompts = load_prompts(Path(args.prompt_file))
    if args.prompts:
        wanted = set(args.prompts.split(","))
        unknown = wanted - {q["id"] for q in prompts}
        if unknown:
            p.error(f"unknown prompt ids: {sorted(unknown)}")
        prompts = [q for q in prompts if q["id"] in wanted]

    base = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        project = base / "deskapi"
        build_project(project, args.ref, descriptions)
        jobs = []
        for n in range(1, args.runs + 1):
            for q in prompts:
                out = RAW / (args.out or args.iteration) / args.model / f"{q['id']}__{n}.jsonl"
                jobs.append((out, q["prompt"]))
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = [
                (out, pool.submit(run_one, base, project, out, prompt, args.model))
                for out, prompt in jobs
            ]
            for out, fut in futures:
                status = fut.result()
                if status != "skip":
                    print(f"{status:<8} {out.relative_to(RAW)}", flush=True)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

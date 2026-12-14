#!/usr/bin/env python3
"""Deterministic state/plan helper for the JeensLab PR-review cron job.

Commands:
  plan   Print JSON: open PRs where de-flandres is requested, with the action
         the cron agent should take. Code identity is the head commit's Git tree
         SHA, so a force-push that keeps the same code is recognised as unchanged.
  record Update the state file after a review or a CI-red comment.
  show   Print the state file.

The script never reviews code itself; it only removes duplicate work and makes
the skip/force-push rules deterministic. It uses only stdlib and the gh CLI.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
import tempfile

REPO = "JeensLab/AI-Companion"
LOGIN = "de-flandres"
OWNER = "JeensLab"
STATE = os.environ.get(
    "JEENSLAB_PR_REVIEW_STATE",
    "/home/ast/.hermes/profiles/jeenslab/cron/state/jeenslab-pr-review.json",
)

PROTECTED = (
    ".github/",
    "AGENTS.md",
    "CLAUDE.md",
    "gradle.properties",
    "build.gradle",
    "settings.gradle",
    "gradlew",
    "gradlew.bat",
    "gradle/",
    "TEMPLATE_LICENSE.txt",
)


def run(args: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(args)}"
    except FileNotFoundError:
        return 127, "", f"not found: {args[0]}"


def gh_json(args: list[str], default=None):
    rc, out, err = run(["gh", *args])
    # gh prints the JSON payload even when the exit code is non-zero (for
    # example `gh pr checks` on a red PR), so parse stdout regardless of rc.
    if out.strip():
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            pass
    return default


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_state() -> dict:
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("state is not an object")
        data.setdefault("version", 1)
        data.setdefault("prs", {})
        return data
    except FileNotFoundError:
        return {"version": 1, "prs": {}}
    except (json.JSONDecodeError, ValueError):
        return {"version": 1, "prs": {}}


def save_state(data: dict) -> None:
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".jeenslab-pr-review-", dir=os.path.dirname(STATE))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, STATE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def locked_state():
    """Context manager: lock the state file for a read-modify-write cycle."""
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    lock_path = STATE + ".lock"
    lock = open(lock_path, "a+", encoding="utf-8")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    return lock


def pr_list() -> list[dict]:
    data = gh_json([
        "pr", "list", "--repo", REPO, "--state", "open", "--limit", "100",
        "--json", "number,title,author,reviewRequests,headRefOid,isDraft,mergeable,mergeStateStatus,baseRefName",
    ], default=[])
    return data if isinstance(data, list) else []


def head_tree(head: str) -> str | None:
    data = gh_json(["api", f"repos/{REPO}/git/commits/{head}"], default={})
    if isinstance(data, dict):
        tree = data.get("tree") or {}
        sha = tree.get("sha")
        return sha if isinstance(sha, str) else None
    return None


def checks(number: int) -> dict:
    data = gh_json([
        "pr", "checks", str(number), "--repo", REPO, "--json", "name,state,bucket",
    ], default=[])
    if not isinstance(data, list):
        data = []
    failed = [c for c in data if str(c.get("bucket", "")).lower() in ("fail", "failure")]
    pending = [c for c in data if str(c.get("bucket", "")).lower() in ("pending", "cancel", "cancelled", "timed_out")]
    passed = [c for c in data if str(c.get("bucket", "")).lower() == "pass"]
    build_ok = any(str(c.get("name", "")) == "build" and str(c.get("bucket", "")).lower() == "pass" for c in data)
    shards = [c for c in data if str(c.get("name", "")).startswith("gametest (")]
    shards_ok = bool(shards) and all(str(c.get("bucket", "")).lower() == "pass" for c in shards)
    sum_ok = any(str(c.get("name", "")) == "gametest-sum" and str(c.get("bucket", "")).lower() == "pass" for c in data)
    if failed:
        status = "red"
    elif pending:
        status = "pending"
    elif not data:
        status = "none"
    elif not (build_ok and shards_ok and sum_ok):
        status = "incomplete"
    elif passed:
        status = "green"
    else:
        status = "pending"
    return {"status": status, "checks": data, "failed": failed, "pending": pending,
            "build_ok": build_ok, "shards_ok": shards_ok, "sum_ok": sum_ok}


def reviews(number: int) -> list[dict]:
    data = gh_json(["api", f"repos/{REPO}/pulls/{number}/reviews"], default=[])
    return data if isinstance(data, list) else []


def comments(number: int) -> list[dict]:
    data = gh_json(["pr", "view", str(number), "--repo", REPO, "--json", "comments"], default={})
    if isinstance(data, dict):
        return data.get("comments") or []
    return []


def review_comments(number: int) -> list[dict]:
    """Inline review comments (the ones under Files changed)."""
    rc, out, _ = run([
        "gh", "api", f"repos/{REPO}/pulls/{number}/comments",
        "--paginate", "--jq", ".[]",
    ])
    if rc != 0:
        return []
    items = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def unresolved_threads(number: int) -> int:
    query = (
        "query($owner:String!,$repo:String!,$pr:Int!){"
        "repository(owner:$owner,name:$repo){pullRequest(number:$pr){"
        "reviewThreads(first:100){nodes{isResolved}}}}}"
    )
    data = gh_json([
        "api", "graphql", "-f", f"query={query}",
        "-F", f"owner={OWNER}", "-F", f"repo={REPO.split('/')[1]}", "-F", f"pr={number}",
    ], default={})
    try:
        nodes = data["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        return sum(1 for n in nodes if not n.get("isResolved"))
    except (KeyError, TypeError):
        return 0


def changed_files(number: int) -> list[str]:
    rc, out, _ = run(["gh", "pr", "diff", str(number), "--repo", REPO, "--name-only"])
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def marker(body: str, kind: str, tree: str) -> str:
    return f"<!-- jeenslab-review:{kind}:{tree} -->"


def has_marker(items: list[dict], kind: str, tree: str) -> bool:
    needle = f"jeenslab-review:{kind}:{tree}"
    for c in items:
        if (c.get("author") or {}).get("login") == LOGIN and needle in (c.get("body") or ""):
            return True
    return False


def our_reviews_at(reviews_list: list[dict], head: str) -> list[dict]:
    return [r for r in reviews_list
            if (r.get("user") or {}).get("login") == LOGIN and r.get("commit_id") == head]


def owner_approved_at(reviews_list: list[dict], head: str) -> bool:
    owner_revs = [r for r in reviews_list
                  if (r.get("user") or {}).get("login") == OWNER and r.get("commit_id") == head]
    # A later COMMENTED review does not withdraw an approval; only a later
    # decisive review (APPROVED / CHANGES_REQUESTED / DISMISSED) does.
    decisive = [r for r in owner_revs
                if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")]
    if not decisive:
        return False
    decisive.sort(key=lambda r: r.get("submitted_at") or "")
    return decisive[-1].get("state") == "APPROVED"


def comments_since(items: list[dict], since: str | None) -> list[dict]:
    if not since:
        return items
    return [c for c in items if (c.get("createdAt") or "") > since]


def latest_manual_override(cmts: list[dict], revs: list[dict], rcomments: list[dict]) -> dict | None:
    """The latest de-flandres comment/review/inline comment not written by cron.

    Cron artifacts carry a `jeenslab-review:` marker. Anything unmarked by our
    account is a human override and outranks the stored automated verdict.
    """
    items = []
    for c in cmts:
        if (c.get("author") or {}).get("login") != LOGIN:
            continue
        body = c.get("body") or ""
        if "jeenslab-review:" in body:
            continue
        at = c.get("updatedAt") or c.get("createdAt") or ""
        if at:
            items.append({"kind": "comment", "at": at, "body": body, "state": None,
                          "id": c.get("id"), "commit_id": None, "path": None, "line": None})
    for r in revs:
        if (r.get("user") or {}).get("login") != LOGIN:
            continue
        body = r.get("body") or ""
        if "jeenslab-review:" in body:
            continue
        at = r.get("submitted_at") or ""
        if at:
            items.append({"kind": "review", "at": at, "body": body,
                          "state": r.get("state"), "id": r.get("id"),
                          "commit_id": r.get("commit_id"), "path": None, "line": None})
    for c in rcomments:
        if (c.get("user") or {}).get("login") != LOGIN:
            continue
        body = c.get("body") or ""
        if "jeenslab-review:" in body:
            continue
        at = c.get("updated_at") or c.get("created_at") or ""
        if at:
            items.append({"kind": "inline", "at": at, "body": body, "state": None,
                          "id": c.get("id"), "commit_id": c.get("commit_id"),
                          "path": c.get("path"), "line": c.get("line") or c.get("original_line")})
    if not items:
        return None
    return max(items, key=lambda x: x["at"])


def plan() -> dict:
    state = load_state()
    state_prs = state.get("prs") or {}
    prs = []
    for p in pr_list():
        author = (p.get("author") or {}).get("login")
        if author == LOGIN or p.get("isDraft") or p.get("baseRefName") != "main":
            continue
        number = int(p["number"])
        requested = [r.get("login") for r in (p.get("reviewRequests") or []) if isinstance(r, dict)]
        revs = reviews(number)
        reviewed_by_us = any((r.get("user") or {}).get("login") == LOGIN for r in revs)
        # A submitted review consumes the review request. Keep following a PR
        # we already reviewed (or commented on) so a later commit/force-push is
        # not missed just because GitHub no longer lists us as requested.
        if LOGIN not in requested and not reviewed_by_us and str(number) not in state_prs:
            continue
        head = p["headRefOid"]
        tree = head_tree(head)
        if not tree:
            prs.append({"number": number, "title": p.get("title"), "head": head,
                        "requested": LOGIN in requested,
                        "action": "error", "reason": "no head tree", "error": "head tree unavailable"})
            continue
        st = state_prs.get(str(number)) or {}
        ci = checks(number)
        cmts = comments(number)
        rcmts = review_comments(number)
        ours = our_reviews_at(revs, head)
        our_state = ours[-1].get("state") if ours else None
        files = changed_files(number)
        protected = [f for f in files if any(f == x or f.startswith(x) for x in PROTECTED)]
        unresolved = unresolved_threads(number)
        since = st.get("reviewed_at")
        new_comments = comments_since(cmts, since)
        manual = latest_manual_override(cmts, revs, rcmts)
        manual_at = manual["at"] if manual else ""
        state_at = max(st.get("reviewed_at") or "", st.get("last_ci_red_at") or "")
        manual_newer = bool(manual and (not state_at or manual_at > state_at))
        owner_approval_required = bool(protected and not owner_approved_at(revs, head))

        action, reason = "review", ""
        previous_decision = st.get("decision")
        previous_body = st.get("review_body") or ""

        if st.get("last_reviewed_tree") == tree and manual_newer:
            action, reason = "skip", "manual_override_no_code_change"
        elif our_state in ("APPROVED", "CHANGES_REQUESTED"):
            action, reason = "skip", "already_reviewed_at_head"
        elif st.get("last_reviewed_tree") == tree:
            if previous_decision in ("APPROVED", "CHANGES_REQUESTED"):
                if ci["status"] == "green":
                    action, reason = "reaffirm", "force_push_same_code_review_stale"
                else:
                    action, reason = "skip", "stale_review_waiting_green_ci"
            elif ci["status"] == "red":
                if has_marker(cmts, "ci-red", head) or st.get("last_ci_red_tree") == tree:
                    action, reason = "skip", "ci_red_already_commented"
                else:
                    action, reason = "comment_ci_red", "ci_red"
            elif ci["status"] == "incomplete":
                if has_marker(cmts, "ci-not-green", head):
                    action, reason = "skip", "ci_not_green_already_commented"
                else:
                    action, reason = "comment_ci_not_green", "ci_incomplete"
            elif ci["status"] == "none":
                action, reason = "comment_ci_not_started", "ci_not_started"
            elif ci["status"] == "pending":
                action, reason = "skip", "ci_pending"
            # else green: review
        else:
            if ci["status"] == "red":
                if has_marker(cmts, "ci-red", head) or st.get("last_ci_red_tree") == tree:
                    action, reason = "skip", "ci_red_already_commented"
                else:
                    action, reason = "comment_ci_red", "ci_red"
            elif ci["status"] == "incomplete":
                if has_marker(cmts, "ci-not-green", head):
                    action, reason = "skip", "ci_not_green_already_commented"
                else:
                    action, reason = "comment_ci_not_green", "ci_incomplete"
            elif ci["status"] == "none":
                if has_marker(cmts, "ci-not-started", head):
                    action, reason = "skip", "ci_not_started_already_commented"
                else:
                    action, reason = "comment_ci_not_started", "ci_not_started"
            elif ci["status"] == "pending":
                action, reason = "skip", "ci_pending"
            # green: review; owner approval and unresolved threads are merge gates,
            # not review blockers. The review body must name them.

        if action == "review" and manual_newer:
            reason = "manual_override_new_code"

        prs.append({
            "number": number,
            "title": p.get("title"),
            "author": author,
            "requested": LOGIN in requested,
            "head": head,
            "tree": tree,
            "ci": ci["status"],
            "checks": ci["checks"],
            "files": files,
            "protected": protected,
            "owner_approved_at_head": owner_approved_at(revs, head),
            "owner_approval_required": owner_approval_required,
            "unresolved_threads": unresolved,
            "our_review_at_head": our_state,
            "previous_decision": previous_decision,
            "previous_body": previous_body,
            "comments_since_review": len(new_comments),
            "manual_override": manual,
            "manual_override_at": manual_at,
            "manual_override_newer": manual_newer,
            "action": action,
            "reason": reason,
        })
    return {"generated_at": now_iso(), "prs": prs}


def record(args: argparse.Namespace) -> dict:
    with locked_state() as lock:
        data = load_state()
        entry = (data.setdefault("prs", {}).setdefault(str(args.number), {}))
        if args.ci_red:
            entry["last_ci_red_tree"] = args.tree
            entry["last_ci_red_head"] = args.head
            entry["last_ci_red_at"] = now_iso()
        else:
            entry["last_reviewed_tree"] = args.tree
            entry["last_reviewed_head"] = args.head
            entry["decision"] = args.decision
            entry["review_body"] = args.body or ""
            entry["reviewed_at"] = now_iso()
        save_state(data)
    return {"recorded": str(args.number), "decision": args.decision, "ci_red": bool(args.ci_red)}


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    sub.add_parser("show")
    rec = sub.add_parser("record")
    rec.add_argument("--number", type=int, required=True)
    rec.add_argument("--tree", required=True)
    rec.add_argument("--head", required=True)
    rec.add_argument("--decision", choices=["APPROVED", "CHANGES_REQUESTED"])
    rec.add_argument("--body", default="")
    rec.add_argument("--body-file", default="")
    rec.add_argument("--ci-red", action="store_true")
    args = parser.parse_args()
    if args.cmd == "plan":
        print(json.dumps(plan(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "show":
        print(json.dumps(load_state(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "record":
        if args.body_file:
            with open(args.body_file, encoding="utf-8") as f:
                args.body = f.read()
        if not args.ci_red and not args.decision:
            parser.error("record needs --decision or --ci-red")
        print(json.dumps(record(args), ensure_ascii=False))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())

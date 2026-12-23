"""Inspect Git's index before a commit and in CI. No network or optional packages."""

import re
import subprocess
import sys
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args])


TOP = {
    "README.md",
    "LICENSE",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    "CODE_OF_CONDUCT.md",
    ".gitattributes",
    ".gitignore",
    "pyproject.toml",
    "requirements.txt",
    "CITATION.cff",
    "src/indiaopts/design.json",
    "src/indiaopts/study.json",
    ".github/pull_request_template.md",
    ".github/workflows/ci.yml",
    ".github/ISSUE_TEMPLATE/bug.yml",
    ".github/ISSUE_TEMPLATE/research.yml",
}
CODE = re.compile(
    r"(?:src/indiaopts/(?:models/|operations/|strategies/)?|tests/|examples/|scripts/)[a-z_][a-z_0-9]*\.py"
)
GUIDE = re.compile(r"docs/[a-z0-9_-]+\.md")
RULES = {
    "personal home path": r"(?:/(?:Users|home)/[^ /\n]+|[A-Za-z]:\\Users\\[^\\\n]+)",
    "local file URL": r"file:" + r"//",
    "credential": r"\b(?:gh[pousr]_[a-zA-Z0-9]{20,}|github_pat_[a-zA-Z0-9_]{22,}|AKIA[A-Z0-9]{16}|sk-[a-zA-Z0-9_-]{24,})\b",
    "private key": r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----",
    "email": r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b",
    "credential in URL": r"https?://[^/ \n]*:[^/ \n]+@",
    "large encoded block": r"[a-zA-Z0-9+/]{180,}={0,2}",
    "possible security identifier": r"\bIN[A-Z][A-Z0-9]{9}\b",
    "possible pasted data": r"(?m)^\d{4}-\d{2}-\d{2},(?:[^,\n]*,){5,}",
}


def inspect(path, mode, data):
    if mode != b"100644" or len(data) > 120_000 or b"\x00" in data:
        yield "unexpected mode, size or binary content"
        return
    if path not in TOP and not (CODE.fullmatch(path) or GUIDE.fullmatch(path)):
        yield "unexpected file path"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        yield "unexpected encoding"
        return
    for name, expr in RULES.items():
        if re.search(expr, text):
            yield name
    if path.endswith(".md"):
        for link in re.findall(r"\[[^]\n]*\]\(([^) \n]+)\)", text):
            if link.startswith(("https://", "#")):
                continue
            target = PurePosixPath(path).parent / link.split("#")[0]
            if str(target).startswith("/") or str(target) not in INDEX:
                from posixpath import normpath

                if normpath(target) not in INDEX:
                    yield "unresolved relative link"


def main():
    global INDEX
    INDEX = {}
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        head, name = entry.split(b"\t", 1)
        mode, oid, stage = head.split()
        if stage != b"0":
            sys.exit("Resolve conflicts before checking the index.")
        INDEX[name.decode()] = mode, oid
    if not {"README.md", "LICENSE", "src/indiaopts/__init__.py"}.issubset(INDEX):
        sys.exit("Run from the root of a complete checkout with the intended changes staged.")
    errors = []
    for path, (mode, oid) in INDEX.items():
        data = git("cat-file", "blob", oid.decode())
        errors.extend(f"{path} — {reason}" for reason in inspect(path, mode, data))
    if errors:
        sys.exit("\n".join(errors))
    print(
        f"Reviewed {len(INDEX)} indexed paths for unexpected files, links and sensitive patterns."
    )


if __name__ == "__main__":
    main()

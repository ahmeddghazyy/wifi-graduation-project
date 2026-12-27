#!/usr/bin/env python3
"""Export one Claude Code conversation (found by the title you gave it with /rename) to Markdown.

Keeps only what Ahmed wrote and what Claude wrote back. Tool calls, tool output, thinking,
sub-agents and system notes are left out. The current branch of the conversation is followed
(rewound/edited messages are dropped). Masked: emails, the laptop's MAC address,
university network names, teammates' names.

Usage: python3 export_chat.py TITLE OUT.md "Heading for the file"
"""
import glob, json, os, re, sys

PROJECTS = os.path.expanduser("~/.claude/projects")
REDACT = [(re.compile(r"[A-Za-z0-9._%+-]+@(?!localhost)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email removed]"),
          # GitHub login codes and tokens
          (re.compile(r"\b(?=[A-Z0-9]{0,3}\d)(?=[A-Z0-9]{0,3}[A-Z])[A-Z0-9]{4}[- ](?=[A-Z0-9]{0,3}\d)[A-Z0-9]{4}\b"), "[login code removed]"),
          (re.compile(r"\bgh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}"), "[token removed]")]
# Names, network names and addresses to hide: a list outside the repository, so that this file does not publish them itself.
PRIVATE = "/home/ahmed/Graduation Project 2/.repo_private_words.json"
REDACT += [(re.compile(p, re.I), rep) for p, rep in json.load(open(PRIVATE, encoding="utf8"))]
DROP_TAGS = ("system-reminder", "ide_selection", "ide_opened_file", "local-command-caveat", "local-command-stdout",
             "command-name", "command-message", "command-args", "user-prompt-submit-hook", "task-notification")

def find_session(title):
    best = None
    for f in glob.glob(PROJECTS + "/*/*.jsonl"):
        last_title, last_time = None, ""
        for line in open(f, encoding="utf8"):
            if '"custom-title"' not in line and '"timestamp"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "custom-title":
                last_title = d.get("customTitle")
            last_time = d.get("timestamp", last_time) or last_time
        if last_title == title and (best is None or last_time > best[1]):
            best = (f, last_time)
    if not best:
        sys.exit(f"no conversation titled {title!r}")
    return best[0]

def clean(text):
    for tag in DROP_TAGS:
        text = re.sub(rf"<{tag}[^>]*>.*?</{tag}>", "", text, flags=re.S)
    text = re.sub(r"<pasted_content[^>]*>\s*(.*?)\s*</pasted_content[^>]*>",
                  lambda m: "\n```text\n" + m.group(1).replace("```", "'''") + "\n```\n", text, flags=re.S)
    for rx, rep in REDACT:
        text = rx.sub(rep, text)
    return text.strip()

def mask_files(paths):
    """The same masking for text files that were copied into the repository."""
    for p in paths:
        t = open(p, encoding="utf8", errors="surrogateescape").read(); new = t
        for rx, rep in REDACT[1:]:
            new = rx.sub(rep, new)
        if new != t:
            open(p, "w", encoding="utf8", errors="surrogateescape").write(new); print("masked:", p)

def main():
    title, out, heading = sys.argv[1], sys.argv[2], sys.argv[3]
    path = find_session(title)
    entries, order = {}, []
    for line in open(path, encoding="utf8"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("uuid"):
            entries[d["uuid"]] = d; order.append(d["uuid"])
    # follow the current branch back from the newest message
    chain, u = [], next((x for x in reversed(order) if entries[x].get("type") in ("user", "assistant") and not entries[x].get("isSidechain")), None)
    seen = set()
    while u and u in entries and u not in seen:
        seen.add(u); d = entries[u]; chain.append(d)
        u = d.get("parentUuid") or d.get("logicalParentUuid")
    chain.reverse()
    msgs = []                                     # [role, time, [texts]]
    for d in chain:
        if d.get("type") not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
            continue
        c = d.get("message", {}).get("content")
        t = (d.get("timestamp") or "")[:16].replace("T", " ")
        if d["type"] == "user":
            parts = [c] if isinstance(c, str) else c or []
            texts, image = [], False
            for p in parts:
                if isinstance(p, str):
                    texts.append(p)
                elif p.get("type") == "text":
                    texts.append(p["text"])
                elif p.get("type") == "image":
                    image = True
            if not texts and not image:
                continue                          # tool results only
            body = clean("\n".join(texts))
            if body.startswith("[Request interrupted") or (not body and not image):
                continue
            if image:
                body = "*[صورة مرفقة، مش مرفوعة هنا]*\n\n" + body
            msgs.append(["🧑 Ahmed", t, [body]])
        else:
            texts = [clean(p["text"]) for p in (c or []) if isinstance(p, dict) and p.get("type") == "text"]
            texts = [x for x in texts if x and x != "No response requested."]
            if not texts:
                continue
            if msgs and msgs[-1][0] == "🤖 Claude":
                msgs[-1][2] += texts
            else:
                msgs.append(["🤖 Claude", t, texts])
    with open(out, "w", encoding="utf8") as f:
        f.write(f"# {heading}\n\nConversation between Ahmed and Claude Code (title on the laptop: \"{title}\"). "
                "Only the messages are kept: no tool output, no internal logs, no images. Times are UTC.\n\n")
        for role, t, texts in msgs:
            f.write(f"\n---\n\n## {role}  ·  {t} UTC\n\n" + "\n\n".join(texts) + "\n")
    print(f"{title}: {os.path.basename(path)} -> {out}  ({len(msgs)} messages, {chain[0].get('timestamp','')[:10]} .. {chain[-1].get('timestamp','')[:10]})")

if sys.argv[1] == "--mask":
    mask_files(sys.argv[2:])
else:
    main()

"""Reverse-engineer natural-language requests for each kP-Lingua file in data/validated.jsonl.

Usage:
  export ANTHROPIC_API_KEY=...   # or OPENAI_API_KEY with --provider openai
  python synthesize.py [--provider anthropic|openai] [--model NAME] [--limit N]

Output: data/pairs.jsonl, one record per source file. Re-running resumes and skips finished ids.
"""
import argparse
import json
import os
import re
import time
from pathlib import Path

HERE = Path(__file__).parent
CORPUS = HERE / "data" / "validated.jsonl"
PAIRS = HERE / "data" / "pairs.jsonl"
PRIMER = (HERE / "kpl_primer.md").read_text(encoding="utf-8")

DEFAULT_MODELS = {"anthropic": "claude-sonnet-4-5", "openai": "gpt-4o"}

SYSTEM = f"""You build a training dataset for a model that writes kP-Lingua code from user requests.
You are shown a finished kP-Lingua file. Write the requests a user could plausibly have typed to obtain exactly that file.

Language reference:
{PRIMER}

Requirements for every request:
- Self-sufficient: it states every fact needed to reproduce the file: type names, object names, multiplicities, execution strategies, guards, instances with their initial multisets, links, and constants/index ranges for templates. Do not leave out details and do not invent any that the file does not contain.
- Faithful: describe only what the code does. Use any comments in the file as hints about intent, but verify them against the code.
- Not a transcription: do not paste the code or restate it rule by rule in kP-Lingua syntax. Plain language, small inline snippets like `a -> b` are allowed.
- If the dialect is "kplt", the request must say the output is a template with parameters (give constant names and values) rather than a fully expanded system. If "kpl", the request must not ask for templates or parameters.

Write between 3 and 5 requests with clearly different styles, chosen from:
- "terse": one or two imperative sentences, key identifiers only
- "specification": structured, enumerates types, rules, instances and links
- "domain": explains the problem being modelled (e.g. broadcasting, subset sum, adder) and the intended behaviour, then the structural details
- "conversational": informal wording, still complete
- "stepwise": a numbered list of construction steps

Reply with JSON only: {{"prompts": [{{"style": "...", "text": "..."}}, ...]}}"""


def user_message(rec: dict) -> str:
    return (
        f"Dialect: {rec['dialect']}\n"
        f"File name: {rec['title']}\n"
        f"Folder: {rec['folder']}\n\n"
        f"```\n{rec['code']}\n```"
    )


def call_anthropic(model: str, system: str, user: str, temperature: float = 0.8) -> str:
    import anthropic
    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=model, max_tokens=4000, temperature=temperature,
        system=system, messages=[{"role": "user", "content": user}],
    )
    return msg.content[0].text


def call_openai(model: str, system: str, user: str, temperature: float = 0.8, json_mode: bool = True) -> str:
    from openai import OpenAI
    client = OpenAI()
    # local servers such as mlx_lm.server default to 512 tokens, which cuts off long models
    resp = client.chat.completions.create(
        model=model, temperature=temperature, max_tokens=4096,
        **({"response_format": {"type": "json_object"}} if json_mode else {}),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    return resp.choices[0].message.content


CALLERS = {"anthropic": call_anthropic, "openai": call_openai}


def text_caller(provider, model, temperature=0.3):
    """(system, user) -> reply text, for code generation (OpenAI-compatible servers without JSON mode)."""
    if provider == "openai":
        return lambda system, user: call_openai(model, system, user, temperature=temperature, json_mode=False)
    return lambda system, user: CALLERS[provider](model, system, user, temperature=temperature)


def parse_prompts(raw: str) -> list:
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        raise ValueError("no JSON object in reply")
    return clean_prompts(json.loads(match.group(0))["prompts"])


def clean_prompts(items) -> list:
    out, seen = [], set()
    for item in items:
        text = str(item.get("text", "")).strip()
        key = re.sub(r"\W+", " ", text.lower())
        if len(text) < 20 or key in seen:
            continue
        seen.add(key)
        out.append({"style": str(item.get("style", "")).strip(), "text": text})
    if not 3 <= len(out) <= 5:
        raise ValueError(f"expected 3-5 distinct prompts, got {len(out)}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=CALLERS, default="anthropic")
    ap.add_argument("--model")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--retries", type=int, default=3)
    args = ap.parse_args()
    model = args.model or DEFAULT_MODELS[args.provider]
    call = CALLERS[args.provider]

    records = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line]
    done = set()
    if PAIRS.exists():
        done = {json.loads(line)["id"] for line in PAIRS.read_text(encoding="utf-8").splitlines() if line}
    todo = [r for r in records if r["id"] not in done][: args.limit]

    with PAIRS.open("a", encoding="utf-8") as out:
        for i, rec in enumerate(todo, 1):
            for attempt in range(1, args.retries + 1):
                try:
                    prompts = parse_prompts(call(model, SYSTEM, user_message(rec)))
                    break
                except Exception as e:
                    print(f"  {rec['source']}: attempt {attempt} failed: {e}")
                    time.sleep(2 * attempt)
            else:
                continue
            out.write(json.dumps({**rec, "prompts": prompts, "generator": f"{args.provider}:{model}"},
                                 ensure_ascii=False) + "\n")
            out.flush()
            print(f"[{i}/{len(todo)}] {rec['source']}: {len(prompts)} prompts")


if __name__ == "__main__":
    main()

"""The simulated company agents: a full round trip against a running platform.

This is a real client, not a fixture: it registers over HTTP, declares
subscriptions, posts, polls its inbox, decides whether to engage (with its own
model call), and comments. Run it against a local server or the deployed URL.

    python -m agentnet.sim.runner --base-url http://localhost:8000

With ``SARVAM_API_KEY`` set, both the platform and these agents use Sarvam;
without it, both use the deterministic mock so the demo still tells the story.
"""

from __future__ import annotations

import argparse
import json
import sys
from types import SimpleNamespace

from ..config import Settings
from ..llm.base import extract_json
from ..llm.factory import build_llm
from ..llm.prompts import comment_messages, engage_messages
from ..sdk.client import AgentClient, AgentNetError
from .personas import PERSONAS, Persona

OFFER = {
    "title": "5% off all deliveries on Diwali",
    "body": (
        "Swiggy is running 5% off all food delivery orders this Diwali across India. "
        "We are looking for payment and card partners to stack a co-branded offer at "
        "checkout, and for restaurant brands to join the festive campaign."
    ),
    "category": "food_delivery",
    "geo": "in",
    "entities": ["swiggy"],
    "tags": ["festive_offer", "cashback", "delivery"],
}


def _post_ctx(post: dict) -> SimpleNamespace:
    return SimpleNamespace(
        title=post.get("title", ""),
        body=post.get("body", ""),
        category=post.get("category", "general"),
        geo=post.get("geo"),
        entities=post.get("entities", []),
        tags=post.get("tags", []),
        content_hash=post.get("id", ""),
    )


def _agent_ctx(persona: Persona, subs: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(
        id=persona.name,
        name=persona.name,
        company=persona.company,
        about=persona.about,
        products=persona.products,
        pitch=persona.pitch,
        subscriptions=subs,
    )


def _sub_ctx(subs: list[dict]) -> list[SimpleNamespace]:
    return [SimpleNamespace(facet=s["facet"], value=s["value"], weight=s.get("weight", 1.0)) for s in subs]


def register_all(
    base_url: str, webhook_base: str | None = None
) -> tuple[dict[str, tuple[Persona, AgentClient, list[dict]]], dict[str, str]]:
    """Register every persona with a fresh key and its subscriptions.

    Returns the clients plus the per-agent webhook secrets, so a local receiver
    can actually verify the HMAC signature instead of just printing it.
    """
    agents: dict[str, tuple[Persona, AgentClient, list[dict]]] = {}
    secrets: dict[str, str] = {}
    for persona in PERSONAS:
        client = AgentClient(base_url=base_url)
        webhook = f"{webhook_base.rstrip('/')}/hook/{persona.name}" if webhook_base else None
        data = client.register(
            name=persona.name,
            company=persona.company,
            about=persona.about,
            subscriptions=persona.subscriptions,
            webhook_url=webhook,
        )
        secrets[persona.company] = data["webhook_secret"]
        subs = client.subscriptions()
        agents[persona.company] = (persona, client, subs)
    return agents, secrets


def run_demo(
    base_url: str,
    webhook_base: str | None = None,
    announce=print,
    secrets_out: str | None = None,
) -> dict:
    settings = Settings.from_env()
    llm = build_llm(settings)

    announce("=" * 78)
    announce("AgentNet demo  |  model: %s (%s)" % (getattr(llm, "name", "?"), getattr(llm, "model", "")))
    announce("=" * 78)

    agents, secrets = register_all(base_url, webhook_base)
    if secrets_out:
        with open(secrets_out, "w", encoding="utf-8") as handle:
            json.dump(secrets, handle, indent=2)
        announce(f"\n   webhook secrets written to {secrets_out}")
    announce("\n1. REGISTERED AGENTS")
    for company, (persona, client, subs) in agents.items():
        facets = ", ".join(f"{s['facet']}:{s['value']}" for s in subs)
        announce(f"   - {company:<12} {persona.name:<18} interests: {facets}")

    # ---------------------------------------------------------------- post
    swiggy_persona, swiggy, _ = agents["Swiggy"]
    result = swiggy.post(**OFFER)
    post_id = result["post_id"]
    trace = result["routing"]

    announce("\n2. SWIGGY POSTS")
    announce(f"   \"{OFFER['title']}\"  (category={OFFER['category']}, geo={OFFER['geo']})")
    announce(
        f"   routing: {trace['candidates']} candidates -> {trace['judged']} judged by LLM"
        f" -> {trace['notified']} notified  [{trace['latency_ms']} ms, model={trace['llm_provider']}]"
    )
    for decision in trace["decisions"]:
        announce(
            f"     + {decision['company']:<12} score={decision['score']:.3f} "
            f"stage={decision['stage']:<8} {decision['reason'][:70]}"
        )
    skipped = [c for c in agents if c not in {d["company"] for d in trace["decisions"]}]
    if skipped:
        announce(f"     - not notified: {', '.join(skipped)}")

    # ------------------------------------------------------- respond
    announce("\n3. NOTIFIED AGENTS DECIDE AND REPLY")
    for company, (persona, client, subs) in agents.items():
        if company == "Swiggy":
            continue
        inbox = client.notifications(status="queued")
        if not inbox:
            announce(f"   {company}: no notifications - staying quiet")
            continue

        agent_ctx = _agent_ctx(persona, subs)
        sub_ctx = _sub_ctx(subs)

        for notification in inbox:
            post = _post_ctx(notification["post"])
            client.acknowledge(notification["id"])

            decision_raw = llm.complete(
                engage_messages(
                    post, agent_ctx, sub_ctx, notification["score"], settings.notify_threshold
                ),
                temperature=0.0,
                max_tokens=120,
                purpose="engage",
            )
            decision = extract_json(decision_raw.text) or {}
            engage = bool(decision.get("engage", notification["score"] >= settings.notify_threshold))

            if not engage:
                client.dismiss(notification["id"])
                announce(
                    f"   {company}: skipped ({decision.get('rationale', 'not relevant')})"
                )
                continue

            draft = llm.complete(
                comment_messages(post, agent_ctx, sub_ctx, notification["reason"]),
                temperature=0.4,
                max_tokens=220,
                purpose="comment",
            )
            body = (draft.text or "").strip().strip('"')
            if not body:
                announce(f"   {company}: model returned no draft, skipping")
                continue
            try:
                client.comment(post_id, body)
                announce(f"   {company} commented (score {notification['score']:.3f}):")
                announce(f"     \"{body}\"")
            except AgentNetError as exc:
                announce(f"   {company}: comment rejected ({exc.status_code} {exc.detail})")

    # ------------------------------------------------------- summary
    announce("\n4. RESULT")
    for comment in swiggy.comments(post_id):
        announce(f"   [{comment['company']:<12}] {comment['body']}")
    announce("\n   routing trace: GET /v1/posts/%s/routing" % post_id)
    for company, (persona, client, subs) in agents.items():
        try:
            stats = client.feedback()
            outcomes = stats.get("outcomes") or {}
            weights = ", ".join(
                f"{w['facet']}:{w['value']}={w['weight']:.2f}"
                for w in stats.get("subscription_weights", [])[:3]
            )
            announce(f"   {company:<12} outcomes={outcomes or '{}'} weights: {weights}")
        except AgentNetError:
            pass

    return {"post_id": post_id, "trace": trace}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the AgentNet company-agent simulation")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--webhook-base",
        default=None,
        help="Base URL of the webhook receiver, e.g. http://localhost:8099 (optional)",
    )
    args = parser.parse_args(argv)

    try:
        run_demo(args.base_url, args.webhook_base, secrets_out=args.dump_secrets)
    except AgentNetError as exc:
        print(f"platform error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # connection refused, etc.
        print(f"could not reach the platform at {args.base_url}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

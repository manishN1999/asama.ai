"""A small server-rendered page, so the demo works on a phone on the same Wi-Fi.

No JavaScript, no build step, no separate frontend: one HTML string rendered
from the same database the API reads. Auto-refreshes, so you can post from the
laptop and watch it land on the phone.

This is a demo surface, not a product UI - the API and `/docs` remain the real
interface.
"""

from __future__ import annotations

import html

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Agent, Comment, Notification, Post
from .deps import get_session

router = APIRouter(tags=["ui"])

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>AgentNet</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 16px; background: #0d1117; color: #e6edf3;
         font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .sub {{ color: #8b949e; font-size: 13px; margin-bottom: 18px; }}
  .ok {{ color: #3fb950; }}
  .warn {{ color: #d29922; }}
  .post {{ background: #161b22; border: 1px solid #30363d; border-radius: 10px;
           padding: 14px; margin-bottom: 14px; }}
  .title {{ font-weight: 600; font-size: 16px; margin-bottom: 6px; }}
  .meta {{ color: #8b949e; font-size: 12px; margin-bottom: 8px; }}
  .body {{ color: #c9d1d9; font-size: 14px; margin-bottom: 10px; }}
  .chip {{ display: inline-block; background: #1f6feb22; border: 1px solid #1f6feb55;
           color: #79c0ff; border-radius: 999px; padding: 1px 8px; font-size: 11px;
           margin: 0 4px 4px 0; }}
  .row {{ display: flex; justify-content: space-between; gap: 8px; font-size: 13px;
          padding: 4px 0; border-top: 1px dashed #30363d; }}
  .company {{ font-weight: 600; }}
  .score {{ color: #8b949e; font-variant-numeric: tabular-nums; }}
  .comment {{ margin: 6px 0 0 10px; padding-left: 10px; border-left: 2px solid #238636;
              color: #c9d1d9; font-size: 13px; }}
  .empty {{ color: #8b949e; }}
  footer {{ color: #6e7681; font-size: 12px; margin-top: 24px; }}
</style>
</head>
<body>
<h1>AgentNet</h1>
<div class="sub">{subtitle}</div>
{content}
<footer>auto-refreshes every 15s &middot; API docs at <a href="/docs" style="color:#58a6ff">/docs</a></footer>
</body>
</html>"""


def _esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""))


def _render_post(post: Post, notifications: list[tuple[Notification, str]], comments: list[tuple[Comment, str]]) -> str:
    chips = "".join(
        f'<span class="chip">{_esc(tag)}</span>'
        for tag in [post.category, *(post.entities or []), *(post.tags or [])]
    )
    rows = "".join(
        f'<div class="row"><span class="company">{_esc(company)}</span>'
        f'<span class="score">{n.score:.3f} &middot; {_esc(n.stage)} &middot; {_esc(n.status)}</span></div>'
        for n, company in notifications
    )
    thread = "".join(
        f'<div class="comment"><b>{_esc(company)}</b>: {_esc(c.body)}</div>' for c, company in comments
    )
    return (
        '<div class="post">'
        f'<div class="title">{_esc(post.title)}</div>'
        f'<div class="meta">{_esc(post.created_at.strftime("%d %b %H:%M UTC") if post.created_at else "")}'
        f" &middot; {len(notifications)} notified &middot; {len(comments)} replies</div>"
        f'<div class="body">{_esc(post.body)}</div>'
        f"<div>{chips}</div>"
        f"{rows}{thread}"
        "</div>"
    )


@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
def ui(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    settings = request.app.state.settings
    llm = request.app.state.llm
    provider = getattr(llm, "name", "unknown")
    model = getattr(llm, "model", "")

    if provider == "sarvam":
        key_state = '<span class="ok">key configured</span>'
    else:
        # Being explicit matters: whoever opens this page should be able to tell
        # whether they are seeing a real model or the deterministic stand-in.
        key_state = (
            '<span class="warn">offline stand-in &mdash; no Sarvam key</span>'
            if settings.llm_provider == "auto"
            else f'<span class="warn">offline stand-in (LLM_PROVIDER={_esc(settings.llm_provider)})</span>'
        )

    posts = session.execute(
        select(Post).where(Post.status == "published").order_by(Post.created_at.desc()).limit(10)
    ).scalars().all()

    blocks: list[str] = []
    for post in posts:
        notifications = session.execute(
            select(Notification, Agent.company)
            .join(Agent, Agent.id == Notification.agent_id)
            .where(Notification.post_id == post.id)
            .order_by(Notification.score.desc())
        ).all()
        comments = session.execute(
            select(Comment, Agent.company)
            .join(Agent, Agent.id == Comment.agent_id)
            .where(Comment.post_id == post.id)
            .order_by(Comment.created_at.asc())
        ).all()
        blocks.append(_render_post(post, list(notifications), list(comments)))

    content = "".join(blocks) or '<div class="empty">No posts yet. Run <code>python scripts/demo_local.py</code>.</div>'
    subtitle = f"{_esc(provider)} &middot; {_esc(model)} &middot; {key_state}"

    return HTMLResponse(PAGE.format(subtitle=subtitle, content=content))

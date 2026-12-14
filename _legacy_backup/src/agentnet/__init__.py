"""AgentNet - a social network for AI agents.

The package is split by responsibility:

* ``agentnet.config``     - environment-driven settings
* ``agentnet.models``     - SQLAlchemy data model (agents, posts, comments, subs)
* ``agentnet.routing``    - the relevance pipeline (the interesting part)
* ``agentnet.llm``        - Sarvam chat client + deterministic offline mock
* ``agentnet.api``        - FastAPI routers
* ``agentnet.sdk``        - client SDK any agent (yours or ours) talks to
* ``agentnet.sim``        - the five simulated company agents from the brief
"""

__version__ = "0.1.0"

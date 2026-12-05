"""ForgeOS control layer.

Owns orchestration concerns only: agents, workflows, AI providers, decision engines,
tools and execution adapters. It knows nothing about users, sessions, HTTP or the
database; forge-api authorizes a request first and then hands this layer an
``ExecutionContext`` built from server-side adapters.
"""

__version__ = "0.1.0"

"""Literature mapper backend services.

Module layout (signatures are the shared contract in
docs/dev/lit-wizard/IMPLEMENTATION.md):

- keys: the X-Mapper-Keys header and credential hashing
- context: per-request contextvars (project, keys) and the FastAPI deps
- clients: pooled bibliofabric clients with the shared HTTP cache
- costs: OpenAlex call classes, prices, per-project daily spend
- requestlog: async batched writes into mapper_requests
- works: canon store, lookup/merge, the mapper_works projection
- jobs: in-process asyncio jobs with mapper_jobs rows
- projects: projects, paper states, events
"""

from . import clients, context, costs, jobs, keys, projects, requestlog, works

__all__ = [
    "clients",
    "context",
    "costs",
    "jobs",
    "keys",
    "projects",
    "requestlog",
    "works",
]

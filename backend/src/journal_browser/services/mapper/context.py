"""Per-request mapper context: the project id and the browser keys.

Both are contextvars so that code several layers below the router (client
builders, request-log listeners) can read them without threading
arguments through every signature. `asyncio.create_task` copies the
current context, so a job started from a request keeps the requester's
project and keys (jobs.py re-sets them explicitly for clarity).
"""

from collections.abc import AsyncIterator
from contextvars import ContextVar
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...models import MapperProject
from . import projects
from .keys import KEY_HEADER, MapperKeys, parse_keys_header

current_project: ContextVar[str | None] = ContextVar("mapper_project", default=None)
# MapperKeys is frozen, so sharing one instance as the default is safe.
current_keys: ContextVar[MapperKeys] = ContextVar("mapper_keys", default=MapperKeys())  # noqa: B039

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def keys_from_request(request: Request) -> MapperKeys:
    """Parse the X-Mapper-Keys header of the current request."""
    return parse_keys_header(request.headers.get(KEY_HEADER))


async def mapper_context(
    project_id: str, request: Request, session: SessionDep
) -> AsyncIterator[MapperProject]:
    """Resolve the project (404 for an unknown id) and set the context
    contextvars for the rest of the request."""
    project = await projects.get(session, project_id)
    if project is None:
        raise HTTPException(status_code=404)
    project_token = current_project.set(project.id)
    keys_token = current_keys.set(keys_from_request(request))
    try:
        yield project
    finally:
        current_project.reset(project_token)
        current_keys.reset(keys_token)


ProjectDep = Annotated[MapperProject, Depends(mapper_context)]
